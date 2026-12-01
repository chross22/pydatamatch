import calendar
import datetime as dt
import sys
import types

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from pydatamatch import copernicus

BOX = {"xmin": -70, "xmax": -69, "ymin": 42, "ymax": 43}


class Fetched(Exception):
    """Raised by the stub download, carrying the steps it was handed."""


@pytest.fixture
def no_download(monkeypatch, tmp_path):
    monkeypatch.setenv("PYDATAMATCH_CACHE", str(tmp_path))

    def stub(items, dataset_id, *args, **kwargs):
        raise Fetched(dataset_id, items)

    monkeypatch.setattr(copernicus, "_download", stub)


def test_one_cell_wide_box_keeps_its_coordinates(tmp_path):
    ds = xr.Dataset(
        {"thetao": (("time", "depth", "latitude", "longitude"), np.ones((1, 1, 3, 1)))},
        coords={
            "time": [np.datetime64("2015-06-01")], "depth": [0.5],
            "latitude": [42.0, 42.5, 43.0], "longitude": [-70.0],
        },
    )
    path = tmp_path / "one.nc"
    ds.to_netcdf(path)
    df = copernicus._read_step({"time": dt.date(2015, 6, 1), "path": path}, ["thetao"], ["SST"])
    assert df["x"].tolist() == [-70.0] * 3
    assert df["y"].tolist() == [42.0, 42.5, 43.0]


def test_raw_code_needs_only_a_dataset_id(no_download):
    with pytest.raises(Fetched) as got:
        copernicus.access_copernicus(
            ["thetao"], years=2015, months=6, bounding_box=BOX,
            dataset_id="cmems_mod_glo_phy_my_0.083deg_P1M-m",
        )
    assert got.value.args[0] == "cmems_mod_glo_phy_my_0.083deg_P1M-m"


def test_daily_request_for_this_month_refuses_days_to_come(no_download):
    today = dt.date.today()
    if today.day == calendar.monthrange(today.year, today.month)[1]:
        pytest.skip("no day of this month is still to come")
    with pytest.raises(ValueError, match="have not happened yet"):
        copernicus.access_copernicus(
            ["SST"], years=today.year, months=today.month,
            frequency="daily", bounding_box=BOX,
        )


def test_empty_months_is_a_clear_error(no_download):
    with pytest.raises(ValueError, match="at least one"):
        copernicus.access_copernicus(["SST"], years=2015, months=[], bounding_box=BOX)


def test_monthly_dataset_refuses_daily_request(no_download):
    with pytest.raises(ValueError, match="monthly means"):
        copernicus.access_copernicus(
            ["thetao"], dates=["20150601"], bounding_box=BOX,
            dataset_id="cmems_mod_glo_phy_my_0.083deg_P1M-m",
        )


def test_daily_dataset_refuses_explicit_monthly(no_download):
    with pytest.raises(ValueError, match="daily fields"):
        copernicus.access_copernicus(
            ["thetao"], years=2015, months=6, frequency="monthly", bounding_box=BOX,
            dataset_id="cmems_mod_glo_phy_my_0.083deg_P1D-m",
        )


def test_hourly_dataset_refused(no_download):
    with pytest.raises(NotImplementedError, match="sub-daily"):
        copernicus.access_copernicus(
            ["eastward_wind"], years=2015, months=6, bounding_box=BOX,
            dataset_id="cmems_obs-wind_glo_phy_my_l4_0.125deg_PT1H",
        )


def test_product_id_checked_against_the_catalog(no_download):
    with pytest.raises(ValueError, match="GLOBAL_MULTIYEAR_PHY_001_030"):
        copernicus.access_copernicus(
            ["SST"], years=2015, months=6, bounding_box=BOX,
            product_id="GLOBAL_MULTIYEAR_BGC_001_029",
        )


def test_one_code_under_two_names_is_fetched_once(monkeypatch, tmp_path):
    monkeypatch.setenv("PYDATAMATCH_CACHE", str(tmp_path))
    seen = {}

    def stub(items, dataset_id, codes, *args, **kwargs):
        seen["codes"] = codes
        raise Fetched()

    monkeypatch.setattr(copernicus, "_download", stub)
    with pytest.raises(Fetched):
        copernicus.access_copernicus(
            ["SST", "thetao", "SST"], years=2015, months=6, bounding_box=BOX,
            dataset_id="cmems_mod_glo_phy_my_0.083deg_P1M-m",
        )
    assert seen["codes"] == ["thetao"]


def write_step(path, times=("2015-06-01",)):
    xr.Dataset(
        {"thetao": (("time", "latitude", "longitude"), np.ones((len(times), 2, 2)))},
        coords={
            "time": np.array(times, dtype="datetime64[ns]"),
            "latitude": [42.0, 43.0], "longitude": [-70.0, -69.0],
        },
    ).to_netcdf(path)


