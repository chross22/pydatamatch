"""Match one set of points to another in space and time.

The Python counterpart of datamatch's ``matchData()``: a spatiotemporal
nearest-neighbour join between two tables that carry coordinates and
``YEAR``/``MONTH``/``DAY`` columns. Neither side has to be species
observations or environmental data — stations against a covariate grid, tag
positions against a model field, one gridded product against another.

The contract, carried over from the R version:

- One row out per row of ``dat``, in the same order, whatever happens. A
  period ``source`` does not cover gives NaN for its columns and a warning
  naming the periods, rather than dropping rows — a silent change in row
  count is a worse outcome than a visible gap.
- ``dat`` keeps its own columns. A ``source`` column that collides with a
  name already in ``dat`` is suffixed ``.matched``.
- Each joined column gets a companion ``<var>_source`` naming where it came
  from, so a table with several sources chained onto it still says which
  produced what.

Nearest means nearest on the sphere: coordinates are taken as degrees and
compared as points on the unit sphere, so a degree of longitude counts for
less toward the poles, and -180/180 and 0-360 longitudes meet correctly.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

_TIME_COLUMNS = ("YEAR", "MONTH", "DAY", "HOUR")

# Day-of-year columns are never a candidate for anything: "yearday" begins
# with "year" and would otherwise be taken as the year itself. The value is an
# ordinal day, so every row would land in a period no source covers.
_DAY_OF_YEAR_NAMES = frozenset(
    ["yearday", "dayofyear", "day_of_year", "jday", "julianday", "julian_day", "doy"]
)

_EARTH_RADIUS_KM = 6371.0088  # mean radius, IUGG

_RESOLUTION_KEYS = {
    "day": ["YEAR", "MONTH", "DAY"],
    "month": ["YEAR", "MONTH"],
    "year": ["YEAR"],
}


def match_data(
    dat: pd.DataFrame,
    source: pd.DataFrame,
    temporal_resolution: str = "auto",
    record_source: bool = True,
    max_distance_km: float | None = None,
) -> pd.DataFrame:
    """Join each row of ``dat`` to the nearest ``source`` point in its period.

    Parameters
    ----------
    dat:
        The points to add columns to. Needs longitude/latitude columns
        (recognised by prefix: ``lon``/``lat``, or ``x``/``y``), plus year
        and month columns, and a day column when matching daily. Columns
        whose names *begin* with those words are recognised, whatever their
        case, so ``Year`` and ``month_utc`` work but ``obs_month`` does not.
    source:
        The points to take values from — what ``access_copernicus`` returns:
        ``x``/``y`` coordinates, variable columns, and time columns.
    temporal_resolution:
        ``"auto"`` (the default) uses the step the access function recorded
        in ``source.attrs["step"]``, or infers it from the time steps
        present. Otherwise one of ``"day"``, ``"month"``, ``"year"``.
    record_source:
        Add a ``<var>_source`` column per joined column, naming the source,
        when ``source`` carries the stamp an access function leaves.
    max_distance_km:
        The furthest a match may be, in kilometres of great-circle distance.
        A row with no ``source`` point this close gets NaN, with a warning,
        rather than the value of a cell however far away: a point on land,
        or outside the box, would otherwise take the nearest wet cell's
        value. ``None`` (the default) sets no limit.

    Returns
    -------
    pandas.DataFrame
        ``dat`` with ``source``'s columns joined on, one row per input row,
        in the input order.
    """
    if temporal_resolution == "auto":
        temporal_resolution = detect_temporal_resolution(source)
    if temporal_resolution not in _RESOLUTION_KEYS:
        raise ValueError(
            f"`temporal_resolution` must be 'auto' or one of "
            f"{sorted(_RESOLUTION_KEYS)}, not {temporal_resolution!r}."
        )
    match_keys = _RESOLUTION_KEYS[temporal_resolution]
    if max_distance_km is not None and not max_distance_km > 0:
        raise ValueError(f"`max_distance_km` must be positive, not {max_distance_km!r}.")

    provenance = source.attrs.get("source")
    dat = standardize_time_columns(dat.copy(), match_keys)
    source = standardize_time_columns(source.copy(), match_keys, name="source")
    dat_x, dat_y = _coordinate_columns(dat, "dat")
    src_x, src_y = _coordinate_columns(source, "source")

    source_vars = [
        c for c in source.columns
        if c not in (*_TIME_COLUMNS, src_x, src_y)
    ]

    # Give a source column that shares a name with one in `dat` an explicit
    # ".matched" suffix, so nothing of dat's is overwritten or renamed. Its
    # provenance column counts too: dat's own "<var>_source" is dat's.
    records = record_source and provenance is not None
    collisions = [
        c for c in source_vars
        if c in dat.columns or (records and f"{c}_source" in dat.columns)
    ]
    if collisions:
        renames = {c: f"{c}.matched" for c in collisions}
        source = source.rename(columns=renames)
        source_vars = [renames.get(c, c) for c in source_vars]

    out = dat.reset_index(drop=True)
    src = source.reset_index(drop=True)

    # Group keys are normalised to tuples on both sides: a single key gives
    # scalar keys, which would never equal the tuple form and leave every
    # row of a yearly match unmatched.
    by = _group_by(match_keys)
    src_groups = {
        _as_tuple(k): np.asarray(idx)
        for k, idx in src.groupby(by, sort=False).groups.items()
    }
    src_xy = src[[src_x, src_y]].to_numpy(dtype=float)
    src_ok = np.isfinite(src_xy).all(axis=1)
    out_xy = out[[dat_x, dat_y]].to_numpy(dtype=float)
    _check_degrees(src_xy, "source", src_y)
    _check_degrees(out_xy, "dat", dat_y)
    src_xyz = _unit_vectors(src_xy)
    out_xyz = _unit_vectors(out_xy)

    # A row with no coordinate or no time cannot be placed, but it still
    # gets its row in the output, as NaN, rather than failing the match.
    incomplete = ~np.isfinite(out_xy).all(axis=1) | out[match_keys].isna().any(axis=1).to_numpy()

    # Position in `src` of each output row's match; -1 where there is none.
    pos = np.full(len(out), -1, dtype=np.intp)
    unmatched: list[str] = []
    too_far = 0

    for period, rows_idx in out.groupby(by, sort=False).groups.items():
        key = _as_tuple(period)
        if any(pd.isna(k) for k in key):
            continue  # reported with the incomplete rows below
        cand = src_groups.get(key)
        cand = cand[src_ok[cand]] if cand is not None else cand
        if cand is None or len(cand) == 0:
            unmatched.append("-".join(str(k) for k in key))
            continue
        rows = np.asarray(rows_idx)
        rows = rows[~incomplete[rows]]
        if len(rows) == 0:
            continue
        chord, nearest = cKDTree(src_xyz[cand]).query(out_xyz[rows])
        if max_distance_km is not None:
            near_enough = _chord_to_km(chord) <= max_distance_km
            too_far += int((~near_enough).sum())
            rows, nearest = rows[near_enough], nearest[near_enough]
        pos[rows] = cand[nearest]

    # Taken by reindexing rather than written into a float NaN column, so
    # each column keeps its own dtype (text, dates) and -1 becomes missing.
    for v in source_vars:
        out[v] = src[v].reindex(pos).set_axis(out.index)

    if unmatched:
        shown = ", ".join(unmatched[:5]) + (", ..." if len(unmatched) > 5 else "")
        warnings.warn(
            f"No data in `source` for {len(unmatched)} period(s); matched "
            f"columns set to NaN for: {shown}",
            stacklevel=2,
        )
    if too_far:
        warnings.warn(
            f"{too_far} row(s) of `dat` are further than {max_distance_km} km "
            "from any `source` point in their period; matched columns set to "
            "NaN for them.",
            stacklevel=2,
        )
    if incomplete.any():
        warnings.warn(
            f"{int(incomplete.sum())} row(s) of `dat` have a missing coordinate "
            "or time value; matched columns set to NaN for them.",
            stacklevel=2,
        )

    if records:
        for v in source_vars:
            out[f"{v}_source"] = provenance

    return out


def detect_temporal_resolution(source: pd.DataFrame) -> str:
    """Infer the temporal resolution of ``source``'s time steps.

    The step the access function recorded is trusted over inspection: a
    ``dates`` request of one date per month — survey dates, typically — is
    indistinguishable from monthly data by looking, and guessing monthly
    there would quietly ignore the day.

    Otherwise: more than one day within any month means daily, more than one
    month within any year means monthly. Annual is inferred only with
    positive evidence — several years, each stamped on the same single
    month. Everything else falls back to monthly, because guessing too
    coarse silently matches the wrong time step, whereas guessing too fine
    leaves rows unmatched and warns.
    """
    recorded = source.attrs.get("step")
    if recorded in _RESOLUTION_KEYS:
        return recorded

    # Time columns are recognised whatever their case, as when matching: a
    # lowercase "day" overlooked here would make daily data look monthly,
    # and every row would take the first day of its month.
    source = source.rename(columns={
        c: c.upper() for c in source.columns
        if isinstance(c, str) and c.upper() in ("YEAR", "MONTH", "DAY")
        and c.upper() not in source.columns
    })
    have = [c for c in ("YEAR", "MONTH", "DAY") if c in source.columns]
    times = source[have].drop_duplicates()
    if {"YEAR", "MONTH", "DAY"} <= set(have):
        if (times.groupby(["YEAR", "MONTH"])["DAY"].nunique() > 1).any():
            return "day"
    if {"YEAR", "MONTH"} <= set(have):
        if (times.groupby("YEAR")["MONTH"].nunique() > 1).any():
            return "month"
        if times["YEAR"].nunique() > 1 and times["MONTH"].nunique() == 1:
            return "year"
    return "month"


def _check_degrees(xy: np.ndarray, name: str, lat_col: str) -> None:
    """Refuse coordinates that cannot be degrees, such as projected metres."""
    lat = xy[:, 1]
    if np.any(np.abs(lat[np.isfinite(lat)]) > 90):
        raise ValueError(
            f"`{name}` column '{lat_col}' has values beyond +/-90, so it is not "
            "latitude in degrees. Coordinates must be longitude/latitude in "
            "degrees; a projected grid needs converting first."
        )


def _unit_vectors(xy: np.ndarray) -> np.ndarray:
    """Longitude/latitude in degrees as points on the unit sphere.

    Straight-line distance between these orders pairs exactly as
    great-circle distance does, so a k-d tree over them finds the nearest
    point on the sphere. Non-finite input gives non-finite rows, which the
    caller has already excluded.
    """
    lon, lat = np.radians(xy[:, 0]), np.radians(xy[:, 1])
    return np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])


def _chord_to_km(chord: np.ndarray) -> np.ndarray:
    return 2 * _EARTH_RADIUS_KM * np.arcsin(np.clip(chord / 2, 0, 1))


def _group_by(keys):
    """A single key by name, so pandas gives scalar group keys in every version."""
    return keys[0] if len(keys) == 1 else keys


def _as_tuple(key) -> tuple:
    return key if isinstance(key, tuple) else (key,)


def standardize_time_columns(dat: pd.DataFrame, match_keys, name: str = "dat") -> pd.DataFrame:
    """Rename ``dat``'s time columns to YEAR/MONTH/DAY.

    Only the columns the requested match keys need are required, so monthly
    matching works on data that has no day column at all. Recognition is by
    prefix — ``Year``, ``month_utc`` — and an ambiguous or missing column is
    an error naming the candidates, so nothing has to be guessed at.
    """
    for key in match_keys:
        if key in dat.columns:
            continue
        prefix = key.lower()
        candidates = [
            c for c in dat.columns
            if c.lower().startswith(prefix) and c.lower() not in _DAY_OF_YEAR_NAMES
        ]
        # An exact match wins over a mere prefix match, so a dataset carrying
        # both "day" and "day_night" resolves to "day".
        exact = [c for c in candidates if c.lower() == prefix]
        if len(exact) == 1:
            candidates = exact
        if len(candidates) == 0:
            near = [c for c in dat.columns if prefix in c.lower()]
            hint = (
                f" These have a similar name but were not used: "
                f"{', '.join(near)}. Rename the intended one to '{key}'."
                if near else ""
            )
            raise ValueError(
                f"`{name}` has no column for '{key}' (looked for names starting "
                f"with '{prefix}'). It is required to match at this temporal "
                f"resolution.{hint}"
            )
        if len(candidates) > 1:
            raise ValueError(
                f"`{name}` has multiple candidate '{key}' columns: "
                f"{', '.join(candidates)}. Rename the intended one to '{key}'."
            )
        dat = dat.rename(columns={candidates[0]: key})
    return dat


def _coordinate_columns(df: pd.DataFrame, name: str) -> tuple[str, str]:
    """Find the longitude and latitude columns of one side of a match."""
    cols = {c.lower(): c for c in df.columns}
    # Exact names first, so lon/lat are never passed over for some other
    # column that merely starts with "x". Named geographic columns come
    # before x/y, which in a table that has both are often projected.
    for x_key, y_key in (("lon", "lat"), ("longitude", "latitude"), ("x", "y")):
        if x_key in cols and y_key in cols:
            return cols[x_key], cols[y_key]
    # Then prefixes, never on a time column: "YEAR", "year_utc" and
    # "yearday" begin with "y" and would otherwise be taken as the latitude.
    time_prefixes = tuple(k.lower() for k in _TIME_COLUMNS)
    candidates = {
        lc: c for lc, c in cols.items()
        if not lc.startswith(time_prefixes) and lc not in _DAY_OF_YEAR_NAMES
    }
    for x_key, y_key in (("lon", "lat"), ("x", "y")):
        x = next((c for lc, c in candidates.items() if lc.startswith(x_key)), None)
        y = next((c for lc, c in candidates.items() if lc.startswith(y_key)), None)
        if x is not None and y is not None:
            return x, y
    raise ValueError(
        f"`{name}` has no recognisable coordinate columns. Looked for x/y, "
        f"lon/lat, or longitude/latitude among: {', '.join(df.columns)}."
    )
