"""Singapore's train timetable (GTFS), kept in a small database, and the live
changes to it (GTFS-Realtime).

The timetable is far too big to hold in a Pi's memory, so it is imported into
SQLite once, and again only when LTA changes it. How LTA names its stops, trips
and routes doesn't matter here: a stop is matched to its station by name or code,
and a trip to its line by the stations it calls at.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

from .provider import fold
from .stations import STATIONS

log = logging.getLogger(__name__)

SINGAPORE = ZoneInfo("Asia/Singapore")
VERSION = "1"  # of the tables below; change it to import again
CODE = re.compile(r"(?<![A-Z])(?:(?:NS|EW|CG|NE|CC|DT|TE|BP|SE|SW|PE|PW)\d{1,2}|STC|PTC)(?!\d)")
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

_TABLES = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE stations (id TEXT PRIMARY KEY, name TEXT, chinese TEXT, codes TEXT, lat REAL, lon REAL);
CREATE TABLE stops (id TEXT PRIMARY KEY, station TEXT, platform TEXT) WITHOUT ROWID;
CREATE TABLE trips (n INTEGER PRIMARY KEY, id TEXT, service TEXT, line TEXT, headsign TEXT,
                    first INTEGER, last_seq INTEGER, destination TEXT, frequent INTEGER DEFAULT 0);
CREATE TABLE times (trip INTEGER, seq INTEGER, stop TEXT, station TEXT, arrives INTEGER, leaves INTEGER,
                    PRIMARY KEY (trip, seq)) WITHOUT ROWID;
CREATE TABLE services (id TEXT, days TEXT, first TEXT, last TEXT);
CREATE TABLE exceptions (service TEXT, day TEXT, added INTEGER);
CREATE TABLE frequencies (trip INTEGER, first INTEGER, last INTEGER, every INTEGER);
"""


@dataclass
class Stop:
    """One call of a trip, in seconds since midnight of its service day."""

    seq: int
    stop: str
    station: str
    arrives: float
    leaves: float
    skipped: bool = False


@dataclass
class Departure:
    """A trip leaving a station."""

    trip: int  # row in trips; -1 = not in the timetable
    id: str
    line: str
    destination: str  # station ID
    headsign: str
    seq: int
    midnight: datetime  # of the service day
    shift: int  # seconds later than its stop times say (trips that repeat)
    leaves: float
    stop: str
    platform: str | None = None
    live: bool = False
    stops: list[Stop] = field(default_factory=list)  # filled in for live trips


def seconds(text: str | None) -> int | None:
    """"25:10:00" is ten past one the next morning."""
    match = re.fullmatch(r"\s*(\d+):(\d\d):(\d\d)\s*", text or "")
    return int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3]) if match else None


def _plain(name: str) -> str:
    """"CITY HALL MRT STATION (NS25/EW13)" and "City Hall Platform A" → "city hall"."""
    name = re.sub(r"\(.*?\)", " ", name)
    name = re.sub(r"\b(mrt|lrt|station|stn|platform|plt|plat)\b.*$", " ", name, flags=re.IGNORECASE)
    return fold(CODE.sub(" ", name))


_BY_NAME = {fold(name): codes[0] for codes, name, _ in STATIONS}
_BY_CODE = {code: codes[0] for codes, _, _ in STATIONS for code in codes}


def station_of(*texts: str | None) -> str | None:
    """The station that a stop's name, code or ID is about."""
    for text in texts:
        if text and (found := _BY_NAME.get(_plain(text))):
            return found
    for text in texts:
        for code in CODE.findall((text or "").upper()):
            if code in _BY_CODE:
                return _BY_CODE[code]
    return None


# ------------------------------------------------------------------- importing


def _rows(archive: zipfile.ZipFile, name: str) -> Iterator[dict]:
    inside = next((n for n in archive.namelist() if n.rsplit("/", 1)[-1] == name), None)
    if inside is None:
        return
    with archive.open(inside) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig", newline=""), skipinitialspace=True)


