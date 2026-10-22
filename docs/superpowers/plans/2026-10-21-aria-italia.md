# Aria Italia Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the 2024 Milan thesis into a local app that forecasts PM10, PM2.5, NO2 and O3 for every Italian air-quality station (today + 4 days), flags legal-limit exceedances, and explains the forecast through a map + city-card web UI.

**Architecture:** A Python package `aria` (uv project, `src/` layout) downloads EEA measurements and Open-Meteo weather into a local DuckDB file, aggregates them to legal daily statistics, trains global quantile models per pollutant and horizon, and serves JSON through FastAPI. A Vite + TypeScript + Leaflet single page (`web/`) is built to `web/dist` and served by the same FastAPI process. `aria run` opens the browser immediately on stored data and updates in a background thread.

**Tech Stack:** Python 3.12, uv, DuckDB, pandas, pyarrow, httpx, scikit-learn (HistGradientBoostingRegressor quantile loss), shapely, FastAPI, uvicorn; pytest, respx, ruff. Frontend: Vite, TypeScript, Leaflet 1.9.4, Vitest.

**Spec:** `docs/superpowers/specs/2026-10-21-aria-italia-design.md`

## Global Constraints

- Runs locally on macOS; no paid services, **no API keys**.
- Python `>=3.12`; managed with `uv`; `pyproject.toml` replaces `requirements.txt`/`setup.py`.
- Pollutants exactly: `PM10`, `PM2.5`, `NO2`, `O3`. Horizon: D+0 … D+4.
- Limits (one config table, `src/aria/limits.py`):
  - PM10: daily mean, limit 50 µg/m³, 35 days/year.
  - PM2.5: daily mean, reference 25 µg/m³ (EU 2024/2881, from 2030, labelled as such), 18 days/year; annual legal limit 25 µg/m³ shown as text.
  - NO2: daily max hourly value, limit 200 µg/m³, 18 hours/year.
  - O3: daily max 8-hour running mean, target 120 µg/m³, 25 days/year.
- Map colour levels: `ok` ≤ 0.8 × limit, `near` ≤ limit, `over` > limit.
- Evaluation is always time-ordered; never shuffled splits; features only use information available at issue time.
- No background job when the app is closed. Full retraining only via `aria train`.
- Launch shows stored data within seconds; downloads run in the background with a visible status.
- Data lives in `ARIA_DATA_DIR` (default `<repo>/var/`), git-ignored.
- UI copy is Italian. Code, identifiers, commits and docs in English.
- Map tiles: Esri `https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}` (key-less, works without Referer), attribution "Tiles © Esri".
- Usability beats benchmarking: CAMS appears only as an optional overlay in the trend chart.

### Facts verified on 2026-10-21 (use them, do not re-discover)

- EEA URLs: `POST https://eeadmz1-downloads-api-appservice.azurewebsites.net/ParquetFile/urls` with JSON `{"countries":["IT"],"cities":[],"pollutants":["PM10"],"dataset":1,"source":"Api","dateTimeStart":"...Z","dateTimeEnd":"...Z","aggregationType":"hour"|"day"}` → text body (UTF-8 BOM), first line header `ParquetFileUrl`, then one URL per line. `dataset` 1 = E2a unverified (rolling recent months, refreshed daily), 2 = E1a verified.
- EEA pollutant codes: PM10=5, PM2.5=6001, O3=7, NO2=8.
- Parquet columns: `Samplingpoint` (e.g. `IT/SPO.IT0063A_5_BETA_2000-05-05_00:00:00`), `Pollutant` int, `Start`, `End` datetime, `Value` decimal-as-object, `Unit`, `AggType` (`hour`/`day`, mixed in one file), `Validity` int, `Verification` int (1 verified, 3 unverified), `ResultTime`, `DataCapture`, `FkObservationLog`.
- EEA station metadata: `GET https://discomap.eea.europa.eu/App/AQViewer/download?fqn=Airquality_Dissem.b2g.measurements&f=csv` → ZIP containing `DataExtract.csv` (~118 MB, all Europe). Useful columns: `Country` (`Italy`), `Air Quality Station EoI Code` (e.g. `IT1016A`), `Air Quality Station Name`, `Sampling Point Id` (matches parquet `Samplingpoint` without the `IT/` prefix), `Air Pollutant`, `Longitude`, `Latitude`, `Air Quality Station Area`, `Air Quality Station Type`, `Operational Activity End`, `Timezone` (`UTC+01`). `Municipality` is free text and parsable for only ~49% of stations — do not rely on it.
- Comune boundaries: `https://raw.githubusercontent.com/openpolis/geojson-italy/master/geojson/limits_IT_municipalities.geojson` (36 MB). Properties used: `name`, `prov_acr`, `prov_name`, `reg_name`, `com_istat_code`.
- Open-Meteo archive `https://archive-api.open-meteo.com/v1/archive`, forecast `https://api.open-meteo.com/v1/forecast`, air quality `https://air-quality-api.open-meteo.com/v1/air-quality` (`domains=cams_europe`). Multiple comma-separated coordinates per request are supported. `boundary_layer_height` is available hourly in archive (back to 2013) and forecast.
- Open-Meteo free limits: 600 calls/min, 5 000/hour, 10 000/day. A request counts as `ceil(days/14) × ceil(variables/10)` units **per location**.
- ~1 000 Italian stations with no end date for the four pollutants; ~350 distinct 0.25° weather cells.

