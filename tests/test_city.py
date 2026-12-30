"""Paris: responses in the shape of PRIM's APIs (SIRI Lite, Navitia, disruptions_bulk)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tubedisplay.city import PARIS, City
from tubedisplay.provider import ApiError

CHATELET, CLIGNANCOURT = "71264", "71410"


def soon(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def local(seconds):
    return (datetime.now(PARIS) + timedelta(seconds=seconds)).strftime("%Y%m%dT%H%M%S")


def area(id, name):
    return {"id": f"stop_area:IDFM:{id}", "name": name, "coord": {"lat": "48.8584", "lon": "2.3470"}}


def visit(id, code, destination, seconds, **call):
    return {
        "ItemIdentifier": id,
        "MonitoredVehicleJourney": {
            "LineRef": {"value": f"STIF:Line::{code}:"},
            "DestinationName": [{"value": destination}],
            "MonitoredCall": {
                "DestinationDisplay": [{"value": destination}],
                "ExpectedDepartureTime": soon(seconds),
                "DepartureStatus": "onTime",
                **call,
            },
        },
    }


def disruption(id, severity, title, begin, end):
    return {"id": id, "severity": severity, "title": title, "message": f"<p>{title}</p>",
            "applicationPeriods": [{"begin": local(begin), "end": local(end)}]}  # fmt: skip


VISITS = [
    visit("b", "C01371", "Château de Vincennes", 300),
    visit("a", "C01374", "Porte de Clignancourt", 125, ArrivalPlatformName={"value": "2"}),
    visit("c", "C01374", "Bagneux - Lucie Aubrac", 20, VehicleAtStop=True),
    visit("rer", "C01742", "Boissy-Saint-Léger", 60),
    visit("end", "C01381", "Châtelet", 60),
    visit("gone", "C01371", "La Défense", -120),
    visit("off", "C01371", "La Défense", 60, DepartureStatus="cancelled"),
]


@pytest.fixture
async def city():
    asked = []

    def handler(request):
        asked.append(request)
        path = request.url.path.removeprefix("/marketplace")
        if path.endswith("/stop_areas"):
            stops = {
                "C01371": [area(CHATELET, "Châtelet")],
                "C01374": [area(CLIGNANCOURT, "Porte de Clignancourt"), area(CHATELET, "Châtelet")],
            }
            return httpx.Response(200, json={"stop_areas": stops.get(path.split(":")[2].split("/")[0], [])})
        if path == "/stop-monitoring":
            delivery = {"StopMonitoringDelivery": [{"MonitoredStopVisit": VISITS}]}
            return httpx.Response(200, json={"Siri": {"ServiceDelivery": delivery}})
        if path == "/v2/navitia/journeys":
            stops = [("Châtelet", 200), ("Les Halles", 290), ("Porte de Clignancourt", 1100)]
            times = [
                {"stop_point": {"name": n}, "departure_date_time": local(s), "arrival_date_time": local(s)}
                for n, s in stops
            ]
            section = {"type": "public_transport", "stop_date_times": times}
            return httpx.Response(200, json={"journeys": [{"sections": [{"type": "street_network"}, section]}]})
        if path == "/disruptions_bulk/disruptions/v2":
            return httpx.Response(200, json={
                "disruptions": [
                    disruption("d1", "PERTURBEE", "Ligne 4 : trafic perturbé", -600, 3600),
                    disruption("d2", "BLOQUANTE", "Travaux, station fermée", 9000, 20000),
                    disruption("d3", "INFORMATION", "Ascenseur", -600, 3600),
                    disruption("d4", "PERTURBEE", "Ligne 1 : terminé", -600, -60),
                    disruption("d5", "PERTURBEE", "Bus 38", -600, 3600),
                ],
                "lines": [
                    {"id": "line:IDFM:C01374", "impactedObjects": [{"disruptionIds": ["d1", "d2", "d3"]}]},
                    {"id": "line:IDFM:C01371", "impactedObjects": [{"disruptionIds": ["d4"]}]},
                    {"id": "line:IDFM:C01105", "impactedObjects": [{"disruptionIds": ["d5"]}]},
                ],
            })  # fmt: skip
        if path == "/v2/navitia/places":
            found = [{"name": "12 Rue de Rivoli (Paris)", "address": {"coord": {"lat": "48.855", "lon": "2.36"}}}]
            return httpx.Response(200, json={"places": found if "Rivoli" in request.url.params["q"] else []})
        return httpx.Response(404)

    c = City("secret", httpx.MockTransport(handler))
    c.asked = asked
    yield c
    await c.aclose()


async def test_stations_are_found_without_accents(city):
    (found,) = await city.search("chatelet")
    assert (found.id, found.name, found.lines) == (CHATELET, "Châtelet", ["1", "4"])
    assert city.asked[0].headers["apikey"] == "secret"
    loaded = len(city.asked)
    await city.search("clignancourt")
    assert len(city.asked) == loaded  # kept, to save requests


async def test_departures(city):
    trains = await city.trains(await city.station(CHATELET))
    assert [(t.line.id, t.destination, t.platform, t.location) for t in trains] == [
        ("4", "Bagneux - Lucie Aubrac", None, "À quai"),
        ("4", "Porte de Clignancourt", "2", None),
        ("1", "Château de Vincennes", None, None),
    ]
    assert city.asked[-1].url.params["MonitoringRef"] == f"STIF:StopArea:SP:{CHATELET}:"
    assert 120 < trains[1].seconds <= 125 and trains[1].line.colour == "#CF009E"


async def test_next_stops_follow_the_train(city):
    station = await city.station(CHATELET)
    train = (await city.trains(station))[1]
    calls = await city.calls(train, station, 125)
    assert [c.name for c in calls] == ["Les Halles", "Porte de Clignancourt"]
    assert abs(calls[0].seconds - 215) < 3 and calls[0].estimated


async def test_disruptions(city):
    now, later = await city.notices()
    assert now.text == "Ligne 4 : trafic perturbé" and [l.id for l in now.lines] == ["4"]
    assert later.text == "Ligne 4 : Travaux, station fermée" and later.category == "severe"
    assert now.starts < city.now() < later.starts


async def test_home(city):
    assert (await city.find_home("12 rue de Rivoli")).lat == 48.855
    with pytest.raises(ValueError):
        await city.find_home("nowhere")


async def test_a_missing_key_is_explained():
    with pytest.raises(ApiError, match="PRIM_API_KEY"):
        await City().notices()


async def test_requests_are_saved_while_the_metro_is_closed(city, monkeypatch):
    for hour, seconds in ((3, 900), (18, 90)):
        monkeypatch.setattr(city, "now", lambda: datetime(2026, 1, 12, hour, tzinfo=PARIS))
        assert city.arrivals_every() == seconds
