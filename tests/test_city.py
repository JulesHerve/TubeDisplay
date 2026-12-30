"""Singapore: a small timetable, live updates to it, and LTA-shaped answers."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timedelta

import httpx
import pytest
from google.transit import gtfs_realtime_pb2

from tubedisplay import gtfs
from tubedisplay.city import City, find_link
from tubedisplay.provider import ApiError
from tubedisplay.service import DisplayService

NOON = datetime(2026, 12, 30, 12, 0, tzinfo=gtfs.SINGAPORE)  # a Wednesday
MIDNIGHT = NOON.replace(hour=0)
EWL = [("RFP", "Raffles Place MRT Station Platform B"), ("CTH", "CITY HALL MRT STATION (EW13/NS25)"), ("BGS", "Bugis"),
       ("PSR", "Pasir Ris")]  # fmt: skip
STOPS = [
    *[(id, name, "", "B") for id, name in EWL],
    ("CTH-A", "City Hall", "", "A"),
    ("X1", "Orchard Platform A", "", ""),
    ("X2", "", "NS28", ""),
    ("SKG", "Sengkang LRT Station", "", ""), ("CPV", "Compassvale", "", ""), ("RMB", "Rumbia", "", ""),
    ("NEW", "Brickland NS3", "", ""),
]  # fmt: skip


def table(header, rows):
    return header + "\n" + "\n".join(",".join(str(v) for v in r) for r in rows)


def times(trip, stops, start, step=120):
    at = [f"{t // 3600:02}:{t % 3600 // 60:02}:{t % 60:02}" for t in range(start, start + step * len(stops), step)]
    return [(trip, t, t, s, n + 1) for n, (t, s) in enumerate(zip(at, stops))]


def feed(**changes):
    ewl = [id for id, _ in EWL]
    noon = 12 * 3600
    files = {
        "stops.txt": table(
            "stop_id,stop_name,stop_code,platform_code,stop_lat,stop_lon",
            [(id, name, code, platform, 1.29, 103.85) for id, name, code, platform in STOPS],
        ),
        "trips.txt": table("route_id,service_id,trip_id,trip_headsign", [
            ("r1", "WD", "ew1", ""), ("r1", "WD", "ew2", ""), ("r1", "WE", "sunday", ""), ("r1", "WD", "night", ""),
            ("r2", "WD", "ns1", ""), ("r3", "WD", "loop", ""), ("r1", "XTRA", "ew3", ""),
        ]),
        "stop_times.txt": table("trip_id,arrival_time,departure_time,stop_id,stop_sequence", [
            *times("ew1", ewl, noon), *times("ew2", ewl, noon + 600), *times("sunday", ewl, noon + 60),
            *times("ew3", ewl, noon + 1200),
            *times("night", ewl, 24 * 3600 + 600),
            ("ns1", "12:04:00", "12:04:00", "X1", 1), ("ns1", "", "", "CTH-A", 2), ("ns1", "12:08:00", "12:08:00", "X2", 3),
            *times("loop", ["SKG", "CPV", "RMB", "SKG"], 6 * 3600),
        ]),
        "calendar.txt": table(f"service_id,{','.join(gtfs._DAYS)},start_date,end_date", [
            ("WD", 1, 1, 1, 1, 1, 0, 0, 20260101, 20271231), ("WE", 0, 0, 0, 0, 0, 1, 1, 20260101, 20271231),
        ]),
        "calendar_dates.txt": table("service_id,date,exception_type", [("XTRA", 20261230, 1), ("WD", 20261225, 2)]),
        "frequencies.txt": table("trip_id,start_time,end_time,headway_secs", [("loop", "06:00:00", "23:00:00", 300)]),
        **changes,
    }  # fmt: skip
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in files.items():
            z.writestr(name, "\ufeff" + text)
    return out.getvalue()


def live(*trips):
    """(trip ID, {stop: seconds since midnight} or relationship)"""
    message = gtfs_realtime_pb2.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    for id, what in trips:
        update = message.entity.add(id=id).trip_update
        update.trip.trip_id = id
        if isinstance(what, int):
            update.trip.schedule_relationship = what
            continue
        if id == "extra":
            update.trip.schedule_relationship = 1
        for stop, at in what.items():
            update.stop_time_update.add(stop_id=stop).arrival.time = int(MIDNIGHT.timestamp()) + at
    return message.SerializeToString()


class World:
    """LTA, S3 and OneMap."""

    def __init__(self):
        self.asked, self.zip, self.live = [], feed(), None
        self.alerts = {"Status": 1, "AffectedSegments": [], "Message": []}

    def __call__(self, request):
        self.asked.append(request)
        host, path = request.url.host, request.url.path.rsplit("/", 1)[-1]
        if host == "files.example":
            assert "accountkey" not in request.headers
            return httpx.Response(200, content=self.zip if path == "zip" else self.live)
        if host == "www.onemap.gov.sg":
            assert "accountkey" not in request.headers
            hit = {"ADDRESS": "1 STADIUM DRIVE SINGAPORE 397629", "LATITUDE": "1.30", "LONGITUDE": "103.87"}
            return httpx.Response(200, json={"results": [hit] if "397629" in request.url.params["searchVal"] else []})
        assert request.headers["accountkey"] == "secret"
        link = lambda name: httpx.Response(200, json={
            "odata.metadata": "https://datamall2.mytransport.sg/$metadata", "value": [{"Link": f"https://files.example/{name}"}]})  # fmt: skip
        if path == "GTFSScheduleTrain":
            return link("zip")
        if path == "GTFSRealtimeTrainTripUpdates":
            return link("live") if self.live is not None else httpx.Response(500)
        if path == "PCDRealTime":
            level = {"NSL": ("NS25", "l"), "EWL": ("EW13", "h")}[request.url.params["TrainLine"]]
            return httpx.Response(200, json={"value": [{"Station": level[0], "CrowdLevel": level[1]}]})
        if path == "TrainServiceAlerts":
            return httpx.Response(200, json={"value": self.alerts})
        return httpx.Response(404)


@pytest.fixture
def world():
    return World()


@pytest.fixture
async def city(world, tmp_path, monkeypatch):
    monkeypatch.setattr(City, "timetable_file", tmp_path / "gtfs.sqlite")
    monkeypatch.setattr(City, "now", lambda self: self.clock)
    monkeypatch.setattr(City, "clock", NOON, raising=False)
    c = City("secret", httpx.MockTransport(world))
    yield c
    await c.aclose()


async def test_stops_become_stations(city):
    station = await city.station("NS25")
    assert (station.name, station.name_local) == ("City Hall", "政府大厦")
    assert [(l.id, l.code) for l in station.lines] == [("NSL", "NS25"), ("EWL", "EW13")]
    assert await city.station("EW13") == station
    for query in ("city hall", "ew 13"):
        assert [s.id for s in await city.search(query)] == ["NS25"]
    assert (await city.station("NS28")).name == "Marina South Pier"  # known by its code alone
    assert [l.id for l in (await city.station("NS3")).lines]  # a name we don't have, with a code


async def test_the_timetable_alone(city):
    trains = await city.trains(await city.station("NS25"))
    assert [(t.line.id, t.destination, t.seconds, t.platform, t.live) for t in trains] == [
        ("EWL", "Pasir Ris", 120, "B", False),
        ("NSL", "Marina South Pier", 360, "A", False),  # its time worked out from its neighbours'
        ("EWL", "Pasir Ris", 720, "B", False),
        ("EWL", "Pasir Ris", 1320, "B", False),  # added for today
    ]
    calls = await city.calls(trains[0], None, 100)
    assert [(c.name, c.seconds, c.estimated) for c in calls] == [("Bugis", 220, True), ("Pasir Ris", 340, True)]


async def test_live_changes(city, world):
    noon = 12 * 3600
    world.live = live(
        ("ew1", {"RFP": noon - 30, "CTH": noon + 90, "PSR": noon + 400}),
        ("ew2", {"RFP": noon + 900}),  # five minutes late, all the way
        ("ew3", 3),  # cancelled
        ("extra", {"BGS": noon + 30, "CTH": noon + 200, "RFP": noon + 330}),
        ("unknown", {"CTH": noon + 60}),
    )
    trains = await city.trains(await city.station("NS25"))
    assert [(t.line.id, t.destination, t.seconds, t.live, t.location) for t in trains] == [
        ("EWL", "Pasir Ris", 90, True, "Left Raffles Place"),
        ("EWL", "Raffles Place", 200, True, None),
        ("NSL", "Marina South Pier", 360, False, None),
        ("EWL", "Pasir Ris", 1020, True, None),
    ]
    calls = await city.calls(trains[0], None, 90)
    assert [(c.name, c.seconds, c.estimated) for c in calls] == [("Bugis", 210, False), ("Pasir Ris", 400, False)]


async def test_after_midnight_and_other_days(city):
    hall = await city.station("NS25")
    city.clock = MIDNIGHT + timedelta(days=1, minutes=5)
    assert [t.seconds for t in await city.trains(hall)] == [420]  # yesterday's 24:12
    city.clock = datetime(2026, 12, 25, 12, tzinfo=gtfs.SINGAPORE)
    assert await city.trains(hall) == []  # no weekday service on Christmas Day
    city.clock = datetime(2027, 1, 3, 12, tzinfo=gtfs.SINGAPORE)
    assert [t.seconds for t in await city.trains(hall)] == [180]  # Sunday's


async def test_trains_that_repeat_every_few_minutes(city):
    trains = await city.trains(await city.station("Compassvale"))
    assert [t.seconds for t in trains[:3]] == [120, 420, 720]
    assert len({t.id for t in trains}) == len(trains)
    assert (trains[0].line.id, trains[0].destination) == ("SLRT", "Sengkang")
    loop = await city.trains(await city.station("Sengkang"))
    assert loop[0].destination == "Sengkang loop"


async def test_the_timetable_is_imported_only_when_it_changes(city, world):
    await city.station("NS25")
    built = city.timetable.path.stat().st_mtime_ns
    city._update_at = 0
    await city.station("NS25")
    await city._updating
    assert city.timetable.path.stat().st_mtime_ns == built
    world.zip = b"not a zip"
    city._update_at = 0
    await city.station("NS25")
    await city._updating
    assert (await city.station("NS25")).name == "City Hall"  # the old one stays
    assert city._update_error


async def test_without_a_key(tmp_path, monkeypatch):
    monkeypatch.setattr(City, "timetable_file", tmp_path / "gtfs.sqlite")
    city = City()
    with pytest.raises(ApiError, match="LTA_ACCOUNT_KEY"):
        await city.search("city hall")
    await city.aclose()


async def test_crowding(city, world):
    hall = await city.station("NS25")
    assert await city.crowding(hall, []) == "Very busy"
    asked = len(world.asked)
    await city.crowding(hall, [])
    assert len(world.asked) == asked


async def test_alerts(city, world):
    assert await city.notices() == []
    world.alerts = {
        "Status": 2,
        "AffectedSegments": [{"Line": "NEL", "Direction": "Punggol", "Stations": "NE1,NE3"}],
        "Message": [{"Content": "1710hrs: East West Line - delays"}, {"Content": "Allow more time"}],
    }
    first, second = await city.notices()
    assert [l.id for l in first.lines] == ["EWL"] and [l.id for l in second.lines] == ["NEL"]
    world.alerts["Message"] = []
    (only,) = await city.notices()
    assert only.text.startswith("North East Line") and only.category == "severe"


async def test_home(city):
    assert (await city.find_home("397629")).lat == 1.30
    with pytest.raises(ValueError):
        await city.find_home("nowhere")


def test_the_link_is_found_however_it_is_wrapped():
    link = "https://files.example/x"
    for answer in ({"value": [{"Link": link}]}, {"value": {"link": link}}, {"odata.metadata": "https://no", "Link": link}):
        assert find_link(answer) == link
    assert find_link({"value": []}) is None


async def test_the_board(city, settings):
    settings.stations = settings.stations[:1]
    settings.stations[0].id = "NS25"
    service = DisplayService(settings, city)
    shown = await service.get_display()
    first = shown.arrivals.arrivals[0]
    assert (first.destination, first.live) == ("Pasir Ris", False) and 115 <= first.seconds <= 120
    assert city.countdown(30) == (0, "Arr")