## Decisions taken in this plan (builder's calls, report them to the owner)

- **Weather history starts 2021-01-01** (EEA pollutant history from 2013-01-01). 350 cells × 5 years ≈ 45 000 Open-Meteo units ≈ 5 days of free quota, so the weather backfill is spread over launches, **newest year first**: the first launch gets ~1 year for every cell, which is enough to train a first model.
- Weather is fetched per **0.25° cell** (`cell_id = f"{round(lat*4)/4:.2f}_{round(lon*4)/4:.2f}"`), shared by stations in the cell.
- **Map markers are stations.** The card is per station; a selector lists the other stations of the same comune; default = station with the highest D+1 median.
- Day boundaries use fixed **UTC+01** (EEA station timezone); Open-Meteo requested with `timezone=Etc/GMT-1`.
- Issue time = launch day D; measurements used up to D−1; D+0 is a forecast. The "history" card compares the **latest measured complete day**, labelled with its date.
- CAMS is fetched **on demand** for the selected station only (overlay); CAMS is not a model feature in this plan.
- Models: one global `HistGradientBoostingRegressor(loss="quantile")` per (pollutant, horizon, quantile ∈ {0.1, 0.5, 0.9}) = 60 small models.

## Review Focus

1. Station with no measurements in the last 7 days, or no trained model yet → map marker grey, card says why ("Nessun dato recente dal <data>" / "Modello non ancora addestrato: chiudi l'app ed esegui `aria train`"), never a fabricated number. Tests in Task 9 and Task 10.
2. Launch while offline or with EEA/Open-Meteo down → UI loads from DuckDB, status shows `error` with a readable message, no crash. Tests in Task 6.
3. First backfill interrupted (Ctrl-C, sleep) → next launch resumes without duplicate rows or re-downloading finished files. Tests in Task 6.
4. Open-Meteo quota exhausted mid-update (HTTP 429 or local budget reached) → stops weather fetching gracefully, keeps what it has, resumes next launch. Tests in Task 5.
5. Search with accents/case/partial input ("forli", "Forlì", "reggio") and province codes ("MI") → returns matches; ambiguous names show province. Tests in Task 10.

---

### Task 1: Move the thesis to `legacy/` and scaffold the `aria` package

**Files:**
- Move: `scripts/`, `tests/`, `data/`, `imgs/`, `best_params.json`, `requirements.txt`, `setup.py` → `legacy/` (with `git mv`)
- Modify: `legacy/scripts/data_gathering.py` (replace the hard-coded app token with `os.environ.get("SOCRATA_APP_TOKEN")`)
- Modify: `.gitignore` (add `var/`, `web/node_modules/`, `web/dist/`)
- Create: `pyproject.toml`, `src/aria/__init__.py`, `src/aria/config.py`, `src/aria/limits.py`, `tests/test_limits.py`, `README.md`

**Interfaces:**
- Produces:
  - `aria.config.data_dir() -> pathlib.Path` (reads `ARIA_DATA_DIR`, default `<repo>/var`, creates it).
  - `aria.config.db_path() -> Path` = `data_dir() / "aria.duckdb"`; `aria.config.cache_dir() -> Path` = `data_dir() / "cache"`.
  - `aria.config.POLLUTANTS: tuple[str, ...] = ("PM10", "PM2.5", "NO2", "O3")`, `HORIZONS = range(0, 5)`, `EEA_CODES = {"PM10": 5, "PM2.5": 6001, "O3": 7, "NO2": 8}`, `HISTORY_START = date(2013,1,1)`, `WEATHER_START = date(2021,1,1)`.
  - `aria.limits.Limit` (frozen dataclass: `pollutant: str, statistic: Literal["daily_mean","daily_max_hour","daily_max_8h"], value: float, unit: str, yearly_allowance: int, allowance_unit: Literal["days","hours"], label: str`) and `LIMITS: dict[str, Limit]`.
  - `aria.limits.level(value: float, limit: float) -> Literal["ok","near","over"]`.

- [ ] **Step 1:** `git mv` the listed paths into `legacy/`; edit the token line; commit `chore: move thesis code to legacy/ and drop hard-coded token`.
- [ ] **Step 2: Write the failing test** `tests/test_limits.py`:

```python
from aria.limits import LIMITS, level

def test_limit_values_match_spec():
    assert (LIMITS["PM10"].value, LIMITS["PM10"].yearly_allowance) == (50, 35)
    assert (LIMITS["PM2.5"].value, LIMITS["PM2.5"].yearly_allowance) == (25, 18)
    assert (LIMITS["NO2"].value, LIMITS["NO2"].allowance_unit) == (200, "hours")
    assert (LIMITS["O3"].value, LIMITS["O3"].statistic) == (120, "daily_max_8h")
    assert "2030" in LIMITS["PM2.5"].label

def test_level_thresholds():
    assert level(40, 50) == "ok"
    assert level(40.01, 50) == "near"
    assert level(50, 50) == "near"
    assert level(50.1, 50) == "over"
```

