from datetime import date, timedelta

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from aria import db
from aria.api import create_app
from aria.sources.openmeteo import AIR_QUALITY_URL

TODAY = date(2026, 10, 21)


def add_station(con, sid, name, comune, prov, lat=44.0, lon=12.0, active=True):
    from aria.sources.stations import comune_key

    con.execute(
        "INSERT INTO stations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            sid,
            name,
            lat,
            lon,
            comune,
            comune_key(comune),
            prov,
            "X",
            "urban",
            "background",
            "44.00_12.00",
            active,
        ],
    )


def add_sp(con, sid, pol):
    con.execute(
        "INSERT INTO sampling_points VALUES (?,?,?)", [f"SP-{sid}-{pol}", sid, pol]
    )


def add_meas(con, sid, pol, d, v):
    con.execute(
        "INSERT OR REPLACE INTO measurements_daily VALUES (?,?,?,?,0,true)",
        [sid, pol, d, v],
    )


def add_fc(con, sid, pol, issue, offset, q50):
    con.execute(
        "INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?,'v1')",
        [sid, pol, issue, issue + timedelta(days=offset), q50 - 5, q50, q50 + 5, 0.2],
    )


@pytest.fixture
def con(tmp_path):
    c = db.shared(tmp_path / "api.duckdb")
    add_station(c, "FC1", "Forlì Roma", "Forlì", "FC", 44.2, 12.0)
    add_station(c, "FC2", "Forlì Parco", "Forlì", "FC", 44.3, 12.1)
    add_station(c, "RE1", "Reggio E", "Reggio nell'Emilia", "RE")
    add_station(c, "RC1", "Reggio C", "Reggio di Calabria", "RC")
    add_station(c, "MI1", "Milano Verziere", "Milano", "MI")
    add_station(c, "OLD", "Old", "Vecchia", "FC", active=False)
    for sid in ("FC1", "FC2", "MI1"):
        for k in range(1, 11):
            add_meas(c, sid, "PM10", TODAY - timedelta(days=k), 30 + k)
    add_meas(c, "RE1", "PM10", TODAY - timedelta(days=30), 40)  # stale
    for sid in ("FC1", "FC2", "RE1", "RC1", "MI1"):
        add_sp(c, sid, "PM10")
    c.execute("INSERT INTO meta VALUES ('model_version','v1')")
    for off in range(5):
        add_fc(c, "FC1", "PM10", TODAY, off, 20 + 15 * off)
        add_fc(c, "FC1", "PM10", TODAY - timedelta(days=1), off, 99)  # older issue
    return c


@pytest.fixture
def client(tmp_path, con):
    app = create_app(
        tmp_path / "api.duckdb",
        None,
        None,
        today=lambda: TODAY,
        client_factory=lambda: httpx.Client(),
    )
    return TestClient(app)


def test_status_without_updater(client):
    r = client.get("/api/status").json()
    assert r == {
        "state": "idle",
        "step": "",
        "progress": None,
        "message": None,
        "last_update": None,
        "today": TODAY.isoformat(),
    }


def test_limits(client):
    r = client.get("/api/limits").json()
    assert set(r) == {"PM10", "PM2.5", "NO2", "O3"}
    assert r["NO2"]["allowance_unit"] == "hours"
    assert r["PM10"]["value"] == 50


def test_map(client):
    r = client.get("/api/map", params={"pollutant": "PM10", "day": 2}).json()
    by = {s["station_id"]: s for s in r}
    assert set(by) == {"FC1", "FC2", "RE1", "RC1", "MI1"}  # active only
    assert by["FC1"]["value"] == 50 and by["FC1"]["level"] == "near"
    assert by["FC1"]["state"] == "ok"
    assert by["FC2"]["state"] == "ok" and by["FC2"]["value"] is None
    assert by["RE1"]["state"] == "stale" and by["RE1"]["level"] is None
    assert by["RC1"]["state"] == "stale"
    assert set(by["FC1"]) == {
        "station_id",
        "name",
        "comune",
        "provincia",
        "lat",
        "lon",
        "value",
        "level",
        "state",
    }


def test_map_no_model(client, con):
    con.execute("DELETE FROM meta WHERE key = 'model_version'")
    r = client.get("/api/map", params={"pollutant": "PM10", "day": 0}).json()
    by = {s["station_id"]: s for s in r}
    assert by["FC1"]["state"] == "no_model" and by["FC1"]["value"] is None


