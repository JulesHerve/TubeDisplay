"""What the rest of the app needs from a city: a Provider.

Everything specific to one transport system (its API, line colours, wording) is
in city.py, which defines `City`, a subclass of the Provider here. The display's
matching half is static/city.js and static/city.css.
"""

from __future__ import annotations

import html
import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .models import Home, Notice, SearchResult, Station, StationLine

log = logging.getLogger(__name__)


class ApiError(Exception):
    """The city's API could not be reached or returned an error."""


class ApiNotFound(ApiError):
    """The API doesn't know what was asked for."""


@dataclass
class Train:
    """A departure, as a provider reports it."""

    id: str
    line: StationLine
    destination: str
    seconds: float  # until it leaves, counted from when it was fetched
    minutes: int | None = None  # for systems that only give whole minutes
    word: str | None = None  # shown instead of the minutes, e.g. "ARR"
    platform: str | None = None
    direction: str | None = None  # e.g. "Outbound"
    location: str | None = None  # e.g. "At Raffles Place"
    note: str | None = None  # e.g. "Limited stops"
    cars: str | None = None
    live: bool = True  # False = from the timetable only
    data: dict = field(default_factory=dict)  # for the provider's own use


@dataclass
class Call:
    """A stop a train makes after this station."""

    name: str
    seconds: float
    estimated: bool = False


def text_colour_for(background_hex: str) -> str:
    """Black or white, whichever reads better on the given background."""
    h = background_hex.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return "#000000" if luminance > 0.179 else "#FFFFFF"


def clean_text(text: str | None) -> str:
    """Plain text on one line: no HTML, no doubled spaces."""
    text = re.sub(r"<(?:br|/p|/li|/div|/h\d)\b[^>]*>", " ", text or "", flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\s+", " ", text).strip()


def parse_time(value: str | None) -> datetime | None:
    """An ISO 8601 time; without a zone it is taken as UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00")))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fold(text: str) -> str:
    """For comparing names: no accents, case or punctuation."""
    import unicodedata

    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plain.casefold()).strip()


def match_names(query: str, stations: list[Station], limit: int = 20) -> list[Station]:
    """Stations whose name contains every word of the query, best matches first.
    If none does, those with most of its words: "Gallery Place" is "Gallery Pl"."""
    wanted = fold(query)
    words = wanted.split()

    def rank(station: Station) -> tuple:
        name = fold(station.name)
        return (name != wanted, not name.startswith(wanted), len(name))

    found = [s for s in stations if words and all(w in fold(s.name) for w in words)]
    if not found:
        shared = {s.id: sum(w in fold(s.name).split() for w in words if len(w) > 3) for s in stations}
        most = max(shared.values(), default=0)
        found = [s for s in stations if most and shared[s.id] == most]
    return sorted(found, key=rank)[:limit]


def distance_metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dy = (lat2 - lat1) * 111_320
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians(lat1))
    return math.hypot(dx, dy)


class Provider:
    # Who and where
    name = ""  # the operator, for messages: "WMATA"
    city = ""
    timezone = ZoneInfo("UTC")
    fahrenheit = False
    key_name = ""  # the .env variable the API key is in
    key_required = True
    # How often to ask. Overridden by config.yaml.
    status_interval = 60
    arrivals_interval = 30

    base_url = ""

    def __init__(self, key: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.key = key
        self._transport = transport
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=15.0,
            # No User-Agent of our own: PRIM's firewall turns away names it doesn't know.
            headers={"Accept": "application/json", **self.auth()},
            transport=transport,
        )
        self._offset = timedelta()

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- for subclasses ------------------------------------------------------

    def auth(self) -> dict[str, str]:
        """The headers that carry the API key."""
        return {}

    async def get(self, path: str, **params: Any) -> Any:
        """GET some JSON. Raises ApiError with a message fit for the screen."""
        if self.key_required and not self.key:
            raise ApiError(f"Add your {self.name} key to .env ({self.key_name})")
        try:
            response = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ApiError(f"Could not reach {self.name}: {exc.__class__.__name__}") from exc
        self._check(response)
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError(f"{self.name} sent something unreadable") from exc

    def _check(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 403 and "html" in response.headers.get("content-type", ""):
            raise ApiError(f"{self.name}'s firewall turned the request away. The key may be fine")
        if status in (401, 403):
            raise ApiError(f"{self.name} refused the API key: check {self.key_name} in .env")
        if status == 404:
            raise ApiNotFound(f"{self.name}: not found")
        if status == 429:
            raise ApiError(f"{self.name}'s request limit was reached")
        if status >= 400:
            raise ApiError(f"{self.name} returned an error (HTTP {status})")
        # A Pi has no battery clock: until it has set its time from the network,
        # go by the API server's.
        if served := response.headers.get("date"):
            try:
                self._offset = parsedate_to_datetime(served) - datetime.now(timezone.utc)
            except (ValueError, TypeError):
                pass

    def now(self) -> datetime:
        return datetime.now(timezone.utc) + self._offset

    def until(self, when: datetime) -> float:
        return (when - self.now()).total_seconds()

    # -- what the app asks for -------------------------------------------------

    def arrivals_every(self) -> int:
        """Seconds between refreshes of the departures. Override to ask less
        often when nothing runs."""
        return self.arrivals_interval

    def countdown(self, seconds: float) -> tuple[int, str | None]:
        """(minutes, word shown instead of them) for a train this far away."""
        return int(seconds // 60), None

    async def search(self, query: str) -> list[SearchResult]:
        raise NotImplementedError

    async def station(self, station_id: str) -> Station:
        """Raises ApiNotFound if there is no such station."""
        raise NotImplementedError

    async def trains(self, station: Station) -> list[Train]:
        raise NotImplementedError

    async def notices(self) -> list[Notice]:
        """Disruptions, now and planned."""
        raise NotImplementedError

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        """Where the train calls after `station`, which it leaves in `seconds`."""
        return []

    async def crowding(self, station: Station, trains: list[Train]) -> str | None:
        """How busy it is, in the display's words, or None if the city doesn't say."""
        return None

    home_hint = "Street address"  # what the phone page asks for
    home_service: str | None = None  # who looks it up, if not the operator; "" = nobody

    async def find_home(self, text: str) -> Home:
        """Raises ValueError, with a message, if it can't be found."""
        raise ValueError("Walking times aren't available for this city")

    async def walk(self, station: Station, home: Home) -> int | None:
        """Minutes on foot. Estimated: a straight line plus 30% for streets, at
        80 metres a minute."""
        if station.lat is None or station.lon is None:
            return None
        return round(distance_metres(home.lat, home.lon, station.lat, station.lon) * 1.3 / 80)
