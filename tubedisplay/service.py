"""Caching, background polling, station resolution and the display's current selection."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .config import INPUT_ACTIONS, Settings, StationConfig
from .extras import Extras, WeatherClient
from .journeys import JourneyPlanner, find_station, journeys_from_now, parse_postcode
from .lines import (
    CATEGORY_RANK,
    MODE_NAMES,
    MODE_ORDER,
    line_colour,
    severity_category,
    text_colour_for,
)
from .models import (
    Arrival,
    ArrivalsResponse,
    Destination,
    DisplayResponse,
    Home,
    JourneyPlan,
    Line,
    LineStatusEntry,
    Place,
    SearchResult,
    Selection,
    SettingsResponse,
    SettingsStation,
    Station,
    StationInfo,
    StationLine,
    StatusResponse,
    StatusSummary,
    TrainStops,
)
from .names import clean_station_name, clean_text, parse_time, platform_number
from .tfl_client import TflClient, TflError, TflNotFound
from .user_settings import SettingsStore

log = logging.getLogger(__name__)

STATION_STOP_TYPES = {"NaptanMetroStation", "NaptanRailStation"}
# Ignore predictions for trains that left more than this long ago.
_DEPARTED_GRACE = timedelta(seconds=30)


class StationNotFound(Exception):
    pass


class TrainNotFound(Exception):
    pass


class InvalidLine(Exception):
    pass


class NoSelection(Exception):
    pass


class LineNotFound(Exception):
    pass


@dataclass
class _Cache:
    data: Any = None
    updated_at: datetime | None = None
    fetched_at: float = 0.0  # monotonic time of last successful fetch, 0 = never
    error: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Favourite:
    index: int
    config: StationConfig
    station: Station | None = None
    error: str | None = None
    permanent_error: bool = False


def _station_line(line_id: str, name: str, mode: str, stop_id: str) -> StationLine:
    colour = line_colour(line_id, mode)
    return StationLine(
        id=line_id,
        name=name,
        mode=mode,
        colour=colour,
        text_colour=text_colour_for(colour),
        stop_id=stop_id,
    )


def _mode_rank(mode: str) -> int:
    return MODE_ORDER.index(mode) if mode in MODE_ORDER else len(MODE_ORDER)


class TflService:
    def __init__(
        self,
        settings: Settings,
        client: TflClient,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        weather: WeatherClient | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._mono = monotonic
        self._modes = set(settings.modes)

        self._status = _Cache()
        self._arrivals: dict[str, _Cache] = {}
        self._stations: dict[str, Station] = {}
        self.store = SettingsStore(settings.user_file)
        saved = self.store.data.stations
        self._favourites = [
            Favourite(i, cfg) for i, cfg in enumerate(settings.stations if saved is None else saved)
        ]
        self._favourites_lock = asyncio.Lock()

        # Current selection: either a configured favourite (by index) or an
        # ad-hoc station ID, plus an optional line filter.
        self._sel_favourite: int | None = None
        self._sel_station_id: str | None = None
        self._sel_line: str | None = None

        self._tasks: list[asyncio.Task] = []
        self._subscribers: set[asyncio.Queue] = set()
        self.extras = Extras(client, weather, settings.modes, self._now, self._mono)
        self.journeys = JourneyPlanner(client, settings.modes, self._now)

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self.load_state()
        self._tasks = [
            asyncio.create_task(self._loop(self.refresh_status, self.settings.status_interval)),
            asyncio.create_task(
                self._loop(self._refresh_selected_arrivals, self.settings.arrivals_interval)
            ),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.extras.close()

    async def _loop(self, fn: Callable[[], Any], interval: int) -> None:
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep polling whatever happens
                log.exception("background refresh failed")
            await asyncio.sleep(interval)

    # ---------------------------------------------------------------- line status

    async def refresh_status(self) -> None:
        async with self._status.lock:
            try:
                raw = await self.client.line_statuses(self.settings.modes)
            except TflError as exc:
                self._status.error = str(exc)
                log.warning("line status refresh failed: %s", exc)
                return
            lines = [self._parse_line(item) for item in raw if item.get("modeName") in self._modes]
            lines.sort(key=lambda l: (_mode_rank(l.mode), l.name))
            self._status.data = lines
            self._status.updated_at = self._now()
            self._status.fetched_at = self._mono()
            self._status.error = None

    def _parse_line(self, raw: dict) -> Line:
        entries: list[LineStatusEntry] = []
        seen: set[tuple[int, str | None]] = set()
        for s in raw.get("lineStatuses", []):
            severity = int(s.get("statusSeverity", -1))
            reason = clean_text(s.get("reason"))
            if (severity, reason) in seen:
                continue
            seen.add((severity, reason))
            entries.append(
                LineStatusEntry(
                    severity=severity,
                    description=s.get("statusSeverityDescription") or "Unknown",
                    category=severity_category(severity),
                    reason=reason,
                )
            )
        if not entries:
            entries.append(
                LineStatusEntry(severity=-1, description="Status unavailable", category="minor")
            )
        worst = max(entries, key=lambda e: (CATEGORY_RANK[e.category], -e.severity))
        mode = raw.get("modeName", "")
        colour = line_colour(raw["id"], mode)
        return Line(
            id=raw["id"],
            name=raw.get("name", raw["id"]),
            mode=mode,
            mode_name=MODE_NAMES.get(mode, mode),
            colour=colour,
            text_colour=text_colour_for(colour),
            category=worst.category,
            status=worst.description,
            reason=worst.reason,
            statuses=entries,
        )

    async def _status_lines(self) -> list[Line]:
        if self._status.data is None:
            await self.refresh_status()
        if self._status.data is None:
            raise TflError(self._status.error or "line status unavailable")
        return self._status.data

    async def get_status(self, mode: str | None = None, disrupted_only: bool = False) -> StatusResponse:
        if mode is not None and mode not in self._modes:
            raise ValueError(f"mode must be one of {self.settings.modes}")
        lines = await self._status_lines()
        if mode:
            lines = [l for l in lines if l.mode == mode]
        good = sum(1 for l in lines if l.category == "good")
        summary = StatusSummary(total=len(lines), good=good, disrupted=len(lines) - good)
        if disrupted_only:
            lines = [l for l in lines if l.category != "good"]
        return StatusResponse(
            updated_at=self._status.updated_at,
            stale=self._status.error is not None,
            error=self._status.error,
            summary=summary,
            lines=lines,
        )

    async def get_line(self, line_id: str) -> Line:
        for line in await self._status_lines():
            if line.id == line_id:
                return line
        raise LineNotFound(f"unknown line '{line_id}'")

    # ------------------------------------------------------------------- stations

    async def search(self, query: str) -> list[SearchResult]:
        matches = await self.client.search_stop_points(query, self.settings.modes)
        results = []
        for m in matches:
            modes = [x for x in m.get("modes", []) if x in self._modes]
            if modes and m.get("id"):
                results.append(
                    SearchResult(id=m["id"], name=clean_station_name(m.get("name", m["id"])), modes=modes)
                )
        return results

    async def resolve_station(self, stop_id: str) -> Station:
        key = stop_id.upper()
        if key in self._stations:
            return self._stations[key]
        try:
            node = await self.client.stop_point(stop_id)
        except TflNotFound as exc:
            raise StationNotFound(f"no station with ID '{stop_id}'") from exc
        station = self._build_station(node)
        self._stations[key] = station
        self._stations[station.id.upper()] = station
        return station

    def _build_station(self, node: dict) -> Station:
        if node.get("stopType") in STATION_STOP_TYPES:
            candidates = [node]
        else:  # a hub / interchange: use its child stations for our modes
            candidates = [
                c
                for c in node.get("children", [])
                if c.get("stopType") in STATION_STOP_TYPES and self._modes & set(c.get("modes", []))
            ]
        names = {l["id"]: l.get("name", l["id"]) for c in [node, *candidates] for l in c.get("lines", [])}
        lines: list[StationLine] = []
        seen: set[str] = set()
        stop_ids: list[str] = []
        for c in candidates:
            served = [
                (group["modeName"], line_id)
                for group in c.get("lineModeGroups", [])
                if group.get("modeName") in self._modes
                for line_id in group.get("lineIdentifier", [])
            ]
            if not served:
                continue
            stop_ids.append(c["naptanId"])
            for mode, line_id in served:
                if line_id not in seen:
                    seen.add(line_id)
                    lines.append(_station_line(line_id, names.get(line_id, line_id), mode, c["naptanId"]))
        name = clean_station_name(node.get("commonName", node.get("naptanId", "?")))
        if not stop_ids:
            raise StationNotFound(f"'{name}' has no {'/'.join(self.settings.modes)} services")
        lines.sort(key=lambda l: (_mode_rank(l.mode), l.name))
        return Station(
            id=node["naptanId"],
            name=name,
            lines=lines,
            stop_ids=stop_ids,
            lat=node.get("lat"),
            lon=node.get("lon"),
        )

    async def _resolve_favourite(self, cfg: StationConfig) -> Station:
        if cfg.id:
            base = await self.resolve_station(cfg.id)
        else:
            matches = await self.search(cfg.name or "")
            if not matches:
                raise StationNotFound(f"no station matches '{cfg.name}'")
            base = await self.resolve_station(matches[0].id)
        lines = base.lines
        if cfg.lines:
            wanted = set(cfg.lines)
            unknown = wanted - {l.id for l in base.lines}
            if unknown:
                log.warning("%s does not serve line(s) %s", base.name, sorted(unknown))
            lines = [l for l in base.lines if l.id in wanted] or base.lines
        return base.model_copy(update={"name": cfg.label or base.name, "lines": lines})

    async def ensure_favourites(self) -> None:
        if all(f.station or f.permanent_error for f in self._favourites):
            return
        async with self._favourites_lock:
            for fav in self._favourites:
                if fav.station or fav.permanent_error:
                    continue
                try:
                    fav.station = await self._resolve_favourite(fav.config)
                    fav.error = None
                except StationNotFound as exc:
                    fav.error, fav.permanent_error = str(exc), True
                    log.error("config station #%d: %s", fav.index, exc)
                except TflError as exc:  # transient; retried on the next call
                    fav.error = str(exc)
                    log.warning("could not resolve config station #%d yet: %s", fav.index, exc)

    async def favourites(self) -> list[Favourite]:
        await self.ensure_favourites()
        return list(self._favourites)

    def _resolved_favourites(self) -> list[Favourite]:
        return [f for f in self._favourites if f.station]

    # ------------------------------------------------------------------- arrivals

    def _parse_arrival(self, raw: dict, line_names: dict[str, str], fetched_mono: float) -> dict | None:
        mode = raw.get("modeName", "")
        line_id = raw.get("lineId")
        if mode not in self._modes or not line_id:
            return None
        time_to_station = int(raw.get("timeToStation") or 0)
        expected = parse_time(raw.get("expectedArrival"))
        if expected is None:
            expected = self._now() + timedelta(seconds=time_to_station)
        towards = clean_text(raw.get("towards"))
        if towards and towards.lower() != "check front of train":
            destination = towards
        else:
            destination = clean_station_name(raw.get("destinationName") or "") or towards or "Check front of train"
        platform = clean_text(raw.get("platformName"))
        return {
            "id": str(raw.get("id") or f"{raw.get('naptanId')}-{raw.get('vehicleId')}-{raw.get('expectedArrival')}"),
            "line_id": line_id,
            "line_name": raw.get("lineName") or line_names.get(line_id, line_id),
            "mode": mode,
            "destination": destination,
            "platform": None if platform in (None, "null") else platform,
            "platform_number": platform_number(platform),
            "direction": clean_text(raw.get("direction")),
            "current_location": clean_text(raw.get("currentLocation")),
            "expected": expected,
            # Countdowns are anchored to TfL's timeToStation and a monotonic
            # clock, so they stay right even if the local wall clock is off
            # (e.g. a Raspberry Pi without an RTC before NTP has synced).
            "_due_mono": fetched_mono + time_to_station,
            # For looking up where the train goes next.
            "_vehicle": raw.get("vehicleId") or "",
            "_stop_id": raw.get("naptanId") or "",
            "_destination_id": raw.get("destinationNaptanId") or "",
        }

    def _is_fresh(self, cache: _Cache) -> bool:
        return cache.fetched_at > 0 and self._mono() - cache.fetched_at < self.settings.arrivals_interval - 1

    async def _fetch_arrivals(self, station: Station) -> _Cache:
        cache = self._arrivals.setdefault(station.id, _Cache())
        async with cache.lock:
            if self._is_fresh(cache):
                return cache
            results = await asyncio.gather(
                *(self.client.arrivals(stop_id) for stop_id in station.stop_ids),
                return_exceptions=True,
            )
            for r in results:
                if isinstance(r, BaseException) and not isinstance(r, TflError):
                    raise r
            errors = [r for r in results if isinstance(r, TflError)]
            if len(errors) == len(results):
                cache.error = str(errors[0])
                log.warning("arrivals refresh for %s failed: %s", station.name, cache.error)
                return cache
            names = {l.id: l.name for l in station.lines}
            fetched_mono = self._mono()
            parsed = [
                a
                for batch in results
                if isinstance(batch, list)
                for raw in batch
                if (a := self._parse_arrival(raw, names, fetched_mono)) is not None
            ]
            # TfL's rail feeds sometimes repeat the same train several times.
            unique: dict[tuple, dict] = {}
            for a in parsed:
                unique.setdefault((a["line_id"], a["destination"], a["platform"], a["expected"]), a)
            parsed = sorted(unique.values(), key=lambda a: a["_due_mono"])
            cache.data = parsed
            cache.updated_at = self._now()
            cache.fetched_at = fetched_mono
            cache.error = f"partial data: {errors[0]}" if errors else None
            return cache

    async def get_arrivals(
        self, station: Station, line: str | None = None, limit: int | None = None
    ) -> ArrivalsResponse:
        allowed = {l.id for l in station.lines}
        if line is not None:
            if line not in allowed:
                raise InvalidLine(f"{station.name} is not served by line '{line}'")
            allowed = {line}
        cache = self._arrivals.get(station.id)
        if cache is None or not self._is_fresh(cache):
            cache = await self._fetch_arrivals(station)
        if cache.data is None:
            raise TflError(cache.error or "arrivals unavailable")

        limit = limit or self.settings.arrivals_limit
        now_mono = self._mono()
        arrivals: list[Arrival] = []
        for a in cache.data:  # soonest first
            if len(arrivals) == limit:
                break
            remaining = a["_due_mono"] - now_mono
            if a["line_id"] not in allowed or remaining < -_DEPARTED_GRACE.total_seconds():
                continue
            seconds = max(0, int(remaining))
            colour = line_colour(a["line_id"], a["mode"])
            fields = {k: v for k, v in a.items() if not k.startswith("_")}
            arrivals.append(
                Arrival(
                    **fields,
                    colour=colour,
                    text_colour=text_colour_for(colour),
                    seconds=seconds,
                    minutes=seconds // 60,
                    due=seconds < 60,
                )
            )
        return ArrivalsResponse(
            station=station,
            line=line,
            updated_at=cache.updated_at,
            stale=cache.error is not None,
            error=cache.error,
            arrivals=arrivals,
        )

    async def next_stops(self, train_id: str) -> TrainStops:
        """The next stops of a train on the selected station's board."""
        station = await self.current_station()
        cache = self._arrivals.get(station.id) if station else None
        for a in (cache.data if cache else None) or []:
            if a["id"] == train_id:
                return await self.extras.next_stops({**a, "_seconds": a["_due_mono"] - self._mono()})
        raise TrainNotFound("that train is no longer on the board")

    async def _refresh_selected_arrivals(self) -> None:
        await self.ensure_favourites()
        station = await self.current_station()
        if station:
            await self._fetch_arrivals(station)

    # ------------------------------------------------------------------ selection

    async def current_station(self) -> Station | None:
        if self._sel_favourite is not None:
            if 0 <= self._sel_favourite < len(self._favourites):
                fav = self._favourites[self._sel_favourite]
                if fav.station:
                    return fav.station
                if not fav.permanent_error:
                    return None  # not resolvable right now (TfL down); keep the choice
        elif self._sel_station_id:
            try:
                return await self.resolve_station(self._sel_station_id)
            except StationNotFound:
                self._sel_station_id = None
            except TflError as exc:
                log.warning("cannot resolve selected station: %s", exc)
                return None
        resolved = self._resolved_favourites()
        if resolved:
            self._sel_favourite, self._sel_station_id = resolved[0].index, None
            return resolved[0].station
        return None

    async def get_selection(self) -> Selection:
        await self.ensure_favourites()
        station = await self.current_station()
        line = None
        if station and self._sel_line:
            line = next((l for l in station.lines if l.id == self._sel_line), None)
            if line is None:
                self._sel_line = None
        return Selection(
            station=station,
            line=line,
            favourite_index=self._sel_favourite if station and self._sel_station_id is None else None,
            favourite_count=len(self._resolved_favourites()),
        )

    async def set_selection(
        self, station_id: str | None = None, favourite: int | None = None, line: str | None = None
    ) -> Selection:
        await self.ensure_favourites()
        if favourite is not None:
            if not (0 <= favourite < len(self._favourites)) or not self._favourites[favourite].station:
                raise StationNotFound(f"no configured station #{favourite}")
            self._sel_favourite, self._sel_station_id = favourite, None
        elif station_id:
            match = next(
                (f for f in self._resolved_favourites() if f.station.id.upper() == station_id.upper()),
                None,
            )
            if match:
                self._sel_favourite, self._sel_station_id = match.index, None
            else:
                station = await self.resolve_station(station_id)
                self._sel_favourite, self._sel_station_id = None, station.id

        station = await self.current_station()
        if station is None:
            raise NoSelection("no station selected; add stations to config.yaml or pick one by ID")
        if line is not None and line not in {l.id for l in station.lines}:
            raise InvalidLine(f"{station.name} is not served by line '{line}'")
        self._sel_line = line
        self.save_state()
        self.publish({"type": "selection"})
        return await self.get_selection()

    async def cycle_station(self, step: int) -> Selection:
        await self.ensure_favourites()
        resolved = self._resolved_favourites()
        if not resolved:
            raise NoSelection("no configured stations are available")
        await self.current_station()  # apply the default selection if none yet
        positions = [f.index for f in resolved]
        if self._sel_station_id is None and self._sel_favourite in positions:
            pos = (positions.index(self._sel_favourite) + step) % len(positions)
        else:
            pos = 0 if step > 0 else len(positions) - 1
        self._sel_favourite, self._sel_station_id, self._sel_line = positions[pos], None, None
        self.save_state()
        self.publish({"type": "selection"})
        return await self.get_selection()

    async def cycle_line(self, step: int) -> Selection:
        await self.ensure_favourites()
        station = await self.current_station()
        if station is None:
            raise NoSelection("no station selected")
        options: list[str | None] = [None, *(l.id for l in station.lines)]
        current = self._sel_line if self._sel_line in options else None
        self._sel_line = options[(options.index(current) + step) % len(options)]
        self.save_state()
        self.publish({"type": "selection"})
        return await self.get_selection()

    # ------------------------------------------------------- phone page settings

    @property
    def home(self) -> Home | None:
        return self.store.data.home

    async def _locate(self, text: str) -> Home:
        """Look up a postcode, or raise ValueError saying what is wrong with it."""
        postcode = parse_postcode(text)
        if not postcode:
            raise ValueError("That doesn't look like a full UK postcode")
        # TfL turns the postcode into a place as part of planning a journey, so
        # ask for one to somewhere that always exists.
        try:
            data = await journeys_from_now(
                self.client, postcode.replace(" ", ""), "940GZZLUKSX", self.journeys.modes, self._now()
            )
            point = data["journeys"][0]["legs"][0]["departurePoint"]
            return Home(postcode=postcode, lat=float(point["lat"]), lon=float(point["lon"]))
        except (TflNotFound, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError("TfL doesn't know that postcode") from exc

    async def set_home(self, postcode: str) -> None:
        home = await self._locate(postcode)
        self.store.data.home = home
        self.store.save()
        # Have the walks ready for the reply, unless TfL is being slow.
        walks = [self.extras.wait_for_walk(f.station, home) for f in await self.favourites() if f.station]
        try:
            await asyncio.wait_for(asyncio.gather(*walks), 12)
        except asyncio.TimeoutError:
            pass  # they carry on loading
        self.publish({"type": "selection"})

    def clear_home(self) -> None:
        self.store.data.home = None
        self.store.save()
        self.publish({"type": "selection"})

    async def set_stations(self, configs: list[StationConfig]) -> None:
        """Replace the list of stations, keeping the current one selected if it stays."""
        await self.ensure_favourites()
        async with self._favourites_lock:
            showing = await self.current_station()
            chosen = None
            if self._sel_favourite is not None:
                chosen = self._favourites[self._sel_favourite].config.model_dump_json()
            old = {f.config.model_dump_json(): f for f in self._favourites}
            new: list[Favourite] = []
            for index, cfg in enumerate(configs):
                known = old.get(cfg.model_dump_json())
                fav = Favourite(index, cfg)
                if known:
                    fav.station, fav.error, fav.permanent_error = known.station, known.error, known.permanent_error
                else:
                    fav.station = await self._resolve_favourite(cfg)  # raises if it isn't a station
                new.append(fav)
            self._favourites = new
            if self._sel_station_id is None:
                same = next((f for f in new if f.config.model_dump_json() == chosen), None) or next(
                    (f for f in new if f.station and showing and f.station.id == showing.id), None
                )
                self._sel_favourite = same.index if same else None
        self.store.data.stations = configs
        self.store.save()
        self.save_state()
        self.publish({"type": "selection"})

    async def get_settings(self) -> SettingsResponse:
        stations = []
        for f in await self.favourites():
            full = self._stations.get(f.station.id.upper()) if f.station else None
            stations.append(
                SettingsStation(
                    id=f.config.id,
                    name=f.config.name,
                    label=f.config.label,
                    lines=f.config.lines,
                    station_name=(full.name if full else None) or f.config.label or f.config.name or f.config.id,
                    all_lines=full.lines if full else [],
                    walk_minutes=self.extras.walk(f.station, self.home) if f.station else None,
                    error=f.error,
                )
            )
        return SettingsResponse(
            home=self.home.postcode if self.home else None,
            stations=stations,
            places=self.store.data.places,
        )

    # ------------------------------------------------------------------- journeys

    async def set_places(self, places: list[Place]) -> None:
        """Replace the saved places, checking any that are new."""
        known = {p.to for p in self.store.data.places}
        checked: list[Place] = []
        for place in places:
            name = place.name.strip()
            if not name:
                raise ValueError("Give the place a name")
            if any(p.name.lower() == name.lower() for p in checked):
                raise ValueError(f"You already have a place called {name}")
            to = place.to.strip()
            if to not in known:
                if not find_station(to):
                    to = (await self._locate(to)).postcode
            checked.append(Place(name=name, to=to))
        self.store.data.places = checked
        self.store.save()
        self.publish({"type": "places"})

    async def destinations(self) -> list[Destination]:
        """What the screen offers: saved places, then the stations on the display."""
        found = [Destination(id=f"place:{p.name}", name=p.name, kind="place") for p in self.store.data.places]
        taken = {p.to for p in self.store.data.places}
        for f in await self.favourites():
            if f.station and f.station.id not in taken:
                taken.add(f.station.id)
                found.append(Destination(id=f.station.id, name=f.station.name, kind="station"))
        return found

    async def plan_journey(self, to: str) -> JourneyPlan:
        name = None
        if to.startswith("place:"):
            wanted = to.removeprefix("place:").lower()
            place = next((p for p in self.store.data.places if p.name.lower() == wanted), None)
            if place is None:
                raise StationNotFound("That place isn't saved any more")
            name, to = place.name, place.to
        if postcode := parse_postcode(to):
            target = postcode
            name = name or postcode
        elif station := find_station(to):
            target = station["ics"]
            label = next((f.station.name for f in self._resolved_favourites() if f.station.id == to), None)
            name = name or label or station["name"]
        else:
            raise StationNotFound(f"no station with ID '{to}'")
        try:
            status = await self._status_lines()
        except TflError:
            status = []  # the journey is still worth having
        return await self.journeys.plan(self.home, target, name, status)

    # ---------------------------------------------------------------- persistence

    def load_state(self) -> None:
        path = self.settings.state_file
        if not path or not Path(path).exists():
            return
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, ValueError) as exc:
            log.warning("ignoring unreadable state file %s: %s", path, exc)
            return
        fav = data.get("favourite")
        if isinstance(fav, int) and 0 <= fav < len(self._favourites):
            self._sel_favourite = fav
        elif isinstance(data.get("station_id"), str):
            self._sel_station_id = data["station_id"]
        if isinstance(data.get("line"), str):
            self._sel_line = data["line"]

    def save_state(self) -> None:
        path = self.settings.state_file
        if not path:
            return
        data = {
            "favourite": self._sel_favourite if self._sel_station_id is None else None,
            "station_id": self._sel_station_id,
            "line": self._sel_line,
        }
        try:
            tmp = Path(f"{path}.tmp")
            tmp.write_text(json.dumps(data))
            tmp.replace(path)
        except OSError as exc:
            log.warning("could not save state to %s: %s", path, exc)

    # -------------------------------------------------------------- input/events

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict) -> None:
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass  # a stuck client shouldn't block the others

    async def handle_input(self, action: str) -> None:
        """A button press or key from any source (GPIO, API, keyboard)."""
        if action not in INPUT_ACTIONS:
            raise ValueError(f"action must be one of {list(INPUT_ACTIONS)}")
        kind, direction = action.split("-")
        step = 1 if direction == "next" else -1
        if kind == "page":
            self.publish({"type": "page", "step": step})
        elif kind == "station":
            await self.cycle_station(step)
        else:
            await self.cycle_line(step)

    # -------------------------------------------------------------------- display

    async def get_display(self, limit: int | None = None, disrupted_only: bool = False) -> DisplayResponse:
        """Everything the screen shows, in one payload."""
        try:
            status = await self.get_status(disrupted_only=disrupted_only)
            status_error = None
        except TflError as exc:
            status, status_error = None, str(exc)
        selection = await self.get_selection()
        arrivals, arrivals_error = None, None
        if selection.station:
            line_filter = selection.line.id if selection.line else None
            try:
                arrivals = await self.get_arrivals(selection.station, line_filter, limit)
            except TflError as exc:
                arrivals_error = str(exc)
        else:
            arrivals_error = "no station selected"
        return DisplayResponse(
            generated_at=self._now(),
            status=status,
            status_error=status_error,
            selection=selection,
            arrivals=arrivals,
            arrivals_error=arrivals_error,
            info=self.extras.info(selection.station, selection.line, self.home)
            if selection.station
            else StationInfo(),
        )
