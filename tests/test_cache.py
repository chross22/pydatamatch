import datetime as dt
from pathlib import Path

import numpy as np

from pydatamatch._cache import cache_dir, cache_file


def test_numpy_box_names_the_same_file(monkeypatch, tmp_path):
    monkeypatch.setenv("PYDATAMATCH_CACHE", str(tmp_path))
    box = {"xmin": -70.0, "xmax": -69.0, "ymin": 42.0, "ymax": 43.0}
    as_numpy = {k: np.float64(v) for k, v in box.items()}
    day = dt.date(2015, 6, 1)
    assert cache_file("ds", day, ["thetao"], box, (0.0, 1.0)) == cache_file(
        "ds", day, ["thetao"], as_numpy, (np.float64(0.0), np.float64(1.0))
    )


def test_empty_cache_variable_is_unset(monkeypatch, tmp_path):
    monkeypatch.setenv("PYDATAMATCH_CACHE", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cache_dir() == Path(tmp_path) / ".cache" / "pydatamatch"
