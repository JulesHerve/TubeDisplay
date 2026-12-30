"""Washington: Metrorail, from WMATA's API (https://developer.wmata.com)."""

from __future__ import annotations

import asyncio
import re
from zoneinfo import ZoneInfo

from . import census
from .models import Home, Notice, SearchResult, Station, StationLine
from .provider import ApiNotFound, Call, Provider, Train, clean_text, fold, match_names, text_colour_for

_COLOURS = {
    "RD": ("Red Line", "#BF0D3E"),
    "OR": ("Orange Line", "#ED8B00"),
    "SV": ("Silver Line", "#919D9D"),
    "BL": ("Blue Line", "#009CDE"),
    "YL": ("Yellow Line", "#FFD100"),
    "GR": ("Green Line", "#00B140"),
}
LINES = {
    code: StationLine(id=code, name=name, short=code, colour=colour, text_colour=text_colour_for(colour))
    for code, (name, colour) in _COLOURS.items()
}


def line_codes(text: str | None) -> list[str]:
    """"RD; GR;" -> ["RD", "GR"]"""
    return [code for code in re.split(r"[;,\s]+", text or "") if code in LINES]


def _run(line: str, first: int, last: int) -> list[str]:
    step = 1 if last >= first else -1
    return [f"{line}{n:02}" for n in range(first, last + step, step)]


# The platforms along each line. WMATA's own path service (jPath) sends trains for
# Vienna the wrong way and leaves out most of the Blue and Orange lines.
_ROSSLYN_STADIUM = [*_run("C", 5, 1), *_run("D", 1, 8)]
_LARGO, _NEW_CARROLLTON = _run("G", 1, 5), _run("D", 9, 13)
_SILVER = [*_run("N", 12, 6), *_run("N", 4, 1), *_run("K", 5, 1), *_ROSSLYN_STADIUM]
ROUTES = {
    "RD": [[*_run("A", 15, 1), *_run("B", 1, 3), "B35", *_run("B", 4, 11)]],
    "OR": [[*_run("K", 8, 1), *_ROSSLYN_STADIUM, *_NEW_CARROLLTON]],
    "SV": [[*_SILVER, *_LARGO], [*_SILVER, *_NEW_CARROLLTON]],
    "BL": [["J03", "J02", *_run("C", 13, 6), *_ROSSLYN_STADIUM, *_LARGO]],
    "YL": [[*_run("C", 15, 7), *_run("F", 3, 1), *_run("E", 1, 10)]],
    "GR": [[*_run("F", 11, 1), *_run("E", 1, 10)]],
}
_SHORTER = {"E01": "Mt Vernon Sq"}


def is_short_for(short: str, name: str) -> bool:
    """"New Crlton" for New Carrollton: the same letters, with some left out."""
    short, letters = (re.sub(r"[^a-z0-9]", "", fold(t)) for t in (short, name))
    rest = iter(letters)
    return bool(short) and short[0] == letters[:1] and all(c in rest for c in short)


