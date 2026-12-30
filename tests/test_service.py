from __future__ import annotations

import httpx
import pytest

from tubedisplay.config import Settings
from tubedisplay.provider import ApiError, clean_text, fold, text_colour_for
from tubedisplay.service import DisplayService, InvalidLine, NoSelection, StationNotFound, TrainNotFound
from tubedisplay.weather import WeatherClient, parse_weather

from .conftest import BLUE, RED, FakeProvider, notice, train


def test_text_helpers():
    assert text_colour_for("#FFD100") == "#000000" and text_colour_for("#0C2340") == "#FFFFFF"
    assert clean_text("<p>Trafic&nbsp;perturb&eacute;.</p><p>Merci</p>") == "Trafic perturbé. Merci"
    assert fold("Châtelet–Les Halles") == "chatelet les halles"


async def test_board_order_filter_and_limit(service):
    station = (await service.get_selection()).station
    board = await service.get_arrivals(station)
    assert [(a.line_id, a.minutes) for a in board.arrivals] == [("red", 1), ("blue", 3), ("red", 6)]
    assert [a.line_id for a in (await service.get_arrivals(station, "blue")).arrivals] == ["blue"]
    assert len((await service.get_arrivals(station, limit=2)).arrivals) == 2
    with pytest.raises(InvalidLine):
        await service.get_arrivals(station, "green")


async def test_a_station_can_be_limited_to_some_lines(service):
    selection = await service.set_selection(favourite=1)
    board = await service.get_arrivals(selection.station)
    assert selection.station.name == "Central Red"
    assert {a.line_id for a in board.arrivals} == {"red"}


async def test_countdown_and_refresh(service, fake, clock):
    station = (await service.get_selection()).station
    await service.get_arrivals(station)
    clock.advance(20)
    assert (await service.get_arrivals(station)).arrivals[0].seconds == 75
    assert fake.asked.count("trains") == 1  # still fresh
    clock.advance(20)
    assert (await service.get_arrivals(station)).arrivals[0].seconds == 95
    assert fake.asked.count("trains") == 2


async def test_whole_minutes_hold_until_the_next_refresh(service, fake, clock):
    fake.board = [train(RED, 180, minutes=3), train(BLUE, 0, word="ARR", minutes=0)]
    station = (await service.get_selection()).station
    await service.get_arrivals(station)
    clock.advance(25)
    arr, three = (await service.get_arrivals(station)).arrivals
    assert three.minutes == 3 and arr.word == "ARR"
    fake.down = True
    clock.advance(50)
    (left,) = (await service.get_arrivals(station)).arrivals  # the arriving train has gone
    assert left.minutes == 2


async def test_an_outage_shows_old_data_and_does_not_hammer_the_api(service, fake, clock):
    station = (await service.get_selection()).station
    await service.get_arrivals(station)
    clock.advance(40)
    fake.down = True
    board = await service.get_arrivals(station)
    assert board.stale and board.arrivals
    asked = fake.asked.count("trains")
    for _ in range(3):
        clock.advance(5)
        await service.get_arrivals(station)
    assert fake.asked.count("trains") == asked
    fake.down = False
    clock.advance(10)
    assert not (await service.get_arrivals(station)).stale


async def test_start_up_without_a_network(service, fake, clock):
    fake.down = True
    display = await service.get_display()
    assert display.selection.station is None and display.arrivals_error == "Could not reach Metro"
    fake.down = False
    assert (await service.get_display()).selection.station is None  # not asked again yet
    clock.advance(30)
    assert (await service.get_display()).selection.station.name == "Central"


async def test_notices_for_the_station(service, fake):
    fake.problems = [
        notice(BLUE, "Blue: slow"),
        notice(RED, "Red: closed", "closed"),
        notice(RED, "Red: closed", "closed"),
        notice(RED, "Red: next week", starts=50),
        notice(RED, "Red: next month", starts=700),
        notice(RED, "Red: over", ends=-1),
    ]
    display = await service.get_display()
    assert [n.text for n in display.status.notices] == ["Red: closed", "Blue: slow"]
    assert [n.text for n in display.info.planned] == ["Red: next week"]
    await service.set_selection(station_id="B2")
    assert [n.text for n in (await service.get_display()).status.notices] == ["Red: closed"]
    assert [l.category for l in await service.get_lines()] == ["closed"]


async def test_selection_cycles_and_is_remembered(service, settings, fake):
    assert (await service.get_selection()).station.name == "Central"
    await service.cycle_line(1)
    assert (await service.cycle_line(1)).line.id == "blue"
    assert (await service.cycle_line(1)).line is None
    assert (await service.cycle_station(-1)).station.name == "Park Street"
    again = DisplayService(settings, fake)
    again.load_state()
    assert (await again.get_selection()).station.name == "Park Street"
    with pytest.raises(StationNotFound):
        await service.set_selection(station_id="ZZ")
    with pytest.raises(NoSelection):
        await DisplayService(Settings(state_file=None, user_file=None), fake).cycle_station(1)


async def test_next_stops(service):
    board = await service.get_arrivals((await service.get_selection()).station)
    stops = await service.next_stops(board.arrivals[0].id)
    assert [(s.name, s.time, s.minutes, s.estimated) for s in stops.stops] == [
        ("Next", "12:03", 3, False),
        ("After", "12:06", 6, True),
    ]
    with pytest.raises(TrainNotFound):
        await service.next_stops("gone")


async def test_home_from_a_maps_coordinates(service):
    await service.set_home(" 10.0, 20.01 ")
    assert (service.home.lat, service.home.lon) == (10.0, 20.01)


async def test_home_walk_and_crowding(service):
    await service.set_home("1 Main St")
    display = await service.get_display()
    await service.cache.settle()
    display = await service.get_display()
    assert display.info.walk_minutes == 18 and display.info.crowding == "Busy"
    assert (await service.get_settings()).home == "1 Main St"
    with pytest.raises(ValueError):
        await service.set_home("nowhere")
    service.clear_home()
    assert (await service.get_display()).info.walk_minutes is None


def test_weather_says_when_it_will_rain():
    raw = {
        "current": {"time": "2030-01-01T12:15", "temperature_2m": 53.6, "weather_code": 3},
        "hourly": {
            "time": ["2030-01-01T12:00", "2030-01-01T17:00", "2030-01-01T18:00"],
            "weather_code": [61, 61, 95],
            "precipitation_probability": [90, 20, 80],
        },
    }
    w = parse_weather(raw)
    assert (w.temperature, w.now, w.next, w.next_hour) == (54, "cloudy", "storm", 18)


async def test_weather_request_is_approximate_and_in_local_units():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(500)

    client = WeatherClient("America/New_York", fahrenheit=True, transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        await client.forecast(38.898303, -77.028099)
    assert seen["latitude"] == "38.9" and seen["longitude"] == "-77.03"
    assert seen["temperature_unit"] == "fahrenheit" and seen["timezone"] == "America/New_York"


async def test_messages_for_a_missing_or_refused_key():
    class City(FakeProvider):
        def __init__(self, key, status):
            super(FakeProvider, self).__init__(key, httpx.MockTransport(lambda r: httpx.Response(status, json={})))

    with pytest.raises(ApiError, match=r"Add your Metro key to .env \(TEST_KEY\)"):
        await City(None, 200).get("/x")
    with pytest.raises(ApiError, match="refused the API key"):
        await City("bad", 401).get("/x")
