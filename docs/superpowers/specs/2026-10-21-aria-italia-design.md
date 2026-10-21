# Aria Italia — design

Date: 2026-10-21
Status: draft, awaiting owner approval

## 1. Intent

This repository is the owner's old bachelor thesis (2024): daily pollutant
regression for three Milan stations (Brera, Città Studi, Montalbino) using ARPA
Lombardia open data and scikit-learn models. It produced CSV metrics and static
PNG plots; there is no saved model, no forecast of future days and no UI.

The owner wants to revive it as a **personal tool, used only by them, running on
their Mac**, that answers four questions about the air in an Italian city or
zone, on real, up-to-date measurements:

1. What will the pollution be in the next days, and will it exceed the legal
   limit?
2. How does today compare with the history of the same period?
3. What has to happen (weather-wise) for it to improve?
4. When will it improve, according to the forecast?

The geographic scope grows from 3 Milan stations to **all of Italy**.

## 2. Goals, non-goals, anti-goals

### Goals
- Nationwide coverage of Italian air-quality stations, refreshed daily.
- Real day-ahead forecasts (horizon: today + 4 days) built only from information
  that is actually available at forecast time.
- Legal-limit awareness: probability of exceeding, plus the count of
  exceedances so far in the current year.
- A single-page web UI: map on the left, city card on the right (see §5).
- Honest model evaluation (time-ordered), so the numbers shown can be trusted.

