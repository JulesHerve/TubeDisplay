from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tubedisplay.config import Settings, StationConfig
from tubedisplay.models import Home, Notice, SearchResult, Station, StationLine
from tubedisplay.provider import ApiError, ApiNotFound, Call, Provider, Train, match_names
from tubedisplay.service import DisplayService

RED = StationLine(id="red", name="Red Line", short="RD", colour="#BF0D3E", text_colour="#FFFFFF")
BLUE = StationLine(id="blue", name="Blue Line", short="BL", colour="#009CDE", text_colour="#000000")
STATIONS = [
    Station(id="A1", name="Central", lines=[RED, BLUE], stop_ids=["a"], lat=10.0, lon=20.0),
    Station(id="B2", name="Park Street", lines=[RED], stop_ids=["b"], lat=10.01, lon=20.0),
]


def train(line: StationLine, seconds: float, destination: str = "North End", **extra) -> Train:
    return Train(id=f"{line.id}-{seconds}", line=line, destination=destination, seconds=seconds, **extra)


class FakeProvider(Provider):
    """A made-up city, for testing everything that isn't about a real one."""

    name = "Metro"
    city = "Testville"
    key_name = "TEST_KEY"
    base_url = "https://example.invalid"

    def __init__(self) -> None:
        super().__init__("key")
        self.board = [train(RED, 95), train(BLUE, 200, "Harbour"), train(RED, 400)]
        self.problems: list[Notice] = []
        self.down = False
        self.asked: list[str] = []

    def _ask(self, what: str) -> None:
        self.asked.append(what)
        if self.down:
            raise ApiError("Could not reach Metro")

    def now(self) -> datetime:
        return datetime(2030, 1, 1, 12, tzinfo=timezone.utc)

    async def search(self, query):
        self._ask("search")
        return [SearchResult(id=s.id, name=s.name) for s in match_names(query, STATIONS)]

    async def station(self, station_id):
        self._ask("station")
        for s in STATIONS:
            if s.id == station_id.upper():
                return s
        raise ApiNotFound("no")

    async def trains(self, station):
        self._ask("trains")
        return list(self.board)

    async def notices(self):
        self._ask("notices")
        return self.problems

    async def calls(self, train, station, seconds):
        return [Call("Next", seconds + 120), Call("After", seconds + 300, True)]

    async def crowding(self, station, trains):
        return "Busy"

    async def find_home(self, text):
        if text == "nowhere":
            raise ApiNotFound("no")
        return Home(address=text, lat=10.0, lon=20.01)


class FakeClock:
    def __init__(self) -> None:
        self.mono = 1000.0

    def advance(self, seconds: float) -> None:
        self.mono += seconds


@pytest.fixture
def fake() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        app_key="key",
        state_file=tmp_path / "state.json",
        user_file=tmp_path / "settings.json",
        stations=[
            StationConfig(id="A1"),
            StationConfig(id="A1", label="Central Red", lines=["red"]),
            StationConfig(name="park street"),
        ],
    )


@pytest.fixture
def service(settings, fake, clock) -> DisplayService:
    return DisplayService(settings, fake, monotonic=lambda: clock.mono)


def notice(line, text, category="minor", starts=None, ends=None) -> Notice:
    start = FakeProvider().now() + timedelta(hours=starts) if starts is not None else None
    end = FakeProvider().now() + timedelta(hours=ends) if ends is not None else None
    return Notice(lines=[line], text=text, category=category, starts=start, ends=end)