def test_one_code_under_two_names_gives_both_columns(tmp_path):
    path = tmp_path / "step.nc"
    write_step(path)
    df = copernicus._read_step(
        {"time": dt.date(2015, 6, 1), "path": path}, ["thetao", "thetao"], ["SST", "thetao"]
    )
    assert list(df.columns[:4]) == ["x", "y", "SST", "thetao"]


def test_several_time_steps_in_one_file_refused(tmp_path):
    path = tmp_path / "step.nc"
    write_step(path, times=("2015-06-01", "2015-06-02"))
    with pytest.raises(RuntimeError, match="2 time steps"):
        copernicus._read_step({"time": dt.date(2015, 6, 1), "path": path}, ["thetao"], ["SST"])


def fake_service(monkeypatch, behaviour):
    module = types.ModuleType("copernicusmarine")
    module.subset = behaviour
    monkeypatch.setitem(sys.modules, "copernicusmarine", module)


def test_interrupted_download_leaves_nothing_cached(monkeypatch, tmp_path):
    def half_then_fail(output_filename, output_directory, **kwargs):
        (tmp_path / output_filename).write_bytes(b"truncated")
        raise ConnectionError("dropped")

    fake_service(monkeypatch, half_then_fail)
    item = {"time": dt.date(2015, 6, 1), "path": tmp_path / "step.nc"}
    with pytest.raises(RuntimeError, match="dropped"):
        copernicus._download([item], "ds", ["thetao"], BOX, (0, 1), daily=False, n_workers=1)
    assert list(tmp_path.iterdir()) == []


def test_completed_download_lands_at_the_cache_path(monkeypatch, tmp_path):
    def whole(output_filename, output_directory, **kwargs):
        write_step(tmp_path / output_filename)

    fake_service(monkeypatch, whole)
    item = {"time": dt.date(2015, 6, 1), "path": tmp_path / "step.nc"}
    copernicus._download([item], "ds", ["thetao"], BOX, (0, 1), daily=False, n_workers=1)
    assert [p.name for p in tmp_path.iterdir()] == ["step.nc"]


def test_numpy_years_and_months_accepted(no_download):
    with pytest.raises(Fetched) as got:
        copernicus.access_copernicus(
            ["SST"], years=np.int64(2015), months=np.array([6, 7]), bounding_box=BOX
        )
    assert [i["time"] for i in got.value.args[1]] == [dt.date(2015, 6, 1), dt.date(2015, 7, 1)]


def test_month_out_of_range_is_a_clear_error(no_download):
    with pytest.raises(ValueError, match="1-12"):
        copernicus.access_copernicus(["SST"], years=2015, months=13, bounding_box=BOX)


def test_cached_steps_flow_through_to_a_match(monkeypatch, tmp_path):
    """The whole workflow offline: cached steps read back, then matched."""
    from pydatamatch import match_data
    from pydatamatch._cache import cache_file

    monkeypatch.setenv("PYDATAMATCH_CACHE", str(tmp_path))
    monkeypatch.setattr(copernicus, "_download", lambda *a, **k: pytest.fail("not cached"))
    dataset = "cmems_mod_glo_phy_my_0.083deg_P1D-m"
    for day, value in ((dt.date(2015, 6, 1), 10.0), (dt.date(2015, 6, 2), 20.0)):
        path = cache_file(dataset, day, ["thetao"], BOX, (0.0, 1.0))
        grid = np.array([[value, value + 1], [value + 2, np.nan]])  # one land cell
        xr.Dataset(
            {"thetao": (("time", "depth", "latitude", "longitude"), grid[None, None])},
            coords={
                "time": [np.datetime64(day, "ns")], "depth": [0.494],
                "latitude": [42.0, 43.0], "longitude": [-70.0, -69.0],
            },
        ).to_netcdf(path)

    env = copernicus.access_copernicus(["SST"], dates=["20150601", "2015-06-02"], bounding_box=BOX)
    assert len(env) == 6  # 2 days x 3 wet cells
    assert env.attrs == {
        "step": "day", "source": f"copernicus:{dataset}",
        "product": "GLOBAL_MULTIYEAR_PHY_001_030",
    }

    obs = pd.DataFrame({
        "Longitude": [-69.9, -69.1, -69.1], "Latitude": [42.1, 42.1, 42.9],
        "Year": [2015, 2015, 2015], "Month": [6, 6, 6], "Day": [2, 1, 1],
    })
    with pytest.warns(UserWarning, match="1 row.*25 km"):
        out = match_data(obs, env, max_distance_km=25)
    # The third point's nearest cell is land, so its nearest wet cell is
    # ~74 km away: beyond the limit, so NaN rather than a distant value.
    assert out["SST"].iloc[:2].tolist() == [20.0, 11.0]
    assert np.isnan(out["SST"].iloc[2])
    assert (out["SST_source"] == f"copernicus:{dataset}").all()
