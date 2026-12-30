"""The weather, from Open-Meteo: free, and needs no key."""

from __future__ import annotations

from datetime import datetime

import httpx

from .models import Weather

_KINDS = {
    0: "clear", 1: "clear", 2: "part cloudy", 3: "cloudy", 45: "fog", 48: "fog",
    51: "drizzle", 53: "drizzle", 55: "drizzle", 56: "drizzle", 57: "drizzle",
    61: "rain", 63: "rain", 65: "rain", 66: "rain", 67: "rain", 80: "rain", 81: "rain", 82: "rain",
    71: "snow", 73: "snow", 75: "snow", 77: "snow", 85: "snow", 86: "snow",
    95: "storm", 96: "storm", 99: "storm",
}  # fmt: skip
_WET = {"drizzle", "rain", "snow", "storm"}


def parse_weather(raw: dict) -> Weather:
    current = raw["current"]
    now = _KINDS.get(int(current["weather_code"]), "")
    weather = Weather(temperature=round(current["temperature_2m"]), now=now)
    if now not in _WET:
        hourly = raw["hourly"]
        for time, code, chance in zip(
            hourly["time"], hourly["weather_code"], hourly["precipitation_probability"]
        ):
            kind = _KINDS.get(int(code), "") if code is not None else ""
            if time > current["time"] and kind in _WET and (chance or 0) >= 50:
                weather.next, weather.next_hour = kind, datetime.fromisoformat(time).hour
                break
    return weather


class WeatherClient:
    def __init__(
        self, timezone: str, fahrenheit: bool = False, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._units = {"temperature_unit": "fahrenheit"} if fahrenheit else {}
        self._timezone = timezone
        self._http = httpx.AsyncClient(
            base_url="https://api.open-meteo.com", timeout=10.0, transport=transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def forecast(self, lat: float, lon: float) -> Weather:
        response = await self._http.get(
            "/v1/forecast",
            params={
                # Two decimals is about a kilometre: plenty for weather, and
                # it doesn't give away the exact address.
                "latitude": round(lat, 2),
                "longitude": round(lon, 2),
                "current": "temperature_2m,weather_code",
                "hourly": "weather_code,precipitation_probability",
                "forecast_hours": 12,
                "timezone": self._timezone,
                **self._units,
            },
        )
        response.raise_for_status()
        return parse_weather(response.json())
