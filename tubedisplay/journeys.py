"""Journeys from home: which trains to take, and when to leave."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .lines import line_colour, text_colour_for
from .models import Home, JourneyOption, JourneyPlan, JourneyStep, Line
from .names import clean_station_name
from .tfl_client import TflClient, TflNotFound

log = logging.getLogger(__name__)
LONDON = ZoneInfo("Europe/London")
MAX_OPTIONS = 3
# Problems on a line are only worth mentioning for a journey about to start.
SOON_MINUTES = 120
_POSTCODE = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?\d[A-Z]{2}")


class JourneyError(Exception):
    """No journey can be shown; the message says why, for the screen or to be spoken."""


def parse_postcode(text: str) -> str | None:
    """"n1c 4tb" -> "N1C 4TB"; None if it isn't a full postcode."""
    compact = re.sub(r"\s+", "", text).upper()
    return f"{compact[:-3]} {compact[-3:]}" if _POSTCODE.fullmatch(compact) else None


@lru_cache(maxsize=1)
def catalogue() -> list[dict]:
    """Every station: {id, name, ics, stops}. See tools/update_stations.py."""
    return json.loads((Path(__file__).parent / "stations.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _by_id() -> dict[str, dict]:
    return {i: s for s in catalogue() for i in (*s["stops"], s["id"])}


def find_station(stop_id: str) -> dict | None:
    return _by_id().get(stop_id.upper())


async def journeys_from_now(client: TflClient, origin: str, to: str, modes: list[str], now: datetime) -> dict:
    """The next journeys. TfL only looks a few hours ahead, so late at night, or on
    Christmas Day, look again from later on."""
    try:
        return await client.journeys(origin, to, modes=modes)
    except TflNotFound:
        later = now.astimezone(LONDON) + timedelta(hours=12)
        return await client.journeys(origin, to, modes=modes, depart=later)


def _day(start: datetime, now: datetime) -> str | None:
    days = (start.date() - now.date()).days
    if days <= 0:
        return None
    return "tomorrow" if days == 1 else f"{start:%A}"


def _place(point: dict) -> str:
    return clean_station_name(point.get("commonName") or "")


def _parse_step(leg: dict, final_name: str | None = None) -> JourneyStep:
    """`final_name` is what you call the place at the end of the last walk, which
    TfL gives as a street address."""
    start = datetime.fromisoformat(leg["departureTime"])
    end = datetime.fromisoformat(leg["arrivalTime"])
    step = JourneyStep(
        kind="walk",
        to=_place(leg["arrivalPoint"]),
        departs=f"{start:%H:%M}",
        arrives=f"{end:%H:%M}",
        minutes=int(leg["duration"]),
    )
    mode = leg["mode"]["id"]
    if mode == "walking":
        step.to = final_name or step.to
        return step
    route = (leg.get("routeOptions") or [{}])[0]
    line = route.get("lineIdentifier") or {}
    colour = line_colour(line.get("id") or mode, mode)
    step.kind = "train"
    step.from_ = _place(leg["departurePoint"])
    step.line_id = line.get("id") or mode
    step.line_name = {"dlr": "DLR", "tram": "Tram"}.get(mode) or line.get("name") or route.get("name") or mode.title()
    step.mode = mode
    step.colour, step.text_colour = colour, text_colour_for(colour)
    step.towards = clean_station_name((route.get("directions") or [""])[0]) or None
    # The stops after boarding, including the one to get off at.
    step.stops = len((leg.get("path") or {}).get("stopPoints") or []) or None
    return step


def parse_journey(raw: dict, name: str, now: datetime, status: dict[str, Line]) -> JourneyOption | None:
    now = now.astimezone(LONDON)
    start = datetime.fromisoformat(raw["startDateTime"]).replace(tzinfo=LONDON)
    end = datetime.fromisoformat(raw["arrivalDateTime"]).replace(tzinfo=LONDON)
    # Compared as instants: subtracting two London times ignores a clock change.
    leave_in = int((start.timestamp() - now.timestamp()) // 60)
    if leave_in < -1:
        return None
    legs = raw.get("legs") or []
    steps = [_parse_step(leg, name if i == len(legs) - 1 else None) for i, leg in enumerate(legs)]
    # Changing platforms is listed as a walk of no minutes.
    steps = [s for s in steps if s.kind == "train" or s.minutes > 0]
    trains = [s for s in steps if s.kind == "train"]
    if leave_in <= SOON_MINUTES:
        for s in trains:
            line = status.get(s.line_id or "")
            if line and line.category != "good":
                s.problem = line.status
    return JourneyOption(
        leave=f"{start:%H:%M}",
        arrive=f"{end:%H:%M}",
        day=_day(start, now),
        leave_in=max(0, leave_in),
        minutes=int(raw["duration"]),
        changes=max(0, len(trains) - 1),
        steps=steps,
    )


class JourneyPlanner:
    def __init__(self, client: TflClient, modes: list[str], now: Callable[[], datetime]) -> None:
        self.client = client
        self.modes = [*modes, "walking"]
        self._now = now

    async def plan(self, home: Home | None, to: str, name: str, status: list[Line]) -> JourneyPlan:
        """`to` is a TfL ICS code or a postcode."""
        if home is None:
            raise JourneyError("Set your home postcode on the phone page first")
        now = self._now()
        try:
            raw = await journeys_from_now(
                self.client, f"{home.lat},{home.lon}", to.replace(" ", ""), self.modes, now
            )
        except TflNotFound as exc:
            raise JourneyError(f"TfL has no journeys to {name} at the moment") from exc
        lines = {l.id: l for l in status}
        options = [o for j in raw.get("journeys") or [] if (o := parse_journey(j, name, now, lines))]
        if not options:
            raise JourneyError(f"TfL has no journeys to {name} at the moment")
        # TfL can list the same trains twice, with a different walk.
        unique: dict[tuple, JourneyOption] = {}
        for o in options:
            key = (o.day, *((s.line_id, s.departs) for s in o.steps if s.kind == "train"))
            unique.setdefault(key if len(key) > 1 else (o.day, "walk"), o)
        return JourneyPlan(name=name, options=list(unique.values())[:MAX_OPTIONS])
