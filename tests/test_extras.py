from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from tubedisplay.config import StationConfig
from tubedisplay.extras import (
    WeatherClient,
    crowding_level,
    last_departure,
    parse_weather,
    reduce_timetable,
    schedule_days,
)
from tubedisplay.names import platform_number
from tubedisplay.service import StationNotFound, TflService, TrainNotFound

from .conftest import make_arrival


def stop(naptan, name):
    return {"id": naptan, "name": name}


def timetable(schedules, trips, stops):
    return {
        "stops": stops,
        "timetable": {
            "routes": [
                {
                    "stationIntervals": [
                        {"id": str(i), "intervals": [{"stopId": s, "timeToArrival": t} for s, t in trip]}
                        for i, trip in enumerate(trips)
                    ],
                    "schedules": [
                        {
                            "name": name,
                            "knownJourneys": [
                                {"hour": str(h), "minute": str(m), "intervalId": i} for h, m, i in journeys
                            ],
                        }
                        for name, journeys in schedules
                    ],
                }
            ]
        },
    }


JUBILEE = timetable(
    schedules=[
        ("Monday - Thursday", [(5, 25, 0), (24, 5, 0), (24, 21, 1)]),
        ("Friday", [(5, 25, 0), (27, 8, 0)]),
        ("Saturday (also Good Friday)", [(3, 18, 0), (27, 8, 0)]),
        ("Sunday", [(3, 18, 0), (23, 47, 0)]),
    ],
    trips=[
        [("W", 3.0), ("C", 6.0), ("STAN", 40.0)],
        [("W", 3.0), ("C", 6.0)],
    ],
    stops=[
        stop("W", "West Ham Underground Station"),
        stop("C", "Canning Town Underground Station"),
        stop("STAN", "Stanmore Underground Station"),
    ],
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Westbound - Platform 13", "13"),
        ("Platform 5", "5"),
        ("4a", "4A"),
        ("Platform Unknown", None),
        ("Eastbound", None),
        (None, None),
    ],
)
def test_platform_number(text, expected):
    assert platform_number(text) == expected


@pytest.mark.parametrize(
    "name, days",
    [
        ("Daily", {0, 1, 2, 3, 4, 5, 6}),
        ("Monday - Thursday", {0, 1, 2, 3}),
        ("Mondays to Fridays", {0, 1, 2, 3, 4}),
        ("Friday", {4}),
        ("Saturday (also Good Friday)", {5}),
        ("Saturdays and Sundays", {5, 6}),
        ("Something else", set()),
    ],
)
def test_schedule_days(name, days):
    assert schedule_days(name) == days


def test_last_departure():
    table = reduce_timetable(JUBILEE)
    assert last_departure(table, 0) == (24 * 60 + 21, "Canning Town")
    assert last_departure(table, 6) == (23 * 60 + 47, "Stanmore")
    assert last_departure(table, 4) is None  # Night Tube: runs until morning
    assert reduce_timetable({}) is None


def test_crowding_levels():
    assert [crowding_level(x) for x in (0.05, 0.3, 0.6, 1.1)] == ["quiet", "moderate", "busy", "very busy"]


def forecast(code, hourly):
    return {
        "current": {"time": "2026-12-24T11:15", "temperature_2m": 11.6, "weather_code": code},
        "hourly": {
            "time": [f"2026-12-24T{h:02d}:00" for h, _, _ in hourly],
            "weather_code": [c for _, c, _ in hourly],
            "precipitation_probability": [p for _, _, p in hourly],
        },
    }


def test_weather_text():
    dry = parse_weather(forecast(3, [(11, 61, 90), (12, 61, 20), (18, 61, 70)]))
    assert (dry.temperature, dry.now, dry.next) == (12, "Cloudy", "Rain 6pm")  # not the hour just gone
    assert parse_weather(forecast(61, [(12, 61, 90)])).next is None  # already raining
    assert parse_weather(forecast(0, [(12, 71, 80)])).next == "Snow 12pm"


# ------------------------------------------------------ against the fake TfL


def serve(fake, routes):
    """Answer some extra TfL paths (matched by prefix) before the usual fixtures."""
    usual = fake.handler

    def handler(request):
        for prefix, reply in routes.items():
            if request.url.path.startswith(prefix):
                fake.calls.append(request.url.path)
                if callable(reply):
                    reply = reply(request)
                return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)
        return usual(request)

    return handler


def walk(minutes, lat=51.5, lon=-0.1):
    return {
        "journeys": [
            {"duration": minutes, "legs": [{"departurePoint": {"lat": lat, "lon": lon}}]}
        ]
    }


@pytest.fixture
def routes():
    return {}


