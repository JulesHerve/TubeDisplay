"""Thin async wrapper around the TfL Unified API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx


class TflError(Exception):
    """The TfL API could not be reached or returned an error."""


class TflNotFound(TflError):
    """TfL returned 404 for the requested resource."""


class TflClient:
    def __init__(
        self,
        base_url: str = "https://api.tfl.gov.uk",
        app_key: str | None = None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._app_key = app_key
        self._http = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            headers={"User-Agent": "TubeDisplay/0.1", "Accept": "application/json"},
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **params: Any) -> Any:
        if self._app_key:
            params["app_key"] = self._app_key
        try:
            response = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise TflError(f"could not reach TfL API: {exc.__class__.__name__}") from exc
        if response.status_code == 404:
            raise TflNotFound(f"TfL API: not found ({path})")
        if response.status_code == 429:
            raise TflError("TfL API rate limit hit; consider adding a TFL_APP_KEY")
        if response.status_code >= 400:
            raise TflError(f"TfL API returned HTTP {response.status_code} for {path}")
        try:
            return response.json()
        except ValueError as exc:
            raise TflError(f"TfL API returned invalid JSON for {path}") from exc

    async def planned_statuses(self, modes: list[str], start: str, end: str) -> list[dict]:
        """Line statuses for a range of dates (YYYY-MM-DD), including planned closures."""
        return await self._get(
            f"/Line/Mode/{','.join(modes)}/Status", startDate=start, endDate=end
        )

    async def journeys(
        self, origin: str, to: str, modes: list[str] | None = None, depart: datetime | None = None
    ) -> dict:
        """Journey Planner. `origin` is a postcode or "lat,lon"; `to` is a station's
        Naptan ID or ICS code (not a hub's ID), or a postcode. An unrecognised
        place comes back as a disambiguation result with no "journeys"; when
        nothing runs for some hours, TfL answers 404. `depart` is London time."""
        params: dict[str, str] = {"mode": ",".join(modes)} if modes else {}
        if depart:
            params |= {"date": f"{depart:%Y%m%d}", "time": f"{depart:%H%M}", "timeIs": "Departing"}
        return await self._get(
            f"/Journey/JourneyResults/{quote(origin, safe=',')}/to/{quote(to, safe='')}", **params
        )

    async def stops_by_mode(self, mode: str) -> list[dict]:
        """Every stop, entrance and platform: some megabytes."""
        return (await self._get(f"/StopPoint/Mode/{quote(mode, safe='')}"))["stopPoints"]

    async def crowding(self, stop_id: str) -> dict:
        return await self._get(f"/crowding/{quote(stop_id, safe='')}/Live")

    async def timetable(self, line_id: str, stop_id: str, direction: str) -> dict:
        return await self._get(
            f"/Line/{quote(line_id, safe='')}/Timetable/{quote(stop_id, safe='')}", direction=direction
        )

    async def vehicle_arrivals(self, vehicle_id: str) -> list[dict]:
        data = await self._get(f"/Vehicle/{quote(vehicle_id, safe='')}/Arrivals")
        return data if isinstance(data, list) else []

    async def line_statuses(self, modes: list[str]) -> list[dict]:
        return await self._get(f"/Line/Mode/{','.join(modes)}/Status")

    async def search_stop_points(self, query: str, modes: list[str]) -> list[dict]:
        data = await self._get(f"/StopPoint/Search/{quote(query, safe='')}", modes=",".join(modes))
        return data.get("matches", []) if isinstance(data, dict) else []

    async def stop_point(self, stop_id: str) -> dict:
        data = await self._get(f"/StopPoint/{quote(stop_id, safe='')}")
        # A comma-separated lookup returns a list; a single ID returns an object.
        if isinstance(data, list):
            if not data:
                raise TflNotFound(f"TfL API: stop {stop_id} not found")
            data = data[0]
        return data

    async def arrivals(self, stop_id: str) -> list[dict]:
        data = await self._get(f"/StopPoint/{quote(stop_id, safe='')}/Arrivals")
        return data if isinstance(data, list) else []
