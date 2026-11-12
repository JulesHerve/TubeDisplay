"""Static reference data: line colours, mode names and status severity buckets."""

from __future__ import annotations

# TfL brand colours. Overground line colours (2024 identities) are close
# approximations of the published values.
LINE_COLOURS: dict[str, str] = {
    "bakerloo": "#B36305",
    "central": "#E32017",
    "circle": "#FFD300",
    "district": "#00782A",
    "hammersmith-city": "#F3A9BB",
    "jubilee": "#A0A5A9",
    "metropolitan": "#9B0056",
    "northern": "#000000",
    "piccadilly": "#003688",
    "victoria": "#0098D4",
    "waterloo-city": "#95CDBA",
    "elizabeth": "#6950A1",
    "dlr": "#00A4A7",
    "tram": "#5FB526",
    "liberty": "#5D6061",
    "lioness": "#FAA61A",
    "mildmay": "#0077AD",
    "suffragette": "#5BB972",
    "weaver": "#823A62",
    "windrush": "#ED1B00",
}

MODE_COLOURS: dict[str, str] = {
    "tube": "#000F9F",
    "overground": "#EE7C0E",
    "elizabeth-line": "#6950A1",
    "dlr": "#00A4A7",
    "tram": "#5FB526",
}

MODE_NAMES: dict[str, str] = {
    "tube": "Underground",
    "overground": "Overground",
    "elizabeth-line": "Elizabeth line",
    "dlr": "DLR",
    "tram": "Trams",
}

# Display order for modes when listing lines.
MODE_ORDER = ["tube", "elizabeth-line", "overground", "dlr", "tram"]

# TfL statusSeverity codes bucketed into four simple categories a display can
# map to colours/icons. Anything not listed counts as "minor".
_GOOD = {10, 18, 19}  # Good Service, No Issues, Information
_SEVERE = {3, 5, 6, 8, 11}  # Part Suspended, Part Closure, Severe Delays, Bus Service, Part Closed
_CLOSED = {1, 2, 4, 16, 20}  # Closed, Suspended, Planned Closure, Not Running, Service Closed

CATEGORY_RANK = {"good": 0, "minor": 1, "severe": 2, "closed": 3}


def severity_category(severity: int) -> str:
    if severity in _GOOD:
        return "good"
    if severity in _SEVERE:
        return "severe"
    if severity in _CLOSED:
        return "closed"
    return "minor"


def line_colour(line_id: str, mode: str | None = None) -> str:
    return LINE_COLOURS.get(line_id) or MODE_COLOURS.get(mode or "", "#808080")


def text_colour_for(background_hex: str) -> str:
    """Black or white, whichever reads better on the given background."""
    h = background_hex.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return "#000000" if luminance > 0.179 else "#FFFFFF"