- [ ] **Step 3:** Create `pyproject.toml` (name `aria`, `requires-python = ">=3.12"`, deps: `duckdb>=1.1`, `pandas>=2.2`, `pyarrow>=17`, `httpx>=0.27`, `scikit-learn>=1.5`, `shapely>=2.0`, `fastapi>=0.115`, `uvicorn>=0.30`; dev group: `pytest>=8`, `respx>=0.21`, `ruff>=0.6`; script `aria = "aria.cli:main"`), then `config.py` and `limits.py` with the Global Constraints values. Italian `label`s, e.g. PM10 `"limite giornaliero 50 µg/m³"`, PM2.5 `"riferimento giornaliero 25 µg/m³ (dir. UE 2030)"`.
- [ ] **Step 4:** Run `uv sync && uv run pytest -q` → 2 passed. `uv run ruff check src tests` → clean.
- [ ] **Step 5:** Commit `feat: scaffold aria package with limits config`.

---

### Task 2: DuckDB schema

**Files:**
- Create: `src/aria/db.py`, `tests/test_db.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: `aria.config.db_path`.
- Produces: `aria.db.connect(path: Path | None = None) -> duckdb.DuckDBPyConnection` (creates schema idempotently). Fixture `db` in `tests/conftest.py` returning a connection on `tmp_path`. Tables (exact names/columns, later tasks rely on them):
  - `stations(station_id TEXT PRIMARY KEY, name TEXT, lat DOUBLE, lon DOUBLE, comune TEXT, comune_key TEXT, provincia TEXT, regione TEXT, area TEXT, type TEXT, cell_id TEXT, active BOOLEAN)` — `comune_key` = lowercased, accent-stripped `comune`.
  - `sampling_points(sampling_point TEXT PRIMARY KEY, station_id TEXT, pollutant TEXT)`
  - `measurements_daily(station_id TEXT, pollutant TEXT, date DATE, value DOUBLE, hours_over INTEGER, verified BOOLEAN, PRIMARY KEY(station_id, pollutant, date))` — `hours_over` only for NO2.
  - `weather_daily(cell_id TEXT, date DATE, temp_mean DOUBLE, temp_max DOUBLE, precip_sum DOUBLE, wind_mean DOUBLE, rh_mean DOUBLE, blh_max DOUBLE, cloud_mean DOUBLE, is_forecast BOOLEAN, PRIMARY KEY(cell_id, date))` — wind in m/s.
  - `forecasts(station_id TEXT, pollutant TEXT, issue_date DATE, target_date DATE, q10 DOUBLE, q50 DOUBLE, q90 DOUBLE, p_exceed DOUBLE, model_version TEXT, PRIMARY KEY(station_id, pollutant, issue_date, target_date))`
  - `fetch_log(source TEXT, key TEXT, etag TEXT, fetched_at TIMESTAMP, PRIMARY KEY(source, key))`
  - `quota(day DATE PRIMARY KEY, units DOUBLE)`
  - `meta(key TEXT PRIMARY KEY, value TEXT)`

- [ ] **Step 1: Write the failing test** `test_schema_is_idempotent`: call `connect(tmp)` twice; assert the 8 table names exist via `information_schema.tables`; insert the same `measurements_daily` row twice with `INSERT OR REPLACE` → `count(*) == 1`.
- [ ] **Step 2:** Run `uv run pytest tests/test_db.py -q` → FAIL (module missing).
- [ ] **Step 3:** Implement `connect` with `CREATE TABLE IF NOT EXISTS` statements.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: add DuckDB schema`.

---

### Task 3: Stations metadata and comune assignment

**Files:**
- Create: `src/aria/sources/__init__.py`, `src/aria/sources/stations.py`, `tests/sources/test_stations.py`, `tests/fixtures/DataExtract_sample.csv`, `tests/fixtures/comuni_sample.geojson`

**Interfaces:**
- Consumes: `aria.db.connect`, `aria.config.cache_dir`, `POLLUTANTS`.
- Produces:
  - `parse_metadata(csv_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]` → (stations: columns `station_id,name,lat,lon,area,type,active`; sampling_points: `sampling_point,station_id,pollutant`). Italy only, the four pollutants only, `active` = no `Operational Activity End` in any of the station's rows, `sampling_point` = `"IT/" + Sampling Point Id` (matches parquet).
  - `assign_comuni(stations: pd.DataFrame, geojson_path: Path) -> pd.DataFrame` adds `comune, comune_key, provincia, regione`: point-in-polygon with shapely `STRtree`; if no polygon contains the point (coast, offshore rounding), use the nearest polygon within 5 km; else `comune = None`.
  - `cell_id(lat: float, lon: float) -> str`.
  - `refresh_stations(con, client: httpx.Client, max_age_days: int = 30) -> int` downloads both files into `cache_dir()` only when older than `max_age_days`, upserts both tables, returns station count.

