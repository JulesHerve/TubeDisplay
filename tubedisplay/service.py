"""Caching, background polling, station resolution and the display's current selection."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .background import BackgroundCache
from .config import INPUT_ACTIONS, Settings, StationConfig
from .models import (
    Arrival,
    ArrivalsResponse,
    DisplayResponse,
    Home,
    Line,
    Notice,
    SearchResult,
    Selection,
    SettingsResponse,
    SettingsStation,
    Station,
    StationInfo,
    StationLine,
    StatusResponse,
    TrainStop,
    TrainStops,
)
from .provider import ApiError, ApiNotFound, Provider, Train
from .user_settings import SettingsStore
from .weather import WeatherClient

log = logging.getLogger(__name__)

MINUTE, HOUR, DAY = 60, 3600, 86400
PLANNED_DAYS = 7
# After a failure, wait this long. The screen asks every few seconds, and most
# of these APIs have a daily limit.
RETRY_SECONDS = 20
CATEGORY_RANK = {"good": 0, "minor": 1, "severe": 2, "closed": 3}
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


@dataclass
class _Cache:
    data: Any = None
    updated_at: datetime | None = None
    fetched_at: float = 0.0  # monotonic time of last successful fetch, 0 = never
    error: str | None = None
    retry_at: float = 0.0  # monotonic; after a failure, don't ask again before this
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Favourite:
    index: int
    config: StationConfig
    station: Station | None = None
    error: str | None = None
    permanent_error: bool = False


def coordinates(text: str) -> Home | None:
    """From "1.2931, 103.8520", as map apps copy them."""
    match = re.fullmatch(r"\s*\(?(-?\d{1,2}\.\d+)\s*[,\s]\s*(-?\d{1,3}\.\d+)\)?\s*", text)
    if not match:
        return None
    return Home(address=f"{match[1]}, {match[2]}", lat=float(match[1]), lon=float(match[2]))


class DisplayService:
    def __init__(
        self,
        settings: Settings,
        provider: Provider,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        weather: WeatherClient | None = None,
    ) -> None:
        self.settings = settings
        self.provider = provider
        self._now = clock or provider.now
        self._mono = monotonic
        self.weather = weather
        self.cache = BackgroundCache(self._mono)

        self._status = _Cache()
        self._arrivals: dict[str, _Cache] = {}
        self._stations: dict[str, Station] = {}
        self.store = SettingsStore(settings.user_file)
        saved = self.store.data.stations
        self._favourites = [
            Favourite(i, cfg) for i, cfg in enumerate(settings.stations if saved is None else saved)
        ]
        self._favourites_lock = asyncio.Lock()
        self._favourites_retry_at = 0.0

        # Current selection: either a configured favourite (by index) or an
        # ad-hoc station ID, plus an optional line filter.
        self._sel_favourite: int | None = None
        self._sel_station_id: str | None = None
        self._sel_line: str | None = None

        self._tasks: list[asyncio.Task] = []
        self._subscribers: set[asyncio.Queue] = set()

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self.load_state()
        self._tasks = [
            asyncio.create_task(self._loop(self.refresh_status, self._status_every)),
            asyncio.create_task(self._loop(self._refresh_selected_arrivals, self._arrivals_every)),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.cache.close()

    def _arrivals_every(self) -> int:
        return self.settings.arrivals_interval or self.provider.arrivals_every()

    def _status_every(self) -> int:
        return self.settings.status_interval or self.provider.status_interval

    async def _loop(self, fn: Callable[[], Any], interval: Callable[[], int]) -> None:
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep polling whatever happens
                log.exception("background refresh failed")
            await asyncio.sleep(interval())

    # ---------------------------------------------------------------- line status

    async def refresh_status(self) -> None:
        async with self._status.lock:
            try:
                notices = await self.provider.notices()
            except ApiError as exc:
                self._status.error = str(exc)
                self._status.retry_at = self._mono() + RETRY_SECONDS
                log.warning("disruptions refresh failed: %s", exc)
                return
            self._status.data = notices
            self._status.updated_at = self._now()
            self._status.fetched_at = self._mono()
            self._status.error = None

    async def _notices(self) -> list[Notice]:
        if self._status.data is None and self._mono() >= self._status.retry_at:
            await self.refresh_status()
        if self._status.data is None:
            raise ApiError(self._status.error or "service information unavailable")
        return self._status.data

    @staticmethod
    def _for_lines(notices: list[Notice], lines: list[StationLine] | None) -> list[Notice]:
        """Those about any of these lines (None = all), each text once."""
        wanted = None if lines is None else {l.id for l in lines}
        found: dict[str, Notice] = {}
        for n in notices:
            if wanted is None or not n.lines or wanted & {l.id for l in n.lines}:
                found.setdefault(n.text, n)
        return list(found.values())

    async def get_status(self, lines: list[StationLine] | None = None) -> StatusResponse:
        """What is wrong now, on these lines or on all of them."""
        now = self._now()
        current = [
            n
            for n in self._for_lines(await self._notices(), lines)
            if (n.starts is None or n.starts <= now) and (n.ends is None or n.ends > now)
        ]
        current.sort(key=lambda n: -CATEGORY_RANK.get(n.category, 1))
        return StatusResponse(
            updated_at=self._status.updated_at,
            stale=self._status.error is not None,
            error=self._status.error,
            notices=current,
        )

    def _planned(self, lines: list[StationLine]) -> list[Notice]:
        now = self._now()
        coming = [
            n
            for n in self._for_lines(self._status.data or [], lines)
            if n.starts and now < n.starts < now + timedelta(days=PLANNED_DAYS)
        ]
        return sorted(coming, key=lambda n: n.starts)

    async def get_lines(self) -> list[Line]:
        """The selected station's lines, and the worst thing wrong with each."""
        station = await self.current_station()
        lines = [Line(**l.model_dump(exclude={"code"})) for l in station.lines] if station else []
        for notice in (await self.get_status(station.lines if station else [])).notices:
            for line in lines:
                if line.id in {l.id for l in notice.lines}:
                    line.category = max(line.category, notice.category, key=lambda c: CATEGORY_RANK.get(c, 1))
        return lines

    # ------------------------------------------------------------------- stations

    async def search(self, query: str) -> list[SearchResult]:
        return await self.provider.search(query)

    async def resolve_station(self, station_id: str) -> Station:
        key = station_id.upper()
        if key in self._stations:
            return self._stations[key]
        try:
            station = await self.provider.station(station_id)
        except ApiNotFound as exc:
            raise StationNotFound(f"no station with ID '{station_id}'") from exc
        self._stations[key] = station
        self._stations[station.id.upper()] = station
        return station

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
            if self._mono() < self._favourites_retry_at:
                return
            for fav in self._favourites:
                if fav.station or fav.permanent_error:
                    continue
                try:
                    fav.station = await self._resolve_favourite(fav.config)
                    fav.error = None
                except StationNotFound as exc:
                    fav.error, fav.permanent_error = str(exc), True
                    log.error("config station #%d: %s", fav.index, exc)
                except ApiError as exc:  # transient; retried on the next call
                    fav.error = str(exc)
                    self._favourites_retry_at = self._mono() + RETRY_SECONDS
                    log.warning("could not resolve config station #%d yet: %s", fav.index, exc)

    async def favourites(self) -> list[Favourite]:
        await self.ensure_favourites()
        return list(self._favourites)

    def _resolved_favourites(self) -> list[Favourite]:
        return [f for f in self._favourites if f.station]

    # ------------------------------------------------------------------- arrivals

    def _is_fresh(self, cache: _Cache) -> bool:
        return cache.fetched_at > 0 and self._mono() - cache.fetched_at < self._arrivals_every() - 1

    async def _fetch_arrivals(self, station: Station) -> _Cache:
        cache = self._arrivals.setdefault(station.id, _Cache())
        async with cache.lock:
            if self._is_fresh(cache) or self._mono() < cache.retry_at:
                return cache
            try:
                trains = await self.provider.trains(station)
            except ApiError as exc:
                cache.error = str(exc)
                cache.retry_at = self._mono() + RETRY_SECONDS
                log.warning("departures refresh for %s failed: %s", station.name, cache.error)
                return cache
            cache.data = sorted(trains, key=lambda t: t.seconds)
            cache.updated_at = self._now()
            cache.fetched_at = self._mono()
            cache.error = None
            return cache

    def _seconds_left(self, train: Train, cache: _Cache) -> float:
        # Counted on a monotonic clock, so it stays right even if the wall clock
        # is changed under us (e.g. when a Raspberry Pi first gets the time).
        return train.seconds - (self._mono() - cache.fetched_at)

    async def get_arrivals(
        self, station: Station, line: str | None = None, limit: int | None = None
    ) -> ArrivalsResponse:
        served = {l.id for l in station.lines}
        if line is not None and line not in served:
            raise InvalidLine(f"{station.name} is not served by line '{line}'")
        full = self._stations.get(station.id.upper())
        if line is not None:
            allowed = {line}
        elif full and len(full.lines) > len(station.lines):
            allowed = served  # only some lines were chosen for this station
        else:
            allowed = None
        cache = self._arrivals.get(station.id)
        if cache is None or not self._is_fresh(cache):
            cache = await self._fetch_arrivals(station)
        if cache.data is None:
            raise ApiError(cache.error or "departures unavailable")

        limit = limit or self.settings.arrivals_limit
        arrivals: list[Arrival] = []
        for t in cache.data:  # soonest first
            if len(arrivals) == limit:
                break
            left = self._seconds_left(t, cache)
            if (allowed and t.line.id not in allowed) or left < -_DEPARTED_GRACE.total_seconds():
                continue
            seconds = max(0, int(left))
            if t.minutes is not None or t.word:
                # Given as text or whole minutes, which hold until the next refresh
                # (or count down if that doesn't come).
                minutes = max(0, (t.minutes or 0) - int((t.seconds - left) // 60))
                word = t.word
            else:
                minutes, word = self.provider.countdown(seconds)
            arrivals.append(
                Arrival(
                    id=t.id,
                    line_id=t.line.id,
                    line_name=t.line.name,
                    short=t.line.short,
                    colour=t.line.colour,
                    text_colour=t.line.text_colour,
                    destination=t.destination,
                    platform=t.platform,
                    direction=t.direction,
                    location=t.location,
                    note=t.note,
                    cars=t.cars,
                    live=t.live,
                    seconds=seconds,
                    minutes=minutes,
                    word=word,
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
        for t in (cache.data if cache else None) or []:
            if t.id != train_id:
                continue
            left = max(0.0, self._seconds_left(t, cache))
            calls = await self.provider.calls(t, station, left)
            now = self._now().astimezone(self.provider.timezone)
            return TrainStops(
                line_name=t.line.name,
                colour=t.line.colour,
                text_colour=t.line.text_colour,
                destination=t.destination,
                stops=[
                    TrainStop(
                        name=c.name,
                        time=f"{now + timedelta(seconds=c.seconds):%H:%M}",
                        minutes=max(0, int(c.seconds // 60)),
                        estimated=c.estimated,
                    )
                    for c in calls
                ],
            )
        raise TrainNotFound("that train is no longer on the board")

    # --------------------------------------------------- walk, crowding, weather

    def _walk_args(self, station: Station, home: Home) -> tuple:
        async def fetch() -> int | None:
            return await self.provider.walk(station, home)

        return ("walking time", home.lat, home.lon, station.id), 7 * DAY, fetch

    def info(self, station: Station, line: StationLine | None) -> StationInfo:
        """What has been loaded so far; never waits for the network."""

        async def crowding() -> str | None:
            cache = self._arrivals.get(station.id)
            return await self.provider.crowding(station, (cache.data if cache else None) or [])

        weather = None
        place = self.home or station
        if self.weather and place.lat is not None and place.lon is not None:
            lat, lon = round(place.lat, 2), round(place.lon, 2)
            weather = self.cache.get(
                ("weather", lat, lon), 15 * MINUTE, lambda: self.weather.forecast(lat, lon), keep=2 * HOUR
            )
        return StationInfo(
            walk_minutes=self.cache.get(*self._walk_args(station, self.home)) if self.home else None,
            crowding=self.cache.get(("crowding", station.id), 2 * MINUTE, crowding, keep=15 * MINUTE),
            weather=weather,
            planned=self._planned([line] if line else station.lines),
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
                    return None  # not resolvable right now (API down); keep the choice
        elif self._sel_station_id:
            try:
                return await self.resolve_station(self._sel_station_id)
            except StationNotFound:
                self._sel_station_id = None
            except ApiError as exc:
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

    async def set_home(self, address: str) -> None:
        try:
            home = coordinates(address) or await self.provider.find_home(address.strip())
        except ApiNotFound as exc:
            raise ValueError("That address wasn't found") from exc
        self.store.data.home = home
        self.store.save()
        # Have the walks ready for the reply, unless the API is being slow.
        walks = [
            self.cache.wait(*self._walk_args(f.station, home)) for f in await self.favourites() if f.station
        ]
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
                    walk_minutes=self.cache.get(*self._walk_args(f.station, self.home))
                    if f.station and self.home
                    else None,
                    error=f.error,
                )
            )
        return SettingsResponse(
            home=self.home.address if self.home else None,
            home_hint=self.provider.home_hint,
            home_service=self.provider.name if self.provider.home_service is None else self.provider.home_service,
            city=self.provider.city,
            operator=self.provider.name,
            stations=stations,
        )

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

    async def get_display(self, limit: int | None = None) -> DisplayResponse:
        """Everything the screen shows, in one payload."""
        selection = await self.get_selection()
        station, line = selection.station, selection.line
        try:
            status = await self.get_status(([line] if line else station.lines) if station else None)
            status_error = None
        except ApiError as exc:
            status, status_error = None, str(exc)
        arrivals, arrivals_error = None, None
        if station:
            try:
                arrivals = await self.get_arrivals(station, line.id if line else None, limit)
            except ApiError as exc:
                arrivals_error = str(exc)
        else:
            errors = [f.error for f in self._favourites if f.error]
            arrivals_error = errors[0] if errors else "no station selected"
        return DisplayResponse(
            generated_at=self._now(),
            status=status,
            status_error=status_error,
            selection=selection,
            arrivals=arrivals,
            arrivals_error=arrivals_error,
            info=self.info(station, line) if station else StationInfo(),
        )
