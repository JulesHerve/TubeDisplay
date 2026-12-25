"""Rebuild tubedisplay/stations.json, the list of every station you can ask for a
journey to, from TfL. Run it when stations open or are renamed:

    python tools/update_stations.py
"""

from __future__ import annotations

import asyncio
import json
import math
from collections import defaultdict
from pathlib import Path

from tubedisplay.config import SUPPORTED_MODES, load_settings
from tubedisplay.names import clean_station_name
from tubedisplay.tfl_client import TflClient

OUT = Path(__file__).parent.parent / "tubedisplay" / "stations.json"
STATIONS = ("NaptanMetroStation", "NaptanRailStation")
SAME_PLACE_METRES = 400


def tidy(name: str) -> str:
    """Drop what only tells apart the parts of one interchange."""
    name = clean_station_name(name)
    for old, new in (
        ("London ", ""),
        ("Heathrow Airport ", "Heathrow "),
        ("King's Cross & St Pancras International", "King's Cross St. Pancras"),
    ):
        if name.startswith(old) and name not in ("London Bridge", "London Fields", "London City Airport"):
            name = new + name[len(old) :]
    return name


def metres(a: dict, b: dict) -> float:
    dy = (a["lat"] - b["lat"]) * 111_320
    dx = (a["lon"] - b["lon"]) * 111_320 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)


def build(stops: list[dict]) -> list[dict]:
    modes = set(SUPPORTED_MODES)
    hubs = {s["id"]: s for s in stops if s["stopType"] == "TransportInterchange"}
    groups: dict[str, list[dict]] = defaultdict(list)
    for s in stops:
        if s["stopType"] in STATIONS and modes & set(s.get("modes", [])) and s.get("icsCode"):
            hub = s.get("hubNaptanCode")
            groups[hub if hub in hubs else f"ics{s['icsCode']}"].append(s)
    found = []
    for key, parts in groups.items():
        main = hubs.get(key) or parts[0]
        found.append(
            {
                "id": main["id"],
                "name": tidy(main["commonName"]),
                "ics": main["icsCode"],
                "stops": sorted({p["id"] for p in parts} - {main["id"]}),
                "at": main,
                "modes": sorted({m for p in parts for m in p["modes"]} & modes),
            }
        )
    # Some interchanges are two stations to TfL, e.g. East Croydon's trains and trams.
    merged: list[dict] = []
    for s in sorted(found, key=lambda s: (s["name"], SUPPORTED_MODES.index(min(s["modes"], key=SUPPORTED_MODES.index)))):
        twin = next((m for m in merged if m["name"] == s["name"]), None)
        if twin and metres(twin["at"], s["at"]) < SAME_PLACE_METRES:
            twin["stops"] = sorted({*twin["stops"], s["id"], *s["stops"]})
            continue
        if twin:  # two different places, e.g. Bethnal Green
            s["name"] += f" {s['modes'][0].replace('-', ' ').title()}"
        merged.append(s)
    return [{k: s[k] for k in ("id", "name", "ics", "stops")} for s in merged]


async def main() -> None:
    settings = load_settings()
    client = TflClient(settings.base_url, settings.app_key, timeout=60)
    try:
        stops: dict[str, dict] = {}
        for mode in SUPPORTED_MODES:  # one at a time: all together, TfL times out
            stops |= {s["id"]: s for s in await client.stops_by_mode(mode)}
        stations = build(list(stops.values()))
    finally:
        await client.aclose()
    OUT.write_text("[\n" + ",\n".join(json.dumps(s, ensure_ascii=False) for s in stations) + "\n]\n")
    print(f"{len(stations)} stations written to {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
