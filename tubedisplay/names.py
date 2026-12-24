"""Tidying up the text TfL sends."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_NAME_SUFFIXES = (
    " Underground Station",
    " DLR Station",
    " Rail Station",
    " Tram Stop",
    " Station",
)
# Tags TfL tacks onto some names: "Paddington (H&C Line)-Underground",
# "Cambridge Heath (London)".
_NAME_TAGS = re.compile(r"(?:-Underground|\s\(London\))$")
_PLATFORM = re.compile(r"(?:^|\bplatform\s+)(\d{1,2}[a-z]?|[a-z])$", re.IGNORECASE)


def clean_station_name(name: str) -> str:
    for suffix in _NAME_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return _NAME_TAGS.sub("", name).strip()


def clean_text(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"\s+", " ", text).strip() or None


def platform_number(text: str | None) -> str | None:
    """"Westbound - Platform 13" -> "13", "4a" -> "4A", "Platform Unknown" -> None."""
    match = _PLATFORM.search(text or "")
    return match.group(1).upper() if match else None


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.replace("Z", "+00:00")
    # TfL sometimes sends 7 fractional digits; Python accepts at most 6.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