def build(zipped: bytes, path: Path, digest: str) -> None:
    """Import a GTFS zip. The old timetable stays in use until this is done."""
    new = path.with_suffix(".tmp")
    new.unlink(missing_ok=True)
    with zipfile.ZipFile(io.BytesIO(zipped)) as archive, closing(sqlite3.connect(new)) as db:
        db.execute("PRAGMA journal_mode = OFF")
        db.execute("PRAGMA synchronous = OFF")
        db.executescript(_TABLES)
        _import_stops(db, archive)
        _import_trips(db, archive)
        db.executemany(
            "INSERT INTO services VALUES (?, ?, ?, ?)",
            (
                (r["service_id"], "".join(r[d].strip() for d in _DAYS), r["start_date"], r["end_date"])
                for r in _rows(archive, "calendar.txt")
            ),
        )
        db.executemany(
            "INSERT INTO exceptions VALUES (?, ?, ?)",
            (
                (r["service_id"], r["date"], r["exception_type"].strip() == "1")
                for r in _rows(archive, "calendar_dates.txt")
            ),
        )
        db.executemany("INSERT INTO meta VALUES (?, ?)", [("version", VERSION), ("digest", digest)])
        if not db.execute("SELECT 1 FROM times LIMIT 1").fetchone():
            raise ValueError("no stop times")
        db.commit()
    os.replace(new, path)


def _import_stops(db: sqlite3.Connection, archive: zipfile.ZipFile) -> None:
    rows = {r["stop_id"]: r for r in _rows(archive, "stops.txt")}
    places: dict[str, list[tuple[float, float]]] = {}
    unknown: dict[str, tuple[str, list[str]]] = {}
    for id, r in rows.items():
        parent = rows.get(r.get("parent_station") or "") or {}
        texts = (r.get("stop_name"), parent.get("stop_name"), r.get("stop_code"), parent.get("stop_code"), id)
        station = station_of(*texts)
        if station is None:
            # Newer than our table: use its own name, and codes if it has any.
            name = parent.get("stop_name") or r.get("stop_name") or id
            codes = sorted({c for t in texts for c in CODE.findall((t or "").upper())})
            station = codes[0] if codes else parent.get("stop_id") or id
            unknown[station] = (name, codes)
            log.info("station not in stations.py: %s", name)
        platform = (r.get("platform_code") or "").strip()
        if not platform and (match := re.search(r"\bplat(?:form)?\s+(\w)\b", r.get("stop_name") or "", re.I)):
            platform = match[1].upper()
        db.execute("INSERT INTO stops VALUES (?, ?, ?)", (id, station, platform or None))
        try:
            places.setdefault(station, []).append((float(r["stop_lat"]), float(r["stop_lon"])))
        except (KeyError, TypeError, ValueError):
            pass
    known = [(codes[0], name, chinese, codes) for codes, name, chinese in STATIONS]
    for id, name, chinese, codes in known + [(s, n, None, c) for s, (n, c) in unknown.items()]:
        if found := places.get(id):
            lat, lon = (sum(axis) / len(found) for axis in zip(*found))
            db.execute("INSERT INTO stations VALUES (?, ?, ?, ?, ?, ?)", (id, name, chinese, " ".join(codes), lat, lon))