def test_map_only_stations_measuring_pollutant(client, con):
    add_station(con, "A", "Alfa", "Alfa", "AA")
    add_station(con, "B", "Beta", "Beta", "BB")
    add_sp(con, "A", "PM10")
    add_sp(con, "B", "NO2")

    def ids(pol):
        r = client.get("/api/map", params={"pollutant": pol}).json()
        return {s["station_id"] for s in r}

    pm10, no2 = ids("PM10"), ids("NO2")
    assert "A" in pm10 and "B" not in pm10
    assert "B" in no2 and "A" not in no2


def test_map_yesterday_is_the_measured_value(client, con):
    add_meas(con, "FC2", "PM10", TODAY - timedelta(days=1), None)
    r = client.get("/api/map", params={"pollutant": "PM10", "day": -1}).json()
    by = {s["station_id"]: s for s in r}
    assert set(by) == {"FC1", "FC2", "RE1", "RC1", "MI1"}
    assert by["FC1"]["value"] == 31 and by["FC1"]["level"] == "ok"
    assert by["FC1"]["state"] == "ok"
    assert by["MI1"]["value"] == 31
    assert by["FC2"]["value"] is None and by["FC2"]["level"] is None
    assert by["RE1"]["value"] is None and by["RE1"]["state"] == "stale"


def test_validation(client):
    assert (
        client.get("/api/map", params={"pollutant": "PM10", "day": -2}).status_code
        == 422
    )
    assert client.get("/api/map", params={"pollutant": "CO"}).status_code == 422
    assert (
        client.get("/api/map", params={"pollutant": "PM10", "day": 5}).status_code
        == 422
    )


def _labels(client, q):
    return client.get("/api/search", params={"q": q}).json()


def test_search_accents_and_province(client):
    for q in ("forli", "Forlì", "FORL"):
        hits = _labels(client, q)
        assert hits[0]["label"] == "Forlì (FC)" and hits[0]["kind"] == "comune"
    h = _labels(client, "Forlì")[0]
    assert h["station_ids"] == ["FC2", "FC1"]  # ordered by name: Parco, Roma
    assert h["lat"] == pytest.approx(44.25)

    mi = _labels(client, "mi")
    assert mi[0]["kind"] == "provincia" and mi[0]["label"] == "Provincia MI"
    assert any(x["label"] == "Milano (MI)" for x in mi)

    reggio = _labels(client, "reggio")
    assert {x["label"] for x in reggio} == {
        "Reggio nell'Emilia (RE)",
        "Reggio di Calabria (RC)",
    }
    assert _labels(client, "") == []
    assert _labels(client, "zzz") == []


def test_station_card(client):
    r = client.get("/api/station/FC1", params={"pollutant": "PM10"}).json()
    assert r["state"] == "ok"
    assert r["station"]["siblings"] == [{"station_id": "FC2", "name": "Forlì Parco"}]
    assert r["station"]["comune"] == "Forlì"
    assert [d["q50"] for d in r["days"]] == [20, 35, 50, 65, 80]
    assert [d["level"] for d in r["days"]] == ["ok", "ok", "near", "over", "over"]
    assert set(r["days"][0]) == {"date", "q10", "q50", "q90", "p_exceed", "level"}
    assert [o["date"] for o in r["observed"]] == sorted(
        o["date"] for o in r["observed"]
    )
    assert len(r["observed"]) == 7
    assert r["observed"][-1]["date"] == (TODAY - timedelta(days=1)).isoformat()
    assert r["limit"]["value"] == 50
    for k in ("exceedances", "history", "conditions", "when_improves"):
        assert k in r


def test_station_stale_has_no_days(client):
    r = client.get("/api/station/RE1", params={"pollutant": "PM10"}).json()
    assert r["state"] == "stale"
    assert r["days"] == []
    assert r["when_improves"] is None


def test_unknown_station_404(client):
    assert (
        client.get("/api/station/NOPE", params={"pollutant": "PM10"}).status_code == 404
    )
    assert (
        client.get(
            "/api/cams", params={"station_id": "NOPE", "pollutant": "PM10"}
        ).status_code
        == 404
    )