@pytest.fixture
async def svc(settings, fake, clock, routes):
    from tubedisplay.tfl_client import TflClient

    client = TflClient(transport=httpx.MockTransport(serve(fake, routes)))
    service = TflService(settings, client, clock=lambda: clock.wall, monotonic=lambda: clock.mono)
    yield service
    await service.stop()
    await client.aclose()


async def loaded_info(svc):
    await svc.get_display()
    await svc.extras.cache.settle()
    return (await svc.get_display()).info


async def test_home_and_walking_time(svc, routes, fake):
    routes["/Journey/JourneyResults/N1C4TB/"] = walk(0, 51.53, -0.12)
    seen = []

    def journey(request):
        seen.append(request.url)
        if request.url.path.endswith("940GZZLUSTD"):
            return walk(14)
        return httpx.Response(404) if request.url.path.endswith("DLSTD") else walk(17)

    routes["/Journey/JourneyResults/51.53,-0.12/"] = journey
    assert (await svc.get_display()).info.walk_minutes is None  # no home yet
    await svc.set_home(" n1c 4tb ")
    assert svc.home.postcode == "N1C 4TB"
    assert (await loaded_info(svc)).walk_minutes == 14  # the nearest entrance
    assert all(url.params["mode"] == "walking" for url in seen)
    # Remembered by the next run, in a file only its owner can read.
    path = svc.settings.user_file
    assert json.loads(path.read_text())["home"]["postcode"] == "N1C 4TB"
    assert path.stat().st_mode & 0o077 == 0
    assert TflService(svc.settings, svc.client).home.lat == 51.53
    svc.clear_home()
    assert (await svc.get_display()).info.walk_minutes is None


async def test_long_walk_is_estimated(svc, routes, fake):
    fake.hub.update(lat=51.54, lon=-0.003)
    routes["/Journey/JourneyResults/N1C4TB/"] = walk(0, 51.57, -0.003)
    await svc.set_home("N1C4TB")  # 3.3km away; walking there answers 404
    assert 50 <= (await loaded_info(svc)).walk_minutes <= 58


async def test_bad_postcodes(svc, routes):
    with pytest.raises(ValueError, match="full UK postcode"):
        await svc.set_home("Stratford")
    routes["/Journey/JourneyResults/"] = {"fromLocationDisambiguation": {"matchStatus": "list"}}
    with pytest.raises(ValueError, match="doesn't know"):
        await svc.set_home("ZZ9 9ZZ")
    assert svc.home is None


async def test_crowding_uses_busiest_part(svc, routes):
    routes["/crowding/940GZZLUSTD"] = {"dataAvailable": True, "percentageOfBaseline": 0.62}
    routes["/crowding/"] = {"dataAvailable": False, "percentageOfBaseline": 0}
    crowding = (await loaded_info(svc)).crowding
    assert (crowding.level, crowding.percent) == ("busy", 62)


async def test_planned_closures(svc, routes, clock):
    def status(line, severity, reason, start):
        return {
            "id": line,
            "name": line.title(),
            "modeName": "tube",
            "lineStatuses": [
                {"statusSeverity": severity, "reason": reason, "validityPeriods": [{"fromDate": start}]}
            ],
        }

    everywhere = "LONDON UNDERGROUND: Tuesday, no service. Services resume later."
    routes["/Line/Mode/"] = lambda request: (
        [
            status("jubilee", 4, everywhere, "2030-01-01T04:00:00Z"),
            status("central", 4, everywhere, "2030-01-01T04:00:00Z"),
            status("dlr", 5, "DLR: no service from King's Cross St. Pancras to Bank. Use buses.", "2030-01-03T04:00:00Z"),
            status("victoria", 4, "VICTORIA LINE: closed.", "2030-01-02T04:00:00Z"),  # not at Stratford
            status("elizabeth", 5, "Started yesterday.", "2029-12-31T04:00:00Z"),
        ]
        if "startDate" in request.url.params
        else []
    )
    info = await loaded_info(svc)
    assert [c.text for c in info.planned] == [
        "LONDON UNDERGROUND: Tuesday, no service",
        "DLR: no service from King's Cross St. Pancras to Bank",
    ]


async def test_last_train_warning(svc, routes, clock):
    routes["/Line/jubilee/Timetable/"] = JUBILEE
    # Tuesday 1 January 2030, 23:30: the last train is after midnight.
    clock.wall = datetime(2030, 1, 1, 23, 30, tzinfo=timezone.utc)
    trains = (await loaded_info(svc)).last_trains
    assert {(t.line_name, t.destination, t.time, t.minutes) for t in trains} == {
        ("Jubilee", "Canning Town", "00:21", 51)
    }
    clock.wall = datetime(2030, 1, 2, 0, 11, tzinfo=timezone.utc)  # still Tuesday's service
    assert (await loaded_info(svc)).last_trains[0].minutes == 10
    clock.wall = datetime(2030, 1, 2, 0, 30, tzinfo=timezone.utc)
    assert (await loaded_info(svc)).last_trains == []