- [ ] **Step 1: Write failing tests** with small fixtures (3 stations: one inside a comune polygon, one 1 km outside the coast polygon, one 50 km away; one non-Italian row; one `SO2` row):
  - `test_parse_metadata_keeps_italy_and_four_pollutants`
  - `test_sampling_point_id_matches_parquet_format` → `"IT/SPO.IT1016A_8_chemi_..."` form.
  - `test_assign_comuni_contains_nearest_and_none` → `"Milano"/"MI"`, nearest fallback, `None`.
  - `test_comune_key_strips_accents` → `"Forlì"` → `"forli"`.
  - `test_cell_id_rounds_to_quarter_degree` → `cell_id(45.464, 9.19) == "45.50_9.25"`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement. Read the CSV with `dtype=str`; accent stripping with `unicodedata.normalize("NFKD")`.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: load EEA stations and assign comuni`.

---

### Task 4: EEA measurements and legal daily statistics

**Files:**
- Create: `src/aria/aggregate.py`, `src/aria/sources/eea.py`, `tests/test_aggregate.py`, `tests/sources/test_eea.py`

**Interfaces:**
- Consumes: `aria.config.EEA_CODES`, `sampling_points` table, `fetch_log` table.
- Produces:
  - `aggregate.daily_stat(hourly: pd.Series, pollutant: str) -> pd.DataFrame` — input indexed by hour **start** in UTC+01, valid values only; output indexed by `date` with columns `value`, `hours_over`. Rules: PM10/PM2.5 mean with ≥ 18 valid hours; NO2 max with ≥ 18 valid hours and `hours_over` = count > 200; O3 8-hour running mean for windows ending at each hour (valid when ≥ 6 of 8 hours), daily max over the 24 windows ending 01:00…24:00 of that day, valid when ≥ 18 of 24 windows are valid.
  - `aggregate.from_parquet_frame(df: pd.DataFrame, pollutant: str) -> pd.DataFrame` — keeps `Validity > 0`, casts `Value` to float, uses `AggType == "day"` rows directly for PM (ignores the hourly rows of those days), aggregates hourly rows via `daily_stat`; returns `date, value, hours_over, verified` (`verified = Verification == 1`).
  - `eea.list_urls(client, pollutant: str, dataset: Literal[1, 2], start: datetime, end: datetime) -> list[str]`.
  - `eea.sync(con, client, pollutant: str, dataset: Literal[1, 2], start, end, workers: int = 8, on_progress: Callable[[int, int], None] | None = None) -> int` — downloads files in parallel into `cache_dir()/eea/`, skips those whose `ETag` matches `fetch_log`, upserts `measurements_daily` via the `sampling_points → station_id` mapping. Rows already `verified=True` are never overwritten by unverified rows. Returns rows written. Unknown sampling points are skipped and counted in a log line.

- [ ] **Step 1: Write failing tests** `tests/test_aggregate.py`:
  - `test_pm_daily_mean_needs_18_hours` → 18 valid hours = value, 17 = row missing.
  - `test_no2_daily_max_and_hours_over` → hourly values with three > 200 → `value` = max, `hours_over == 3`.
  - `test_o3_max_8h_running_mean_crosses_midnight` → constant 100 except 8 hours at 150 from 20:00 to 03:00 → the day after gets `value == 150`, the window ending 01:00 uses hours 17:00–00:00 of the previous day.
  - `test_pm_day_rows_win_over_hourly_rows` and `test_invalid_validity_is_dropped` for `from_parquet_frame`.
- [ ] **Step 2: Write failing tests** `tests/sources/test_eea.py` with `respx`: `list_urls` strips the BOM and header; `sync` twice with the same ETag downloads once; an unverified row does not replace a verified one for the same day; an HTTP 500 on one file does not stop the others and is reported.
- [ ] **Step 3:** Run → FAIL. Implement both modules. Run `uv run pytest tests/test_aggregate.py tests/sources/test_eea.py -q` → PASS.
- [ ] **Step 4:** Smoke check (network): `uv run python -c "from aria.sources import eea; import httpx, datetime as d; print(len(eea.list_urls(httpx.Client(timeout=60), 'PM10', 1, d.datetime(2026,10,14), d.datetime(2026,10,21))))"` → a number in the hundreds.
- [ ] **Step 5:** Commit `feat: download EEA data and compute legal daily statistics`.

---

### Task 5: Open-Meteo weather with quota budget

**Files:**
- Create: `src/aria/sources/openmeteo.py`, `tests/sources/test_openmeteo.py`

**Interfaces:**
- Consumes: `weather_daily`, `quota` tables; `stations.cell_id`.
- Produces:
  - `HOURLY_VARS = ("temperature_2m", "precipitation", "wind_speed_10m", "relative_humidity_2m", "boundary_layer_height", "cloud_cover")`; requests always use `wind_speed_unit=ms`, `timezone=Etc/GMT-1`.
  - `units(days: int, n_vars: int, n_locations: int) -> float` = `ceil(days/14) * ceil(n_vars/10) * n_locations`.
  - `class QuotaExceeded(Exception)`.
  - `class Budget(con, daily_limit: float = 9000)` with `spend(units: float) -> None` (raises `QuotaExceeded` when the day's total would pass the limit) and `remaining() -> float`. Keeps 1 000 units headroom below the 10 000 free limit.
  - `hourly_to_daily(df: pd.DataFrame) -> pd.DataFrame` → the `weather_daily` columns (`temp_mean`, `temp_max`, `precip_sum`, `wind_mean`, `rh_mean`, `blh_max`, `cloud_mean`).
  - `fetch_history(con, client, budget, cells: list[tuple[str, float, float]], start: date, end: date, batch: int = 20) -> int` — archive API, up to `batch` cells per request.
  - `fetch_recent_and_forecast(con, client, budget, cells, past_days: int = 14) -> int` — forecast API with `past_days` and `forecast_days=5`; past days written with `is_forecast=False`, future with `True`; overwrites earlier forecasts.
  - `fetch_cams(client, lat: float, lon: float, pollutant: str, days: int = 5) -> list[dict]` → `[{"date": "YYYY-MM-DD", "value": float}]` using the same daily statistic as `LIMITS[pollutant].statistic` (mean, max hour, max 8h).

- [ ] **Step 1: Write failing tests:**
  - `test_units_formula` → `units(14,6,1) == 1`, `units(365,6,20) == 27*20`.
  - `test_budget_raises_when_exhausted` → spending past 9 000 raises `QuotaExceeded`; persisted in `quota` across a new `Budget` instance on the same day.
  - `test_http_429_raises_quota_exceeded` (respx).
  - `test_hourly_to_daily_values` → precip summed, BLH max, wind mean.
  - `test_forecast_overwrites_previous_forecast_rows`.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: fetch Open-Meteo weather within a daily quota`.

