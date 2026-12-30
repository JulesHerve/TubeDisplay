from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tubedisplay.api import create_app

from .conftest import RED, notice


@pytest.fixture
def api(settings, fake):
    with TestClient(create_app(settings, provider=fake, run_background=False)) as tc:
        yield tc


def test_display_payload(api, fake):
    fake.problems = [notice(RED, "Red: slow")]
    data = api.get("/api/display", params={"limit": 2}).json()
    assert data["selection"]["station"]["name"] == "Central"
    first, second = data["arrivals"]["arrivals"]
    assert (first["short"], first["minutes"], first["destination"]) == ("RD", 1, "North End")
    assert data["status"]["notices"][0]["text"] == "Red: slow"
    assert api.get("/api/status").json()["notices"]
    assert api.get("/api/lines").json()[0]["category"] == "minor"
    assert data["wifi"] is None


def test_stations_and_selection(api):
    assert [r["id"] for r in api.get("/api/stations/search", params={"q": "street park"}).json()] == ["B2"]
    assert api.get("/api/stations/B2").json()["name"] == "Park Street"
    assert api.get("/api/stations/ZZ").status_code == 404
    assert api.post("/api/selection/station/next").json()["favourite_index"] == 1
    assert api.put("/api/selection", json={"station_id": "A1", "line": "blue"}).json()["line"]["id"] == "blue"
    assert api.put("/api/selection", json={"line": "green"}).status_code == 400
    assert [a["line_id"] for a in api.get("/api/arrivals").json()["arrivals"]] == ["blue"]
    assert api.get("/api/arrivals/A1", params={"line": "red"}).json()["line"] == "red"


def test_outage(api, fake):
    fake.down = True
    assert api.get("/api/stations/A1").status_code == 503
    data = api.get("/api/display").json()
    assert data["status"] is None and "Could not reach" in data["arrivals_error"]


def test_pages(api):
    page = api.get("/display").text
    for asset in ("display.js", "city.js", "display.css", "city.css"):
        assert f"/static/{asset}" in page
    assert api.get("/").url.path == "/display"
    assert api.get("/static/display.js").status_code == 200
    assert "settings.js" in api.get("/settings").text


def test_input(api):
    assert api.post("/api/input/station-next").status_code == 204
    assert api.get("/api/selection").json()["favourite_index"] == 1
    assert api.post("/api/input/explode").status_code == 400


def test_phone_page_settings(api):
    data = api.get("/api/settings").json()
    assert data["home_service"] == "Metro"
    assert data["home"] is None and data["operator"] == "Metro" and data["home_hint"] == "Street address"
    assert data["stations"][1]["lines"] == ["red"] and len(data["stations"][1]["all_lines"]) == 2
    r = api.put("/api/settings/stations", json=[{"id": "B2", "label": "Work"}])
    assert [s["label"] for s in r.json()["stations"]] == ["Work"]
    assert api.get("/api/display").json()["selection"]["station"]["name"] == "Work"
    assert api.put("/api/settings/stations", json=[{"id": "ZZ"}]).status_code == 404
    assert api.put("/api/settings/home", json={"address": "1 Main St"}).json()["home"] == "1 Main St"
    assert api.put("/api/settings/home", json={"address": "nowhere"}).status_code == 400
    assert api.delete("/api/settings/home").json()["home"] is None


def test_train_stops(api):
    train = api.get("/api/display").json()["arrivals"]["arrivals"][0]
    assert api.get(f"/api/trains/{train['id']}/stops").json()["stops"][0]["name"] == "Next"
    assert api.get("/api/trains/gone/stops").status_code == 404


def test_wifi_is_off_unless_asked_for(api):
    assert api.get("/api/wifi").json()["available"] is False
    assert api.post("/api/wifi/connect", json={"ssid": "x", "password": "password1"}).status_code == 400


def test_other_websites_cannot_change_anything(api):
    assert api.post("/api/input/station-next", headers={"Origin": "http://evil.example"}).status_code == 403
    assert api.post("/api/input/station-next", headers={"Origin": "http://testserver"}).status_code == 204
