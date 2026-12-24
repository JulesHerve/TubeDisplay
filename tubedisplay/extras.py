"""Extras around the departures: walking time, crowding, weather, last trains,
planned closures, and the stops a train calls at next."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import httpx

from .background import BackgroundCache
from .lines import line_colour, severity_category, text_colour_for
from .models import (
    Crowding,
    Home,
    LastTrain,
    PlannedClosure,
    Station,
    StationInfo,
    StationLine,
    TrainStop,
    TrainStops,
    Weather,
)
from .names import clean_station_name, clean_text, parse_time
from .tfl_client import TflClient, TflNotFound

log = logging.getLogger(__name__)

LONDON = ZoneInfo("Europe/London")
MINUTE, HOUR, DAY = 60, 3600, 86400

# Further than this isn't worth showing as a walk.
MAX_WALK_MINUTES = 90
# A last train is announced this many minutes before it leaves.
LAST_TRAIN_NOTICE = 60
# Timetables run past midnight as hours 24, 25...; the next day starts at 3am.
SERVICE_DAY_START = timedelta(hours=3)
# A "last train" after 2:30am is the Night Tube, which runs until morning.
NIGHT_SERVICE = 26 * 60 + 30
PLANNED_DAYS = 7

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def crowding_level(share: float) -> str:
    """TfL gives crowding as a share of the station's usual peak."""
    if share < 0.25:
        return "quiet"
    if share < 0.55:
        return "moderate"
    if share < 0.8:
        return "busy"
    return "very busy"


# ------------------------------------------------------------------ timetables


def schedule_days(name: str) -> set[int]:
    """Which weekdays (Monday = 0) a TfL schedule called e.g. "Monday - Thursday",
    "Saturday (also Good Friday)" or "Daily" covers."""
    name = re.sub(r"\(.*?\)", "", name).lower()
    if "daily" in name or "every day" in name:
        return set(range(7))
    found = [_DAYS.index(d) for d in re.findall("|".join(_DAYS), name)]
    if len(found) == 2 and re.search(r"day\s*s?\s*(-|–|to)\s*\w+day", name):
        first, last = found
        return {(first + i) % 7 for i in range((last - first) % 7 + 1)}
    return set(found)


def reduce_timetable(raw: dict) -> dict | None:
    """Keep the little we use of TfL's (up to 500KB) timetable: where each kind of
    train goes and how long it takes, and the last departure of each schedule."""
    routes = (raw.get("timetable") or {}).get("routes") or []
    if not routes:
        return None
    names = {
        s["id"]: clean_station_name(s.get("name", s["id"]))
        for s in [*(raw.get("stations") or []), *(raw.get("stops") or [])]
        if s.get("id")
    }
    trips: list[list[tuple[str, float]]] = []
    last: list[tuple[frozenset[int], int, str]] = []  # days, minutes after midnight, final stop
    for route in routes:
        ends: dict[str, str] = {}
        for pattern in route.get("stationIntervals") or []:
            stops = [(i["stopId"], float(i["timeToArrival"])) for i in pattern.get("intervals") or []]
            if stops:
                trips.append(stops)
                ends[str(pattern["id"])] = stops[-1][0]
        for schedule in route.get("schedules") or []:
            journeys = schedule.get("knownJourneys") or []
            if not journeys:
                continue
            final = max(journeys, key=lambda j: int(j["hour"]) * 60 + int(j["minute"]))
            end = ends.get(str(final.get("intervalId")))
            if end:
                last.append(
                    (
                        frozenset(schedule_days(schedule.get("name", ""))),
                        int(final["hour"]) * 60 + int(final["minute"]),
                        end,
                    )
                )
    return {"names": names, "trips": trips, "last": last}


def last_departure(timetable: dict, weekday: int) -> tuple[int, str] | None:
    """(minutes after midnight, destination) of the last train on a weekday."""
    today = [entry for entry in timetable["last"] if weekday in entry[0]]
    if not today:
        return None
    _, minutes, end = max(today, key=lambda entry: entry[1])
    if minutes >= NIGHT_SERVICE:
        return None
    return minutes, timetable["names"].get(end, "")


# --------------------------------------------------------------------- weather