---

### Task 6: Update orchestrator (launch-time update, resumable backfill, status)

**Files:**
- Create: `src/aria/update.py`, `tests/test_update.py`

**Interfaces:**
- Consumes: `refresh_stations`, `eea.sync`, `openmeteo.fetch_history`, `openmeteo.fetch_recent_and_forecast`, `Budget`, `QuotaExceeded`, `aria.model.predict.predict_all` (Task 7; inject as a callable so this task's tests don't need it).
- Produces:
  - `@dataclass class Status: state: Literal["idle","updating","done","error"]; step: str; progress: float | None; message: str | None; last_update: datetime | None`.
  - `class Updater(db_path: Path, client_factory: Callable[[], httpx.Client], predict: Callable[[duckdb.DuckDBPyConnection], int])` with `start() -> None` (runs `run_once` in a daemon thread; a second call while running is a no-op), `status() -> Status` (thread-safe), `run_once() -> None`.
  - `run_once` order: (1) stations (30-day cache); (2) EEA E2a from `max(date in measurements_daily) − 3 days` (or the last 120 days if empty) to now, then — if `meta.eea_backfill_done` is not set — E1a backfill from `HISTORY_START`, newest year first, one year per `fetch_log` key `e1a:<pollutant>:<year>`; (3) weather recent + forecast for active cells; (4) weather history backfill from `WEATHER_START`, newest year first, until `QuotaExceeded`; (5) `predict(con)` if a model exists; (6) `meta.last_update` = now. Italian `step` texts (e.g. `"Scarico misure EEA"`, `"Scarico meteo"`, `"Calcolo previsioni"`).
  - Failures: any network exception in a step sets `state="error"`, `message` = readable Italian text naming the source, and the remaining independent steps still run; `QuotaExceeded` is not an error (message `"Quota meteo giornaliera esaurita, riprendo al prossimo avvio"`).

- [ ] **Step 1: Write failing tests** (all sources stubbed with fakes):
  - `test_second_start_while_running_is_noop`.
  - `test_offline_sets_error_and_keeps_db_readable` → client raises `httpx.ConnectError`; `status().state == "error"`; existing rows still queryable.
  - `test_backfill_resumes_newest_year_first` → first run interrupted after year 2025 (fake raises `KeyboardInterrupt`-like stop), second run starts at 2024 and does not re-request 2025.
  - `test_quota_exceeded_is_not_error`.
  - `test_predict_called_only_when_model_exists`.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: orchestrate incremental update and backfill`.

---

### Task 7: Features, training and prediction

**Files:**
- Create: `src/aria/model/__init__.py`, `src/aria/model/features.py`, `src/aria/model/train.py`, `src/aria/model/predict.py`, `src/aria/model/probability.py`, `tests/model/test_features.py`, `tests/model/test_probability.py`, `tests/model/test_train_predict.py`

**Interfaces:**
- Consumes: `measurements_daily`, `weather_daily`, `stations`, `forecasts` tables; `LIMITS`.
- Produces:
  - `features.build(con, pollutant: str, horizon: int, issue_dates: pd.DatetimeIndex | None = None) -> pd.DataFrame` — one row per (station, issue_date D) with target date `D+h`. Columns: `station_id, issue_date, target_date, y` (NaN at inference) and features: `lag1…lag7` (values at D−1…D−7), `mean7`, `clim` (station mean for target day-of-year ±15 days, computed **only from years before the issue year**), `doy_sin`, `doy_cos`, `weekday_target`, `is_holiday_target` (Italian national holidays, fixed list + Easter Monday), `area`, `type` (categorical), target-day weather (`temp_mean, temp_max, precip_sum, wind_mean, rh_mean, blh_max, cloud_mean`) and D−1 weather with `_prev` suffix. Rows with no `lag1` are dropped.
  - `probability.p_exceed(q10: float, q50: float, q90: float, limit: float) -> float` — piecewise-linear CDF through (q10, 0.1), (q50, 0.5), (q90, 0.9), extended linearly beyond with the nearest segment's slope, clipped to [0.01, 0.99]; returns `1 − CDF(limit)`.
  - `train.train(con, until: date | None = None, out_dir: Path | None = None) -> str` — fits 60 models (`HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=300, categorical_features="from_dtype")`), saves with joblib to `data_dir()/models/<version>/<pollutant>_h<h>_q<q>.joblib`, writes `meta.model_version`, returns the version string (`YYYYMMDD-HHMM`). Enforces q10 ≤ q50 ≤ q90 at prediction by sorting.
  - `predict.predict_all(con, issue_date: date | None = None) -> int` — for every active station with a measurement in the last 7 days, writes D+0…D+4 rows to `forecasts`; returns rows written; no-op returning 0 when `meta.model_version` is missing.
  - `train.has_model(con) -> bool`.
  - `train.fit_models(X: pd.DataFrame, y: pd.Series) -> dict[float, HistGradientBoostingRegressor]` (one per quantile; used by `train` and by Task 8).

- [ ] **Step 1: Write failing tests:**
  - `test_lags_use_only_past_days` → `lag1` for issue date D equals the value at D−1, never D.
  - `test_climatology_excludes_issue_year`.
  - `test_target_weather_aligned_to_target_date`.
  - `test_p_exceed_monotonic_and_bounds` → `p_exceed(30,40,50,40) == 0.5`; limit far above q90 → 0.01; far below q10 → 0.99.
  - `test_train_then_predict_writes_five_horizons` on a synthetic DB of 3 stations × 2 years → 5 rows per station and pollutant, `q10 <= q50 <= q90`.
  - `test_predict_skips_stale_station` → no rows for a station whose last measurement is 10 days old.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: quantile forecasting models`.

