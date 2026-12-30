"""Boston: responses in the shape of the MBTA V3 API (JSON:API)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tubedisplay.city import City

RED = ["place-alfcl", "place-pktrm", "place-dwnxg", "place-jfk", "place-asmnl", "place-brntn"]
NAMES = dict(zip(RED, ["Alewife", "Park Street", "Downtown Crossing", "JFK/UMass", "Ashmont", "Braintree"]))
NAMES["place-river"] = "Riverside"


def soon(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def rel(**ids):
    return {k: {"data": {"id": v, "type": k} if v else None} for k, v in ids.items()}


def stop(id, name):
    return {"id": id, "type": "stop", "attributes": {"name": name, "latitude": 42.356, "longitude": -71.062}}


def prediction(id, route, seconds, direction, trip="t1", vehicle=None, platform="70076", **attributes):
    when = soon(seconds) if seconds is not None else None
    return {
        "id": id, "type": "prediction",
        "attributes": {"arrival_time": when, "departure_time": when, "direction_id": direction, "stop_sequence": 50,
                       "schedule_relationship": None, "status": None, **attributes},
        "relationships": rel(route=route, stop=platform, trip=trip, vehicle=vehicle),
    }  # fmt: skip


def vehicle(id, status, platform, **attributes):
    return {"id": id, "type": "vehicle", "attributes": {"current_status": status, **attributes}, "relationships": rel(stop=platform)}


def trip(id, headsign):
    return {"id": id, "type": "trip", "attributes": {"headsign": headsign}, "relationships": {}}


def alert(effect, route, header, *periods, severity=5):
    return {"id": header, "type": "alert", "attributes": {
        "effect": effect, "severity": severity, "header": header, "informed_entity": [{"route": route, "route_type": 1}],
        "active_period": [{"start": a, "end": b} for a, b in periods]}}  # fmt: skip


@pytest.fixture
async def city():
    asked = []
    board = {
        "data": [
            prediction("p1", "Red", 118, 1, "t1", "v1"),
            prediction("p2", "Green-D", 185, 0, "t2"),
            prediction("p3", "Red", 20, 0, "t3", "v2"),
            prediction("p4", "Red", 300, 0, "t3", schedule_relationship="CANCELLED"),
            prediction("p5", "Red", None, 0, "t3"),
        ],
        "included": [
            trip("t1", "Alewife"), trip("t2", "Riverside"), trip("t3", "Braintree"),
            vehicle("v1", "STOPPED_AT", "70078", occupancy_status=None,
                    carriages=[{"occupancy_status": "FULL"}, {"occupancy_status": "FEW_SEATS_AVAILABLE"}]),
            vehicle("v2", "STOPPED_AT", "70076"),
        ],
    }  # fmt: skip

    def handler(request):
        asked.append(request)
        q, path = request.url.params, request.url.path
        if path == "/stops" and "filter[id]" in q:
            names = {"70078": "Downtown Crossing", "70076": "Park Street"}
            return httpx.Response(200, json={"data": [stop(i, names[i]) for i in q["filter[id]"].split(",")]})
        if path == "/stops":
            ids = {"Red": RED, "Green-D": ["place-pktrm", "place-river"]}.get(q["filter[route]"], [])
            return httpx.Response(200, json={"data": [stop(i, NAMES[i]) for i in ids]})
        if path == "/predictions" and "filter[trip]" in q:
            data = [prediction("a", "Red", 118, 1), prediction("b", "Red", 240, 1, platform="70074", stop_sequence=60)]
            return httpx.Response(200, json={"data": data, "included": [stop("70074", "Charles/MGH")]})
        if path == "/predictions":
            return httpx.Response(200, json=board)
        if path == "/alerts":
            return httpx.Response(200, json={"data": [
                alert("DELAY", "Green-D", "Green Line D: delays of about 10 minutes", (soon(-600), None)),
                alert("SHUTTLE", "Red", "Red Line: buses this weekend", (soon(-9000), soon(-8000)), (soon(9000), soon(9900))),
                alert("ELEVATOR_CLOSURE", "Red", "Elevator out", (soon(-600), None)),
                alert("DELAY", "Red", "Red Line: over", (soon(-600), soon(-60))),
                alert("DELAY", "39", "Bus 39", (soon(-600), None)),
                alert("STATION_CLOSURE", "Red", "Closed since the summer", (soon(-9000000), None)),
                alert("SERVICE_CHANGE", "Red", "A trifle", (soon(-600), None), severity=1),
            ]})  # fmt: skip
        return httpx.Response(404)

    c = City("secret", httpx.MockTransport(handler))
    c.asked = asked
    yield c
    await c.aclose()


async def test_stations(city):
    (found,) = await city.search("park")
    station = await city.station(found.id)
    assert station.name == "Park Street" and [l.id for l in station.lines] == ["Red", "Green-D"]
    assert city.asked[0].headers["x-api-key"] == "secret"


async def test_board(city):
    trains = await city.trains(await city.station("place-pktrm"))
    assert [(t.destination, t.word, t.location, t.direction) for t in trains] == [
        ("Braintree", "BRD", None, "Outbound"),
        ("Alewife", None, "At Downtown Crossing", "Outbound"),
        ("Riverside", None, None, "Outbound"),
    ]
    assert trains[1].line.colour == "#DA291C" and trains[2].line.short == "D"
    assert await city.crowding(None, trains) == "Busy"


async def test_minutes_are_rounded_as_the_mbta_asks():
    city = City()
    assert [city.countdown(s) for s in (20, 40, 85, 95)] == [(0, "ARR"), (1, None), (1, None), (2, None)]


async def test_inbound_and_outbound(city):
    await city.station("place-pktrm")
    assert city.heading("place-jfk", "Red", 1) == "Inbound"
    assert city.heading("place-jfk", "Red", 0) == "Outbound"
    assert city.heading("place-alfcl", "Red", 0) == "Inbound"
    assert city.heading("place-river", "Green-D", 0) == "Outbound"


async def test_a_train_is_never_far_away_at_this_very_station(city):
    station = await city.station("place-pktrm")
    comes = city.now() + timedelta(minutes=7)
    assert city._location("STOPPED_AT", "Park Street", station, comes) is None
    assert city._location("INCOMING_AT", "Park Street", station, city.now()) == "Arriving"


async def test_next_stops(city):
    station = await city.station("place-pktrm")
    alewife = (await city.trains(station))[1]
    ((name, seconds),) = [(c.name, c.seconds) for c in await city.calls(alewife, station, 118)]
    assert name == "Charles/MGH" and 235 < seconds <= 240


async def test_alerts(city):
    now, later = await city.notices()
    assert now.text.startswith("Green Line D") and now.category == "minor" and now.starts < city.now()
    assert later.category == "severe" and later.starts > city.now()
