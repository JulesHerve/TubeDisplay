"""Caching, background polling, station resolution and the display's current selection."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .config import INPUT_ACTIONS, Settings, StationConfig
from .diagram import build_window, locate_train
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
    DiagramStation,
    DiagramTrain,
    DisplayResponse,
    Line,
    LineDiagram,
    LineStatusEntry,
    SearchResult,
    Selection,
    Station,
    StationLine,
    StatusResponse,
    StatusSummary,
)
from .tfl_client import TflClient, TflError, TflNotFound

log = logging.getLogger(__name__)

STATION_STOP_TYPES = {"NaptanMetroStation", "NaptanRailStation"}
_NAME_SUFFIXES = (
    " Underground Station",
    " DLR Station",
    " Rail Station",
    " Tram Stop",
    " Station",
)
# Ignore predictions for trains that left more than this long ago.
_DEPARTED_GRACE = timedelta(seconds=30)
# Line route sequences barely change; refetch once a day.
_ROUTE_TTL = 24 * 3600


class StationNotFound(Exception):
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


# Tags TfL tacks onto some names: "Paddington (H&C Line)-Underground",
# "Cambridge Heath (London)".
_NAME_TAGS = re.compile(r"(?:-Underground|\s\(London\))$")


def clean_station_name(name: str) -> str:
    for suffix in _NAME_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return _NAME_TAGS.sub("", name).strip()


def _clean_text(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"\s+", " ", text).strip() or None


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.replace("Z", "+00:00")
    # TfL sometimes sends 7 fractional digits; Python accepts at most 6.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _station_line(line_id: str, name: str, mode: str) -> StationLine:
    colour = line_colour(line_id, mode)
    return StationLine(
        id=line_id, name=name, mode=mode, colour=colour, text_colour=text_colour_for(colour)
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
    ) -> None:
        self.settings = settings
        self.client = client
        self._now = clock or (lambda: datetime.now(timezone.utc))
        self._mono = monotonic
        self._modes = set(settings.modes)

        self._status = _Cache()
        self._arrivals: dict[str, _Cache] = {}
        self._stations: dict[str, Station] = {}
        self._favourites = [Favourite(i, cfg) for i, cfg in enumerate(settings.stations)]
        self._favourites_lock = asyncio.Lock()

        # Current selection: either a configured favourite (by index) or an
        # ad-hoc station ID, plus an optional line filter.
        self._sel_favourite: int | None = None
        self._sel_station_id: str | None = None
        self._sel_line: str | None = None

        self._tasks: list[asyncio.Task] = []
        self._routes: dict[str, tuple[float, dict]] = {}
        self._subscribers: set[asyncio.Queue] = set()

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
            reason = _clean_text(s.get("reason"))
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
                    lines.append(_station_line(line_id, names.get(line_id, line_id), mode))
        name = clean_station_name(node.get("commonName", node.get("naptanId", "?")))
        if not stop_ids:
            raise StationNotFound(f"'{name}' has no {'/'.join(self.settings.modes)} services")
        lines.sort(key=lambda l: (_mode_rank(l.mode), l.name))
        return Station(id=node["naptanId"], name=name, lines=lines, stop_ids=stop_ids)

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
        expected = _parse_time(raw.get("expectedArrival"))
        if expected is None:
            expected = self._now() + timedelta(seconds=time_to_station)
        towards = _clean_text(raw.get("towards"))
        if towards and towards.lower() != "check front of train":
            destination = towards
        else:
            destination = clean_station_name(raw.get("destinationName") or "") or towards or "Check front of train"
        platform = _clean_text(raw.get("platformName"))
        return {
            "line_id": line_id,
            "line_name": raw.get("lineName") or line_names.get(line_id, line_id),
            "mode": mode,
            "destination": destination,
            "platform": None if platform in (None, "null") else platform,
            "direction": _clean_text(raw.get("direction")),
            "current_location": _clean_text(raw.get("currentLocation")),
            "expected": expected,
            # Countdowns are anchored to TfL's timeToStation and a monotonic
            # clock, so they stay right even if the local wall clock is off
            # (e.g. a Raspberry Pi without an RTC before NTP has synced).
            "_due_mono": fetched_mono + time_to_station,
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

        now_mono = self._mono()
        arrivals: list[Arrival] = []
        for a in cache.data:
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
        arrivals = arrivals[: limit or self.settings.arrivals_limit]
        return ArrivalsResponse(
            station=station,
            line=line,
            updated_at=cache.updated_at,
            stale=cache.error is not None,
            error=cache.error,
            arrivals=arrivals,
        )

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
        elif kind == "view":
            self.publish({"type": "view", "step": step})
        elif kind == "station":
            await self.cycle_station(step)
        else:
            await self.cycle_line(step)

    # ------------------------------------------------------------------ diagrams

    async def _route(self, line_id: str) -> dict:
        cached = self._routes.get(line_id)
        if cached and self._mono() - cached[0] < _ROUTE_TTL:
            return cached[1]
        try:
            raw = await self.client.route_sequence(line_id)
        except TflError:
            if cached:
                return cached[1]
            raise
        names: dict[str, str] = {}
        for seq in raw.get("stopPointSequences", []):
            for sp in seq.get("stopPoint", []):
                stop = sp.get("stationId") or sp.get("id")
                if stop and sp.get("name"):
                    names.setdefault(stop, clean_station_name(sp["name"]))
        for st in raw.get("stations", []):
            if st.get("id") and st.get("name"):
                names.setdefault(st["id"], clean_station_name(st["name"]))
        data = {
            "names": names,
            "routes": [r["naptanIds"] for r in raw.get("orderedLineRoutes", []) if r.get("naptanIds")],
        }
        self._routes[line_id] = (self._mono(), data)
        return data

    async def get_diagram(
        self, station: Station, line_id: str, arrivals: list[Arrival], span: int = 2
    ) -> LineDiagram | None:
        line = next((l for l in station.lines if l.id == line_id), None)
        if line is None:
            return None
        route = await self._route(line_id)
        window = build_window(route["routes"], set(station.stop_ids), span)
        if window is None:
            return None
        names = [route["names"].get(stop, stop) for stop in window.stations]
        trains: dict[int, DiagramTrain] = {}
        for a in arrivals:  # already soonest first
            if a.line_id != line_id:
                continue
            index = locate_train(a.current_location, names, window.current_index)
            if index is None or index in trains:
                continue
            trains[index] = DiagramTrain(
                station_index=index,
                direction="down" if index < window.current_index else "up",
                destination=a.destination,
                seconds=a.seconds,
                minutes=a.minutes,
                due=a.due,
            )
        return LineDiagram(
            line_id=line.id,
            line_name=line.name,
            colour=line.colour,
            text_colour=line.text_colour,
            stations=[
                DiagramStation(id=stop, name=name, current=i == window.current_index)
                for i, (stop, name) in enumerate(zip(window.stations, names))
            ],
            current_index=window.current_index,
            trains=sorted(trains.values(), key=lambda t: t.station_index),
        )

    # -------------------------------------------------------------------- display

    async def get_display(
        self, limit: int | None = None, disrupted_only: bool = False, span: int = 2
    ) -> DisplayResponse:
        try:
            status = await self.get_status(disrupted_only=disrupted_only)
            status_error = None
        except TflError as exc:
            status, status_error = None, str(exc)
        selection = await self.get_selection()
        arrivals, arrivals_error = None, None
        diagrams: dict[str, LineDiagram] = {}
        station = selection.station
        if station:
            line_filter = selection.line.id if selection.line else None
            try:
                # Fetch generously so trains further down the line can be
                # placed on the diagram, then trim to what was asked for.
                arrivals = await self.get_arrivals(station, line_filter, 50)
            except TflError as exc:
                arrivals_error = str(exc)
            all_arrivals = arrivals.arrivals if arrivals else []
            if arrivals:
                arrivals.arrivals = arrivals.arrivals[: limit or self.settings.arrivals_limit]
            wanted = list(dict.fromkeys(a.line_id for a in (arrivals.arrivals if arrivals else [])))
            if not wanted and station.lines:
                wanted = [line_filter or station.lines[0].id]
            results = await asyncio.gather(
                *(self.get_diagram(station, line_id, all_arrivals, span) for line_id in wanted),
                return_exceptions=True,
            )
            for line_id, result in zip(wanted, results):
                if isinstance(result, LineDiagram):
                    diagrams[line_id] = result
                elif isinstance(result, TflError):
                    log.warning("no diagram for %s: %s", line_id, result)
                elif isinstance(result, BaseException):
                    raise result
        else:
            arrivals_error = "no station selected"
        return DisplayResponse(
            generated_at=self._now(),
            status=status,
            status_error=status_error,
            selection=selection,
            arrivals=arrivals,
            arrivals_error=arrivals_error,
            diagrams=diagrams,
        )