---

### Task 8: Backtest report

**Files:**
- Create: `src/aria/model/backtest.py`, `tests/model/test_backtest.py`

**Interfaces:**
- Consumes: `features.build`, `train.fit_models` (Task 7).
- Produces: `backtest.run(con, test_year: int) -> pd.DataFrame` with columns `pollutant, horizon, model, mae, coverage_80, n` for models `aria` (quantile median), `persistence` (`lag1`), `thesis_rf` (`RandomForestRegressor(n_estimators=512, max_depth=8, min_samples_leaf=2)`, from `legacy/best_params.json`, on the same features with categoricals one-hot); training data strictly before `test_year`. `coverage_80` = share of `y` within [q10, q90] (NaN for baselines). `backtest.write_report(df, path: Path) -> None` writes Markdown to `data_dir()/reports/backtest-<year>.md`.

- [ ] **Step 1: Write failing tests:** `test_training_rows_strictly_before_test_year`; `test_persistence_mae_matches_manual_computation` on a tiny synthetic frame; `test_report_contains_all_pollutants`.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: time-ordered backtest report`.

---

### Task 9: Insights for the city card

**Files:**
- Create: `src/aria/insights.py`, `tests/test_insights.py`

**Interfaces:**
- Consumes: tables `measurements_daily`, `weather_daily`, `forecasts`, `stations`; `LIMITS`, `level`.
- Produces (all return plain dicts ready for JSON; Italian-free — the UI formats text):
  - `CONDITIONS: dict[str, list[Condition]]` with `Condition(key: str, label: str, column: str, op: Literal[">=", "<", ">"], threshold: float)`:
    - PM10, PM2.5: `rain` precip_sum ≥ 5; `wind` wind_mean ≥ 3; `mixing` blh_max > 800.
    - NO2: `wind` wind_mean ≥ 3; `mixing` blh_max > 600; `holiday` (weekend or holiday, evaluated on calendar).
    - O3: `cool` temp_max < 28; `cloudy` cloud_mean > 60.
  - `exceedances_ytd(con, station_id, pollutant, today: date) -> dict` → `{"count": int, "allowed": int, "unit": "days"|"hours"}` (NO2 sums `hours_over`).
  - `history(con, station_id, pollutant, today: date, window_days: int = 15) -> dict | None` → `{"date": latest measured day, "value", "percentile": 0–100 vs same window in years before the current one since 2013, "p25", "p75", "since_year", "yearly_means": [{"year", "mean"}]}` (years with ≥ 50% window coverage only); `None` if fewer than 3 past years.
  - `conditions(con, station_id, pollutant, today: date) -> dict` → `{"status": "already_ok"|"ok"|"insufficient_data", "items": [{"key","label","share","forecast_date": "YYYY-MM-DD"|None}]}`. Method: in the station's history since `WEATHER_START`, events = days with value > limit within ±30 days of today's day-of-year; for each event, "improved" if any of the next 3 days ≤ limit. For each condition: `share` = fraction of improved events where the condition held on the improvement day; keep a condition only if `share` exceeds its frequency among non-improved next-days. `forecast_date` = first D+1…D+4 day whose forecast weather meets the condition. `already_ok` when D+0 and D+1 medians are ≤ limit. `insufficient_data` when < 10 events.
  - `when_improves(forecast_rows: list[dict], limit: float) -> dict` → `{"status": "already_ok"|"date"|"not_in_horizon", "date", "probability"}`; `date` = first target day with `q50 <= limit` and `p_exceed < 0.5`, `probability = 1 − p_exceed` rounded to 2 decimals.
  - `station_state(con, station_id, pollutant, today) -> Literal["ok","stale","no_model"]`.

- [ ] **Step 1: Write failing tests:** one per function, including `test_history_none_with_two_years`, `test_conditions_keeps_only_discriminating_conditions`, `test_when_improves_already_ok`, `test_no2_exceedances_count_hours`, `test_station_state_stale_after_7_days`.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: history, improvement conditions and exceedance insights`.