async def test_no_timetables_in_the_daytime(svc, fake, clock):
    clock.wall = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    await loaded_info(svc)
    assert not any("Timetable" in call for call in fake.calls)


async def test_extras_do_not_break_the_board(svc, fake):
    fake.arrivals = {"940GZZLUSTD": [make_arrival("940GZZLUSTD", "jubilee", "tube", 90)]}
    fake.failing = {"/crowding", "/Journey"}
    await loaded_info(svc)
    calls = fake.count("/crowding")
    response = await svc.get_display()
    assert len(response.arrivals.arrivals) == 1 and response.info.crowding is None
    await svc.extras.cache.settle()
    assert fake.count("/crowding") == calls  # waits before trying again


# ----------------------------------------------------------------- next stops


def train(vehicle="207", **extra):
    return {
        **make_arrival("940GZZLUSTD", "jubilee", "tube", 60, towards="Stanmore"),
        "id": "42",
        "vehicleId": vehicle,
        "destinationNaptanId": "STAN",
        **extra,
    }


def call(naptan, name, seconds, line="jubilee", destination="STAN"):
    return {
        "lineId": line,
        "naptanId": naptan,
        "stationName": name,
        "timeToStation": seconds,
        "destinationNaptanId": destination,
    }


async def test_next_stops_combine_live_and_timetable(svc, fake, routes):
    fake.arrivals = {"940GZZLUSTD": [train()]}
    routes["/Line/jubilee/Timetable/"] = JUBILEE
    routes["/Vehicle/207/Arrivals"] = [
        call("X", "Euston Underground Station", 90, line="victoria", destination="Z"),  # another 207
        call("940GZZLUSTD", "Stratford Underground Station", 60),
        call("W", "West Ham Underground Station", 300),
    ]
    await svc.get_display()
    result = await svc.next_stops("42")
    # A minute behind the timetable at West Ham (due at 240s), so later stops are too.
    assert [(s.name, s.minutes, s.estimated) for s in result.stops] == [
        ("West Ham", 5, False),
        ("Canning Town", 8, True),
        ("Stanmore", 42, True),
    ]
    assert result.stops[0].time == "00:05"


async def test_unnumbered_trains_use_the_timetable(svc, fake, routes):
    fake.arrivals = {"940GZZLUSTD": [train(vehicle="000")]}
    routes["/Line/jubilee/Timetable/"] = JUBILEE
    await svc.get_display()
    result = await svc.next_stops("42")
    assert [s.minutes for s in result.stops] == [4, 7, 41] and all(s.estimated for s in result.stops)
    assert fake.count("/Vehicle/") == 0


async def test_live_only_lines_merge_stations_listed_twice(svc, fake, routes):
    fake.arrivals = {"940GZZLUSTD": [train(vehicle="2026122")]}  # and no timetable
    routes["/Vehicle/"] = [
        call("A1", "Whitechapel Rail Station", 300),
        call("B1", "London Liverpool Street Rail Station", 480),
        call("B2", "Liverpool Street", 480),
        call("STAN", "Stanmore", 900),
    ]
    await svc.get_display()
    assert [s.name for s in (await svc.next_stops("42")).stops] == ["Whitechapel", "Liverpool Street", "Stanmore"]
    with pytest.raises(TrainNotFound):
        await svc.next_stops("43")


# ------------------------------------------------------------------- stations


async def test_editing_stations(svc, settings):
    await svc.set_selection(favourite=1, line="jubilee")
    first, second, third = settings.stations
    # Reordered: the same station stays on the display.
    await svc.set_stations([third, second])
    selection = await svc.get_selection()
    assert (selection.favourite_index, selection.station.name, selection.line.id) == (1, "Stratford Tube", "jubilee")
    # Removed: back to the first.
    await svc.set_stations([first])
    assert (await svc.get_selection()).favourite_index == 0
    with pytest.raises(StationNotFound):
        await svc.set_stations([first, StationConfig(id="NOPE")])
    assert len(await svc.favourites()) == 1  # a bad list changes nothing
    # The next run uses these, not config.yaml's.
    assert len(TflService(settings, svc.client)._favourites) == 1
    await svc.set_stations([])
    assert (await svc.get_display()).selection.station is None


async def test_unreadable_settings_are_ignored(settings, client):
    settings.user_file.write_text("{oops")
    assert len(TflService(settings, client)._favourites) == 3


async def test_weather_request_is_approximate():
    seen = []

    def handler(request):
        seen.append(request.url.params)
        return httpx.Response(200, json=forecast(0, []))

    client = WeatherClient(httpx.MockTransport(handler))
    await client.forecast(51.531053, -0.124677)
    await client.aclose()
    assert (seen[0]["latitude"], seen[0]["longitude"]) == ("51.53", "-0.12")
