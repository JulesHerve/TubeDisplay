"""Singapore: the MRT and LRT, from LTA DataMall.

LTA has no "next train" feed. It publishes the timetable, and a feed of live
changes to it; this puts the two together. A train no live update covers is shown
as timetabled ("Scheduled").
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import sqlite3
import time
import zipfile
from datetime import datetime
from pathlib import Path

import httpx

from . import gtfs
from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import ApiError, ApiNotFound, Call, Provider, Train, clean_text, fold, match_names

log = logging.getLogger(__name__)

LINES = {
    id: StationLine(id=id, name=name, short=id, colour=colour, text_colour=text)
    for id, name, colour, text in [
        ("NSL", "North South Line", "#D42E12", "#FFFFFF"),
        ("EWL", "East West Line", "#009645", "#FFFFFF"),
        ("CGL", "Changi Airport Line", "#009645", "#FFFFFF"),
        ("NEL", "North East Line", "#9900AA", "#FFFFFF"),
        ("CCL", "Circle Line", "#FA9E0D", "#000000"),
        ("DTL", "Downtown Line", "#005EC4", "#FFFFFF"),
        ("TEL", "Thomson-East Coast Line", "#9D5B25", "#FFFFFF"),
        ("BPL", "Bukit Panjang LRT", "#748477", "#FFFFFF"),
        ("SLRT", "Sengkang LRT", "#748477", "#FFFFFF"),
        ("PLRT", "Punggol LRT", "#748477", "#FFFFFF"),
    ]
}
# The letters in a station's code → its line.
_LETTERS = {
    "NS": "NSL", "EW": "EWL", "CG": "CGL", "NE": "NEL", "CC": "CCL", "DT": "DTL", "TE": "TEL", "BP": "BPL",
    "STC": "SLRT", "SE": "SLRT", "SW": "SLRT", "PTC": "PLRT", "PE": "PLRT", "PW": "PLRT",
}  # fmt: skip
# Other names LTA's alerts use.
_ALIASES = {"CEL": "CCL", "SKL": "SLRT", "SPL": "SLRT", "PGL": "PLRT", "PPL": "PLRT"}
_CROWDS = {"l": (0, "Quiet"), "m": (1, "Busy"), "h": (2, "Very busy")}

DAY = 86400
CROWDING_EVERY = 300
AHEAD = 3 * 3600  # how far on to look for trains
LATE = 1800  # and how late one may be


def line_of(code: str) -> StationLine | None:
    line = LINES.get(_LETTERS.get(re.sub(r"\d", "", code), ""))
    return line.model_copy(update={"code": code}) if line else None


def lines_in(text: str) -> list[StationLine]:
    """The lines a message mentions."""
    upper = text.upper()
    found = []
    for id in [*LINES, *_ALIASES]:
        line = LINES[_ALIASES.get(id, id)]
        named = re.search(rf"\b{id}\b", upper) or fold(line.name) in fold(text)
        if named and line not in found:
            found.append(line)
    return found


def find_link(answer: object) -> str | None:
    """The first web address in an answer other than its own "odata" ones."""
    if isinstance(answer, str):
        return answer if answer.startswith("https://") else None
    if isinstance(answer, dict):
        answer = [v for k, v in answer.items() if not k.startswith(("odata", "@odata"))]
    if isinstance(answer, list):
        return next((link for v in answer if (link := find_link(v))), None)
    return None


class City(Provider):
    name = "LTA"
    city = "Singapore"
    timezone = gtfs.SINGAPORE
    key_name = "LTA_ACCOUNT_KEY"
    base_url = "https://datamall2.mytransport.sg/ltaodataservice"
    arrivals_interval = 60
    status_interval = 60
    home_hint = "Postal code or address"
    home_service = "OneMap"
    timetable_file = Path("gtfs.sqlite")

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The files LTA links to are on another company's servers, which must not
        # be sent the key; nor must OneMap.
        self._files = httpx.AsyncClient(
            timeout=60.0, headers={"User-Agent": "TubeDisplay/0.1"}, transport=self._transport
        )
        self.timetable = gtfs.Timetable(self.timetable_file)
        self._stations: dict[str, Station] = {}
        self._updating: asyncio.Task | None = None
        self._update_at = 0.0  # when to look for a new timetable, on the monotonic clock
        self._update_error: str | None = None
        self._crowds: dict[str, tuple[float, dict[str, str]]] = {}

    async def aclose(self) -> None:
        if self._updating:
            self._updating.cancel()
            await asyncio.gather(self._updating, return_exceptions=True)
        await self._files.aclose()
        await super().aclose()

    def auth(self) -> dict[str, str]:
        return {"AccountKey": self.key} if self.key else {}

    def countdown(self, seconds: float) -> tuple[int, str | None]:
        minutes = int(seconds // 60)
        return minutes, None if minutes else "Arr"

    async def _download(self, dataset: str) -> bytes:
        """LTA answers with a link to the file, good for a few minutes."""
        link = find_link(await self.get(f"/{dataset}"))
        if not link:
            raise ApiError(f"LTA gave no link for {dataset}")
        try:
            response = await self._files.get(link)
        except httpx.HTTPError as exc:
            raise ApiError(f"Could not download {dataset}: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise ApiError(f"Could not download {dataset} (HTTP {response.status_code})")
        return response.content

    # -- the timetable ---------------------------------------------------------

    async def _update(self) -> None:
        """Fetch the timetable, and import it if it has changed."""
        try:
            zipped = await self._download("GTFSScheduleTrain")
            digest = hashlib.sha256(zipped).hexdigest()
            if digest != self.timetable.digest():
                log.info("importing the train timetable")
                await asyncio.to_thread(gtfs.build, zipped, self.timetable.path, digest)
                self._stations = {}
                log.info("timetable imported")
            self._update_error = None
            self._update_at = time.monotonic() + DAY
        except ApiError as exc:
            self._update_error = str(exc)
            self._update_at = time.monotonic() + (3600 if self.timetable.digest() else 60)
            log.warning("timetable update failed: %s", exc)
        except (zipfile.BadZipFile, sqlite3.Error, KeyError, ValueError, OSError) as exc:
            self._update_error = "LTA's timetable could not be read"
            self._update_at = time.monotonic() + 3600
            log.exception("timetable import failed: %s", exc)

    async def _ready(self) -> None:
        """Keep the timetable up to date, in the background. Raises ApiError while
        there is none at all."""
        if self._updating and self._updating.done():
            self._updating = None
        if not self._updating and time.monotonic() >= self._update_at:
            self._updating = asyncio.create_task(self._update())
        if self.timetable.digest() is None:
            if self._updating:  # it may fail at once, e.g. without a key
                await asyncio.wait([self._updating], timeout=5)
            if self.timetable.digest() is None:
                raise ApiError(self._update_error or "Loading the timetable: the first time takes a minute or so")

    async def _load(self) -> dict[str, Station]:
        await self._ready()
        if not self._stations:
            self._stations = {
                id: Station(
                    id=id,
                    name=name,
                    name_local=chinese,
                    lines=[line for code in codes if (line := line_of(code))],
                    lat=lat,
                    lon=lon,
                )
                for id, name, chinese, codes, lat, lon in await asyncio.to_thread(self.timetable.stations)
            }
        return self._stations

    async def search(self, query: str) -> list[SearchResult]:
        stations = list((await self._load()).values())
        code = query.replace(" ", "").upper()
        found = [s for s in stations if any(l.code == code for l in s.lines)] or match_names(query, stations)
        return [SearchResult(id=s.id, name=s.name, lines=[l.id for l in s.lines]) for s in found]

    async def station(self, station_id: str) -> Station:
        stations = await self._load()
        station = stations.get(station_id) or stations.get(gtfs.station_of(station_id.upper()) or "")
        if not station:
            raise ApiNotFound(f"no station {station_id}")
        return station

    # -- departures ------------------------------------------------------------

    async def trains(self, station: Station) -> list[Train]:
        stations = await self._load()
        updates = await self._updates()
        now = self.now()
        departures = await asyncio.to_thread(self._departures, station.id, now, updates)
        trains = []
        for d in departures:
            line = LINES.get(_LETTERS.get(d.line, ""))
            seconds = d.midnight.timestamp() + d.leaves - now.timestamp()
            if not line or not -30 <= seconds <= AHEAD:
                continue
            end = stations.get(d.destination)
            if end and d.destination != station.id:
                destination = end.name
            else:  # a loop, back to where it started
                destination = d.headsign or (f"{end.name} loop" if end else "Unknown")
            trains.append(
                Train(
                    id=f"{d.id}-{d.midnight:%m%d}-{d.shift}",
                    line=line,
                    destination=destination,
                    seconds=max(0.0, seconds),
                    platform=d.platform,
                    location=self._whereabouts(d, stations, now) if d.live else None,
                    live=d.live,
                    data={"departure": d},
                )
            )
        return sorted(trains, key=lambda t: t.seconds)

    async def _updates(self) -> dict[str, list]:
        """Live changes to the timetable, or {} if they can't be had."""
        try:
            return gtfs.read_updates(await self._download("GTFSRealtimeTrainTripUpdates"))
        except ApiError as exc:
            log.warning("no live train times: %s", exc)
        except Exception as exc:  # protobuf's DecodeError, whose import is slow
            log.warning("live train times could not be read: %s", exc.__class__.__name__)
        return {}

    def _departures(self, station: str, now: datetime, updates: dict[str, list]) -> list[gtfs.Departure]:
        kept = []
        for d in self.timetable.departures(station, now, LATE if updates else 30, AHEAD):
            if d.id in updates:
                d.stops = self.timetable.calls(d.trip, d.shift)
                if update := gtfs.update_for(d, updates):
                    if update.trip.schedule_relationship in gtfs.CANCELLED:
                        continue
                    gtfs.apply(update, d.stops, d.midnight)
                    here = next(s for s in d.stops if s.seq == d.seq)
                    if here.skipped:
                        continue
                    d.leaves, d.live = here.leaves, True
            kept.append(d)
        return kept + self._extra(station, now, updates)

    def _extra(self, station: str, now: datetime, updates: dict[str, list]) -> list[gtfs.Departure]:
        """Trains that aren't in the timetable."""
        added = [u for us in updates.values() for u in us if u.trip.schedule_relationship in gtfs.ADDED]
        if not added:
            return []
        places = self.timetable.stops()
        codes = {id: codes for id, _, _, codes, _, _ in self.timetable.stations()}
        midnight = now.astimezone(gtfs.SINGAPORE).replace(hour=0, minute=0, second=0, microsecond=0)
        start = midnight.timestamp()
        found = []
        for update in added:
            stops = []
            for n, change in enumerate(update.stop_time_update):
                arrives = change.arrival.time or change.departure.time
                if arrives and change.stop_id in places and change.schedule_relationship != gtfs.SKIPPED:
                    leaves = change.departure.time or arrives
                    stops.append(
                        gtfs.Stop(n, change.stop_id, places[change.stop_id][0], arrives - start, leaves - start)
                    )
            for s in stops[:-1]:
                if s.station == station:
                    line = gtfs.line_for([s.station for s in stops], codes)
                    found.append(
                        gtfs.Departure(-1, update.trip.trip_id, line, stops[-1].station, "", s.seq, midnight, 0,
                                       s.leaves, s.stop, places[s.stop][1], True, stops)
                    )  # fmt: skip
        return found

    @staticmethod
    def _whereabouts(d: gtfs.Departure, stations: dict[str, Station], now: datetime) -> str | None:
        """"At Raffles Place", going by its live times."""
        at = now.timestamp() - d.midnight.timestamp()
        before = [s for s in d.stops if s.seq < d.seq and not s.skipped and s.arrives <= at]
        if not before or before[-1].station not in stations:
            return None
        name = stations[before[-1].station].name
        return f"At {name}" if at <= before[-1].leaves else f"Left {name}"

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        d: gtfs.Departure = train.data["departure"]
        stations = await self._load()
        stops = d.stops or await asyncio.to_thread(self.timetable.calls, d.trip, d.shift)
        return [
            Call(stations[s.station].name, seconds + s.arrives - d.leaves, estimated=not d.live)
            for s in stops
            if s.seq > d.seq and s.station in stations and not s.skipped
        ]

    # -- crowding and alerts ---------------------------------------------------

    async def crowding(self, station: Station, trains: list[Train]) -> str | None:
        levels = []
        for line in station.lines:
            fetched, crowds = self._crowds.get(line.id, (float("-inf"), {}))
            if time.monotonic() - fetched > CROWDING_EVERY:
                raw = await self.get("/PCDRealTime", TrainLine=line.id)
                crowds = {r["Station"]: str(r.get("CrowdLevel") or "").lower() for r in raw.get("value") or []}
                self._crowds[line.id] = (time.monotonic(), crowds)
            if level := _CROWDS.get(crowds.get(line.code or "", "")):
                levels.append(level)
        return max(levels)[1] if levels else None

    async def notices(self) -> list[Notice]:
        value = (await self.get("/TrainServiceAlerts")).get("value") or {}
        if isinstance(value, list):
            value = value[0] if value else {}
        disrupted = str(value.get("Status")) == "2"
        segments = value.get("AffectedSegments") or []
        affected = lines_in(" ".join(str(s.get("Line")) for s in segments))
        category = "severe" if disrupted else "minor"
        found = []
        for message in value.get("Message") or []:
            if text := clean_text(message.get("Content")):
                found.append(Notice(lines=lines_in(text) or affected, text=text, category=category))
        if disrupted and not found:
            for line in affected:
                found.append(Notice(lines=[line], text=f"{line.name}: train service is disrupted", category=category))
        return found

    # -- home ------------------------------------------------------------------

    async def find_home(self, text: str) -> Home:
        try:
            response = await self._files.get(
                "https://www.onemap.gov.sg/api/common/elastic/search",
                params={"searchVal": text, "returnGeom": "Y", "getAddrDetails": "Y", "pageNum": 1},
            )
            response.raise_for_status()
            results = response.json().get("results") or []
        except (httpx.HTTPError, ValueError) as exc:
            raise ApiError("OneMap could not be reached") from exc
        if not results:
            raise ValueError("That address wasn't found. Try your postal code")
        first = results[0]
        return Home(address=first["ADDRESS"].title(), lat=float(first["LATITUDE"]), lon=float(first["LONGITUDE"]))