def _import_trips(db: sqlite3.Connection, archive: zipfile.ZipFile) -> None:
    numbers = {}
    for n, r in enumerate(_rows(archive, "trips.txt")):
        numbers[r["trip_id"]] = n
        db.execute(
            "INSERT INTO trips (n, id, service, headsign) VALUES (?, ?, ?, ?)",
            (n, r["trip_id"], r["service_id"], r.get("trip_headsign") or ""),
        )
    stations = dict(db.execute("SELECT id, station FROM stops"))
    db.executemany(
        "INSERT OR REPLACE INTO times VALUES (?, ?, ?, ?, ?, ?)",
        (
            (numbers[r["trip_id"]], int(r["stop_sequence"]), r["stop_id"], stations.get(r["stop_id"]),
             seconds(r.get("arrival_time")), seconds(r.get("departure_time")))
            for r in _rows(archive, "stop_times.txt")
            if r["trip_id"] in numbers
        ),
    )  # fmt: skip
    # Times may be given only at some stops: space the rest evenly between.
    gaps = [n for (n,) in db.execute("SELECT DISTINCT trip FROM times WHERE arrives IS NULL OR leaves IS NULL")]
    for n in gaps:
        calls = list(db.execute("SELECT seq, arrives, leaves FROM times WHERE trip = ? ORDER BY seq", (n,)))
        timed = [(i, a if a is not None else d, d if d is not None else a) for i, (_, a, d) in enumerate(calls)
                 if a is not None or d is not None]  # fmt: skip
        for i, (seq, a, d) in enumerate(calls):
            before = [t for t in timed if t[0] <= i]
            after = [t for t in timed if t[0] >= i]
            if not before or not after:
                continue
            (i0, a0, d0), (i1, a1, _) = before[-1], after[0]
            if i0 == i1:
                values = (a0, d0)
            else:
                at = round(d0 + (a1 - d0) * (i - i0) / (i1 - i0))
                values = (at, at)
            db.execute("UPDATE times SET arrives = ?, leaves = ? WHERE trip = ? AND seq = ?", (*values, n, seq))
    db.execute("DELETE FROM times WHERE arrives IS NULL OR leaves IS NULL")
    db.execute("CREATE INDEX by_station ON times (station, leaves)")

    codes = {id: text.split() for id, text in db.execute("SELECT id, codes FROM stations")}
    found, calls = [], []
    last = None
    for row in db.execute("SELECT trip, seq, station, leaves FROM times ORDER BY trip, seq"):
        if row[0] != last and calls:
            found.append(_summary(calls, codes))
            calls = []
        last = row[0]
        calls.append(row)
    if calls:
        found.append(_summary(calls, codes))
    db.executemany("UPDATE trips SET line = ?, first = ?, last_seq = ?, destination = ? WHERE n = ?", found)
    for r in _rows(archive, "frequencies.txt"):
        first, end, every = seconds(r["start_time"]), seconds(r["end_time"]), int(r["headway_secs"])
        if r["trip_id"] in numbers and first is not None and end is not None and every > 0:
            db.execute("INSERT INTO frequencies VALUES (?, ?, ?, ?)", (numbers[r["trip_id"]], first, end, every))
    db.execute("UPDATE trips SET frequent = 1 WHERE n IN (SELECT trip FROM frequencies)")


def line_for(stations: list[str | None], codes: dict[str, list[str]]) -> str:
    """The line (as the letters of its codes) most of these stations are on."""
    votes = Counter(
        {"STC": "SE", "SW": "SE", "PTC": "PE", "PW": "PE"}.get(prefix, prefix)
        for s in stations
        for prefix in {re.sub(r"\d", "", c) for c in codes.get(s or "", [])}
    )
    return votes.most_common(1)[0][0] if votes else ""


def _summary(calls: list[tuple], codes: dict[str, list[str]]) -> tuple:
    return line_for([c[2] for c in calls], codes), calls[0][3], calls[-1][1], calls[-1][2], calls[0][0]


# --------------------------------------------------------------------- reading


