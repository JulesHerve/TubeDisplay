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
        self._paths: dict[tuple[str, str], list[dict]] = {}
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
        raw = await self.get(f"/StationPrediction.svc/json/GetPrediction/{','.join(station.stop_ids)}")
        trains = []
        for i, t in enumerate(raw.get("Trains") or []):
            line = LINES.get(t.get("Line") or "")  # "No" and "--" are trains not in service
            minutes = (t.get("Min") or "").strip()
            if not line or not (minutes.isdigit() or minutes in ("ARR", "BRD")):
                continue
            whole = int(minutes) if minutes.isdigit() else 0
            cars = t.get("Car")
            trains.append(
                Train(
                    id=f"{t.get('LocationCode')}-{t.get('Group')}-{line.id}-{t.get('DestinationCode')}-{i}",
                    line=line,
                    destination=t.get("DestinationName") or t.get("Destination") or line.name,
                    seconds=whole * 60,
                    minutes=whole,
                    word=None if minutes.isdigit() else minutes,
                    cars=cars if cars and cars.isdigit() else None,
                    data={"from": t.get("LocationCode"), "to": t.get("DestinationCode")},
                )
            )
        return sorted(trains, key=lambda t: (t.minutes, t.word != "BRD"))

    async def calls(self, train: Train, station: Station, seconds: float) -> list[Call]:
        """The stations between here and the destination, at the usual journey times."""
        start, end = train.data["from"], train.data["to"]
        if not end:  # WMATA leaves the code out for some trains
            wanted = fold(train.destination)
            end = next((s.stop_ids[0] for s in await self._all_stations() if fold(s.name) == wanted), None)
        if not start or not end:
            return []
        if (start, end) not in self._paths:
            path = await self.get("/Rail.svc/json/jPath", FromStationCode=start, ToStationCode=end)
            self._paths[start, end] = path.get("Path") or []
        if start not in self._times:
            info = await self.get("/Rail.svc/json/jSrcStationToDstStationInfo", FromStationCode=start)
            self._times[start] = {
                i["DestinationStation"]: float(i["RailTime"]) for i in info.get("StationToStationInfos") or []
            }
        times = self._times[start]
        return [
            Call(stop["StationName"], seconds + times[stop["StationCode"]] * 60, estimated=True)
            for stop in self._paths[start, end]
            if stop["StationCode"] != start and stop["StationCode"] in times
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
