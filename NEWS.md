# pydatamatch 0.2.0

## New features

* **Nearest is measured on the sphere.** `match_data()` compares coordinates
  as points on the unit sphere rather than as raw degrees, so a degree of
  longitude counts for less toward the poles, and 0–360 and ±180 longitudes
  meet across the antimeridian.

* **`max_distance_km`** in `match_data()` leaves a row with no source point
  that close as NaN, with a warning, rather than giving it the value of the
  nearest wet cell however far away — a point on land, or outside the box.
  The default, `None`, sets no limit.

* **`product_url()`** gives the Copernicus Marine product page for a product
  identifier, as in datamatch. `access_copernicus()` records the product in
  `df.attrs["product"]`.

* **Citation metadata.** `CITATION.cff`, `.zenodo.json`, and a "What to cite"
  section in the README carrying the Copernicus product DOIs, in the form
  Copernicus asks for and consistent with datamatch. A quarterly workflow
  checks that every DOI still resolves.

## Bug fixes

* Yearly matching (`temporal_resolution="year"`) matched nothing: every row
  came back NaN.
* A daily source with lowercase time columns (`day`) was detected as monthly,
  and every row took the first day of its month.
* Coordinate columns were found by prefix before exact name, so a column
  such as `x_id` beside `lon`/`lat` was matched as the longitude and `YEAR`
  as the latitude. Exact `lon`/`lat` names now come first, and time columns
  are never taken as coordinates.
* A missing coordinate or time in one row failed the whole match. Such rows
  now come back as NaN, with a warning counting them.
* `dat`'s own `<var>_source` column could be overwritten by the provenance of
  a matched column of the same name.
* Text and other non-numeric source columns were written into a float column
  — deprecated in pandas 2 and an error in pandas 3.
* A box one grid cell wide or tall could not be read: its length-1
  longitude or latitude was squeezed away.
* Raw Copernicus codes required an unused `product_id`; `dataset_id` alone
  now suffices.
* A daily request for the current month queued the days still to come.
* A run killed mid-download left a truncated file that later runs took for a
  cached step. Downloads are now written under a temporary name and renamed
  into place.
* A variable named twice, or under two names (`"SST"` and `"thetao"`), failed
  to read back. It is now fetched once and returned under each name.
* `dates` rejected numpy `datetime64` values and failed on `NaT` with an
  unrelated `TypeError`; `years` rejected numpy integers.
* A box given as numpy floats did not find the cache files of the same box
  given as Python floats. An empty `PYDATAMATCH_CACHE` put the cache in the
  working directory.

## Behaviour changes

* A dataset whose time step disagrees with the request is refused: days from
  a monthly (`P1M`) dataset, `frequency="monthly"` from a daily (`P1D`) one,
  and any sub-daily (`PT1H`) dataset, which has no `HOUR` column to label it
  with. These previously returned empty or mislabelled data.
* A `product_id` that disagrees with the catalog's product for the requested
  variables is refused.
* Latitude beyond ±90 is refused as not being degrees.
* Matches may differ from 0.1.0 at higher latitudes, where nearest-in-degrees
  and nearest-on-the-sphere disagree.
* An integer source column that matches every row stays an integer column.

# pydatamatch 0.1.0

First release: the Python counterpart of the R package
[datamatch](https://github.com/chross22/datamatch), covering the Copernicus
Marine accessor and the spatiotemporal join.

* `access_copernicus()` fetches monthly or daily fields by short catalog name
  (25 variables across physics, ocean colour, biogeochemistry, and wind), with
  per-time-step NetCDF caching and partial-failure retry.
* `match_data()` joins fields onto point observations by nearest grid cell
  within the same period: one row out per row in, no overwritten columns, and
  per-variable provenance.
* `dates=` fetches exact dates, for daily matching.
