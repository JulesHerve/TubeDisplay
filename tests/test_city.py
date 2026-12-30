"""Washington: responses in the shape WMATA documents."""

from __future__ import annotations

import httpx
import pytest

from tubedisplay.city import ROUTES, City, is_short_for, line_codes
from tubedisplay.provider import ApiError


def stop(code, name, *lines, other=""):
    codes = {f"LineCode{i}": (lines[i - 1] if i <= len(lines) else None) for i in range(1, 5)}
    return {"Code": code, "Name": name, "StationTogether1": other, "StationTogether2": "", "Lat": 38.898303, "Lon": -77.028099, **codes}


def predicted(line, minutes, destination="Shady Grove", code="A15", car="8", at="A01"):
    return {
        "Car": car, "Destination": destination[:10], "DestinationCode": code, "DestinationName": destination,
        "Group": "2", "Line": line, "LocationCode": at, "LocationName": "Metro Center", "Min": minutes,
    }  # fmt: skip


RESPONSES = {
    "/Rail.svc/json/jStations": {
        "Stations": [
            stop("A01", "Metro Center", "RD", other="C01"),
            stop("C01", "Metro Center", "BL", "OR", "SV", other="A01"),
            stop("A02", "Farragut North", "RD"),
            stop("A15", "Shady Grove", "RD"),
            stop("D13", "New Carrollton", "OR"),
            stop("C02", "McPherson Square", "BL", "OR", "SV"),
            stop("K08", "Vienna/Fairfax-GMU", "OR"),
        ]
    },
    "/StationPrediction.svc/json/GetPrediction/A01,C01": {
        "Trains": [
            predicted("OR", "3", "New Crlton", None, "-", "C01"),
            predicted("OR", "6", "Vienna/Fairfax-GMU", "K08", "8", "C01"),
            predicted("RD", "ARR"),
            predicted("RD", "BRD"),
            predicted("No", "2", "No Passenger", None),
            predicted("RD", "---"),
            predicted("RD", "", "Glenmont"),
        ]
    },
    "/Incidents.svc/json/Incidents": {
        "Incidents": [
            {"Description": "Red Line: Expect 5-10 minute delays.", "IncidentType": "Delay", "LinesAffected": "RD;"},
            {"Description": "No train service at two stations.", "IncidentType": "Alert", "LinesAffected": "BL; OR; SV;"},
        ]
    },
    "/Rail.svc/json/jSrcStationToDstStationInfo": {
        "StationToStationInfos": [
            {"SourceStation": "A01", "DestinationStation": code, "RailTime": minutes}
            for code, minutes in {"A02": 2, "A15": 34, "C02": 1, "K08": 29, "D13": 28}.items()
        ]
    },
}


@pytest.fixture
async def city():
    asked = []

    def handler(request):
        asked.append(request)
        body = RESPONSES.get(request.url.path)
        return httpx.Response(200, json=body) if body else httpx.Response(404)

    c = City("secret", httpx.MockTransport(handler))
    c.asked = asked
    yield c
    await c.aclose()


def test_line_codes():
    assert line_codes("RD; GR;") == ["RD", "GR"] and line_codes(None) == []


async def test_two_level_stations_are_one(city):
    (found,) = await city.search("metro cen")
    station = await city.station("c01")
    assert station.id == found.id == "A01" and station.stop_ids == ["A01", "C01"]
    assert [l.short for l in station.lines] == ["RD", "OR", "SV", "BL"]
    assert city.asked[0].headers["api_key"] == "secret"


async def test_board(city):
    trains = await city.trains(await city.station("A01"))
    assert trains[2].destination == "New Carrollton"
    assert [(t.line.id, t.word, t.minutes, t.cars) for t in trains] == [
        ("RD", "BRD", 0, "8"),
        ("RD", "ARR", 0, "8"),
        ("OR", None, 3, None),
        ("OR", None, 6, "8"),
    ]


async def test_next_stops(city):
    station = await city.station("A01")
    red, _, east, west = await city.trains(station)
    assert [(c.name, c.seconds) for c in await city.calls(red, station, 60)] == [
        ("Farragut North", 180),
        ("Shady Grove", 60 + 34 * 60),
    ]
    assert [c.name for c in await city.calls(east, station, 60)] == ["New Carrollton"]
    assert [c.name for c in await city.calls(west, station, 60)] == ["McPherson Square", "Vienna/Fairfax-GMU"]


def test_abbreviations():
    for short, name in (("NewCrlton", "New Carrollton"), ("Shady Grv", "Shady Grove"), ("Hntingtn", "Huntington")):
        assert is_short_for(short, name)
    assert not is_short_for("Branch Av", "Greenbelt") and not is_short_for("", "Greenbelt")


def test_routes():
    assert {line: [len(r) for r in routes] for line, routes in ROUTES.items()} == {
        "RD": [27], "OR": [26], "SV": [34, 34], "BL": [28], "YL": [22], "GR": [21]
    }  # fmt: skip


async def test_a_name_that_is_nearly_right(city):
    assert [s.name for s in await city.search("Metro Centre")] == ["Metro Center"]


async def test_incidents(city):
    delay, closure = await city.notices()
    assert [l.id for l in delay.lines] == ["RD"] and delay.category == "minor"
    assert [l.id for l in closure.lines] == ["BL", "OR", "SV"] and closure.category == "severe"


async def test_address_lookup():
    match = {"matchedAddress": "600 5TH ST NW, WASHINGTON, DC, 20001", "coordinates": {"x": -77.0199, "y": 38.8973}}

    def handler(request):
        found = [match] if "5th" in request.url.params["address"] else []
        return httpx.Response(200, json={"result": {"addressMatches": found}})

    city = City("k", httpx.MockTransport(handler))
    home = await city.find_home("600 5th St NW, Washington, DC")
    assert (home.lat, home.lon) == (38.8973, -77.0199)
    with pytest.raises(ValueError, match="wasn't found"):
        await city.find_home("nowhere")


async def test_a_key_is_needed():
    with pytest.raises(ApiError, match="WMATA_API_KEY"):
        await City(None).notices()
