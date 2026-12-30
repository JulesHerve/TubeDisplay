"""Finds US street addresses, with the Census Bureau's geocoder: free, no key."""

from __future__ import annotations

import re

import httpx

from .models import Home

NAME = "The US Census Bureau"
HINT = "Street address, city, state and ZIP code"


async def find_address(text: str, transport: httpx.AsyncBaseTransport | None = None) -> Home:
    """Raises ValueError, with a message, if it can't be found."""
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
            response = await http.get(
                "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress",
                params={"address": text, "benchmark": "Public_AR_Current", "format": "json"},
            )
            response.raise_for_status()
            matches = response.json()["result"]["addressMatches"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ValueError("The address finder didn't answer. Try again in a minute.") from exc
    if not matches:
        raise ValueError("That address wasn't found. Try it like: 600 5th St NW, Washington, DC 20001")
    best = matches[0]
    # It ignores a wrong ZIP code, and big cities have several streets of a name.
    if typed := re.search(r"\b\d{5}$", text.strip()):
        best = next((m for m in matches if typed[0] in str(m.get("matchedAddress"))), None)
        if best is None:
            raise ValueError("Not found in that ZIP code. Try your coordinates, copied from a map app")
    return Home(
        address=best.get("matchedAddress") or text,
        lat=float(best["coordinates"]["y"]),
        lon=float(best["coordinates"]["x"]),
    )
