"""Response models for the JSON API. These are the contract a display consumes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class LineStatusEntry(BaseModel):
    severity: int
    description: str
    category: str
    reason: str | None = None


class Line(BaseModel):
    id: str
    name: str
    mode: str
    mode_name: str
    colour: str
    text_colour: str
    category: str  # good | minor | severe | closed (worst current status)
    status: str  # e.g. "Good Service", "Severe Delays"
    reason: str | None = None
    statuses: list[LineStatusEntry]


class StatusSummary(BaseModel):
    total: int
    good: int
    disrupted: int


class StatusResponse(BaseModel):
    updated_at: datetime | None
    stale: bool
    error: str | None = None
    summary: StatusSummary
    lines: list[Line]


class StationLine(BaseModel):
    id: str
    name: str
    mode: str
    colour: str
    text_colour: str
    stop_id: str | None = None  # the TfL stop at this station that serves the line


class Station(BaseModel):
    id: str
    name: str
    lines: list[StationLine]
    stop_ids: list[str]  # the underlying TfL station IDs arrivals are fetched from
    lat: float | None = None
    lon: float | None = None


class SearchResult(BaseModel):
    id: str
    name: str
    modes: list[str]


class Arrival(BaseModel):
    id: str  # TfL's prediction ID, for /api/trains/{id}/stops
    line_id: str
    line_name: str
    mode: str
    colour: str
    text_colour: str
    destination: str
    platform: str | None = None
    platform_number: str | None = None  # "13", "4A"; None when TfL doesn't know it
    direction: str | None = None
    current_location: str | None = None
    expected: datetime
    seconds: int
    minutes: int
    due: bool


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
    """Pick a station by TfL ID or by its position in config.yaml, plus an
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
    time: str  # London time, "17:42"
    minutes: int
    estimated: bool  # from the timetable rather than this train's live data


class TrainStops(BaseModel):
    line_name: str
    colour: str
    text_colour: str
    destination: str
    stops: list[TrainStop]


class Crowding(BaseModel):
    level: str  # quiet | moderate | busy | very busy
    percent: int  # of the station's usual peak


class Weather(BaseModel):
    temperature: int
    now: str  # "Cloudy"
    next: str | None = None  # "Rain 6pm"


class PlannedClosure(BaseModel):
    line_id: str
    line_name: str
    starts: datetime
    text: str


class StationInfo(BaseModel):
    """The extras for the selected station. Each is empty until it has loaded."""

    walk_minutes: int | None = None
    crowding: Crowding | None = None
    weather: Weather | None = None
    planned: list[PlannedClosure] = []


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
    postcode: str
    lat: float
    lon: float


class HomeUpdate(BaseModel):
    postcode: str


class Place(BaseModel):
    """Somewhere you go often: a name for a station or a postcode."""

    name: str = Field(min_length=1, max_length=30)
    to: str  # a station's TfL ID, or a postcode


class Destination(BaseModel):
    id: str  # for `to` in the journey calls
    name: str
    kind: str  # place | station


class JourneyStep(BaseModel):
    kind: str  # walk | train
    to: str
    departs: str  # London time, "08:34"
    arrives: str
    minutes: int
    # Trains only:
    from_: str | None = Field(None, serialization_alias="from")
    line_id: str | None = None
    line_name: str | None = None
    mode: str | None = None
    colour: str | None = None
    text_colour: str | None = None
    towards: str | None = None
    stops: int | None = None
    problem: str | None = None  # "Severe Delays", if the line has trouble now


class JourneyOption(BaseModel):
    leave: str  # London time
    arrive: str
    day: str | None  # "tomorrow" or "Monday"; None = today
    leave_in: int  # minutes from now
    minutes: int
    changes: int
    steps: list[JourneyStep]


class JourneyPlan(BaseModel):
    name: str
    options: list[JourneyOption]


class JourneyRequest(BaseModel):
    to: str = Field(min_length=1, max_length=60)  # a Destination.id, a station ID or a postcode


class VoiceUpdate(BaseModel):
    """What the voice assistant is doing, for the screen."""

    state: Literal["idle", "listening", "thinking", "message"]
    text: str = Field("", max_length=200)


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
    home: str | None  # postcode
    stations: list[SettingsStation]
    places: list[Place] = []


class DisplayResponse(BaseModel):
    generated_at: datetime
    status: StatusResponse | None
    status_error: str | None = None
    selection: Selection
    arrivals: ArrivalsResponse | None
    arrivals_error: str | None = None
    info: StationInfo = StationInfo()
    wifi: WifiStatus | None = None  # only when the screen should show something about it