**Priority (owner's words): the focus is the usability of the application,
not the comparison with Copernicus.** When a trade-off arises, a smooth,
fast, clear UI wins over benchmarking completeness.

### Non-goals (for this version)
- Multiple users, login, sharing, hosting on a server, mobile app.
- Countries other than Italy (the chosen data source makes this a later,
  cheap extension, but it is not in scope now).
- Pollutants other than PM10, PM2.5, NO2, O3. The thesis also covered C6H6 and
  CO; they have only annual / 8h limits and sparse coverage, so they are
  dropped for now (builder's note, not owner's decision — see §9).
- Hourly forecasts in the UI. The UI works on daily values (for NO2/O3 the
  daily statistic relevant to the limit, see §4.3).

### Anti-goals (would make it a failure even if it technically works)
- **Waiting minutes on every launch.** Opening the app must show the last
  stored data within a few seconds; updating happens in the background.
- A clunky or confusing UI: slow interactions, empty states without
  explanation, having to know station codes instead of city names.
- Inflated metrics from leakage (the thesis' shuffled split and same-day
  measured weather as features). Any metric shown must come from a
  time-ordered evaluation.

## 3. Current state (what the builder inherits)

- `scripts/data_gathering.py`: Socrata client on `www.dati.lombardia.it` with a
  hard-coded app token, fetching per-sensor daily aggregates.
  - All 14 ARPA datasets still exist (verified 2026-10-21). However ARPA now
    splits history from the current year: `g2hp-ar79` ("dal 2018") stops at
    2026-01-01 and the current year lives in `nicp-bhqi` (air) and
    `647i-nhxk` (weather). The old code would get nothing after January 2026.
  - The app token still works but is **committed in a public GitHub repo**.
- `scripts/data_prep.py`, `preprocessing.py`, `data_study.py`,
  `scripts/models/*.py`: IQR outlier removal, merge with same-day weather,
  lag-1 feature, three "scenarios" (base / + yearly Fourier term / + nearby
  stations), GridSearchCV over RF, GB, Ridge, SVR (XGBoost unused).
  Results in `data/stats/Scenario N/<station>/<pollutant>.csv`
  (e.g. test R² 0.69 PM10 … 0.92 O3 at Brera).
- Known problems: `train_test_split(shuffle=True)` on a time series; features
  use the target day's measured weather (unknown in the future);
  `mean_squared_error(squared=False)` was removed in recent scikit-learn;
  `requirements.txt` is UTF-16 encoded; relative hard-coded paths; no packaging.
- `data/` (~27 MB of CSV) and `imgs/` are committed.

## 4. Decisions

### 4.1 Data sources (decided after checking them live on 2026-10-21)

| Need | Source | Notes |
|---|---|---|
| Air-quality measurements, all Italy | **EEA Air Quality Download Service** (`eeadmz1-downloads-api-appservice.azurewebsites.net`), country `IT` | Free, no key. Parquet file per sampling point. Dataset 1 = up-to-date unverified (E2a, files refreshed same day), dataset 2 = verified (E1a). For IT, last week: ~580 NO2, ~290 O3, ~230 PM10, ~150 PM2.5 sampling points. Station metadata (coordinates, municipality, station type) must come from the EEA station metadata; the builder finds the current endpoint. |
| Historical weather per station | **Open-Meteo Historical Weather API** (`archive-api.open-meteo.com`) | Free, no key, any coordinate. Replaces the per-station ARPA weather sensors. |
| Weather forecast | **Open-Meteo Forecast API** | Same variables as history, so training and inference features match. |
| Copernicus CAMS (optional overlay / feature) | **Open-Meteo Air Quality API** (domain `cams_europe`) | 4–5 day pollutant forecasts per coordinate. History back to at least 2013 is also served (verified 2026-10-21 for Milan); past values are CAMS analyses, not the forecasts issued at the time. Live forecasts fetched on launch are stored; gaps on days the app was not opened are accepted. |

ARPA Lombardia is no longer needed (Lombardy stations are in EEA). The old
token should be revoked and removed from the code. OpenAQ is rejected (now
requires a key, worse Italian coverage).

Weather features should include, besides the thesis' rain / wind / temperature
/ humidity, the **boundary layer height** (mixing height), which matters a lot
for PM in the Po Valley. The builder verifies which Open-Meteo endpoint offers
it for both history and forecast; if history is not available far enough
back, use what exists and document the gap.

### 4.2 Forecasting approach

- Target: daily value per station and pollutant, for D+0 … D+4, issued once a
  day with data available up to the issue time.
- Features allowed: past measurements (lags), calendar/seasonality, **forecast**
  weather for the target day (historical weather stands in for forecast
  weather during training — a known, accepted approximation), nearby-station
  information from past days only.
- Evaluation: time-ordered split (e.g. train up to year N, test year N+1, or
  rolling-origin backtest). Never shuffled.
- Baselines the model is compared against in an offline backtest report:
  persistence (tomorrow = today) and the thesis' best model retrained under
  the new protocol. CAMS is included in the report if cheap; it is not a
  gate.
- Output must include uncertainty so that the UI can show a band and a
  **probability of exceeding the limit** (e.g. quantile models or an empirical
  residual distribution). The probability must be reasonably calibrated.
- CAMS values **may be used as an input feature** (statistical correction of
  CAMS with local measurements is allowed and encouraged). Training uses the
  historical CAMS series from Open-Meteo; inference uses the live CAMS
  forecast. The UI shows raw CAMS only as the optional overlay.
- Model family, whether one model per station or one global model across
  stations, and the exact feature set are left to the builder (see §8).

### 4.3 Legal limits (Italian law, D.Lgs. 155/2010)

| Pollutant | Daily quantity shown | Limit used for "exceeds" | Yearly allowance |
|---|---|---|---|
| PM10 | daily mean | 50 µg/m³ | 35 days |
| PM2.5 | daily mean | no daily legal limit today; show annual limit 25 µg/m³ and use the EU 2024/2881 daily value 25 µg/m³ (from 2030) as a reference, labelled as such | 18 days (2030 rule) |
| NO2 | daily max hourly value | 200 µg/m³ hourly | 18 hours |
| O3 | daily max 8-hour running mean | 120 µg/m³ target value | 25 days (3-yr average) |

Limits live in one config table so they can be changed (e.g. when the 2030
values take effect). The exceedance counter counts days/hours in the current
calendar year from measured data.

### 4.4 Architecture and stack (builder's call, stated to the owner)

- **Python 3.12**, managed with `uv`, packaged as a proper project
  (`pyproject.toml`), replacing `requirements.txt`/`setup.py`.
- **Storage:** local files only — raw parquet cache + a DuckDB (or SQLite)
  database for daily aggregates, forecasts, CAMS forecasts and metrics. No
  database server.
- **Backend:** FastAPI serving JSON to the UI.
- **Frontend:** separate web UI (Vite + TypeScript + Leaflet; chart library at
  the builder's choice), visually matching the approved prototype.
- **Map tiles:** must work without API keys. CARTO now requires a key; the OSM
  tile servers reject requests without a Referer. Esri "World Light Gray Base"
  worked in the prototype; the builder may choose another key-less provider.
- **One command** starts everything and opens the browser.

### 4.5 Update behaviour (runs on the owner's Mac)

- No background job when the app is closed (owner's decision: nothing runs
  until the app is opened).
- On launch: the UI is served immediately from stored data. In the
  background the app downloads only the missing days (EEA, Open-Meteo, CAMS),
  computes new forecasts, and the UI shows a small "updating… / updated at"
  status and refreshes when done.
- Full retraining is slow and is run manually by a command.
  Not on launch.
- The **first run** performs a one-off historical backfill for all Italy and
  may take long; it must show progress and be resumable if interrupted.
- History depth: from 2013 onwards at minimum (owner did not specify; builder's
  call, adjustable).

### 4.6 Repository

- Same repository. The thesis code moves to `legacy/` (not deleted).
- Remove the hard-coded ARPA token from the code.
- Downloaded data and DB files are git-ignored; only small config/metadata is
  committed. The existing committed `data/` and `imgs/` move under `legacy/`.
- `.superpowers/` (brainstorm mockups) is git-ignored.

## 5. UI (approved with the owner via an interactive prototype)

Single page, two columns (stacked on narrow windows).

**Header:** app name; pollutant selector (PM10 · PM2.5 · NO2 · O3); search box
for city or zone.

**Left — map of Italy:** one marker per city/station, coloured by the forecast
for the selected day relative to the limit: green (≤ 80% of limit), amber
(80–100%), red (above). A day selector on the map (Today … D+4) changes the
colouring. Legend in a corner. Clicking a marker selects the city on the right.

**Right — city card** for the selected city and pollutant, title shows the
limit being used. Cards:

1. **Today → tomorrow**: values, the probability of exceeding the limit
   tomorrow, and "Exceedances in <year>: N of M allowed".
2. **When it improves**: first forecast day at or below the limit, with its
   probability; or "Not in the next 4 days"; or "Already below".
3. **Trend chart**: last ~7 measured days (solid) + forecast (dashed) with an
   uncertainty band, limit as a dashed red line; a toggle overlays the CAMS
   forecast.
4. **Compared with history**: today's value as a percentile of the same period
   (same calendar window, e.g. ±15 days) over past years — "worse than 91% of
   October days since 2015" — with a bar showing the normal range; plus the
   long-term trend of that period's mean (e.g. 2016 → 2021 → 2026).
5. **What has to happen to improve**: from history, find days with similar
   conditions and value, and report which weather conditions were present
   when the value dropped below the limit the next days (e.g. "rain ≥ 5 mm in
   81% of cases"), each marked with whether the weather forecast predicts it
   in the next days and when. Conditions depend on the pollutant (PM: rain,
   wind, mixing height; NO2: wind, mixing height, weekend; O3: lower max
   temperature, cloud cover).

The CAMS overlay toggle in card 3 is the only place Copernicus appears in the
UI; no reliability/benchmark panel.

Prototype reference (not production code):
`.superpowers/brainstorm/21267-1792608436/content/prototipo-v4.html`.

## 6. Constraints

- Runs locally on macOS; no paid services, no API keys required.
- Respect rate limits / fair use of EEA and Open-Meteo (cache, incremental
  downloads, no hammering on each launch).
- Data shown must be real; when a station has no recent data the UI says so
  instead of showing a forecast.

## 7. What "done" looks like

- Launching the app shows the map and card for any Italian city with stations
  within seconds (after the first backfill).
- Forecasts for D+0…D+4 exist for all stations with enough history.
- Selecting a city, switching pollutant or day feels instant (no visible
  wait on interactions; only the background update may take time).
- A time-ordered backtest report shows the model beating persistence per
  pollutant.

## 8. Left to the builder

- Model family and structure (per station vs global), feature engineering,
  uncertainty method.
- How "city or zone" groups stations: default is municipality (aggregate the
  stations of a comune, or pick the most representative one); a zone search
  (e.g. province) is welcome if cheap.
- Similar-days method for card 5 and its thresholds.
- Chart library, exact visual styling within the prototype's look.
- Exact handling of verified (E1a) vs unverified (E2a) data overlap.
- Test strategy.

## 9. Builder's calls made during design (owner should check)

- Pollutants limited to PM10, PM2.5, NO2, O3 (C6H6 and CO from the thesis dropped).
- Forecast horizon today + 4 days.
- Exceedance expressed as a probability, not yes/no.
- PM2.5 uses the 2030 EU daily value as a labelled reference.
- History from 2013.
- Stack: Python/uv, DuckDB, FastAPI, Vite + TypeScript + Leaflet.
- Thesis code kept in `legacy/`.
- CAMS allowed as a model input, shown in the UI only as an optional overlay.
- "Same period" for the history card = ±15 days around today's date.
- Full retraining is manual (a command), not automatic.
