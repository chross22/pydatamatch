"""Access environmental data from the Copernicus Marine Service.

The Python counterpart of datamatch's ``accessCopernicus()``. Where the R
package shells out to the ``copernicusmarine`` command-line client, this one
imports the official Python package directly — same service, one less moving
part. Credentials are the ones ``copernicusmarine login`` stores.

Each time step is downloaded once into the cache (see ``_cache``) and read
locally after that, so re-running a call retries only what failed.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from ._cache import cache_file
from ._dates import parse_dates, stop_if_future
from .variables import COPERNICUS_VARIABLES, infer_dataset, resolve_variables

_FREQUENCIES = ("monthly", "daily")

# The time step a Copernicus dataset id declares, e.g. "..._P1M-m", "..._P1D",
# "..._PT1H": P1M monthly, P1D daily, PT<n>H sub-daily.
_STEP_PATTERN = re.compile(r"_P(T\d+H|1D|1M)(?:-|$)")


def access_copernicus(
    variables,
    years=None,
    months=None,
    bounding_box: dict | None = None,
    dates=None,
    frequency: str | None = None,
    depth=(0.0, 1.0),
    product_id: str | None = None,
    dataset_id: str | None = None,
    n_workers: int = 4,
    overwrite: bool = False,
) -> pd.DataFrame:
    """Fetch a Copernicus dataset over a box and time range as a DataFrame.

    Parameters
    ----------
    variables:
        Names from the catalog (``"SST"``, ``"CHL"``, ``"MLD"``), raw
        Copernicus codes, or a mixture. Catalog names carry through to the
        result, so a request for ``"SST"`` returns a column called ``SST``
        rather than ``thetao``.
    years, months:
        Whole months to fetch. Required unless ``dates`` names the time
        steps itself.
    bounding_box:
        ``{"xmin": ..., "xmax": ..., "ymin": ..., "ymax": ...}`` in degrees.
    dates:
        Exact dates to fetch — YYYYMMDD, YYYY-MM-DD, or date objects.
        Implies ``frequency="daily"`` and replaces ``years``/``months``.
        This is the argument to use when matching daily data to
        observations: take the dates from the observations themselves.
    frequency:
        ``"monthly"`` (the default) or ``"daily"``. Note the cost of daily:
        three months is ~91 downloads rather than 3.
    depth:
        ``(min, max)`` in metres. The default selects the surface level.
    product_id, dataset_id:
        Optional when every requested variable is in the catalog, which
        knows where each one lives. Only ``dataset_id`` is needed to fetch;
        raw codes need just that. ``product_id`` is recorded in
        ``df.attrs["product"]``, and when the dataset is inferred it is
        checked against the product the catalog names.
    n_workers:
        Concurrent downloads. The limit is the service, not local cores, so
        keep it modest.
    overwrite:
        Re-download steps already in the cache.

    Returns
    -------
    pandas.DataFrame
        One row per grid cell and time step: ``x``, ``y``, one column per
        variable, and ``YEAR``/``MONTH``/``DAY``. ``df.attrs`` records the
        temporal ``step`` and the ``source`` for provenance, which
        ``match_data`` reads.
    """
    if isinstance(variables, str):
        variables = [variables]
    if bounding_box is None:
        raise ValueError("`bounding_box` is required: a dict with xmin, xmax, ymin, ymax.")
    missing_keys = {"xmin", "xmax", "ymin", "ymax"} - set(bounding_box)
    if missing_keys:
        raise ValueError(f"`bounding_box` is missing: {', '.join(sorted(missing_keys))}")

    for name in variables:
        entry = COPERNICUS_VARIABLES.get(name)
        if entry is not None and entry.derived:
            raise NotImplementedError(
                f"{name} is a derived variable (deepest wet level of "
                f"'{entry.derived['from']}'), which this port does not "
                "compute yet. Fetch the column with the raw code and derive "
                "it yourself, or use the R package for now."
            )

    frequency_given = frequency is not None
    if frequency_given and frequency not in _FREQUENCIES:
        raise ValueError(f"`frequency` must be one of {_FREQUENCIES}.")

    if dates is not None:
        dates = parse_dates(dates)
        if years is not None or months is not None:
            raise ValueError(
                "`dates` already names which time steps to fetch, so `years` "
                "and `months` are not used with it."
            )
        if frequency_given and frequency == "monthly":
            raise ValueError(
                "`dates` names days to fetch, but frequency='monthly' was "
                "given. A monthly mean has one field per month, so a date "
                "within it selects nothing."
            )
        frequency = "daily"
    else:
        if years is None or months is None:
            raise ValueError(
                "`years` and `months` are required, unless `dates` names the "
                "exact dates to fetch."
            )
        frequency = frequency or "monthly"
        years = [int(y) for y in np.atleast_1d(years)]
        months = [int(m) for m in np.atleast_1d(months)]
        if not years or not months:
            raise ValueError("`years` and `months` must each name at least one value.")
        bad_months = [m for m in months if not 1 <= m <= 12]
        if bad_months:
            raise ValueError(f"`months` must be 1-12; got {bad_months}.")

    # A variable named twice is fetched and returned once.
    variables = list(dict.fromkeys(variables))
    codes, out_names = resolve_variables(variables)
    # Two names for one code ("SST" and "thetao") share one download.
    fetch_codes = list(dict.fromkeys(codes))

    # Only the dataset is needed to fetch; a given dataset_id is used as is,
    # so raw codes need nothing else.
    if dataset_id is None:
        inferred_product, dataset_id = infer_dataset(variables, frequency=frequency)
        if product_id is not None and product_id != inferred_product:
            raise ValueError(
                f"`product_id` is {product_id}, but the catalog serves these "
                f"variables from {inferred_product} ({dataset_id}). Drop "
                "`product_id`, or pass the `dataset_id` you mean as well."
            )
        product_id = inferred_product

    daily = _is_daily(dataset_id, frequency, frequency_given, dates is not None)

    # One work item per time step: its date and its cache path, resolved once
    # so the download and read phases agree on where the file is.
    if dates is not None:
        step_dates = dates
    elif daily:
        step_dates = [
            _dt.date(y, m, d)
            for y in years for m in months
            for d in range(1, calendar.monthrange(y, m)[1] + 1)
        ]
    else:
        step_dates = [_dt.date(y, m, 1) for y in years for m in months]

    # Checked on every step, not just the first of the latest month: a daily
    # request for the current month would otherwise queue the days to come.
    stop_if_future(step_dates, "Copernicus")

    items = [
        {"time": d, "path": cache_file(dataset_id, d, fetch_codes, bounding_box, depth)}
        for d in step_dates
    ]

    needed = [i for i in items if overwrite or not i["path"].exists()]
    if needed:
        _download(needed, dataset_id, fetch_codes, bounding_box, depth,
                  daily=daily, n_workers=n_workers)

    frames = [_read_step(i, codes, out_names) for i in items]
    out = pd.concat(frames, ignore_index=True)
    out.attrs["step"] = "day" if daily else "month"
    out.attrs["source"] = f"copernicus:{dataset_id}"
    out.attrs["product"] = product_id
    return out


def _is_daily(dataset_id, frequency, frequency_given, from_dates) -> bool:
    """Whether to fetch day by day, refusing a dataset whose step disagrees.

    The dataset id declares its own time step. A request whose step is
    different would fetch windows the dataset cannot fill: days from a
    monthly mean select nothing, and a month of an hourly dataset is several
    hundred fields that would all be labelled with one date.
    """
    found = _STEP_PATTERN.search(dataset_id)
    step = found.group(1) if found else None
    if step is not None and step.startswith("T"):
        raise NotImplementedError(
            f"{dataset_id} is a sub-daily (P{step}) dataset. Hourly fields are "
            "not supported yet: there is no HOUR column to label them with."
        )
    if step == "1M" and frequency == "daily":
        asked = "`dates`" if from_dates else "frequency='daily'"
        raise ValueError(
            f"{dataset_id} holds monthly means, but {asked} asks for days. "
            "Use the dataset's daily (P1D) counterpart."
        )
    if step == "1D" and frequency_given and frequency == "monthly":
        raise ValueError(
            f"{dataset_id} holds daily fields, but frequency='monthly' was "
            "given. Use the dataset's monthly (P1M) counterpart, or "
            "frequency='daily'."
        )
    return step == "1D" or frequency == "daily"


def _download(items, dataset_id, codes, bounding_box, depth, daily, n_workers):
    """Download the missing steps, a few at a time, collecting every failure.

    A step that fails does not abort the others: every one is attempted, the
    successes stay in the cache, and the error names each failure — so
    re-running the same call retries only those.
    """
    import copernicusmarine  # deferred: only a real fetch needs credentials

    def fetch(item):
        day = item["time"]
        if daily:
            start = _dt.datetime.combine(day, _dt.time.min)
            end = _dt.datetime.combine(day, _dt.time.max)
        else:
            # A monthly mean is one field somewhere in the month, so the
            # window is the whole month.
            last = calendar.monthrange(day.year, day.month)[1]
            start = _dt.datetime(day.year, day.month, 1)
            end = _dt.datetime(day.year, day.month, last, 23, 59, 59)
        # Written under a temporary name and renamed into place only once
        # complete, so a run killed mid-download never leaves a file that a
        # later run would take for a cached step.
        part = item["path"].with_name(f"{item['path'].stem}.{uuid.uuid4().hex[:8]}.part.nc")
        try:
            copernicusmarine.subset(
                dataset_id=dataset_id,
                variables=list(codes),
                minimum_longitude=bounding_box["xmin"],
                maximum_longitude=bounding_box["xmax"],
                minimum_latitude=bounding_box["ymin"],
                maximum_latitude=bounding_box["ymax"],
                start_datetime=start,
                end_datetime=end,
                minimum_depth=depth[0],
                maximum_depth=depth[1],
                output_filename=part.name,
                output_directory=str(part.parent),
                overwrite=True,
                disable_progress_bar=True,
            )
            if not part.exists():
                raise RuntimeError("the service reported success but wrote no file")
            os.replace(part, item["path"])
            return None
        except Exception as e:  # noqa: BLE001 - reported, not swallowed
            part.unlink(missing_ok=True)  # never cache a truncated file
            return f"  {day.isoformat()}: {e}"

    workers = max(1, min(n_workers, len(items)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        failures = [f for f in pool.map(fetch, items) if f is not None]

    if failures:
        raise RuntimeError(
            f"{len(failures)} of {len(items)} time step(s) could not be "
            "downloaded:\n" + "\n".join(failures) +
            "\nThe steps that did succeed are cached, so re-running this "
            "call retries only the failures."
        )


def _read_step(item, codes, out_names) -> pd.DataFrame:
    """Read one cached time step into a flat DataFrame.

    Columns take the names the caller asked for, so requesting "SST" yields
    a column called SST rather than thetao.
    """
    import xarray as xr

    day = item["time"]
    with xr.open_dataset(item["path"]) as ds:
        missing = [c for c in codes if c not in ds.data_vars]
        if missing:
            raise RuntimeError(
                f"The download for {day.isoformat()} did not return: "
                f"{', '.join(missing)}. It contains: "
                f"{', '.join(ds.data_vars)}. That variable may not exist in "
                "this dataset, or may not be served at the requested depth "
                "or date."
            )
        ds = ds[list(dict.fromkeys(codes))]
        # More than one time step would all be labelled with this one date.
        if "time" in ds.dims and ds.sizes["time"] > 1:
            raise RuntimeError(
                f"The download for {day.isoformat()} holds {ds.sizes['time']} "
                "time steps, where one was expected. The dataset's time step "
                "does not match the request's frequency."
            )
        # A depth range spanning several model levels would silently multiply
        # the rows; say which levels rather than mislabelling anything.
        if "depth" in ds.dims and ds.sizes["depth"] > 1:
            levels = ", ".join(f"{d:.3f}" for d in ds["depth"].values)
            raise RuntimeError(
                f"The depth range returned several model levels: {levels}. "
                "Request a single level, e.g. depth=(0, 1)."
            )
        # Only time and depth are squeezed: a box one cell wide or tall has
        # a length-1 longitude or latitude that must survive as a column.
        single = [d for d in ("time", "depth") if d in ds.dims and ds.sizes[d] == 1]
        df = ds.squeeze(single, drop=True).to_dataframe().reset_index()

    lon = next((c for c in df.columns if c.lower() in ("longitude", "lon", "x")), None)
    lat = next((c for c in df.columns if c.lower() in ("latitude", "lat", "y")), None)
    if lon is None or lat is None:
        raise RuntimeError(
            f"Could not find longitude/latitude columns in {sorted(df.columns)}."
        )

    # Built column by column so one code can feed two names ("SST", "thetao").
    df = pd.DataFrame(
        {"x": df[lon], "y": df[lat], **{n: df[c] for c, n in zip(codes, out_names)}}
    )
    # Land and clipped cells hold nothing for any variable; drop them, as the
    # R version does, rather than returning a grid of NA rows.
    df = df.dropna(how="all", subset=out_names).reset_index(drop=True)
    df["YEAR"] = day.year
    df["MONTH"] = day.month
    df["DAY"] = day.day
    return df
