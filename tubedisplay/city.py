"""Boston: the T's subway lines, from the MBTA V3 API (https://api-v3.mbta.com)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import census
from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import ApiNotFound, Call, Provider, Train, clean_text, match_names, parse_time, text_colour_for

_ROUTES = [  # id, name, badge, colour
    ("Red", "Red Line", "", "#DA291C"),
    ("Mattapan", "Mattapan Line", "M", "#DA291C"),
    ("Orange", "Orange Line", "", "#ED8B00"),
    ("Blue", "Blue Line", "", "#003DA5"),
    ("Green-B", "Green Line B", "B", "#00843D"),
    ("Green-C", "Green Line C", "C", "#00843D"),
    ("Green-D", "Green Line D", "D", "#00843D"),
    ("Green-E", "Green Line E", "E", "#00843D"),
]
LINES = {
    id: StationLine(id=id, name=name, short=short, colour=colour, text_colour=text_colour_for(colour))
    for id, name, short, colour in _ROUTES
}
for _line in LINES.values():
    if _line.colour == "#DA291C":
        _line.text_colour = "#FFFFFF"  # as on the T's own signs
ALL_ROUTES = ",".join(LINES)

# Where the lines cross downtown. Trains towards these are "inbound"; from them,
# every train is "outbound".
CORE = {"place-pktrm", "place-dwnxg", "place-gover", "place-state"}

_SEVERE = {"SUSPENSION", "SHUTTLE", "NO_SERVICE", "STATION_CLOSURE", "STOP_CLOSURE", "DETOUR", "CANCELLATION"}
# Not about the trains.
# Closures that have gone on for longer than this are no longer news.
OLD = timedelta(days=21)
_IGNORED = {
    "ACCESS_ISSUE", "AMBER_ALERT", "BIKE_ISSUE", "ELEVATOR_CLOSURE", "ESCALATOR_CLOSURE",
    "FACILITY_ISSUE", "NOTICE", "PARKING_CLOSURE", "PARKING_ISSUE", "POLICY_CHANGE", "STATION_ISSUE",
    "STOP_SHOVELING",
}  # fmt: skip

_FULLNESS = {
    "EMPTY": 0, "MANY_SEATS_AVAILABLE": 0, "FEW_SEATS_AVAILABLE": 1,
    "STANDING_ROOM_ONLY": 2, "CRUSHED_STANDING_ROOM_ONLY": 3, "FULL": 3,
}  # fmt: skip
_CROWDING = ["Not busy", "Fairly busy", "Busy", "Very busy"]


def related(item: dict, name: str) -> str | None:
    data = ((item.get("relationships") or {}).get(name) or {}).get("data")
    return data.get("id") if isinstance(data, dict) else None


def fullness(vehicle: dict) -> int | None:
    """0 to 3, from the train or, on newer trains, the average of its cars."""
    a = vehicle.get("attributes") or {}
    if (whole := _FULLNESS.get(a.get("occupancy_status") or "")) is not None:
        return whole
    cars = [_FULLNESS[s] for c in a.get("carriages") or [] if (s := c.get("occupancy_status")) in _FULLNESS]
    return round(sum(cars) / len(cars)) if cars else None


class City(Provider):
    name = "MBTA"
    city = "Boston"
    timezone = ZoneInfo("America/New_York")
    fahrenheit = True
    key_name = "MBTA_API_KEY"
    key_required = False  # but without one the limit is 20 requests a minute
    base_url = "https://api-v3.mbta.com"
    arrivals_interval = 15
    home_hint = census.HINT
    home_service = census.NAME

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._stations: dict[str, Station] = {}
        self._order: dict[str, list[str]] = {}  # line -> its stations, in direction 0
        self._loading = asyncio.Lock()
        self._platforms: dict[str, str] = {}  # platform ID -> station name

    def auth(self) -> dict[str, str]:
        return {"x-api-key": self.key} if self.key else {}

    def countdown(self, seconds: float) -> tuple[int, str | None]:
        """As the MBTA asks apps to show it: "ARR" in the last half minute, then
        minutes rounded to the nearest."""
        if seconds <= 30:
            return 0, "ARR"
        return max(1, int(seconds / 60 + 0.5)), None

    # -- stations --------------------------------------------------------------

    async def _load(self) -> dict[str, Station]:
        async with self._loading:
            if self._stations:
                return self._stations

            async def stops(line: str) -> list[dict]:
                query = {"filter[route]": line, "filter[direction_id]": 0}
                return (await self.get("/stops", **query))["data"]

            found: dict[str, Station] = {}
            order: dict[str, list[str]] = {}
            for id, listed in zip(LINES, await asyncio.gather(*(stops(id) for id in LINES))):
                order[id] = [s["id"] for s in listed]
                for s in listed:
                    a = s["attributes"]
                    station = found.setdefault(
                        s["id"],
                        Station(
                            id=s["id"], name=a["name"], lines=[], stop_ids=[s["id"]],
                            lat=a.get("latitude"), lon=a.get("longitude"),
                        ),
                    )  # fmt: skip
                    station.lines.append(LINES[id])
            self._stations, self._order = found, order
        return self._stations

    async def search(self, query: str) -> list[SearchResult]:
        found = match_names(query, list((await self._load()).values()))
        return [SearchResult(id=s.id, name=s.name, lines=[l.id for l in s.lines]) for s in found]

    async def station(self, station_id: str) -> Station:
        for s in (await self._load()).values():
            if s.id.casefold() == station_id.casefold():
                return s
        raise ApiNotFound(f"no station {station_id}")

    def heading(self, station_id: str, line: str, direction: int | None) -> str | None:
        """Inbound (towards downtown) or outbound, as the T's signs say."""
        if direction not in (0, 1):
            return None
        if station_id in CORE:
            return "Outbound"
        order = self._order.get(line) or []
        core = [i for i, s in enumerate(order) if s in CORE]
        if not core or station_id not in order:
            return ("Outbound", "Inbound")[direction]
        here = order.index(station_id)
        ahead = any(i > here for i in core) if direction == 0 else any(i < here for i in core)
        return "Inbound" if ahead else "Outbound"

    # -- departures ------------------------------------------------------------

    async def trains(self, station: Station) -> list[Train]:
        raw = await self.get(
            "/predictions",
            **{
                "filter[stop]": station.id,
                "filter[route]": ",".join(l.id for l in station.lines) or ALL_ROUTES,
                "include": "trip,vehicle",
                "sort": "departure_time",
                "page[limit]": 40,
            },
        )
        included = {(i["type"], i["id"]): i for i in raw.get("included") or []}
        vehicles = [v for (kind, _), v in included.items() if kind == "vehicle"]
        await self._name_platforms({p for v in vehicles if (p := related(v, "stop"))})
        trains = []
        for p in raw.get("data") or []:
            a = p["attributes"]
            line = LINES.get(related(p, "route") or "")
            leaves = parse_time(a.get("departure_time"))  # none = it ends here
            if not line or not leaves or a.get("schedule_relationship") in ("CANCELLED", "SKIPPED"):
                continue
            trip = included.get(("trip", related(p, "trip"))) or {}
            vehicle = included.get(("vehicle", related(p, "vehicle"))) or {}
            comes = parse_time(a.get("arrival_time")) or leaves
            seconds, leaving = self.until(comes), self.until(leaves)
            if leaving < -30:
                continue
            status = (vehicle.get("attributes") or {}).get("current_status")
            at = related(vehicle, "stop")
            boarding = status == "STOPPED_AT" and at == related(p, "stop") and leaving <= 90
            trains.append(
                Train(
                    id=p["id"],
                    line=line,
                    destination=(trip.get("attributes") or {}).get("headsign") or line.name,
                    seconds=max(0.0, leaving if boarding else seconds),
                    word="BRD" if boarding else None,
                    direction=self.heading(station.id, line.id, a.get("direction_id")),
                    location=None if boarding else self._location(status, self._platforms.get(at or ""), station, comes),
                    data={"trip": related(p, "trip"), "sequence": a.get("stop_sequence"), "full": fullness(vehicle)},
                )
            )
        return sorted(trains, key=lambda t: t.seconds)

    def _location(self, status: str | None, place: str | None, station: Station, comes: datetime) -> str | None:
        if not place:
            return None
        if place == station.name:
            # Nearly here; or here on an earlier trip, which says nothing about this one.
            return "Arriving" if self.until(comes) <= 90 else None
        return {"STOPPED_AT": "At", "INCOMING_AT": "Arriving at", "IN_TRANSIT_TO": "On the way to"}.get(
            status or "", "Near"
        ) + f" {place}"

    async def _name_platforms(self, ids: set[str]) -> None:
        """Trains say which platform they are at; look up names we haven't met."""
        new = sorted(ids - self._platforms.keys())
        if new:
            for stop in (await self.get("/stops", **{"filter[id]": ",".join(new)}))["data"]:
                self._platforms[stop["id"]] = stop["attributes"]["name"]
            for id in new:
                self._platforms.setdefault(id, "")

    async def crowding(self, station: Station, trains: list[Train]) -> str | None:
        """How full the next train that says so is. Not every line reports it."""
        for train in trains[:4]:
            if train.data["full"] is not None:
                return _CROWDING[train.data["full"]]
        return None

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        if not train.data["trip"]:
            return []
        raw = await self.get(
            "/predictions",
            **{"filter[trip]": train.data["trip"], "include": "stop", "sort": "stop_sequence"},
        )
        names = {i["id"]: i["attributes"]["name"] for i in raw.get("included") or [] if i["type"] == "stop"}
        calls = []
        for p in raw.get("data") or []:
            a = p["attributes"]
            when = parse_time(a.get("arrival_time") or a.get("departure_time"))
            if when and (a.get("stop_sequence") or 0) > (train.data["sequence"] or 0):
                calls.append(Call(names.get(related(p, "stop") or "", "?"), max(0.0, self.until(when))))
        return calls

    # -- disruptions -----------------------------------------------------------

    async def notices(self) -> list[Notice]:
        raw = await self.get("/alerts", **{"filter[route]": ALL_ROUTES, "filter[activity]": "BOARD,EXIT,RIDE"})
        found = []
        for alert in raw.get("data") or []:
            a = alert["attributes"]
            text = clean_text(a.get("header"))
            routes = {e.get("route") for e in a.get("informed_entity") or []}
            lines = [line for id, line in LINES.items() if id in routes]
            if not text or not lines or a.get("effect") in _IGNORED or (a.get("severity") or 10) < 3:
                continue
            period = self._period(a.get("active_period") or [])
            if period is None:
                continue
            if period[0] and self.now() - period[0] > OLD:
                continue
            severe = a.get("effect") in _SEVERE
            found.append(
                Notice(lines=lines, text=text, category="severe" if severe else "minor", starts=period[0], ends=period[1])
            )
        return found

    def _period(self, periods: list[dict]) -> tuple[datetime | None, datetime | None] | None:
        """The one in effect now, or else the next; None if they are all over."""
        now = self.now()
        coming = []
        for p in periods:
            start, end = parse_time(p.get("start")), parse_time(p.get("end"))
            if end and end <= now:
                continue
            if start is None or start <= now:
                return start, end
            coming.append((start, end))
        return min(coming, key=lambda p: p[0]) if coming else (None if periods else (None, None))

    async def find_home(self, text: str) -> Home:
        return await census.find_address(text, self._transport)
