"""Sydney: Sydney Trains, the Metro and intercity trains, from Transport for
NSW's Trip Planner APIs."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import (
    ApiError,
    ApiNotFound,
    Call,
    Provider,
    Train,
    clean_text,
    fold,
    match_names,
    parse_time,
    text_colour_for,
)

SYDNEY = ZoneInfo("Australia/Sydney")

LINES = {
    id: StationLine(id=id, name=name, short=id, colour=colour, text_colour=text_colour_for(colour))
    for id, name, colour in [
        ("T1", "T1 North Shore & Western", "#F99D1C"),
        ("T2", "T2 Leppington & Inner West", "#0098CD"),
        ("T3", "T3 Liverpool & Inner West", "#F37021"),
        ("T4", "T4 Eastern Suburbs & Illawarra", "#005AA3"),
        ("T5", "T5 Cumberland", "#C4258F"),
        ("T6", "T6 Lidcombe & Bankstown", "#7D3F21"),
        ("T7", "T7 Olympic Park", "#6F818E"),
        ("T8", "T8 Airport & South", "#00954C"),
        ("T9", "T9 Northern", "#D11F2F"),
        ("M1", "M1 Metro North West & Bankstown", "#168388"),
        ("BMT", "Blue Mountains", "#F99D1C"),
        ("CCN", "Central Coast & Newcastle", "#D11F2F"),
        ("HUN", "Hunter", "#833134"),
        ("SCO", "South Coast", "#005AA3"),
        ("SHL", "Southern Highlands", "#00954C"),
    ]
}
_ORDER = list(LINES)
_CROWDS = {"MANY_SEATS": "Quiet", "FEW_SEATS": "Busy", "STANDING_ONLY": "Very busy"}

TRAINS = {1, 2}  # product classes: train, metro
# Leave out light rail, buses, coaches, ferries and school buses.
_NO_OTHERS = {"excludedMeans": "checkbox", **{f"exclMOT_{n}": 1 for n in (4, 5, 7, 9, 11)}}
# "City Circle" trains go round and come back to Central. The journey planner only
# suggests the short way, so ask for each half: to the far side, and on from there
# to the last station of the loop, by which way round the train goes.
LOOP_TOP = "Circular Quay"
_LOOP_ENDS = {"Museum": "Town Hall", "Town Hall": "Museum"}
# Trains to look up per refresh, for their stopping patterns and for where they
# are. The API allows 60,000 requests a day, and 5 a second.
PATTERNS, LOCATIONS = 3, 4
# Alerts about one train, or about lifts and toilets at a station.
_SMALL_ALERTS = {"tripMessage", "stopInfo", "infrastructure"}


def line_of(transport: dict) -> StationLine | None:
    """From a "transportation", if it is a train."""
    if (transport.get("product") or {}).get("class") not in TRAINS:
        return None
    for text in (transport.get("disassembledName"), transport.get("number"), transport.get("name")):
        text = text or ""
        if match := re.search(r"\b(T\d|M\d|BMT|CCN|HUN|SCO|SHL)\b", text):
            if match[1] in LINES:
                return LINES[match[1]]
        for id in _ORDER[10:]:  # "Blue Mountains Line"
            if fold(LINES[id].name) in fold(text):
                return LINES[id]
    return None


def station_name(text: str | None) -> str:
    """"Town Hall Station, Platform 6, Sydney" → "Town Hall"."""
    return re.sub(r"\s+Station$", "", clean_text((text or "").split(",")[0]))


def platform_of(location: dict) -> str | None:
    properties = location.get("properties") or {}
    for text in (location.get("disassembledName"), location.get("name"), properties.get("platformName")):
        if match := re.search(r"Platform\s+(\w{1,3})\b", text or "", re.IGNORECASE):
            return match[1]
    return None


def place_of(location: dict) -> str:
    # The airport stations' short names are just ", Platform 2".
    return station_name(location.get("disassembledName")) or station_name(location.get("name"))


def times_of(location: dict) -> tuple[datetime | None, datetime | None]:
    """(arrives, leaves), in real time where there is one."""
    arrives, leaves = (
        parse_time(location.get(f"{what}TimeEstimated") or location.get(f"{what}TimePlanned"))
        for what in ("arrival", "departure")
    )
    return arrives or leaves, leaves or arrives


def severe(info: dict, text: str) -> bool:
    """No trains on some stretch. Trackwork has a "normal" priority too."""
    if info.get("priority") == "veryHigh":
        return True
    return re.search(r"replace trains|do not run|trains run .*\bonly\b", text, re.IGNORECASE) is not None


class City(Provider):
    name = "Transport for NSW"
    city = "Sydney"
    timezone = SYDNEY
    key_name = "TFNSW_API_KEY"
    base_url = "https://api.transport.nsw.gov.au/v1/tp"
    arrivals_interval = 30
    status_interval = 120
    home_hint = "Street address and suburb"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Train id → the note on its stopping pattern, or None if unknown.
        self._patterns: dict[str, str | None] = {}
        self._ids: dict[str, str | None] = {}  # station name → id
        self._few = asyncio.Semaphore(2)

    def auth(self) -> dict[str, str]:
        return {"Authorization": f"apikey {self.key}"} if self.key else {}

    async def ask(self, path: str, **params) -> dict:
        return await self.get(path, outputFormat="rapidJSON", coordOutputFormat="EPSG:4326", **params)

    def countdown(self, seconds: float) -> tuple[int, str | None]:
        minutes = int(seconds // 60)
        return minutes, None if minutes else "Now"

    # -- stations --------------------------------------------------------------

    async def _find(self, text: str) -> list[Station]:
        raw = await self.ask("/stop_finder", type_sf="stop", name_sf=text, TfNSWSF="true")
        found = {}
        for place in raw.get("locations") or []:
            classes = {int(m) for m in place.get("modes") or place.get("productClasses") or []}
            coord = place.get("coord") or []
            if place.get("type") != "stop" or not classes & TRAINS or len(coord) != 2:
                continue
            id = str((place.get("properties") or {}).get("stopId") or place["id"])
            name = station_name(place.get("disassembledName") or place.get("name"))
            found[id] = Station(id=id, name=name, lines=[], stop_ids=[id], lat=coord[0], lon=coord[1])
        return list(found.values())

    async def search(self, query: str) -> list[SearchResult]:
        found = await self._find(query)
        # Its own order, except that names containing what was typed come first.
        close = match_names(query, found)
        rest = [s for s in found if s not in close]
        return [SearchResult(id=s.id, name=s.name) for s in close + rest]

    async def station(self, station_id: str) -> Station:
        found = await self._find(station_id) if station_id.isdigit() else []
        station = next((s for s in found if s.id == station_id), None)
        if not station:
            raise ApiNotFound(f"no station {station_id}")
        # The API doesn't list a station's lines: see which ones call there on a
        # weekday morning, and now.
        morning = self.now().astimezone(SYDNEY).replace(hour=8, minute=0) + timedelta(days=1)
        while morning.weekday() > 4:
            morning += timedelta(days=1)
        lines = {}
        for when in (morning, None):
            for event in await self._board(station.id, when):
                if line := line_of(event.get("transportation") or {}):
                    lines[line.id] = line
        station.lines = sorted(lines.values(), key=lambda l: _ORDER.index(l.id))
        return station

    # -- departures ------------------------------------------------------------

    async def _board(self, stop_id: str, when: datetime | None = None) -> list[dict]:
        at = {"itdDate": f"{when:%Y%m%d}", "itdTime": f"{when:%H%M}"} if when else {}
        raw = await self.ask(
            "/departure_mon",
            mode="direct",
            type_dm="stop",
            name_dm=stop_id,
            depArrMacro="dep",
            departureMonitorMacro="true",
            TfNSWDM="true",
            **_NO_OTHERS,
            **at,
        )
        return raw.get("stopEvents") or []

    async def trains(self, station: Station) -> list[Train]:
        trains = []
        for event in await self._board(station.stop_ids[0]):
            transport = event.get("transportation") or {}
            line = line_of(transport)
            here = event.get("location") or {}
            planned = parse_time(event.get("departureTimePlanned"))
            live = parse_time(event.get("departureTimeEstimated"))
            when = live or planned
            sign = clean_text((transport.get("destination") or {}).get("name"))
            if not line or not when or not sign or event.get("isCancelled"):
                continue
            if "CANCELLED" in str(event.get("realtimeStatus") or "").upper():
                continue
            seconds = self.until(when)
            if seconds < -30:
                continue
            destination, _, via = re.sub(r"\s+via\s+", "|", sign, flags=re.IGNORECASE).partition("|")
            trains.append(
                Train(
                    id=self._id(event, planned or when),
                    line=line,
                    destination=station_name(destination),
                    seconds=max(0.0, seconds),
                    platform=platform_of(here),
                    note=f"Via {station_name(via)}" if via else None,
                    live=live is not None,
                    data={
                        "planned": planned or when,
                        "leaves": when,
                        "trip": (transport.get("properties") or {}).get("tripCode"),
                        "from": (transport.get("origin") or {}).get("id"),
                        "to": (transport.get("destination") or {}).get("id"),
                        "via": station_name(via),
                        "crowd": (here.get("properties") or {}).get("occupancy"),
                    },
                )
            )
        trains.sort(key=lambda t: t.seconds)
        await self._look_up(station, trains)
        return trains

    async def _look_up(self, station: Station, trains: list[Train]) -> None:
        """Where each line's next train is, and the stopping patterns of new ones.
        The list of departures has neither, so ask the journey planner."""
        unknown = [t for t in trains[:16] if not t.note and t.line.id != "M1" and t.id not in self._patterns]
        first = {}
        for train in trains:
            if train.live and train.seconds < 1800:
                first.setdefault(train.line.id, train)
        jobs = [self._find_location(t, station) for t in list(first.values())[:LOCATIONS]]
        jobs += [self._find_pattern(t, station) for t in unknown[:PATTERNS]]
        for result in await asyncio.gather(*jobs, return_exceptions=True):
            # Trains are worth showing without it.
            if isinstance(result, BaseException) and not isinstance(result, ApiError):
                raise result
        for train in trains:
            pattern = "Stops all stations" if train.line.id == "M1" else self._patterns.get(train.id)
            train.note = train.note or pattern
        while len(self._patterns) > 300:
            del self._patterns[next(iter(self._patterns))]

    async def _find_pattern(self, train: Train, station: Station) -> None:
        stops = await self._stops_after(train, station)
        # The stations it runs through are in the list, without a time.
        skips = any(times_of(stop)[0] is None for stop in stops)
        self._patterns[train.id] = ("Limited stops" if skips else "Stops all stations") if stops else None

    async def _find_location(self, train: Train, station: Station) -> None:
        origin = train.data["from"]
        if not origin or origin == station.id:
            return
        now, last = self.now(), None
        for stop in (await self._journey(train, origin, station.id, train.data["planned"], "arr"))[:-1]:
            arrives, leaves = times_of(stop)
            if arrives and arrives <= now:
                last = f"At {place_of(stop)}" if now <= leaves else f"Left {place_of(stop)}"
        train.location = last

    @staticmethod
    def _id(event: dict, when: datetime) -> str:
        properties = event.get("properties") or {}
        transport = event.get("transportation") or {}
        trip = properties.get("RealtimeTripId") or (transport.get("properties") or {}).get("tripCode")
        return f"{trip or transport.get('id')}-{when:%H%M}".replace("/", "-")

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        calls = []
        for stop in await self._stops_after(train, station):
            arrives, _ = times_of(stop)
            if arrives:
                after = (arrives - train.data["leaves"]).total_seconds()
                calls.append(Call(place_of(stop), seconds + after, estimated=not stop.get("arrivalTimeEstimated")))
        return calls

    async def _stops_after(self, train: Train, station: Station) -> list[dict]:
        here, when = station.id, train.data["planned"]
        if train.destination != "City Circle":
            # The id is only as far as Central, for trains that change number there.
            end = await self._id_of(train.destination) if train.data["via"] else None
            return (await self._journey(train, here, end or train.data["to"], when))[1:]
        top = await self._id_of(LOOP_TOP)
        end = await self._id_of(_LOOP_ENDS.get(train.data["via"], LOOP_TOP))
        if here == top:
            return (await self._journey(train, top, end, when))[1:]
        up = await self._journey(train, here, top, when)
        when = parse_time(up[-1].get("arrivalTimePlanned")) if up else None
        down = await self._journey(train, top, end, when) if when else []
        return up[1:] + down[1:]

    async def _id_of(self, name: str) -> str | None:
        if name not in self._ids:
            self._ids[name] = next((s.id for s in await self._find(name) if s.name == name), None)
        return self._ids[name]

    async def _journey(
        self, train: Train, start: str, end: str | None, when: datetime, macro: str = "dep"
    ) -> list[dict]:
        """Every stop of this very train from start to end; none if it isn't found."""
        if not end or start == end or not train.data["trip"]:
            return []
        local = when.astimezone(SYDNEY)
        async with self._few:
            raw = await self.ask(
                "/trip",
                depArrMacro=macro,
                itdDate=f"{local:%Y%m%d}",
                itdTime=f"{local:%H%M}",
                type_origin="stop",
                name_origin=start,
                type_destination="stop",
                name_destination=end,
                calcNumberOfTrips=3,
                TfNSWTR="true",
                **_NO_OTHERS,
            )
        for journey in raw.get("journeys") or []:
            for leg in (journey.get("legs") or [])[:1]:
                transport, stops = leg.get("transportation") or {}, leg.get("stopSequence") or []
                if (transport.get("properties") or {}).get("tripCode") != train.data["trip"] or not stops:
                    continue
                here = stops[0].get("departureTimePlanned") if macro == "dep" else stops[-1].get("arrivalTimePlanned")
                here = parse_time(here)
                # On the City Circle, a train can pass here twice.
                if here and abs((here - when).total_seconds()) < 300 and len(journey["legs"]) == 1:
                    return stops
        return []

    async def crowding(self, station: Station, trains: list[Train]) -> str | None:
        """How full the next train that reports it is."""
        crowds = (_CROWDS.get(str(t.data.get("crowd")).upper()) for t in trains[:4])
        return next((c for c in crowds if c), None)

    # -- alerts ----------------------------------------------------------------

    async def notices(self) -> list[Notice]:
        raw = await self.ask("/add_info", filterPublicationStatus="current")
        found = []
        for info in (raw.get("infos") or {}).get("current") or []:
            affected = (info.get("affected") or {}).get("lines") or []
            lines = {line.id: line for a in affected if (line := line_of(a))}
            text = clean_text(info.get("subtitle") or info.get("urlText"))
            if not lines or not text or info.get("priority") in ("low", "veryLow"):
                continue
            if info.get("type") in _SMALL_ALERTS:
                continue
            if period := self._period((info.get("timestamps") or {}).get("validity") or [{}]):
                found.append(
                    Notice(
                        lines=sorted(lines.values(), key=lambda l: _ORDER.index(l.id)),
                        text=text,
                        category="severe" if severe(info, text) else "minor",
                        starts=period[0],
                        ends=period[1],
                    )
                )
        return found

    def _period(self, periods: list[dict]) -> tuple[datetime | None, datetime | None] | None:
        """The one in effect now, or else the next."""
        now = self.now()
        left = [(parse_time(p.get("from")), parse_time(p.get("to"))) for p in periods]
        left = [p for p in left if p[1] is None or p[1] > now]
        return min(left, key=lambda p: p[0] or now, default=None)

    # -- home ------------------------------------------------------------------

    async def find_home(self, text: str) -> Home:
        raw = await self.ask("/stop_finder", type_sf="any", name_sf=text, TfNSWSF="true")
        places = [p for p in raw.get("locations") or [] if len(p.get("coord") or []) == 2 and p.get("type") != "stop"]
        if not places:
            raise ValueError("That address wasn't found. Try it like: 1 Martin Place, Sydney")
        best = max(places, key=lambda p: (bool(p.get("isBest")), p.get("matchQuality") or 0))
        return Home(address=best.get("name") or text, lat=best["coord"][0], lon=best["coord"][1])
