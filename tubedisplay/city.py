"""Sydney: Sydney Trains, the Metro and intercity trains, from Transport for
NSW's Trip Planner APIs."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import (
    ApiNotFound,
    Call,
    Provider,
    Train,
    clean_text,
    distance_metres,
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
# Neighbouring stations are closer than this almost everywhere.
SKIPPED_METRES = 5500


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
    parent = location.get("parent") or {}
    if parent.get("type") == "stop" and parent.get("disassembledName"):
        return station_name(parent["disassembledName"])
    return station_name(location.get("disassembledName") or location.get("name"))


def times_of(location: dict) -> tuple[datetime | None, datetime | None]:
    """(arrives, leaves), in real time where there is one."""
    arrives, leaves = (
        parse_time(location.get(f"{what}TimeEstimated") or location.get(f"{what}TimePlanned"))
        for what in ("arrival", "departure")
    )
    return arrives or leaves, leaves or arrives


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
        # Stations seen one after the other → those that some train called at in
        # between: what tells a limited-stops train from one that stops at them all.
        self._between: dict[tuple[str, str], set[str]] = {}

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
            includeCompleteStopSeq=1,
            **_NO_OTHERS,
            **at,
        )
        return raw.get("stopEvents") or []

    async def trains(self, station: Station) -> list[Train]:
        trains = []
        now = self.now()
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
            onward = event.get("onwardLocations") or []
            trains.append(
                Train(
                    id=self._id(event, planned or when),
                    line=line,
                    destination=station_name(destination),
                    seconds=max(0.0, seconds),
                    platform=platform_of(here),
                    location=self._whereabouts(event, now) if live else None,
                    note=f"Via {station_name(via)}" if via else None,
                    live=live is not None,
                    data={
                        "leaves": when,
                        "onward": onward,
                        "route": [here, *onward],
                        "to": (transport.get("destination") or {}).get("id"),
                        "crowd": (here.get("properties") or {}).get("occupancy"),
                    },
                )
            )
        for train in trains:
            self._learn(train.data["route"])
        for train in trains:
            train.note = train.note or self._pattern(train)
        return sorted(trains, key=lambda t: t.seconds)

    @staticmethod
    def _id(event: dict, when: datetime) -> str:
        properties = event.get("properties") or {}
        transport = event.get("transportation") or {}
        trip = properties.get("RealtimeTripId") or (transport.get("properties") or {}).get("tripCode")
        return f"{trip or transport.get('id')}-{when:%H%M}".replace("/", "-")

    @staticmethod
    def _whereabouts(event: dict, now: datetime) -> str | None:
        """"At Redfern", going by its live times."""
        last = None
        for stop in event.get("previousLocations") or []:
            arrives, leaves = times_of(stop)
            if arrives and arrives <= now:
                last = f"At {place_of(stop)}" if now <= leaves else f"Left {place_of(stop)}"
        return last

    # -- stopping patterns: the API has none, so compare trains ----------------

    def _learn(self, route: list[dict]) -> None:
        names = [place_of(stop) for stop in route]
        for i, a in enumerate(names):
            for j in range(i + 2, min(len(names), i + 14)):
                self._between.setdefault((a, names[j]), set()).update(names[i + 1 : j])

    def _pattern(self, train: Train) -> str | None:
        if train.line.id == "M1":
            return "Stops all stations"
        route = train.data["route"]
        if len(route) < 2:
            return None  # the API didn't say where it calls
        for a, b in pairwise(route):
            if self._between.get((place_of(a), place_of(b))):
                return "Limited stops"
            from_, to = a.get("coord"), b.get("coord")
            if from_ and to and distance_metres(*from_, *to) > SKIPPED_METRES:
                return "Limited stops"
        return "Stops all stations"

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        stops = train.data["onward"] or await self._trip(train, station)
        calls = []
        for stop in stops:
            arrives, _ = times_of(stop)
            if arrives:
                after = (arrives - train.data["leaves"]).total_seconds()
                calls.append(Call(place_of(stop), seconds + after, estimated=not stop.get("arrivalTimeEstimated")))
        return calls

    async def _trip(self, train: Train, station: Station) -> list[dict]:
        """Its stops from the journey planner, if they didn't come with the train."""
        if not train.data["to"]:
            return []
        leaves = train.data["leaves"].astimezone(SYDNEY)
        raw = await self.ask(
            "/trip",
            depArrMacro="dep",
            itdDate=f"{leaves:%Y%m%d}",
            itdTime=f"{leaves:%H%M}",
            type_origin="stop",
            name_origin=station.stop_ids[0],
            type_destination="stop",
            name_destination=train.data["to"],
            calcNumberOfTrips=3,
            TfNSWTR="true",
            **_NO_OTHERS,
        )
        for journey in raw.get("journeys") or []:
            legs = [l for l in journey.get("legs") or [] if line_of(l.get("transportation") or {})]
            stops = legs[0].get("stopSequence") or [] if len(legs) == 1 else []
            if stops and line_of(legs[0]["transportation"]) == train.line:
                _, left = times_of(stops[0])
                if left and abs((left - train.data["leaves"]).total_seconds()) < 90:
                    return stops[1:]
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
            # The low ones are lifts, car parks and the like.
            if not lines or not text or info.get("priority") in ("low", "veryLow"):
                continue
            if period := self._period((info.get("timestamps") or {}).get("validity") or [{}]):
                found.append(
                    Notice(
                        lines=sorted(lines.values(), key=lambda l: _ORDER.index(l.id)),
                        text=text,
                        category="severe" if info.get("priority") == "veryHigh" else "minor",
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
