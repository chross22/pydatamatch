import numpy as np
import pandas as pd
import pytest

from pydatamatch.match import (
    detect_temporal_resolution,
    match_data,
    standardize_time_columns,
)


def grid(year, month, sst):
    """A 2x2 source grid for one month, with a known value per cell."""
    return pd.DataFrame({
        "x": [-70.0, -69.0, -70.0, -69.0],
        "y": [42.0, 42.0, 43.0, 43.0],
        "SST": sst,
        "YEAR": year,
        "MONTH": month,
    })


def test_nearest_cell_in_the_same_period():
    source = pd.concat(
        [grid(2015, 1, [1.0, 2.0, 3.0, 4.0]), grid(2015, 2, [5.0, 6.0, 7.0, 8.0])],
        ignore_index=True,
    )
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "lon": [-69.9, -69.1], "lat": [42.1, 42.9],
        "year": [2015, 2015], "month": [1, 2],
    })
    out = match_data(dat, source)
    # Nearest to (-70, 42) in January is 1.0; nearest to (-69, 43) in February is 8.0.
    assert out["SST"].tolist() == [1.0, 8.0]


def test_row_count_and_order_preserved_with_gaps():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "lon": [-70.0, -70.0, -70.0], "lat": [42.0, 42.0, 42.0],
        "year": [2015, 2016, 2015], "month": [2, 1, 1],
    })
    with pytest.warns(UserWarning, match="2 period"):
        out = match_data(dat, source)
    assert len(out) == 3
    # Uncovered periods give NaN, in place, rather than dropped rows.
    assert np.isnan(out["SST"].iloc[0])
    assert np.isnan(out["SST"].iloc[1])
    assert out["SST"].iloc[2] == 1.0


def test_colliding_column_suffixed_not_overwritten():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "lon": [-70.0], "lat": [42.0], "year": [2015], "month": [1],
        "SST": [99.0],  # the caller's own SST column
    })
    out = match_data(dat, source)
    assert out["SST"].iloc[0] == 99.0
    assert out["SST.matched"].iloc[0] == 1.0


def test_provenance_column_recorded():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    source.attrs["source"] = "copernicus:cmems_mod_glo_phy_my_0.083deg_P1M-m"
    dat = pd.DataFrame({"lon": [-70.0], "lat": [42.0], "year": [2015], "month": [1]})
    out = match_data(dat, source)
    assert out["SST_source"].iloc[0].startswith("copernicus:")


def test_daily_matching_needs_a_day_column():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source["DAY"] = 5
    source.attrs["step"] = "day"
    dat = pd.DataFrame({"lon": [-70.0], "lat": [42.0], "year": [2015], "month": [1]})
    with pytest.raises(ValueError, match="'DAY'"):
        match_data(dat, source)


def test_detects_daily_from_time_steps():
    a = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    a["DAY"] = 1
    b = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    b["DAY"] = 2
    assert detect_temporal_resolution(pd.concat([a, b])) == "day"


def test_detects_monthly_from_time_steps():
    both = pd.concat([grid(2015, 1, [1.0] * 4), grid(2015, 2, [1.0] * 4)])
    assert detect_temporal_resolution(both) == "month"


def test_recorded_step_beats_inference():
    # One date per month looks monthly by inspection; the recorded step wins.
    one = grid(2015, 1, [1.0] * 4)
    one["DAY"] = 15
    one.attrs["step"] = "day"
    assert detect_temporal_resolution(one) == "day"


def test_day_of_year_columns_never_used():
    dat = pd.DataFrame({"yearday": [100], "month": [4]})
    with pytest.raises(ValueError, match="yearday"):
        standardize_time_columns(dat, ["YEAR", "MONTH"])


def test_prefix_match_with_exact_tiebreak():
    dat = pd.DataFrame({"Year": [2015], "month_utc": [4], "day": [2], "day_night": ["d"]})
    out = standardize_time_columns(dat, ["YEAR", "MONTH", "DAY"])
    assert {"YEAR", "MONTH", "DAY", "day_night"} <= set(out.columns)
    assert out["DAY"].iloc[0] == 2


def test_yearly_matching_matches():
    source = pd.concat(
        [grid(2015, 6, [1.0, 2.0, 3.0, 4.0]), grid(2016, 6, [5.0, 6.0, 7.0, 8.0])],
        ignore_index=True,
    )
    dat = pd.DataFrame({"lon": [-70.0, -69.0], "lat": [42.0, 43.0], "year": [2015, 2016]})
    out = match_data(dat, source, temporal_resolution="year")
    assert out["SST"].tolist() == [1.0, 8.0]


def test_exact_lon_lat_beat_an_x_prefixed_column():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    # x_id starts with "x" and YEAR with "y"; neither is a coordinate.
    dat = pd.DataFrame({
        "x_id": [7], "lon": [-69.9], "lat": [42.1], "year": [2015], "month": [1],
    })
    assert match_data(dat, source)["SST"].iloc[0] == 1.0


def test_prefix_coordinates_never_take_a_time_column():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "x_id": [7], "lon_dd": [-69.9], "lat_dd": [42.1], "year": [2015], "month": [1],
    })
    assert match_data(dat, source)["SST"].iloc[0] == 1.0