class City(Provider):
    name = "WMATA"
    city = "Washington"
    timezone = ZoneInfo("America/New_York")
    fahrenheit = True
    key_name = "WMATA_API_KEY"
    base_url = "https://api.wmata.com"
    arrivals_interval = 20  # WMATA's own refresh rate is 20 to 30 seconds
    home_hint = census.HINT
    home_service = census.NAME

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._stations: list[Station] = []
        self._codes: dict[str, str] = {}  # platform code -> name
        self._loading = asyncio.Lock()
        self._times: dict[str, dict[str, float]] = {}

    def auth(self) -> dict[str, str]:
        return {"api_key": self.key} if self.key else {}

    # -- stations --------------------------------------------------------------

    async def _all_stations(self) -> list[Station]:
        async with self._loading:
            if not self._stations:
                raw = (await self.get("/Rail.svc/json/jStations"))["Stations"]
                self._codes = {s["Code"]: s["Name"] for s in raw}
                self._stations = self._merge(raw)
        return self._stations

    @staticmethod
    def _merge(raw: list[dict]) -> list[Station]:
        """Metro Center is A01 (upper level) and C01 (lower): one station here."""
        by_code = {s["Code"]: s for s in raw}
        stations, done = [], set()
        for s in sorted(raw, key=lambda s: s["Code"]):
            if s["Code"] in done:
                continue
            parts = [s["Code"], *(c for k in ("StationTogether1", "StationTogether2") if (c := s.get(k)))]
            done.update(parts)
            served = {by_code[c].get(f"LineCode{i}") for c in parts if c in by_code for i in range(1, 5)}
            stations.append(
                Station(
                    id=s["Code"],
                    name=s["Name"],
                    lines=[line for code, line in LINES.items() if code in served],
                    stop_ids=parts,
                    lat=s.get("Lat"),
                    lon=s.get("Lon"),
                )
            )
        return stations

    async def search(self, query: str) -> list[SearchResult]:
        found = match_names(query, await self._all_stations())
        return [SearchResult(id=s.id, name=s.name, lines=[l.id for l in s.lines]) for s in found]

    async def station(self, station_id: str) -> Station:
        for s in await self._all_stations():
            if station_id.upper() in s.stop_ids:
                return s
        raise ApiNotFound(f"no station {station_id}")

    # -- departures ------------------------------------------------------------

    async def trains(self, station: Station) -> list[Train]:
        await self._all_stations()  # for their names
        raw = await self.get(f"/StationPrediction.svc/json/GetPrediction/{','.join(station.stop_ids)}")
        trains = []
        for i, t in enumerate(raw.get("Trains") or []):
            line = LINES.get(t.get("Line") or "")  # "No" and "--" are trains not in service
            minutes = (t.get("Min") or "").strip()
            if not line or not (minutes.isdigit() or minutes in ("ARR", "BRD")):
                continue
            whole = int(minutes) if minutes.isdigit() else 0
            cars = t.get("Car")
            to, destination = self._destination(line.id, t)
            trains.append(
                Train(
                    id=f"{t.get('LocationCode')}-{t.get('Group')}-{line.id}-{to}-{i}",
                    line=line,
                    destination=destination or line.name,
                    seconds=whole * 60,
                    minutes=whole,
                    word=None if minutes.isdigit() else minutes,
                    cars=cars if cars and cars.isdigit() else None,
                    data={"from": t.get("LocationCode"), "to": to},
                )
            )
        return sorted(trains, key=lambda t: (t.minutes, t.word != "BRD"))

    def _destination(self, line: str, train: dict) -> tuple[str | None, str | None]:
        """(platform code, name). WMATA often gives just an abbreviation."""
        code, text = train.get("DestinationCode"), train.get("DestinationName") or train.get("Destination")
        if not code and text:
            on_line = {c: self._codes[c] for route in ROUTES[line] for c in route if c in self._codes}
            matches = [c for c, name in on_line.items() if is_short_for(text, name)]
            ends = {route[i] for route in ROUTES[line] for i in (0, -1)}
            code = min(matches, key=lambda c: (c not in ends, len(on_line[c])), default=None)
        return code, _SHORTER.get(code) or self._codes.get(code) or text

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        """The stations between here and the destination, at the usual journey times."""
        start, end = train.data["from"], train.data["to"]
        route = next((r for r in ROUTES[train.line.id] if start in r and end in r), None)
        if not route:
            return []
        here, there = route.index(start), route.index(end)
        ahead = route[here + 1 : there + 1] if there > here else route[there:here][::-1]
        if start not in self._times:
            info = await self.get("/Rail.svc/json/jSrcStationToDstStationInfo", FromStationCode=start)
            self._times[start] = {
                i["DestinationStation"]: float(i["RailTime"]) for i in info.get("StationToStationInfos") or []
            }
        times = self._times[start]
        return [
            Call(self._codes[code], seconds + times[code] * 60, estimated=True)
            for code in ahead
            if code in times and code in self._codes
        ]

    # -- disruptions -----------------------------------------------------------

    async def notices(self) -> list[Notice]:
        raw = await self.get("/Incidents.svc/json/Incidents")
        found = []
        for incident in raw.get("Incidents") or []:
            text = clean_text(incident.get("Description"))
            if not text:
                continue
            severe = re.search(r"\b(suspend|no train service|shuttle|closed)", text, re.IGNORECASE)
            found.append(
                Notice(
                    lines=[LINES[c] for c in line_codes(incident.get("LinesAffected"))],
                    text=text,
                    category="severe" if severe else "minor",
                )
            )
        return found

    async def find_home(self, text: str) -> Home:
        return await census.find_address(text, self._transport)
