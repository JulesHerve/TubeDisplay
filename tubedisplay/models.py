"""Response models for the JSON API. These are the contract a display consumes."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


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


class Station(BaseModel):
    id: str
    name: str
    lines: list[StationLine]
    stop_ids: list[str]  # the underlying TfL station IDs arrivals are fetched from


class SearchResult(BaseModel):
    id: str
    name: str
    modes: list[str]


class Arrival(BaseModel):
    line_id: str
    line_name: str
    mode: str
    colour: str
    text_colour: str
    destination: str
    platform: str | None = None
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


class DiagramStation(BaseModel):
    id: str
    name: str
    current: bool


class DiagramTrain(BaseModel):
    station_index: int  # index into LineDiagram.stations the train is at/near
    direction: str  # "down" or "up": which way it moves on the diagram
    destination: str
    seconds: int
    minutes: int
    due: bool


class LineDiagram(BaseModel):
    """A short strip map of the line around the selected station (top to
    bottom), with approaching trains placed on it."""

    line_id: str
    line_name: str
    colour: str
    text_colour: str
    stations: list[DiagramStation]
    current_index: int
    trains: list[DiagramTrain]


class FavouriteStation(BaseModel):
    index: int
    station: Station | None  # None if it could not be resolved
    error: str | None = None


class DisplayResponse(BaseModel):
    generated_at: datetime
    status: StatusResponse | None
    status_error: str | None = None
    selection: Selection
    arrivals: ArrivalsResponse | None
    arrivals_error: str | None = None
    diagrams: dict[str, LineDiagram] = {}  # keyed by line ID