@respx.mock
def test_cams_ok_and_failure(client):
    hourly = {
        "time": [f"2026-10-21T{h:02d}:00" for h in range(24)],
        "pm10": [10.0] * 24,
    }
    route = respx.get(AIR_QUALITY_URL).mock(
        return_value=httpx.Response(200, json={"hourly": hourly})
    )
    r = client.get("/api/cams", params={"station_id": "FC1", "pollutant": "PM10"})
    assert r.status_code == 200
    assert r.json() == [{"date": "2026-10-21", "value": 10.0}]
    route.mock(side_effect=httpx.ConnectError("down"))
    r = client.get("/api/cams", params={"station_id": "FC1", "pollutant": "PM10"})
    assert r.status_code == 502
    assert r.json() == {"detail": "Copernicus non raggiungibile"}


def test_static_mounted_after_api(tmp_path, con):
    static = tmp_path / "web"
    static.mkdir()
    (static / "index.html").write_text("<h1>hi</h1>")
    app = create_app(tmp_path / "api.duckdb", None, static, today=lambda: TODAY)
    c = TestClient(app)
    assert "hi" in c.get("/").text
    assert c.get("/api/limits").status_code == 200


def _stale_issue_station(con):
    add_station(con, "OLDF", "Vecchia Previsione", "Cesena", "FC")
    add_sp(con, "OLDF", "PM10")
    for k in range(1, 4):
        add_meas(con, "OLDF", "PM10", TODAY - timedelta(days=k), 30)
    issue = TODAY - timedelta(days=3)
    for off in range(5):
        add_fc(con, "OLDF", "PM10", issue, off, 10 + 10 * off)  # today = 40


def test_map_with_old_issue_shows_today_not_issue_day(client, con):
    _stale_issue_station(con)

    def value(day):
        r = client.get("/api/map", params={"pollutant": "PM10", "day": day}).json()
        return {s["station_id"]: s for s in r}["OLDF"]["value"]

    assert value(0) == 40
    assert value(1) == 50
    assert value(2) is None  # beyond the old issue's horizon: no fabricated number


def test_station_card_with_old_issue_starts_today(client, con):
    _stale_issue_station(con)
    r = client.get("/api/station/OLDF", params={"pollutant": "PM10"}).json()
    assert r["today"] == TODAY.isoformat()
    assert [d["date"] for d in r["days"]] == [
        TODAY.isoformat(),
        (TODAY + timedelta(days=1)).isoformat(),
    ]
    assert [d["q50"] for d in r["days"]] == [40, 50]


def _search(client, q, pollutant=None):
    params = {"q": q} | ({"pollutant": pollutant} if pollutant else {})
    return client.get("/api/search", params=params).json()


def test_search_prefers_stations_measuring_the_pollutant(client, con):
    add_station(con, "FC3", "Forlì Aaa", "Forlì", "FC")
    add_sp(con, "FC3", "NO2")
    # measuring first, then highest D+1 median (FC1 has one, FC2 none), then the rest
    assert _search(client, "forli", "PM10")[0]["station_ids"] == ["FC1", "FC2", "FC3"]
    assert _search(client, "forli")[0]["station_ids"] == ["FC3", "FC2", "FC1"]  # names

    add_sp(con, "RE1", "NO2")
    labels = [h["label"] for h in _search(client, "reggio", "NO2")]
    assert labels == ["Reggio nell'Emilia (RE)", "Reggio di Calabria (RC)"]
    labels = [h["label"] for h in _search(client, "reggio")]
    assert labels == ["Reggio di Calabria (RC)", "Reggio nell'Emilia (RE)"]


def test_search_ranks_by_tomorrows_median(client, con):
    for off in range(5):
        add_fc(con, "FC2", "PM10", TODAY, off, 30)  # D+1 30 < FC1's 35
    assert _search(client, "forli", "PM10")[0]["station_ids"] == ["FC1", "FC2"]


def test_siblings_only_measure_the_card_pollutant(client, con):
    add_station(con, "FC3", "Forlì Aaa", "Forlì", "FC")
    add_sp(con, "FC3", "NO2")
    r = client.get("/api/station/FC1", params={"pollutant": "PM10"}).json()
    assert [s["station_id"] for s in r["station"]["siblings"]] == ["FC2"]
    r = client.get("/api/station/FC3", params={"pollutant": "NO2"}).json()
    assert r["station"]["siblings"] == []
