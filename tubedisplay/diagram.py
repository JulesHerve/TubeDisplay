"""Build a short strip map of a line around a station and place trains on it.

TfL gives each line as a set of ordered routes (one per service pattern, e.g.
Ealing Broadway -> Upminster). Around a branching station the neighbours differ
by route, so for each side we pick the longest, then most common, run of
stations. Trains are placed by matching their free-text `currentLocation`
("Between Barons Court and Earl's Court", "At Gloucester Road Platform 2")
against the station names shown.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass


@dataclass
class Window:
    stations: list[str]  # stop IDs, top to bottom
    current_index: int


def _best_chain(chains: list[tuple[str, ...]]) -> tuple[str, ...]:
    if not chains:
        return ()
    counts = Counter(chains)
    # Longest first, then most common; ties keep TfL's route order.
    return max(counts, key=lambda c: (len(c), counts[c]))


def build_window(routes: list[list[str]], stop_ids: set[str], span: int) -> Window | None:
    """Pick up to `span` stations either side of the station in `stop_ids`."""
    before: list[tuple[str, ...]] = []
    after: list[tuple[str, ...]] = []
    current: str | None = None
    for route in routes:
        index = next((i for i, s in enumerate(route) if s in stop_ids), None)
        if index is None:
            continue
        current = current or route[index]
        before.append(tuple(route[max(0, index - span) : index]))
        after.append(tuple(route[index + 1 : index + 1 + span]))
    if current is None:
        return None
    top = list(reversed(_best_chain(after)))  # onward stations at the top
    bottom = list(reversed(_best_chain(before)))
    return Window(stations=[*top, current, *bottom], current_index=len(top))


def _normalise(text: str) -> str:
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[’'`.]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return f" {text} "


def locate_train(location: str | None, names: list[str], current_index: int) -> int | None:
    """Index of the shown station a train is at or coming from, if any."""
    if not location:
        return None
    text = _normalise(location)
    found: list[int] = []
    # Longest names first so "Wimbledon Park" isn't also read as "Wimbledon".
    for index in sorted(range(len(names)), key=lambda i: -len(names[i])):
        key = _normalise(names[index])
        if key.strip() and key in text:
            found.append(index)
            text = text.replace(key, " ")
    found = [i for i in found if i != current_index]
    if not found:
        return None
    # "Between A and B": show it at the station it is coming from.
    return max(found, key=lambda i: abs(i - current_index))
