"""FastAPI app exposing departures, disruptions and the display's selection as JSON."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import Settings, StationConfig, load_settings
from .models import (
    ArrivalsResponse,
    DisplayResponse,
    FavouriteStation,
    HomeUpdate,
    Line,
    SearchResult,
    Selection,
    SelectionUpdate,
    SettingsResponse,
    Station,
    StatusResponse,
    TrainStops,
    WifiConnect,
    WifiNetwork,
    WifiStatus,
)
from .provider import ApiError, Provider
from .service import (
    DisplayService,
    InvalidLine,
    NoSelection,
    StationNotFound,
    TrainNotFound,
)
from .weather import WeatherClient
from .wifi import WifiManager

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
# How often the event stream sends a keep-alive comment.
EVENT_KEEPALIVE = 15.0


def create_app(
    settings: Settings | None = None,
    provider: Provider | None = None,
    run_background: bool = True,
    wifi: WifiManager | None = None,
) -> FastAPI:
    if settings is None:
        from .city import City

        settings = load_settings(key_name=City.key_name)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        city = provider
        if city is None:
            from .city import City

            city = City(settings.app_key)
        weather = None
        if settings.weather and run_background:
            weather = WeatherClient(str(city.timezone), city.fahrenheit)
        service = DisplayService(settings, city, weather=weather)
        app.state.service = service
        app.state.wifi = wifi or WifiManager(
            service.store.hotspot_password,
            settings.port,
            available=None if settings.wifi_setup else False,
        )
        if run_background:
            await service.start()
            app.state.wifi.start()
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
            await app.state.wifi.stop()
            await service.stop()
            if weather:
                await weather.aclose()
            if provider is None:
                await city.aclose()

    app = FastAPI(
        title="TubeDisplay",
        version=__version__,
        description="Live metro departures and disruptions for a home display.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def same_site_only(request: Request, call_next):
        """Phones on the home network may change things; other websites open in
        their browsers may not."""
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin:
            if urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse(status_code=403, content={"detail": "cross-site request"})
        return await call_next(request)

    def _error(status: int):
        async def handler(_: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": str(exc)})

        return handler

    app.add_exception_handler(StationNotFound, _error(404))
    app.add_exception_handler(TrainNotFound, _error(404))
    app.add_exception_handler(InvalidLine, _error(400))
    app.add_exception_handler(ValueError, _error(400))
    app.add_exception_handler(NoSelection, _error(409))
    app.add_exception_handler(ApiError, _error(503))

    def svc(request: Request) -> DisplayService:
        return request.app.state.service

    def wifi_of(request: Request) -> WifiManager:
        return request.app.state.wifi

    Limit = Query(None, ge=1, le=50, description="Max departures (default from config)")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse("/display")

    @app.get("/display", include_in_schema=False)
    async def display_page() -> FileResponse:
        """The full-screen display UI (open this in the kiosk browser)."""
        return FileResponse(STATIC_DIR / "display.html", headers={"Cache-Control": "no-cache"})

    @app.get("/settings", include_in_schema=False)
    async def settings_page() -> FileResponse:
        """The phone page: remote control, stations, home and Wi-Fi."""
        return FileResponse(STATIC_DIR / "settings.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health", tags=["meta"])
    async def health(service: DisplayService = Depends(svc)) -> dict:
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
        service: DisplayService = Depends(svc),
        wifi: WifiManager = Depends(wifi_of),
    ) -> DisplayResponse:
        """Disruptions + current selection + its departures, in one payload."""
        response = await service.get_display(limit=limit)
        response.wifi = wifi.for_screen()
        return response

    @app.get("/api/trains/{train_id}/stops", response_model=TrainStops, tags=["arrivals"])
    async def train_stops(train_id: str, service: DisplayService = Depends(svc)) -> TrainStops:
        """Where a train on the selected station's board calls next, and when."""
        return await service.next_stops(train_id)

    # -- input from buttons / touch / keyboard ------------------------------
    @app.post("/api/input/{action}", status_code=204, tags=["display"])
    async def press(action: str, service: DisplayService = Depends(svc)) -> None:
        """Same as pressing a button: page-next/prev, station-next/prev, line-next/prev."""
        await service.handle_input(action)

    @app.get("/api/events", tags=["display"])
    async def events(request: Request, service: DisplayService = Depends(svc)) -> StreamingResponse:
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

    # -- disruptions --------------------------------------------------------
    @app.get("/api/status", response_model=StatusResponse, tags=["status"])
    async def status(service: DisplayService = Depends(svc)) -> StatusResponse:
        """Everything that is wrong now, on any line."""
        return await service.get_status()

    @app.get("/api/lines", response_model=list[Line], tags=["status"])
    async def lines(service: DisplayService = Depends(svc)) -> list[Line]:
        """The selected station's lines and how each is running."""
        return await service.get_lines()

    # -- stations -----------------------------------------------------------
    @app.get("/api/stations", response_model=list[FavouriteStation], tags=["stations"])
    async def stations(service: DisplayService = Depends(svc)) -> list[FavouriteStation]:
        """The stations from config.yaml that the display can cycle through."""
        return [
            FavouriteStation(index=f.index, station=f.station, error=f.error)
            for f in await service.favourites()
        ]

    @app.get("/api/stations/search", response_model=list[SearchResult], tags=["stations"])
    async def search(
        q: str = Query(..., min_length=2, description="Part of a station's name"),
        service: DisplayService = Depends(svc),
    ) -> list[SearchResult]:
        return await service.search(q)

    @app.get("/api/stations/{station_id}", response_model=Station, tags=["stations"])
    async def station(station_id: str, service: DisplayService = Depends(svc)) -> Station:
        return await service.resolve_station(station_id)

    # -- the phone page ------------------------------------------------------
    @app.get("/api/settings", response_model=SettingsResponse, tags=["settings"])
    async def get_settings(service: DisplayService = Depends(svc)) -> SettingsResponse:
        return await service.get_settings()

    @app.put("/api/settings/stations", response_model=SettingsResponse, tags=["settings"])
    async def put_stations(
        body: list[StationConfig], service: DisplayService = Depends(svc)
    ) -> SettingsResponse:
        """Replace the whole list of stations (from then on config.yaml's is ignored)."""
        if len(body) > 30:
            raise HTTPException(400, "That's too many stations")
        await service.set_stations(body)
        return await service.get_settings()

    @app.put("/api/settings/home", response_model=SettingsResponse, tags=["settings"])
    async def put_home(body: HomeUpdate, service: DisplayService = Depends(svc)) -> SettingsResponse:
        await service.set_home(body.address)
        return await service.get_settings()

    @app.delete("/api/settings/home", response_model=SettingsResponse, tags=["settings"])
    async def delete_home(service: DisplayService = Depends(svc)) -> SettingsResponse:
        service.clear_home()
        return await service.get_settings()

    @app.get("/api/wifi", response_model=WifiStatus, tags=["settings"])
    async def wifi_status(wifi: WifiManager = Depends(wifi_of)) -> WifiStatus:
        wifi.phone_seen()
        return wifi.status()

    @app.get("/api/wifi/networks", response_model=list[WifiNetwork], tags=["settings"])
    async def wifi_networks(wifi: WifiManager = Depends(wifi_of)) -> list[WifiNetwork]:
        wifi.phone_seen()
        return await wifi.networks() if wifi.available else []

    @app.post("/api/wifi/connect", status_code=202, tags=["settings"])
    async def wifi_connect(body: WifiConnect, wifi: WifiManager = Depends(wifi_of)) -> None:
        wifi.phone_seen()
        wifi.connect(body.ssid, body.password)

    # -- arrivals -----------------------------------------------------------
    @app.get("/api/arrivals", response_model=ArrivalsResponse, tags=["arrivals"])
    async def current_arrivals(
        limit: int | None = Limit, service: DisplayService = Depends(svc)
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
        line: str | None = Query(None, description="Only the line with this ID"),
        limit: int | None = Limit,
        service: DisplayService = Depends(svc),
    ) -> ArrivalsResponse:
        station = await service.resolve_station(station_id)
        return await service.get_arrivals(station, line, limit)

    # -- selection (what the display is showing) ------------------------------
    @app.get("/api/selection", response_model=Selection, tags=["selection"])
    async def get_selection(service: DisplayService = Depends(svc)) -> Selection:
        return await service.get_selection()

    @app.put("/api/selection", response_model=Selection, tags=["selection"])
    async def put_selection(body: SelectionUpdate, service: DisplayService = Depends(svc)) -> Selection:
        if body.station_id and body.favourite is not None:
            raise HTTPException(400, "give station_id or favourite, not both")
        return await service.set_selection(body.station_id, body.favourite, body.line)

    @app.post("/api/selection/station/{direction}", response_model=Selection, tags=["selection"])
    async def cycle_station(
        direction: Literal["next", "prev"], service: DisplayService = Depends(svc)
    ) -> Selection:
        """Move to the next/previous configured station (resets the line filter)."""
        return await service.cycle_station(1 if direction == "next" else -1)

    @app.post("/api/selection/line/{direction}", response_model=Selection, tags=["selection"])
    async def cycle_line(
        direction: Literal["next", "prev"], service: DisplayService = Depends(svc)
    ) -> Selection:
        """Cycle the line filter: all lines → each line at the station → all lines."""
        return await service.cycle_line(1 if direction == "next" else -1)

    return app
