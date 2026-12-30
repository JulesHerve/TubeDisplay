"""Paris: the Métro, from Île-de-France Mobilités' PRIM APIs.

PRIM allows about 1,000 departure requests a day per key, so this asks every 90
seconds and lets the countdowns run in between.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import ApiNotFound, Call, Provider, Train, clean_text, fold, match_names, parse_time

PARIS = ZoneInfo("Europe/Paris")

_LINES = [  # number, PRIM's ID, colour, text colour
    ("1", "C01371", "#FFCD00", "#000000"),
    ("2", "C01372", "#003CA6", "#FFFFFF"),
    ("3", "C01373", "#837902", "#FFFFFF"),
    ("3B", "C01386", "#6EC4E8", "#000000"),
    ("4", "C01374", "#CF009E", "#FFFFFF"),
    ("5", "C01375", "#FF7E2E", "#000000"),
    ("6", "C01376", "#6ECA97", "#000000"),
    ("7", "C01377", "#FA9ABA", "#000000"),
    ("7B", "C01387", "#6ECA97", "#000000"),
    ("8", "C01378", "#E19BDF", "#000000"),
    ("9", "C01379", "#B6BD00", "#000000"),
    ("10", "C01380", "#C9910D", "#000000"),
    ("11", "C01381", "#704B1C", "#FFFFFF"),
    ("12", "C01382", "#007852", "#FFFFFF"),
    ("13", "C01383", "#6EC4E8", "#000000"),
    ("14", "C01384", "#62259D", "#FFFFFF"),
]
LINES = {
    number: StationLine(id=number, name=f"Ligne {number}", short=number, colour=colour, text_colour=text)
    for number, _, colour, text in _LINES
}
_CODES = {code: number for number, code, _, _ in _LINES}
_REFS = {number: f"line:IDFM:{code}" for code, number in _CODES.items()}


def line_of(ref: str | None) -> StationLine | None:
    """From "STIF:Line::C01374:" or "line:IDFM:C01374"."""
    match = re.search(r"C\d{5}", ref or "")
    return LINES.get(_CODES.get(match.group(), "")) if match else None


def value(field: object) -> str:
    """SIRI wraps texts as {"value": …}, often in a list."""
    if isinstance(field, list):
        field = field[0] if field else None
    if isinstance(field, dict):
        field = field.get("value")
    return clean_text(field if isinstance(field, str) else "")


def local_time(text: str | None) -> datetime | None:
    """"20260112T053000", in Paris time."""
    try:
        return datetime.strptime(text or "", "%Y%m%dT%H%M%S").replace(tzinfo=PARIS)
    except ValueError:
        return None


LONG_MESSAGE = 260


class City(Provider):
    name = "PRIM"
    city = "Paris"
    timezone = PARIS
    key_name = "PRIM_API_KEY"
    base_url = "https://prim.iledefrance-mobilites.fr/marketplace"
    arrivals_interval = 90
    status_interval = 300
    home_hint = "Adresse, ville"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._stations: dict[str, Station] = {}
        self._loading = asyncio.Lock()

    def auth(self) -> dict[str, str]:
        return {"apikey": self.key} if self.key else {}

    def arrivals_every(self) -> int:
        # The métro is closed: save requests.
        return 900 if 2 <= self.now().astimezone(PARIS).hour < 5 else self.arrivals_interval

    # -- stations --------------------------------------------------------------

    async def _load(self) -> dict[str, Station]:
        async with self._loading:
            if not self._stations:
                found: dict[str, Station] = {}
                for number, ref in _REFS.items():  # one at a time: PRIM allows 5 a second
                    raw = await self.get(f"/v2/navitia/lines/{ref}/stop_areas", count=100)
                    for area in raw.get("stop_areas") or []:
                        coord = area.get("coord") or {}
                        station = found.setdefault(
                            area["id"],
                            Station(
                                id=area["id"].rsplit(":", 1)[-1],
                                name=area["name"],
                                lines=[],
                                stop_ids=[area["id"]],
                                lat=float(coord["lat"]) if coord else None,
                                lon=float(coord["lon"]) if coord else None,
                            ),
                        )
                        station.lines.append(LINES[number])
                self._stations = {s.id: s for s in found.values()}
        return self._stations

    async def search(self, query: str) -> list[SearchResult]:
        found = match_names(query, list((await self._load()).values()))
        return [SearchResult(id=s.id, name=s.name, lines=[l.id for l in s.lines]) for s in found]

    async def station(self, station_id: str) -> Station:
        station = (await self._load()).get(station_id.rsplit(":", 1)[-1])
        if not station:
            raise ApiNotFound(f"no station {station_id}")
        return station

    # -- departures ------------------------------------------------------------

    async def trains(self, station: Station) -> list[Train]:
        raw = await self.get("/stop-monitoring", MonitoringRef=f"STIF:StopArea:SP:{station.id}:")
        deliveries = raw["Siri"]["ServiceDelivery"].get("StopMonitoringDelivery") or []
        trains = []
        for visit in (v for d in deliveries for v in d.get("MonitoredStopVisit") or []):
            journey = visit.get("MonitoredVehicleJourney") or {}
            call = journey.get("MonitoredCall") or {}
            line = line_of(value(journey.get("LineRef")))
            when = parse_time(call.get("ExpectedDepartureTime") or call.get("ExpectedArrivalTime"))
            destination = value(call.get("DestinationDisplay")) or value(journey.get("DestinationName"))
            if not line or not when or not destination or call.get("DepartureStatus") == "cancelled":
                continue
            if fold(destination) == fold(station.name):
                continue  # it ends here
            seconds = self.until(when)
            if seconds < -30:
                continue
            platform = value(call.get("ArrivalPlatformName")) or value(call.get("DeparturePlatformName"))
            trains.append(
                Train(
                    id=visit.get("ItemIdentifier") or f"{line.id}-{destination}-{when:%H%M%S}",
                    line=line,
                    destination=destination.title() if destination.isupper() else destination,
                    seconds=max(0.0, seconds),
                    platform=(platform if len(platform) <= 3 else "") or None,
                    location="À quai" if call.get("VehicleAtStop") else None,
                )
            )
        return sorted(trains, key=lambda t: t.seconds)

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        """The timetabled stops to the destination, moved to match this train."""
        wanted = fold(train.destination)
        there = next(
            (s for s in (await self._load()).values() if train.line in s.lines and fold(s.name) == wanted), None
        )
        if not there:
            return []
        raw = await self.get(
            "/v2/navitia/journeys",
            **{
                "from": station.stop_ids[0],
                "to": there.stop_ids[0],
                "allowed_id[]": _REFS[train.line.id],
                "max_nb_transfers": 0,
                "datetime": f"{self.now().astimezone(PARIS):%Y%m%dT%H%M%S}",
            },
        )
        for journey in raw.get("journeys") or []:
            for section in journey.get("sections") or []:
                stops = section.get("stop_date_times") or []
                if section.get("type") != "public_transport" or len(stops) < 2:
                    continue
                start = local_time(stops[0].get("departure_date_time"))
                return [
                    Call(s["stop_point"]["name"], seconds + (at - start).total_seconds(), estimated=True)
                    for s in stops[1:]
                    if start and (at := local_time(s.get("arrival_date_time")))
                ]
        return []

    # -- disruptions -----------------------------------------------------------

    async def notices(self) -> list[Notice]:
        raw = await self.get("/disruptions_bulk/disruptions/v2")
        lines: dict[str, list[StationLine]] = {}
        for entry in raw.get("lines") or []:
            if line := line_of(entry.get("id")):
                for thing in entry.get("impactedObjects") or []:
                    for id in thing.get("disruptionIds") or []:
                        about = lines.setdefault(id, [])
                        if line not in about:
                            about.append(line)
        found = []
        for d in raw.get("disruptions") or []:
            about = lines.get(d.get("id"))
            # "INFORMATION" is lifts, events and the like.
            if not about or d.get("severity") not in ("BLOQUANTE", "PERTURBEE"):
                continue
            title, message = clean_text(d.get("title")), clean_text(d.get("message"))
            # The title doesn't say where or when ("Arrêt non desservi"); the message does.
            text = message if message and len(message) <= LONG_MESSAGE else title
            if not text or not (period := self._period(d.get("applicationPeriods") or [])):
                continue
            if not re.search(rf"\b(ligne|m[ée]tro)\s+{about[0].id}\b", text, re.IGNORECASE):
                text = f"{about[0].name} : {text}"
            found.append(
                Notice(
                    lines=about,
                    text=text,
                    # "BLOQUANTE" is also said of a single closed station.
                    category="severe" if d["severity"] == "BLOQUANTE" and "desservi" not in (title or "") else "minor",
                    starts=period[0],
                    ends=period[1],
                )
            )
        return found

    def _period(self, periods: list[dict]) -> tuple[datetime, datetime | None] | None:
        """The one in effect now, or else the next."""
        now, left = self.now(), []
        for p in periods:
            start, end = local_time(p.get("begin")), local_time(p.get("end"))
            if start and (end is None or end > now):
                left.append((start, end))
        return min(left, key=lambda p: p[0], default=None)

    async def find_home(self, text: str) -> Home:
        raw = await self.get("/v2/navitia/places", **{"q": text, "type[]": "address", "count": 1})
        for place in raw.get("places") or []:
            coord = (place.get("address") or {}).get("coord")
            if coord:
                return Home(address=place["name"], lat=float(coord["lat"]), lon=float(coord["lon"]))
        raise ValueError("That address wasn't found. Try it like: 12 rue de Rivoli, Paris")