---

### Task 10: FastAPI JSON API

**Files:**
- Create: `src/aria/api.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `insights.*`, `Updater`, `fetch_cams`, `LIMITS`, `level`.
- Produces: `create_app(db_path: Path, updater: Updater | None, static_dir: Path | None) -> FastAPI`. DuckDB opened read-only per request (the updater holds the writer; use `duckdb.connect(path, read_only=True)` and retry once on lock). Endpoints (frontend Task 12–14 relies on these shapes):
  - `GET /api/status` → `Status` as JSON.
  - `GET /api/limits` → `{pollutant: {value, unit, label, statistic, yearly_allowance, allowance_unit}}`.
  - `GET /api/map?pollutant=PM10&day=0` → `[{"station_id","name","comune","provincia","lat","lon","value": float|null,"level": "ok"|"near"|"over"|null,"state": "ok"|"stale"|"no_model"}]`, value = latest issue's `q50` for `target_date = issue_date + day`.
  - `GET /api/search?q=` → up to 10 `[{"kind": "comune"|"provincia", "label": "Forlì (FC)", "lat", "lon", "station_ids": [...] }]`; matches `comune_key` prefix then substring; province by `provincia` code exact (case-insensitive) or province name prefix; accent/case-insensitive.
  - `GET /api/station/{station_id}?pollutant=PM10` → `{"station": {...,"siblings": [{"station_id","name"}]}, "state", "limit": {...}, "days": [{"date","q10","q50","q90","p_exceed","level"} × 5], "observed": [{"date","value"} × last 7], "exceedances", "history", "conditions", "when_improves"}`; 404 for unknown id.
  - `GET /api/cams?station_id=…&pollutant=…` → `[{"date","value"}]`; 502 with `{"detail": "Copernicus non raggiungibile"}` on failure.
  - Static files from `static_dir` at `/` when provided.

- [ ] **Step 1: Write failing tests** with `fastapi.testclient.TestClient` on a seeded tmp DB: shapes of each endpoint; `test_search_accents_and_province` (`"forli"`, `"Forlì"`, `"FORL"` → Forlì; `"mi"` → provincia MI first; `"reggio"` → both Reggio Emilia and Reggio Calabria with provinces in labels); `test_station_stale_has_no_days`; `test_unknown_station_404`.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: JSON API for map, search and station card`.

---

### Task 11: CLI and launcher