def test_missing_coordinate_gives_nan_not_an_error():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "lon": [np.nan, -69.0], "lat": [42.0, 43.0], "year": [2015, 2015], "month": [1, 1],
    })
    with pytest.warns(UserWarning, match="1 row"):
        out = match_data(dat, source)
    assert np.isnan(out["SST"].iloc[0])
    assert out["SST"].iloc[1] == 4.0


def test_missing_time_value_gives_nan_and_warns():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "lon": [-70.0, -70.0], "lat": [42.0, 42.0], "year": [np.nan, 2015], "month": [1, 1],
    })
    with pytest.warns(UserWarning, match="1 row") as caught:
        out = match_data(dat, source)
    assert np.isnan(out["SST"].iloc[0])
    assert out["SST"].iloc[1] == 1.0
    assert not [w for w in caught if "period" in str(w.message)]


def test_non_numeric_source_column_keeps_its_values(recwarn):
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0]).assign(flag=["a", "b", "c", "d"])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({"lon": [-69.0], "lat": [43.0], "year": [2015], "month": [1]})
    out = match_data(dat, source)
    assert out["flag"].tolist() == ["d"]
    assert not [w for w in recwarn if "incompatible dtype" in str(w.message)]


def test_source_time_columns_in_lowercase():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0]).rename(
        columns={"YEAR": "year", "MONTH": "month"}
    )
    dat = pd.DataFrame({"lon": [-70.0], "lat": [42.0], "year": [2015], "month": [1]})
    out = match_data(dat, source, temporal_resolution="month")
    assert out["SST"].iloc[0] == 1.0
    assert "month" not in out.columns.drop("MONTH")


def test_leftover_time_column_never_taken_as_latitude():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    # No latitude at all: an error, not a match on (x_cm, year_utc).
    dat = pd.DataFrame({
        "x_cm": [1], "lon_dd": [-70.0], "YEAR": [2015], "year_utc": [2015], "month": [1],
    })
    with pytest.raises(ValueError, match="coordinate"):
        match_data(dat, source)


def one_period(xs, ys, values):
    source = pd.DataFrame({"x": xs, "y": ys, "SST": values, "YEAR": 2015, "MONTH": 1})
    source.attrs["step"] = "month"
    return source


def point(lon, lat):
    return pd.DataFrame({"lon": [lon], "lat": [lat], "year": [2015], "month": [1]})


def test_nearest_is_on_the_sphere_not_in_degrees():
    # At 60N a degree of longitude is half a degree of latitude: (1.5, 60) is
    # ~83 km away, (0, 61) ~111 km, though 1.5 degrees is more than 1.
    source = one_period([1.5, 0.0], [60.0, 61.0], [1.0, 2.0])
    assert match_data(point(0.0, 60.0), source)["SST"].iloc[0] == 1.0


def test_nearest_across_the_antimeridian():
    source = one_period([-179.9, 179.0], [0.0, 0.0], [1.0, 2.0])
    assert match_data(point(179.9, 0.0), source)["SST"].iloc[0] == 1.0


def test_longitudes_0_360_meet_minus_180_180():
    source = one_period([-70.0, -60.0], [42.0, 42.0], [1.0, 2.0])
    assert match_data(point(290.0, 42.0), source)["SST"].iloc[0] == 1.0


def test_max_distance_leaves_far_rows_unmatched():
    source = one_period([-70.0], [42.0], [1.0])
    dat = pd.concat([point(-70.1, 42.0), point(-60.0, 42.0)], ignore_index=True)
    with pytest.warns(UserWarning, match="1 row.*50 km"):
        out = match_data(dat, source, max_distance_km=50)
    assert out["SST"].iloc[0] == 1.0
    assert np.isnan(out["SST"].iloc[1])


def test_max_distance_must_be_positive():
    with pytest.raises(ValueError, match="positive"):
        match_data(point(0.0, 0.0), one_period([0.0], [0.0], [1.0]), max_distance_km=0)


def test_projected_coordinates_refused():
    source = one_period([500000.0], [4650000.0], [1.0])
    with pytest.raises(ValueError, match="not latitude in degrees"):
        match_data(point(-70.0, 42.0), source)


def test_auto_detects_daily_from_lowercase_time_columns():
    source = pd.DataFrame({
        "x": 0.0, "y": 0.0, "SST": [1.0, 2.0], "year": 2015, "month": 6, "day": [1, 2],
    })
    dat = pd.DataFrame({"lon": [0.0], "lat": [0.0], "year": [2015], "month": [6], "day": [2]})
    assert match_data(dat, source)["SST"].iloc[0] == 2.0


def test_dats_own_source_column_never_overwritten():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    source.attrs["source"] = "copernicus:ds"
    dat = pd.DataFrame({
        "lon": [-70.0], "lat": [42.0], "year": [2015], "month": [1], "SST_source": ["mine"],
    })
    out = match_data(dat, source)
    assert out["SST_source"].iloc[0] == "mine"
    assert out["SST.matched"].iloc[0] == 1.0
    assert out["SST.matched_source"].iloc[0] == "copernicus:ds"


def test_lon_lat_preferred_over_projected_x_y():
    source = grid(2015, 1, [1.0, 2.0, 3.0, 4.0])
    source.attrs["step"] = "month"
    dat = pd.DataFrame({
        "x": [500000.0], "y": [4650000.0], "lon": [-69.0], "lat": [43.0],
        "year": [2015], "month": [1],
    })
    assert match_data(dat, source)["SST"].iloc[0] == 4.0
