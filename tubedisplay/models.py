"""Response models for the JSON API. These are the contract a display consumes."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class StationLine(BaseModel):
    id: str
    name: str
    short: str  # what goes in its badge: "RD", "4", "T4"
    colour: str
    text_colour: str
    code: str | None = None  # the station's own code on this line, e.g. "NS25"


class Line(BaseModel):
    """A line and how it is running."""

    id: str
    name: str
    short: str
    colour: str
    text_colour: str
    category: str = "good"  # good | minor | severe | closed


class Notice(BaseModel):
    """A disruption, or one that is coming."""

    lines: list[StationLine]
    text: str
    category: str = "minor"
    starts: datetime | None = None
    ends: datetime | None = None


class StatusResponse(BaseModel):
    updated_at: datetime | None
    stale: bool
    error: str | None = None
    notices: list[Notice]  # in effect now


class Station(BaseModel):
    id: str
    name: str
    name_local: str | None = None  # in the other language on the signs
    lines: list[StationLine]
    stop_ids: list[str] = []  # the API's own IDs for its parts
    lat: float | None = None
    lon: float | None = None


class SearchResult(BaseModel):
    id: str
    name: str
    lines: list[str] = []


class Arrival(BaseModel):
    id: str  # for /api/trains/{id}/stops
    line_id: str
    line_name: str
    short: str
    colour: str
    text_colour: str
    destination: str
    platform: str | None = None
    direction: str | None = None
    location: str | None = None
    note: str | None = None
    cars: str | None = None
    live: bool = True  # False = from the timetable only
    seconds: int
    minutes: int
    word: str | None = None  # shown instead of the minutes, e.g. "ARR"


class ArrivalsResponse(BaseModel):
    station: Station
    line: str | None  # active line filter, None = all lines
    updated_at: datetime | None
    stale: bool
    error: str | None = None
    arrivals: list[Arrival]


class Selection(BaseModel):
    station: Station | None
    line: StationLine | None  # None = all lines at the station
    favourite_index: int | None  # position in config stations, None if ad-hoc
    favourite_count: int


class SelectionUpdate(BaseModel):
    """Pick a station by ID or by its position in config.yaml, plus an
    optional line filter (omit or null for all lines)."""

    station_id: str | None = None
    favourite: int | None = None
    line: str | None = None


class FavouriteStation(BaseModel):
    index: int
    station: Station | None  # None if it could not be resolved
    error: str | None = None


class TrainStop(BaseModel):
    name: str
    time: str  # local time, "17:42"
    minutes: int
    estimated: bool  # from the timetable rather than this train's live data


class TrainStops(BaseModel):
    line_name: str
    colour: str
    text_colour: str
    destination: str
    stops: list[TrainStop]


class Weather(BaseModel):
    temperature: int
    now: str  # what kind: clear, cloudy, fog, drizzle, rain, snow, storm
    next: str | None = None  # the wet weather coming, if it is dry now
    next_hour: int | None = None  # and when, 0-23


class StationInfo(BaseModel):
    """The extras for the selected station. Each is empty until it has loaded."""

    walk_minutes: int | None = None
    crowding: str | None = None
    weather: Weather | None = None
    planned: list[Notice] = []


class WifiNetwork(BaseModel):
    ssid: str
    signal: int
    secure: bool
    in_use: bool = False


class WifiStatus(BaseModel):
    available: bool  # False = this computer's Wi-Fi isn't ours to manage
    mode: str = "unknown"  # unknown | online | offline | hotspot | connecting
    ssid: str | None = None  # connected to, or connecting to
    error: str | None = None
    hotspot_ssid: str | None = None  # these three only while the hotspot is on
    hotspot_password: str | None = None
    setup_url: str | None = None


class WifiConnect(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    password: str = Field("", max_length=64)


class Home(BaseModel):
    address: str
    lat: float
    lon: float


class HomeUpdate(BaseModel):
    address: str = Field(min_length=2, max_length=200)


class SettingsStation(BaseModel):
    id: str | None
    name: str | None  # as given in config.yaml, for stations not yet looked up
    label: str | None
    lines: list[str] | None  # chosen lines, None = all
    station_name: str
    all_lines: list[StationLine]
    walk_minutes: int | None = None
    error: str | None = None


class SettingsResponse(BaseModel):
    home: str | None  # address
    home_hint: str  # what to type
    home_service: str  # who looks it up
    city: str
    operator: str
    stations: list[SettingsStation]


class DisplayResponse(BaseModel):
    generated_at: datetime
    status: StatusResponse | None
    status_error: str | None = None
    selection: Selection
    arrivals: ArrivalsResponse | None
    arrivals_error: str | None = None
    info: StationInfo = StationInfo()
    wifi: WifiStatus | None = None  # only when the screen should show something about it
