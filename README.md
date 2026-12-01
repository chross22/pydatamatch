# pydatamatch

[![CI](https://github.com/chross22/pydatamatch/actions/workflows/ci.yml/badge.svg)](https://github.com/chross22/pydatamatch/actions/workflows/ci.yml)

Match point observations to ocean model and satellite fields in space and
time. The Python counterpart of the R package
[datamatch](https://github.com/chross22/datamatch), starting with the
Copernicus Marine Service accessor.

The workflow is two calls: fetch an environmental field, then join it onto
your observations by nearest grid cell within the same time period.

```python
import pydatamatch as dm

env = dm.access_copernicus(
    variables=["SST", "SSS", "MLD"],
    years=range(2003, 2018), months=range(1, 13),
    bounding_box={"xmin": -76, "xmax": -65, "ymin": 35, "ymax": 45},
)

matched = dm.match_data(observations, env)

# Chains, so several sources land on one table
matched = dm.match_data(matched, chlorophyll)
```

`observations` is any `pandas.DataFrame` with longitude/latitude columns and
year/month (and day, for daily matching) columns. Column names are recognised
by prefix — `Year`, `month_utc` — and never guessed: an ambiguous or missing
name is an error naming the candidates.

## Installation

```bash
pip install git+https://github.com/chross22/pydatamatch@v0.2.0
```

Some Copernicus datasets may require a (free) Copernicus Marine account;
others download without one. If a fetch asks for credentials, log in once
and they are stored:

```bash
copernicusmarine login
```

## Variables

Variables are requested by short catalog names rather than Copernicus codes —
`"SST"` rather than `thetao` — and the names carry through to the result's
columns. `pydatamatch.copernicus_variables()` lists the catalog: physics
(`SST`, `SSS`, `BOTT`, `UO`, `VO`, `SSH`, `MLD`, `SIC`), satellite ocean
colour (`CHL`, `PP`, `DIATO`, `DINO`), biogeochemistry (`NO3`, `PO4`, `O2`,
`PH`, `CHL_MODEL`, `NPP_MODEL`) and wind (`WSPD`, `UWND`, `VWND`, `TAUX`,
`TAUY`, `TAU`). Raw Copernicus codes pass through for anything the catalog
does not cover, with `dataset_id` given explicitly.

Because the catalog knows which product and dataset holds each variable,
those identifiers can usually be omitted. Variables from different datasets
cannot share a request and are refused before anything is downloaded; fetch
them separately and chain `match_data`.

## Monthly, daily, and exact dates

`frequency="monthly"` (the default) fetches monthly means. `frequency="daily"`
fetches the daily datasets — note the cost: three months of daily data is ~91
downloads rather than 3. When matching daily data to observations, name the
exact dates instead, taken from the observations themselves:

```python
env = dm.access_copernicus(
    variables=["SST"],
    dates=observations["date"].unique(),
    bounding_box=bb,
)
```

`YYYYMMDD`, `YYYY-MM-DD`, and `date` objects are all accepted. A date the
calendar does not have (`20150230`) is an error naming it, never a silently
dropped request, and dates that have not happened yet are refused before
anything is fetched.

## Caching

Every time step is one NetCDF file in the cache (`~/.cache/pydatamatch`, or
`$PYDATAMATCH_CACHE`). Re-running a call downloads only what is missing, and
a partially failed fetch keeps its successes — the error names each failed
step, and re-running retries only those. Each file is written under a
temporary name and renamed into place when complete, so an interrupted run
never leaves a truncated file in the cache.

## Matching guarantees

`match_data` preserves the contract of the R original:

- **One row out per row in, in the same order.** A period the source does not
  cover, or a row with a missing coordinate or time, gives NaN and a warning,
  never a dropped row or a failed match.
- **Nearest is measured on the sphere.** Coordinates are longitude/latitude in
  degrees, so distance shrinks with latitude as it should, and 0–360 and
  ±180 longitudes meet across the antimeridian. Pass `max_distance_km` to
  leave rows with no source point that close as NaN rather than taking the
  value of a cell however far away (a point on land, or outside the box).
- **Your columns are never overwritten.** A source column colliding with one
  of yours is suffixed `.matched`.
- **Provenance travels with the values.** Each joined column gets a
  `<var>_source` companion (e.g. `"copernicus:cmems_mod_glo_phy_my_0.083deg_P1M-m"`),
  so a table with several sources chained onto it still says which produced
  what. Pass `record_source=False` for the narrower table.

## Not yet ported

Relative to the R package, this port does not yet have: the other six
accessors (FVCOM, HYCOM, NOAA CEFI, CCMP, NOAA ERDDAP, NASA OB.DAAC), hourly
wind, forecast mode, derived bottom salinity (`BOTS`), bathymetry and climate
indices, regridding/retiming, gap filling, plotting, and EML metadata. The
Copernicus catalog, caching, date handling, and the spatiotemporal join are
feature-equivalent, and the variable names are shared, so a covariate arrives
in a column of the same name in either language.

## Citing

Everything pydatamatch returns comes from someone else's data, and the
obligation to cite travels with the data rather than with this package.
**Cite whichever products you actually used** — they are listed under
[What to cite](#what-to-cite) below. `df.attrs["product"]` on what
`access_copernicus()` returns names the product, and `<var>_source` on a
matched table names the dataset behind each column.

To cite pydatamatch itself, use GitHub's "Cite this repository" button, which
reads [`CITATION.cff`](CITATION.cff), or:

```bibtex
@software{ross_pydatamatch,
  author  = {Ross, Camille},
  title   = {pydatamatch: Fetch Copernicus Marine Data and Match It in Space and Time},
  year    = {2026},
  version = {0.2.0},
  url     = {https://github.com/chross22/pydatamatch}
}
```

## References

### Data sources

#### What to cite

[Copernicus asks for a specific
form](https://help.marine.copernicus.eu/en/articles/4444611-how-to-cite-copernicus-marine-products-and-services),
including the access date:

> *Product Title*. E.U. Copernicus Marine Service Information (CMEMS). Marine
> Data Store (MDS). DOI: 10.48670/moi-xxxxx (Accessed on DD MMM YYYY)

| Product | `product_id` | Supplies | DOI |
|---|---|---|---|
| Global Ocean Physics Reanalysis (GLORYS12V1) | `GLOBAL_MULTIYEAR_PHY_001_030` | `SST`, `SSS`, `BOTT`, `UO`, `VO`, `SSH`, `MLD`, `SIC` | [10.48670/moi-00021](https://doi.org/10.48670/moi-00021) |
| Global Ocean Biogeochemistry Hindcast | `GLOBAL_MULTIYEAR_BGC_001_029` | `CHL_MODEL`, `NPP_MODEL`, `NO3`, `PO4`, `O2`, `PH` | [10.48670/moi-00019](https://doi.org/10.48670/moi-00019) |
| Global Ocean Colour (Copernicus-GlobColour) | `OCEANCOLOUR_GLO_BGC_L4_MY_009_104` | satellite `CHL`, `PP`, `DIATO`, `DINO` | [10.48670/moi-00281](https://doi.org/10.48670/moi-00281) |
| Global Ocean Monthly Mean Sea Surface Wind and Stress | `WIND_GLO_PHY_CLIMATE_L4_MY_012_003` | `WSPD`, `UWND`, `VWND`, `TAUX`, `TAUY`, `TAU` | [10.48670/moi-00181](https://doi.org/10.48670/moi-00181) |

The titles and DOIs are the ones datamatch cites, so a study using both
packages cites each product once. `product_url()` gives each product's page,
for coverage, revision history, and the current dataset identifiers:

```python
dm.product_url("GLOBAL_MULTIYEAR_PHY_001_030")
# 'https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description'
```

Downloads go through the [Copernicus Marine
Toolbox](https://toolbox-docs.marine.copernicus.eu/), which publishes no DOI
of its own — cite the products.

#### Keeping these current

Data centres reissue a DOI when a record is superseded and retire the old one,
so a reference that was correct when written stops resolving on its own. The
registry in [`tools/citations.csv`](tools/citations.csv) holds every DOI and
URL cited here, taken verbatim from datamatch's, and a quarterly
[workflow](.github/workflows/check-citations.yaml) checks each one with the
same engine datamatch uses, opening an issue rather than editing anything.
`tests/test_metadata.py` checks that the registry, this README, and the
package metadata agree.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests are offline: nothing in the suite touches the Copernicus API.

To release, bump `__version__` in `src/pydatamatch/__init__.py`, then
`version` and `date-released` in `CITATION.cff`, the BibTeX and install line
above, and add a section to [`NEWS.md`](NEWS.md); `tests/test_metadata.py`
fails until they agree. Tag `vX.Y.Z` and publish a GitHub release.
