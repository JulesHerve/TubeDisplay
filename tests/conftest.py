from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from tubedisplay.config import Settings, StationConfig
from tubedisplay.service import TflService
from tubedisplay.tfl_client import TflClient

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def make_arrival(
    naptan: str,
    line: str,
    mode: str,
    seconds: int,
    towards: str = "",
    destination: str = "Somewhere Underground Station",
    platform: str = "Platform 1",
    location: str = "",
) -> dict:
    return {
        "naptanId": naptan,
        "lineId": line,
        "lineName": line.title(),
        "modeName": mode,
        "timeToStation": seconds,
        "towards": towards,
        "destinationName": destination,
        "platformName": platform,
        "direction": "outbound",
        "currentLocation": location,
        "expectedArrival": "2026-11-12T20:00:00Z",
    }


class FakeTfl:
    """An httpx transport that serves recorded TfL fixtures."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.arrivals: dict[str, list[dict]] = {}
        self.failing: set[str] = set()  # path prefixes that return HTTP 500
        self.down = False
        self.hub = load("stoppoint_HUBSRA.json")
        self.status = load("line_status.json")
        # A trimmed Central line route sequence around Stratford.
        central = ["940GZZLUBLG", "940GZZLUMED", "940GZZLUSTD", "940GZZLULYN", "940GZZLULYS"]
        names = ["Bethnal Green", "Mile End", "Stratford", "Leyton", "Leytonstone"]
        self.routes = {
            "central": {
                "lineId": "central",
                "stopPointSequences": [
                    {"stopPoint": [{"id": s, "stationId": s, "name": f"{n} Underground Station"}
                                   for s, n in zip(central, names)]}
                ],
                "orderedLineRoutes": [{"name": "West Ruislip - Epping", "naptanIds": central}],
            }
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if self.down:
            raise httpx.ConnectError("network down", request=request)
        if any(path.startswith(p) for p in self.failing):
            return httpx.Response(500)
        if path.startswith("/Line/Mode/"):
            return httpx.Response(200, json=self.status)
        if m := re.fullmatch(r"/Line/([^/]+)/Route/Sequence/outbound", path):
            if m.group(1) in self.routes:
                return httpx.Response(200, json=self.routes[m.group(1)])
            return httpx.Response(404)
        if path.startswith("/StopPoint/Search/"):
            query = path.rsplit("/", 1)[1].lower()
            data = load("search_stratford.json") if "stratford" in query else {"matches": []}
            return httpx.Response(200, json=data)
        if m := re.fullmatch(r"/StopPoint/([^/]+)/Arrivals", path):
            return httpx.Response(200, json=self.arrivals.get(m.group(1), []))
        if m := re.fullmatch(r"/StopPoint/([^/]+)", path):
            stop_id = m.group(1)
            if stop_id == "HUBSRA":
                return httpx.Response(200, json=self.hub)
            for child in self.hub["children"]:
                if child["naptanId"] == stop_id:
                    return httpx.Response(200, json=child)
            return httpx.Response(404, json={"message": "not found"})
        return httpx.Response(404)

    def count(self, prefix: str) -> int:
        return sum(1 for c in self.calls if c.startswith(prefix))


class FakeClock:
    def __init__(self) -> None:
        self.mono = 1000.0
        # Deliberately far from the fixture timestamps: countdowns must not
        # depend on the wall clock.
        self.wall = datetime(2030, 1, 1, tzinfo=timezone.utc)

    def advance(self, seconds: float) -> None:
        self.mono += seconds


@pytest.fixture
def fake() -> FakeTfl:
    return FakeTfl()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        state_file=tmp_path / "state.json",
        stations=[
            StationConfig(id="HUBSRA", label="Stratford"),
            StationConfig(id="940GZZLUSTD", label="Stratford Tube", lines=["jubilee"]),
            StationConfig(name="Stratford"),
        ],
    )


@pytest.fixture
async def client(fake):
    c = TflClient(transport=httpx.MockTransport(fake.handler))
    yield c
    await c.aclose()


@pytest.fixture
def service(settings, client, clock) -> TflService:
    return TflService(settings, client, clock=lambda: clock.wall, monotonic=lambda: clock.mono)