_WEATHER = {
    0: "Clear", 1: "Clear", 2: "Part cloudy", 3: "Cloudy", 45: "Fog", 48: "Fog",
    51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Drizzle", 57: "Drizzle",
    61: "Rain", 63: "Rain", 65: "Rain", 66: "Rain", 67: "Rain", 80: "Rain", 81: "Rain", 82: "Rain",
    71: "Snow", 73: "Snow", 75: "Snow", 77: "Snow", 85: "Snow", 86: "Snow",
    95: "Storm", 96: "Storm", 99: "Storm",
}  # fmt: skip
_WET = {"Drizzle", "Rain", "Snow", "Storm"}


def parse_weather(raw: dict) -> Weather:
    current = raw["current"]
    now = _WEATHER.get(int(current["weather_code"]), "")
    upcoming = None
    if now not in _WET:
        hourly = raw["hourly"]
        for time, code, chance in zip(
            hourly["time"], hourly["weather_code"], hourly["precipitation_probability"]
        ):
            kind = _WEATHER.get(int(code), "") if code is not None else ""
            if time > current["time"] and kind in _WET and (chance or 0) >= 50:
                hour = datetime.fromisoformat(time).hour
                upcoming = f"{kind} {hour % 12 or 12}{'am' if hour < 12 else 'pm'}"
                break
    return Weather(temperature=round(current["temperature_2m"]), now=now, next=upcoming)