**Files:**
- Create: `src/aria/cli.py`, `tests/test_cli.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `create_app`, `Updater`, `train.train`, `backtest.run/write_report`, `predict_all`.
- Produces: `main(argv: list[str] | None = None) -> int` with subcommands:
  - `aria run [--port 8765] [--no-browser] [--no-update]` → if `web/dist/index.html` is missing, exits 2 with `"Interfaccia non compilata: esegui 'npm --prefix web install && npm --prefix web run build'"`; otherwise starts uvicorn on `127.0.0.1`, opens the browser with `webbrowser.open` once the port answers, starts the updater. If no model exists and at least 365 days of weather exist for ≥ 80% of active cells after the update, trains once automatically and predicts.
  - `aria update` (foreground `run_once` with a progress line), `aria train`, `aria backtest --year 2025`.
- README: one-paragraph intro in Italian for the owner, setup (`uv sync`, frontend build, `uv run aria run`), first-run note ("il primo avvio scarica lo storico: può richiedere tempo, e il meteo storico si completa in più giorni per i limiti gratuiti di Open-Meteo").

- [ ] **Step 1: Write failing tests:** `test_run_without_dist_exits_2_with_message`; `test_subcommands_dispatch` (monkeypatched targets).
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS.
- [ ] **Step 3:** Commit `feat: aria CLI and launcher`.

---

### Task 12: Frontend shell and map

**Files:**
- Create: `web/package.json`, `web/vite.config.ts`, `web/tsconfig.json`, `web/index.html`, `web/src/main.ts`, `web/src/api.ts`, `web/src/state.ts`, `web/src/map.ts`, `web/src/levels.ts`, `web/src/styles.css`, `web/src/levels.test.ts`

**Interfaces:**
- Consumes: `/api/limits`, `/api/map`, `/api/status`.
- Produces:
  - `api.ts`: typed fetchers `getLimits()`, `getMap(pollutant, day)`, `getStation(id, pollutant)`, `search(q)`, `getStatus()`, `getCams(id, pollutant)`, with TS types mirroring Task 10 shapes.
  - `state.ts`: `type AppState = {pollutant: Pollutant; day: 0|1|2|3|4; stationId: string | null; cams: boolean}`, `subscribe(fn)`, `set(patch)`; persists `pollutant` in `localStorage` (wrapped in try/catch).
  - `levels.ts`: `levelColor(level: Level | null): string` (ok `#2e7d32`, near `#e08e0b`, over `#c0392b`, null `#9ca3af`), `dayLabels(today: Date): string[]` → `["Oggi","Gio 22",…]` in Italian.
  - `map.ts`: `initMap(el: HTMLElement, onSelect: (stationId: string) => void)`, `renderMarkers(points)`; circle markers radius 7, tooltip `"<name> · <pollutant> <value>"`, day selector overlay and legend as in the prototype.
  - Layout: header (title "Aria Italia", pollutant segmented control, search input), two-column `main` (map left, card right), stacked under 900 px; the map container uses `position:absolute; inset:0` inside a relatively positioned wrapper (the prototype's zero-height bug).
  - Dev: `vite.config.ts` proxies `/api` to `http://127.0.0.1:8765`.

- [ ] **Step 1: Write failing Vitest** `levels.test.ts` (`describe`/`it`): colours per level, `dayLabels(new Date("2026-10-21"))` → `["Oggi","Gio 22","Ven 23","Sab 24","Dom 25"]`.
- [ ] **Step 2:** `npm --prefix web install && npm --prefix web test -- --run` → FAIL. Implement. Re-run → PASS.
- [ ] **Step 3:** `npm --prefix web run build` → `web/dist/index.html` exists. With a seeded DB, `uv run aria run --no-update` shows the map of Italy with coloured markers (check visually or with headless Chrome screenshot).
- [ ] **Step 4:** Commit `feat(web): app shell and station map`.

---

### Task 13: Frontend station card

**Files:**
- Create: `web/src/card.ts`, `web/src/chart.ts`, `web/src/format.ts`, `web/src/format.test.ts`, `web/src/chart.test.ts`

**Interfaces:**
- Consumes: `getStation`, `getCams`, `AppState`, `levelColor`.
- Produces: `renderCard(el: HTMLElement, data: StationCard, state: AppState)` with the five cards of spec §5 in this order: "Oggi → domani", "Quando migliora", "Andamento" (wide), "Rispetto allo storico", "Cosa deve succedere per migliorare"; a station selector when `siblings.length > 0`. `chart.ts`: `trendSvg(observed, days, limit, cams?: {date,value}[]): string` — inline SVG, solid grey observed, dashed blue q50, band q10–q90, dashed red limit line labelled `"limite <value>"`, CAMS purple line when given. `format.ts`: `fmtValue(v)` (integer µg/m³), `fmtPercent(p)`, `conditionText(item, pollutant)`, `historySentence(history, monthName)` → `"Peggio del 91% dei giorni di ottobre dal 2015"` (or "Meglio del …" when percentile < 50).
- Empty states (exact copy): stale → `"Nessun dato recente dal <data>"`; no_model → `"Modello non ancora addestrato: chiudi l'app ed esegui aria train"`; history null → `"Storico insufficiente per il confronto"`; conditions insufficient → `"Pochi casi simili nello storico"`; already_ok → `"Già sotto il limite"`; not_in_horizon → `"Non nei prossimi 4 giorni"`.

- [ ] **Step 1: Write failing Vitest:** `historySentence` both directions; `conditionText` for `rain` with and without `forecast_date`; `trendSvg` contains the limit label and no CAMS polyline when `cams` is undefined.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS. Build.
- [ ] **Step 3:** Commit `feat(web): station card with trend chart and insights`.

---

### Task 14: Search, status indicator, CAMS overlay

**Files:**
- Create: `web/src/search.ts`, `web/src/status.ts`, `web/src/search.test.ts`
- Modify: `web/src/main.ts`, `web/src/card.ts`

**Interfaces:**
- Consumes: `search`, `getStatus`, `getCams`, `initMap`.
- Produces: `initSearch(input, onPick)` with debounced (200 ms) dropdown of results labelled with province; picking a comune selects its first station and flies the map to it (zoom 11); picking a province flies to the stations' bounds. `initStatus(el, onDone)` polls `/api/status` every 2 s while `updating`, shows `"Aggiornamento: <step>…"`, `"Aggiornato alle HH:MM"` or the error message; on transition to `done` calls `onDone` to refetch map and card. CAMS checkbox `"Confronta con Copernicus"` fetches `/api/cams` once per station/pollutant, shows `"Copernicus non raggiungibile"` inline on 502.

- [ ] **Step 1: Write failing Vitest** `search.test.ts`: debounce collapses three keystrokes into one request; empty query shows no dropdown.
- [ ] **Step 2:** Run → FAIL. Implement. Run → PASS. Build.
- [ ] **Step 3:** Commit `feat(web): search, update status and CAMS overlay`.

---

### Task 15: End-to-end run on real data

**Files:**
- Modify: `README.md` (add "Prima esecuzione" with the measured timings)

- [ ] **Step 1:** `rm -rf var && uv run aria update` on the real network; record duration and the final status. Expected: stations ≈ 1 000, E2a measurements for the last ~120 days, weather for all active cells, quota stop message possibly shown.
- [ ] **Step 2:** `uv run aria train` then `uv run aria backtest --year 2025` (if 2025 weather history exists; otherwise the latest full year available). Expected: report written; `aria` MAE below `persistence` for each pollutant at horizon 1. If not, stop and report the table to the owner instead of tuning silently.
- [ ] **Step 3:** `uv run aria run`; check with headless Chrome screenshot: map with coloured markers, Milano card with all five sections, search "forli" works, status reaches "Aggiornato alle…".
- [ ] **Step 4:** `uv run pytest -q && npm --prefix web test -- --run && uv run ruff check src tests` → all green.
- [ ] **Step 5:** Commit `docs: first-run notes`.