class Timetable:
    """Reads the database. Each call opens it afresh, so it can be used from
    any thread and never holds an old one open."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _open(self) -> closing:
        return closing(sqlite3.connect(f"file:{self.path.absolute()}?mode=ro", uri=True))

    def digest(self) -> str | None:
        """Which download this is, or None if there is no usable timetable."""
        if not self.path.exists():
            return None
        try:
            with self._open() as db:
                meta = dict(db.execute("SELECT key, value FROM meta"))
        except sqlite3.Error:
            return None
        return meta.get("digest") if meta.get("version") == VERSION else None

    def stations(self) -> list[tuple[str, str, str | None, list[str], float, float]]:
        with self._open() as db:
            rows = list(db.execute("SELECT id, name, chinese, codes, lat, lon FROM stations"))
        return [(id, name, zh, codes.split(), lat, lon) for id, name, zh, codes, lat, lon in rows]

    @staticmethod
    def _services(db: sqlite3.Connection, day: date) -> list[str]:
        """The services that run on this day."""
        text = f"{day:%Y%m%d}"
        running = {
            id for id, days, first, last in db.execute("SELECT * FROM services")
            if first <= text <= last and days[day.weekday()] == "1"
        }  # fmt: skip
        for id, added in db.execute("SELECT service, added FROM exceptions WHERE day = ?", (text,)):
            (running.add if added else running.discard)(id)
        return sorted(running)

    def departures(self, station: str, now: datetime, back: int, ahead: int) -> list[Departure]:
        """Trains timetabled to leave from `back` seconds ago to `ahead` seconds on."""
        today = now.astimezone(SINGAPORE).date()
        found = []
        with self._open() as db:
            platforms = dict(db.execute("SELECT id, platform FROM stops WHERE station = ?", (station,)))
            # Yesterday's service runs on past midnight.
            for day in (today - timedelta(days=1), today):
                services = self._services(db, day)
                if not services:
                    continue
                midnight = datetime.combine(day, time(), SINGAPORE)
                at = (now - midnight).total_seconds()
                select = f"""SELECT t.n, t.id, t.line, t.destination, t.headsign, t.first, s.seq, s.leaves, s.stop
                             FROM times s JOIN trips t ON t.n = s.trip
                             WHERE s.station = ? AND s.seq < t.last_seq
                             AND t.service IN ({",".join("?" * len(services))})"""
                for n, id, line, dest, sign, first, seq, leaves, stop in db.execute(
                    select + " AND t.frequent = 0 AND s.leaves BETWEEN ? AND ?",
                    (station, *services, at - back, at + ahead),
                ):
                    found.append(Departure(n, id, line, dest, sign, seq, midnight, 0, leaves, stop, platforms[stop]))
                for n, id, line, dest, sign, first, seq, leaves, stop in list(
                    db.execute(select + " AND t.frequent = 1", (station, *services))
                ):
                    for start, end, every in db.execute(
                        "SELECT first, last, every FROM frequencies WHERE trip = ?", (n,)
                    ):
                        for shift in range(start - first, end - first, every):
                            if at - back <= leaves + shift <= at + ahead:
                                found.append(Departure(n, id, line, dest, sign, seq, midnight, shift,
                                                       leaves + shift, stop, platforms[stop]))  # fmt: skip
        return found

    def calls(self, trip: int, shift: int = 0) -> list[Stop]:
        with self._open() as db:
            rows = db.execute(
                "SELECT seq, stop, station, arrives, leaves FROM times WHERE trip = ? ORDER BY seq", (trip,)
            )
            return [Stop(seq, stop, station, a + shift, d + shift) for seq, stop, station, a, d in rows]

    def stops(self) -> dict[str, tuple[str, str | None]]:
        """Stop ID → (station, platform)."""
        with self._open() as db:
            return {id: (station, platform) for id, station, platform in db.execute("SELECT * FROM stops")}


# ---------------------------------------------------------------- live changes


def read_updates(raw: bytes) -> dict[str, list]:
    """Trip ID → its TripUpdates (one per start time or day)."""
    from google.transit import gtfs_realtime_pb2

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(raw)
    found: dict[str, list] = {}
    for entity in feed.entity:
        if entity.HasField("trip_update") and not entity.is_deleted:
            found.setdefault(entity.trip_update.trip.trip_id, []).append(entity.trip_update)
    return found


CANCELLED, ADDED = {3, 7}, {1, 8}  # ScheduleRelationship: CANCELED, DELETED; ADDED, NEW
SKIPPED = 1


def update_for(departure: Departure, updates: dict[str, list]):
    """The one about this run of the trip, or None."""
    for update in updates.get(departure.id, []):
        trip = update.trip
        if trip.start_date and trip.start_date != f"{departure.midnight:%Y%m%d}":
            continue
        if departure.shift and seconds(trip.start_time) is not None:
            if abs(seconds(trip.start_time) - departure.stops[0].leaves) > 30:
                continue
        return update
    return None


def apply(update, stops: list[Stop], midnight: datetime) -> None:
    """Move a trip's stop times to match a live update. As GTFS-Realtime says, a
    delay carries on down the line until the next stop that has one of its own."""
    start = midnight.timestamp()
    changes = {}
    for change in update.stop_time_update:
        if change.HasField("stop_sequence"):
            changes[change.stop_sequence] = change
        elif match := next((s for s in stops if s.stop == change.stop_id and s.seq not in changes), None):
            changes[match.seq] = change
    delay = update.delay if update.HasField("delay") else 0
    for stop in stops:
        change = changes.get(stop.seq)
        arrives, leaves = stop.arrives + delay, stop.leaves + delay
        if change is not None:
            stop.skipped = change.schedule_relationship == SKIPPED
            for name in ("arrival", "departure"):
                if not change.HasField(name):
                    continue
                event = getattr(change, name)
                planned = stop.arrives if name == "arrival" else stop.leaves
                delay = event.time - start - planned if event.time else event.delay
                if name == "arrival":
                    arrives = planned + delay
                leaves = stop.leaves + delay
            leaves = max(arrives, leaves)
        stop.arrives, stop.leaves = arrives, leaves
