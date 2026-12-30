"""Sydney: answers in the shape of the Trip Planner APIs (rapidJSON)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tubedisplay.city import City, line_of
from tubedisplay.provider import ApiNotFound

T4 = {"number": "T4 Eastern Suburbs & Illawarra Line", "disassembledName": "T4", "product": {"class": 1}}
T8 = {"number": "T8 Airport & South Line", "disassembledName": "T8", "product": {"class": 1}}
M1 = {"number": "M1 Metro North West & Bankstown Line", "disassembledName": "M1", "product": {"class": 2}}
BUS = {"number": "333", "disassembledName": "333", "product": {"class": 5}}


def soon(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def stop(name, platform=1, coord=None, **times):
    return {
        "id": name, "name": f"{name} Station, Platform {platform}, Sydney",
        "disassembledName": f"{name} Station, Platform {platform}", "coord": coord or [-33.88, 151.2],
        "parent": {"id": "1", "type": "stop", "disassembledName": f"{name} Station"},
        **{k: soon(v) for k, v in times.items()},
    }  # fmt: skip


def event(transport, destination, seconds, platform, onward=(), previous=(), live=True, **more):
    here = stop("Central", platform)
    here["properties"] = {"occupancy": more.pop("occupancy", None)}
    onward = [stop(n, arrivalTimePlanned=seconds + 120 * (i + 1), arrivalTimeEstimated=seconds + 120 * (i + 1))
              for i, n in enumerate(onward)]  # fmt: skip
    return {
        "location": here,
        "departureTimePlanned": soon(seconds - 60),
        **({"departureTimeEstimated": soon(seconds)} if live else {}),
        "transportation": {**transport, "id": "nsw:1", "destination": {"id": "9", "name": destination}},
        "properties": {"RealtimeTripId": f"{destination}/{seconds}"},
        "onwardLocations": onward,
        "previousLocations": list(previous),
        **more,
    }


BOARD = [
    event(T8, "Macarthur via Airport", 400, 23, ["Redfern", "Wolli Creek"]),
    event(T4, "Bondi Junction", 125, 24, ["Town Hall", "Martin Place", "Kings Cross"], occupancy="STANDING_ONLY",
          previous=[stop("Sydenham", arrivalTimeEstimated=-300, departureTimeEstimated=-270),
                    stop("Redfern", arrivalTimeEstimated=-10, departureTimeEstimated=20)]),
    event(T4, "Edgecliff", 500, 24, ["Town Hall", "Kings Cross"]),
    event(M1, "Tallawong", 200, 26, live=False),
    event(BUS, "Bondi", 60, 1),
    event(T8, "Revesby", 90, 21, isCancelled=True),
    event(T8, "Penrith", -200, 21),
]  # fmt: skip


def info(text, priority, transport, start, end):
    return {"id": text, "priority": priority, "subtitle": text, "affected": {"lines": [transport]},
            "timestamps": {"validity": [{"from": soon(start), "to": soon(end)}]}}  # fmt: skip


@pytest.fixture
async def city():
    asked = []

    def handler(request):
        asked.append(request)
        q, path = request.url.params, request.url.path.rsplit("/", 1)[-1]
        assert request.headers["authorization"] == "apikey secret"
        assert q["outputFormat"] == "rapidJSON"
        if path == "stop_finder" and q["type_sf"] == "any":
            place = {"type": "singlehouse", "name": "1 Martin Place, Sydney", "coord": [-33.867, 151.207], "isBest": True}
            return httpx.Response(200, json={"locations": [place] if "Martin" in q["name_sf"] else []})
        if path == "stop_finder":
            found = [
                {"id": "x", "type": "stop", "disassembledName": "Eddy Ave", "coord": [-33.88, 151.2], "modes": [5]},
                {"id": "10101100", "type": "stop", "disassembledName": "Central Station", "coord": [-33.884, 151.206],
                 "modes": [1, 2, 4, 5], "properties": {"stopId": "200060"}},
            ]  # fmt: skip
            return httpx.Response(200, json={"locations": found if q["name_sf"] in ("central", "200060") else []})
        if path == "departure_mon":
            return httpx.Response(200, json={"stopEvents": BOARD})
        if path == "trip":
            stops = [stop("Central", departureTimePlanned=140), stop("Gadigal", arrivalTimePlanned=260)]
            leg = {"transportation": M1, "stopSequence": stops}
            return httpx.Response(200, json={"journeys": [{"legs": [leg]}]})
        if path == "add_info":
            return httpx.Response(200, json={"infos": {"current": [
                info("T4: delays after a signal fault", "high", T4, -600, 3600),
                info("T8: trackwork this weekend", "normal", T8, 9000, 20000),
                info("Lift out", "low", T4, -600, 3600),
                info("T8: over", "high", T8, -600, -60),
                info("Bus 333 diverted", "high", BUS, -600, 3600),
            ]}})  # fmt: skip
        return httpx.Response(404)

    c = City("secret", httpx.MockTransport(handler))
    c.asked = asked
    yield c
    await c.aclose()


async def test_stations(city):
    (found,) = await city.search("central")
    assert (found.id, found.name) == ("200060", "Central")
    station = await city.station("200060")
    assert [l.id for l in station.lines] == ["T4", "T8", "M1"]
    morning = next(r.url.params for r in city.asked if "itdDate" in r.url.params)
    assert morning["itdTime"] == "0800"
    assert datetime.strptime(morning["itdDate"], "%Y%m%d").weekday() < 5
    for unknown in ("999999", "nowhere"):
        with pytest.raises(ApiNotFound):
            await city.station(unknown)


async def test_departures(city):
    trains = await city.trains(await city.station("200060"))
    assert [(t.line.id, t.destination, t.platform, t.note, t.location, t.live) for t in trains] == [
        ("T4", "Bondi Junction", "24", "Stops all stations", "At Redfern", True),
        ("M1", "Tallawong", "26", "Stops all stations", None, False),
        ("T8", "Macarthur", "23", "Via Airport", None, True),
        ("T4", "Edgecliff", "24", "Limited stops", None, True),  # it misses Martin Place
    ]
    assert 120 < trains[0].seconds <= 125
    assert len({t.id for t in trains}) == 4 and "/" not in trains[0].id
    assert await city.crowding(None, trains) == "Very busy"
    assert city.countdown(20) == (0, "Now")


async def test_next_stops(city):
    station = await city.station("200060")
    bondi, metro, *_ = await city.trains(station)
    calls = await city.calls(bondi, station, 100)
    assert [c.name for c in calls] == ["Town Hall", "Martin Place", "Kings Cross"]
    assert abs(calls[0].seconds - 220) <= 2 and not calls[0].estimated
    (gadigal,) = await city.calls(metro, station, 100)  # from the journey planner
    assert gadigal.name == "Gadigal" and gadigal.estimated


async def test_alerts(city):
    now, later = await city.notices()
    assert now.text.startswith("T4: delays") and [l.id for l in now.lines] == ["T4"]
    assert now.starts < city.now() < later.starts


async def test_home(city):
    assert (await city.find_home("1 Martin Place")).lat == -33.867
    with pytest.raises(ValueError):
        await city.find_home("nowhere")


def test_intercity_lines():
    train = {"product": {"class": 1}}
    assert line_of({**train, "number": "Blue Mountains Line", "disassembledName": "BMT"}).id == "BMT"
    assert line_of({**train, "number": "Central Coast & Newcastle Line"}).id == "CCN"
    assert line_of({**train, "number": "Hunter Line"}).id == "HUN"
    assert line_of({**train, "number": "Regional Trains"}) is None