class WeatherClient:
    """Open-Meteo: free, and needs no key."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(
            base_url="https://api.open-meteo.com", timeout=10.0, transport=transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def forecast(self, lat: float, lon: float) -> dict:
        response = await self._http.get(
            "/v1/forecast",
            params={
                # Two decimals is about a kilometre: plenty for weather, and
                # it doesn't give away the exact address.
                "latitude": round(lat, 2),
                "longitude": round(lon, 2),
                "current": "temperature_2m,weather_code",
                "hourly": "weather_code,precipitation_probability",
                "forecast_hours": 12,
                "timezone": "Europe/London",
            },
        )
        response.raise_for_status()
        return response.json()


# ---------------------------------------------------------------------- extras


def _estimated_walk(home: Home, station: Station) -> int | None:
    """For walks the Journey Planner refuses as too long: straight line, plus 30%
    for streets, at 80 metres a minute."""
    if station.lat is None or station.lon is None:
        return None
    dy = (station.lat - home.lat) * 111_320
    dx = (station.lon - home.lon) * 111_320 * math.cos(math.radians(home.lat))
    return round(math.hypot(dx, dy) * 1.3 / 80)


class Extras:
    def __init__(
        self,
        client: TflClient,
        weather: WeatherClient | None,
        modes: list[str],
        now: Callable[[], datetime],
        monotonic: Callable[[], float],
    ) -> None:
        self.client = client
        self.weather = weather
        self.modes = modes
        self._now = now
        self.cache = BackgroundCache(monotonic)

    def info(self, station: Station, line: StationLine | None, home: Home | None) -> StationInfo:
        """What has been loaded so far; never waits for the network."""
        lines = [line] if line else station.lines
        return StationInfo(
            walk_minutes=self.walk(station, home),
            crowding=self._crowding(station),
            weather=self._weather(station, home),
            last_trains=self._last_trains(lines),
            planned=self._planned({l.id for l in lines}),
        )

    # -- walking -------------------------------------------------------------

    def _walk_args(self, station: Station, home: Home) -> tuple:
        async def fetch() -> int | None:
            async def one(stop_id: str) -> int | None:
                try:
                    data = await self.client.journeys(f"{home.lat},{home.lon}", stop_id, walking=True)
                except TflNotFound:  # too far
                    return None
                times = [j["duration"] for j in data.get("journeys") or [] if len(j["legs"]) == 1]
                return min(times, default=None)

            times = await asyncio.gather(*(one(s) for s in station.stop_ids))
            minutes = min((t for t in times if t is not None), default=None)
            if minutes is None:
                minutes = _estimated_walk(home, station)
            return minutes if minutes is not None and minutes <= MAX_WALK_MINUTES else None

        return ("walking time", home.lat, home.lon, station.id), 7 * DAY, fetch

    def walk(self, station: Station, home: Home | None) -> int | None:
        return self.cache.get(*self._walk_args(station, home)) if home else None

    async def wait_for_walk(self, station: Station, home: Home) -> int | None:
        return await self.cache.wait(*self._walk_args(station, home))

    # -- crowding ------------------------------------------------------------

    def _crowding(self, station: Station) -> Crowding | None:
        async def fetch() -> Crowding | None:
            results = await asyncio.gather(*(self.client.crowding(s) for s in station.stop_ids))
            shares = [r["percentageOfBaseline"] for r in results if r.get("dataAvailable")]
            if not shares:
                return None
            share = max(shares)
            return Crowding(level=crowding_level(share), percent=round(share * 100))

        return self.cache.get(("crowding", station.id), 5 * MINUTE, fetch, keep=20 * MINUTE)

    # -- weather -------------------------------------------------------------

    def _weather(self, station: Station, home: Home | None) -> Weather | None:
        place = home or station
        if not self.weather or place.lat is None or place.lon is None:
            return None
        lat, lon = round(place.lat, 2), round(place.lon, 2)

        async def fetch() -> Weather:
            return parse_weather(await self.weather.forecast(lat, lon))

        return self.cache.get(("weather", lat, lon), 15 * MINUTE, fetch, keep=2 * HOUR)

    # -- planned closures ----------------------------------------------------

    def _planned(self, line_ids: set[str]) -> list[PlannedClosure]:
        today = self._now().astimezone(LONDON).date()

        async def fetch() -> list[PlannedClosure]:
            until = today + timedelta(days=PLANNED_DAYS)
            raw = await self.client.planned_statuses(self.modes, today.isoformat(), until.isoformat())
            found: dict[tuple[str, str], PlannedClosure] = {}
            for line in raw:
                for status in line.get("lineStatuses") or []:
                    starts = min(
                        (t for p in status.get("validityPeriods") or [] if (t := parse_time(p.get("fromDate")))),
                        default=None,
                    )
                    reason = clean_text(status.get("reason"))
                    if not reason or not starts or severity_category(status["statusSeverity"]) == "good":
                        continue
                    # "CENTRAL LINE: Boxing Day, 26 December, no service between A and B.
                    # Replacement buses operate..." The first sentence says it all.
                    text = re.split(r"(?<!\bSt)\.\s", reason, maxsplit=1)[0].rstrip(".")
                    found.setdefault(
                        (line["id"], text),
                        PlannedClosure(
                            line_id=line["id"], line_name=line.get("name", line["id"]), starts=starts, text=text
                        ),
                    )
            return sorted(found.values(), key=lambda c: c.starts)

        closures = self.cache.get(("planned closures", today), 3 * HOUR, fetch) or []
        now = self._now()
        # What has already started is in the live line status. TfL repeats a notice
        # about several lines under each of them.
        wanted = [c for c in closures if c.line_id in line_ids and c.starts > now]
        return list({c.text: c for c in reversed(wanted)}.values())[::-1]

    # -- timetables: last trains and next stops --------------------------------

    def _service_day(self) -> tuple[Any, int]:
        """The date London's trains are running to, and minutes since its midnight."""
        now = self._now().astimezone(LONDON).replace(tzinfo=None)
        day = (now - SERVICE_DAY_START).date()
        return day, int((now - datetime.combine(day, datetime.min.time())).total_seconds() // 60)

    def _timetable_args(self, line_id: str, stop_id: str, direction: str) -> tuple:
        async def fetch() -> dict | None:
            try:
                return reduce_timetable(await self.client.timetable(line_id, stop_id, direction))
            except TflNotFound:  # e.g. the Elizabeth line and Overground
                return None

        # Fetched afresh each day: TfL changes them for engineering works and holidays.
        return ("timetable", line_id, stop_id, direction, self._service_day()[0]), DAY, fetch

    def _last_trains(self, lines: list[StationLine]) -> list[LastTrain]:
        day, minutes = self._service_day()
        if minutes < 19 * 60:  # no need to load timetables before the evening
            return []
        found = []
        for line in lines:
            if not line.stop_id:
                continue
            for direction in ("inbound", "outbound"):
                timetable = self.cache.get(*self._timetable_args(line.id, line.stop_id, direction))
                last = last_departure(timetable, day.weekday()) if timetable else None
                if last and 0 <= last[0] - minutes <= LAST_TRAIN_NOTICE:
                    found.append(
                        LastTrain(
                            line_name=line.name,
                            colour=line.colour,
                            destination=last[1],
                            time=f"{last[0] // 60 % 24:02d}:{last[0] % 60:02d}",
                            minutes=last[0] - minutes,
                        )
                    )
        return sorted(found, key=lambda t: t.minutes)

    async def _live_stops(self, train: dict) -> list[tuple[str, str, float]]:
        """(stop ID, name, seconds from now) this train itself is predicted at."""
        vehicle = train["_vehicle"]
        # Tube trains without a number are all called "000".
        if not vehicle or not vehicle.strip("0"):
            return []

        async def fetch() -> list[dict]:
            return await self.client.vehicle_arrivals(vehicle)

        raw = await self.cache.wait(("vehicle", vehicle), 20, fetch) or []
        here = max(0, train["_seconds"])
        stops: list[tuple[str, str, float]] = []
        for r in sorted(raw, key=lambda r: r.get("timeToStation") or 0):
            # Other lines reuse the same numbers.
            if r.get("lineId") != train["line_id"] or r.get("destinationNaptanId") != train["_destination_id"]:
                continue
            seconds, name = float(r["timeToStation"]), clean_station_name(r.get("stationName") or "")
            if seconds <= here + 20 or r["naptanId"] == train["_stop_id"]:
                continue
            # Elizabeth line stations are listed twice: "Liverpool Street" and
            # "London Liverpool Street".
            if stops and (stops[-1][0] == r["naptanId"] or abs(stops[-1][2] - seconds) < 5):
                previous = stops[-1]
                if len(name) < len(previous[1]):
                    stops[-1] = (r["naptanId"], name, previous[2])
                continue
            stops.append((r["naptanId"], name, seconds))
        return stops

    async def _timetabled_trip(self, train: dict, live: list) -> tuple[list[tuple[str, float]], dict]:
        """The timetabled stops (ID, minutes from here) of trains like this one."""
        directions = [train["direction"]] if train["direction"] else ["inbound", "outbound"]
        seen = {s[0] for s in live}
        best: tuple[int, list, dict] = (-1, [], {})
        for direction in directions:
            table = await self.cache.wait(
                *self._timetable_args(train["line_id"], train["_stop_id"], direction)
            )
            for trip in table["trips"] if table else []:
                ids = [stop for stop, _ in trip]
                if train["_destination_id"] not in ids:
                    continue
                trip = trip[: ids.index(train["_destination_id"]) + 1]
                matches = sum(1 for stop, _ in trip if stop in seen)
                if matches > best[0]:
                    best = (matches, trip, table["names"])
        return best[1], best[2]

    async def next_stops(self, train: dict) -> TrainStops:
        """Where a train calls after this station: its own predictions where TfL has
        them, filled in with timetabled journey times."""
        live = await self._live_stops(train)
        trip, names = await self._timetabled_trip(train, live)
        here = max(0.0, float(train["_seconds"]))
        found: list[tuple[str, float, bool]] = []
        if trip:
            predicted = {stop: seconds for stop, _, seconds in live}
            shift = 0.0  # how far from the timetable the train is running
            for stop, minutes in trip:
                planned = here + minutes * 60
                if stop in predicted:
                    shift = predicted[stop] - planned
                at = max(planned + shift, found[-1][1] if found else here)
                name = names.get(stop, stop)
                if not found or found[-1][0] != name:  # some timetables repeat a stop
                    found.append((name, at, stop not in predicted))
        else:
            found = [(name, seconds, False) for _, name, seconds in live]
        now = self._now().astimezone(LONDON)
        colour = line_colour(train["line_id"], train["mode"])
        return TrainStops(
            line_name=train["line_name"],
            colour=colour,
            text_colour=text_colour_for(colour),
            destination=train["destination"],
            stops=[
                TrainStop(
                    name=name,
                    time=f"{now + timedelta(seconds=seconds):%H:%M}",
                    minutes=int(seconds // 60),
                    estimated=estimated,
                )
                for name, seconds, estimated in found
            ],
        )

    async def close(self) -> None:
        await self.cache.close()
