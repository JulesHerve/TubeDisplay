from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tubedisplay.api import create_app

from .conftest import make_arrival


@pytest.fixture
def api(settings, client, fake):
    fake.arrivals = {
        "940GZZLUSTD": [make_arrival("940GZZLUSTD", "jubilee", "tube", 90, towards="Stanmore")],
        "940GZZDLSTD": [make_arrival("940GZZDLSTD", "dlr", "dlr", 200, destination="Lewisham DLR Station")],
    }
    app = create_app(settings, client=client, run_background=False)
    with TestClient(app) as tc:
        yield tc


def test_display_payload(api):
    r = api.get("/api/display", params={"limit": 5})
    assert r.status_code == 200
    data = r.json()
    assert data["status"]["summary"]["total"] == 20
    assert data["selection"]["station"]["name"] == "Stratford"
    assert [a["line_id"] for a in data["arrivals"]["arrivals"]] == ["jubilee", "dlr"]
    first = data["arrivals"]["arrivals"][0]
    assert first["minutes"] == 1 and first["colour"] == "#A0A5A9"


def test_status_endpoints(api):
    assert api.get("/api/status", params={"disrupted": True}).json()["summary"]["disrupted"] == 3
    assert api.get("/api/status/victoria").json()["status"] == "Good Service"
    assert api.get("/api/status/nope").status_code == 404
    assert api.get("/api/status", params={"mode": "bus"}).status_code == 400


def test_station_endpoints(api):
    favs = api.get("/api/stations").json()
    assert [f["index"] for f in favs] == [0, 1, 2]
    results = api.get("/api/stations/search", params={"q": "stratford"}).json()
    assert results[0]["id"] == "HUBSRA"
    assert "national-rail" not in results[0]["modes"]
    assert api.get("/api/stations/HUBSRA").json()["name"] == "Stratford"
    assert api.get("/api/stations/NOPE").status_code == 404


def test_arrivals_endpoints(api):
    r = api.get("/api/arrivals/HUBSRA", params={"line": "dlr"})
    assert [a["line_id"] for a in r.json()["arrivals"]] == ["dlr"]
    assert api.get("/api/arrivals/HUBSRA", params={"line": "victoria"}).status_code == 400
    assert api.get("/api/arrivals").json()["station"]["id"] == "HUBSRA"


def test_selection_endpoints(api):
    assert api.post("/api/selection/station/next").json()["favourite_index"] == 1
    assert api.post("/api/selection/line/next").json()["line"]["id"] == "jubilee"
    assert api.post("/api/selection/line/next").json()["line"] is None
    r = api.put("/api/selection", json={"station_id": "HUBSRA", "line": "dlr"})
    assert r.status_code == 200 and r.json()["line"]["id"] == "dlr"
    assert [a["line_id"] for a in api.get("/api/arrivals").json()["arrivals"]] == ["dlr"]
    assert api.put("/api/selection", json={"line": "victoria"}).status_code == 400
    assert api.put("/api/selection", json={"station_id": "HUBSRA", "favourite": 0}).status_code == 400
    assert api.post("/api/selection/station/sideways").status_code == 422


def test_tfl_outage(api, fake):
    fake.down = True
    assert api.get("/api/stations/940GZZDLSTD").status_code == 503
    # Display still answers, using whatever it has.
    data = api.get("/api/display").json()
    assert data["status"] is None and "could not reach" in data["status_error"]


def test_no_selection_conflict(settings, client):
    settings.stations = []
    with TestClient(create_app(settings, client=client, run_background=False)) as tc:
        assert tc.get("/api/arrivals").status_code == 409
        assert tc.post("/api/selection/station/next").status_code == 409


def test_display_page_and_assets(api):
    page = api.get("/display")
    assert page.status_code == 200 and "display.js" in page.text
    assert api.get("/").url.path == "/display"
    assert api.get("/static/display.js").status_code == 200
    assert api.get("/static/fonts/DotGothic16.woff2").status_code == 200


def test_input_endpoint(api):
    assert api.post("/api/input/station-next").status_code == 204
    assert api.get("/api/selection").json()["favourite_index"] == 1
    assert api.post("/api/input/page-next").status_code == 204
    assert api.post("/api/input/explode").status_code == 400


def test_settings_page_and_stations(api, settings):
    assert "settings.js" in api.get("/settings").text
    assert api.get("/static/settings.js").status_code == 200
    data = api.get("/api/settings").json()
    assert data["home"] is None and [s["label"] for s in data["stations"]][:2] == ["Stratford", "Stratford Tube"]
    assert len(data["stations"][1]["all_lines"]) > 1 and data["stations"][1]["lines"] == ["jubilee"]
    r = api.put("/api/settings/stations", json=[{"id": "HUBSRA", "label": "Work"}])
    assert [s["label"] for s in r.json()["stations"]] == ["Work"]
    assert api.get("/api/display").json()["selection"]["station"]["name"] == "Work"
    assert api.put("/api/settings/stations", json=[{"id": "NOPE"}]).status_code == 404
    assert api.put("/api/settings/stations", json=[{}]).status_code == 422
    assert api.put("/api/settings/home", json={"postcode": "nope"}).status_code == 400
    assert api.delete("/api/settings/home").json()["home"] is None


def test_train_stops_endpoint(api):
    train = api.get("/api/display").json()["arrivals"]["arrivals"][0]
    assert api.get(f"/api/trains/{train['id']}/stops").json()["stops"] == []
    assert api.get("/api/trains/gone/stops").status_code == 404


def test_wifi_is_off_unless_asked_for(api):
    assert api.get("/api/wifi").json()["available"] is False
    assert api.get("/api/wifi/networks").json() == []
    assert api.post("/api/wifi/connect", json={"ssid": "x", "password": "password1"}).status_code == 400
    assert api.get("/api/display").json()["wifi"] is None


def test_other_websites_cannot_change_anything(api):
    evil = {"Origin": "http://evil.example"}
    assert api.post("/api/input/station-next", headers=evil).status_code == 403
    assert api.put("/api/settings/stations", json=[], headers=evil).status_code == 403
    assert api.post("/api/input/station-next", headers={"Origin": "http://testserver"}).status_code == 204
