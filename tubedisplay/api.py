"""FastAPI app exposing line status, arrivals and display selection as JSON."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import Settings, load_settings
from .models import (
    ArrivalsResponse,
    DisplayResponse,
    FavouriteStation,
    Line,
    SearchResult,
    Selection,
    SelectionUpdate,
    Station,
    StatusResponse,
)
from .service import (
    InvalidLine,
    LineNotFound,
    NoSelection,
    StationNotFound,
    TflService,
)
from .tfl_client import TflClient, TflError

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
# How often the event stream sends a keep-alive comment.
EVENT_KEEPALIVE = 15.0


def create_app(
    settings: Settings | None = None,
    client: TflClient | None = None,
    run_background: bool = True,
) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tfl = client or TflClient(settings.base_url, settings.app_key)
        service = TflService(settings, tfl)
        app.state.service = service
        if run_background:
            await service.start()
        else:
            service.load_state()
        buttons = []
        if settings.buttons and run_background:
            try:
                from .buttons import start_buttons

                buttons = start_buttons(
                    service, asyncio.get_running_loop(), settings.buttons, settings.button_hold_time
                )
            except Exception as exc:  # no gpiozero / not a Pi: keep serving
                log.error("buttons disabled: %s", exc)
        try:
            yield
        finally:
            for button in buttons:
                button.close()
            await service.stop()
            if client is None:
                await tfl.aclose()

    app = FastAPI(
        title="TubeDisplay",
        version=__version__,
        description="TfL line status and live arrivals for a home display.",
        lifespan=lifespan,
    )

    def _error(status: int):
        async def handler(_: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": str(exc)})

        return handler

    app.add_exception_handler(StationNotFound, _error(404))
    app.add_exception_handler(LineNotFound, _error(404))
    app.add_exception_handler(InvalidLine, _error(400))
    app.add_exception_handler(ValueError, _error(400))
    app.add_exception_handler(NoSelection, _error(409))
    app.add_exception_handler(TflError, _error(503))

    def svc(request: Request) -> TflService:
        return request.app.state.service

    Limit = Query(None, ge=1, le=50, description="Max departures (default from config)")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/display")

    @app.get("/display", include_in_schema=False)
    async def display_page() -> FileResponse:
        """The full-screen display UI (open this in the kiosk browser)."""
        return FileResponse(STATIC_DIR / "display.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health", tags=["meta"])
    async def health(service: TflService = Depends(svc)) -> dict:
        return {
            "ok": True,
            "version": __version__,
            "status_updated_at": service._status.updated_at,
            "status_error": service._status.error,
        }

    # -- the one call a display needs ---------------------------------------
    @app.get("/api/display", response_model=DisplayResponse, tags=["display"])
    async def display(
        limit: int | None = Limit,
        disrupted: bool = Query(False, description="Only include lines that are not Good Service"),
        span: int = Query(2, ge=0, le=6, description="Stations either side on the line diagram"),
        service: TflService = Depends(svc),
    ) -> DisplayResponse:
        """Line status + current selection + its departures + line diagrams, in one payload."""
        return await service.get_display(limit=limit, disrupted_only=disrupted, span=span)

    # -- input from buttons / touch / keyboard ------------------------------
    @app.post("/api/input/{action}", status_code=204, tags=["display"])
    async def press(action: str, service: TflService = Depends(svc)) -> None:
        """Same as pressing a button: page-next/prev, station-next/prev, line-next/prev."""
        await service.handle_input(action)

    @app.get("/api/events", tags=["display"])
    async def events(request: Request, service: TflService = Depends(svc)) -> StreamingResponse:
        """Server-sent events telling open displays to page or refresh."""
        queue = service.subscribe()

        async def stream():
            try:
                yield "retry: 2000\n\n"
                while not await request.is_disconnected():
                    try:
                        event = await asyncio.wait_for(queue.get(), EVENT_KEEPALIVE)
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    yield f"data: {json.dumps(event)}\n\n"
            finally:
                service.unsubscribe(queue)

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    # -- line status --------------------------------------------------------
    @app.get("/api/status", response_model=StatusResponse, tags=["status"])
    async def status(
        mode: str | None = Query(None, description="tube, overground, elizabeth-line, dlr or tram"),
        disrupted: bool = Query(False, description="Only lines that are not Good Service"),
        service: TflService = Depends(svc),
    ) -> StatusResponse:
        return await service.get_status(mode=mode, disrupted_only=disrupted)

    @app.get("/api/status/{line_id}", response_model=Line, tags=["status"])
    async def line_status(line_id: str, service: TflService = Depends(svc)) -> Line:
        return await service.get_line(line_id)

    # -- stations -----------------------------------------------------------
    @app.get("/api/stations", response_model=list[FavouriteStation], tags=["stations"])
    async def stations(service: TflService = Depends(svc)) -> list[FavouriteStation]:
        """The stations from config.yaml that the display can cycle through."""
        return [
            FavouriteStation(index=f.index, station=f.station, error=f.error)
            for f in await service.favourites()
        ]

    @app.get("/api/stations/search", response_model=list[SearchResult], tags=["stations"])
    async def search(
        q: str = Query(..., min_length=2, description="Station name, e.g. 'oxford circus'"),
        service: TflService = Depends(svc),
    ) -> list[SearchResult]:
        return await service.search(q)

    @app.get("/api/stations/{station_id}", response_model=Station, tags=["stations"])
    async def station(station_id: str, service: TflService = Depends(svc)) -> Station:
        return await service.resolve_station(station_id)

    # -- arrivals -----------------------------------------------------------
    @app.get("/api/arrivals", response_model=ArrivalsResponse, tags=["arrivals"])
    async def current_arrivals(
        limit: int | None = Limit, service: TflService = Depends(svc)
    ) -> ArrivalsResponse:
        """Departures for the currently selected station and line."""
        selection = await service.get_selection()
        if selection.station is None:
            raise NoSelection("no station selected; add stations to config.yaml or PUT /api/selection")
        return await service.get_arrivals(
            selection.station, selection.line.id if selection.line else None, limit
        )

    @app.get("/api/arrivals/{station_id}", response_model=ArrivalsResponse, tags=["arrivals"])
    async def station_arrivals(
        station_id: str,
        line: str | None = Query(None, description="Only this line, e.g. 'victoria'"),
        limit: int | None = Limit,
        service: TflService = Depends(svc),
    ) -> ArrivalsResponse:
        station = await service.resolve_station(station_id)
        return await service.get_arrivals(station, line, limit)

    # -- selection (what the display is showing) ------------------------------
    @app.get("/api/selection", response_model=Selection, tags=["selection"])
    async def get_selection(service: TflService = Depends(svc)) -> Selection:
        return await service.get_selection()

    @app.put("/api/selection", response_model=Selection, tags=["selection"])
    async def put_selection(body: SelectionUpdate, service: TflService = Depends(svc)) -> Selection:
        if body.station_id and body.favourite is not None:
            raise HTTPException(400, "give station_id or favourite, not both")
        return await service.set_selection(body.station_id, body.favourite, body.line)

    @app.post("/api/selection/station/{direction}", response_model=Selection, tags=["selection"])
    async def cycle_station(
        direction: Literal["next", "prev"], service: TflService = Depends(svc)
    ) -> Selection:
        """Move to the next/previous configured station (resets the line filter)."""
        return await service.cycle_station(1 if direction == "next" else -1)

    @app.post("/api/selection/line/{direction}", response_model=Selection, tags=["selection"])
    async def cycle_line(
        direction: Literal["next", "prev"], service: TflService = Depends(svc)
    ) -> Selection:
        """Cycle the line filter: all lines → each line at the station → all lines."""
        return await service.cycle_line(1 if direction == "next" else -1)

    return app
