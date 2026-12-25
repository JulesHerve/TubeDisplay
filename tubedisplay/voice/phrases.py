"""What can be said, and what is said back."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import product
from typing import Callable

WAKE = "hey tube"
# Things that sound a little like the wake phrase. Listening for them too gives the
# recogniser somewhere better to put them than "hey tube".
WAKE_DECOYS = [
    "hey", "tube", "you", "hey you", "hey jude", "hey do", "hey to", "hey two", "hey dude", "hate you",
    "a tube", "the tube", "may to", "day two", "they do", "hey june", "hey student", "hey google", "hey siri",
    "hey too bad", "hey tuesday", "hey do you", "hey do be", "hey two of", "hey tea", "hey tom", "hey soup",
    "stay tuned", "tuesday", "tuned", "tunes", "too bad", "student", "stupid", "hey stupid", "tubes",
    "stay two", "way too", "way to", "say to", "they to", "a two",
    "youtube", "a", "the", "okay", "yes", "no", "to", "do", "two", "in", "and", "it", "is", "that", "what",
]

ASKING = [
    "take me to", "how do i get to", "how do we get to", "get me to", "i want to go to", "i need to get to",
    "i'm going to", "we're going to", "when should i leave for", "when do i leave for", "directions to",
    "navigate to", "go to", "plan a journey to", "plan a route to", "what's the best way to", "please", "station",
    "no", "no wait", "sorry",
]
CANCEL = ["cancel", "never mind", "stop"]
_ASKING_WORDS = {w for phrase in ASKING for w in phrase.split()}

# How the names on the signs are said.
_WORDS = {
    "&": "and", "st": "saint", "st.": "saint", "rd": "road", "2": "two", "3": "three", "4": "four", "5": "five",
}
_NUMBERS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_TENS = "zero ten twenty thirty forty fifty".split()


@dataclass(frozen=True)
class Target:
    id: str  # what the journey calls take as `to`
    name: str
    spoken: tuple[str, ...]  # the ways of saying it


def spoken_form(name: str) -> str:
    """"King's Cross St. Pancras" -> "king's cross saint pancras"."""
    name = re.sub(r"\s*\((?:olympia)\)", " olympia", name, flags=re.IGNORECASE)
    name = re.sub(r"\s*\([^)]*\)", "", name).lower().replace("’", "'")
    words = re.sub(r"[^a-z0-9'&. ]+", " ", name).split()
    return " ".join(_WORDS.get(w, w.strip(".")) for w in words)


def other_names(name: str, taken: set[str]) -> list[str]:
    """Shorter ways people say a station, e.g. "king's cross", "elephant"."""
    extra = {
        "King's Cross St. Pancras": ["king's cross", "saint pancras"],
        "Heathrow Terminals 2 & 3": ["heathrow", "heathrow terminal two", "heathrow terminal three", "heathrow airport"],
        "Elephant & Castle": ["elephant"],
        "Kensington (Olympia)": ["olympia"],
        "Bank": ["bank station"],
        "Edgware Road (Circle Line)": ["edgware road circle line"],
        "Edgware Road (Bakerloo)": ["edgware road bakerloo"],
        "Highbury & Islington": ["highbury"],
        "Harrow & Wealdstone": ["wealdstone"],
        "Hayes & Harlington": ["hayes"],
        "Totteridge & Whetstone": ["totteridge"],
        "London City Airport": ["city airport"],
    }
    return [n for n in extra.get(name, []) if n not in taken]


def station_targets(stations: list[dict]) -> list[Target]:
    names = {spoken_form(s["name"]) for s in stations}
    return [
        Target(s["id"], s["name"], (spoken_form(s["name"]), *other_names(s["name"], names))) for s in stations
    ]


def place_targets(places: list[dict]) -> list[Target]:
    """Saved places: "Work", "Grandma's"."""
    found = []
    for p in places:
        words = spoken_form(p["name"])
        if words:
            found.append(Target(p["id"], p["name"], (words, *([f"my {words}"] if len(words.split()) == 1 else []))))
    return found


class Vocabulary:
    """The words the recogniser is told to expect, and what they mean.

    `knows(word)` says if the recogniser has the word at all. `respell` has other
    spellings to listen for as well, for words it doesn't have ("cockfosters": "cock
    fosters") or expects to be said another way ("southwark": "suthers").
    """

    def __init__(
        self,
        targets: list[Target],
        knows: Callable[[str], bool] = lambda word: True,
        respell: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self.unknown: list[str] = []  # names that can't be listened for
        self._heard: dict[str, Target] = {}
        for target in targets:
            usable = False
            for spoken in target.spoken:
                ways = [(w, *(respell or {}).get(w, ())) for w in spoken.split()]
                for said in map(" ".join, product(*ways)):
                    if all(knows(w) for w in said.split()):
                        self._heard.setdefault(said, target)  # places come first and win
                        usable = True
            if not usable:
                self.unknown.append(target.name)

    def grammar(self) -> list[str]:
        return [WAKE, *ASKING, *CANCEL, *self._heard, "[unk]"]

    def understand(self, text: str) -> Target | str | None:
        """The place asked for, "cancel", or None if it made no sense."""
        text = " ".join(w for w in text.lower().split() if w != "[unk]")
        text = " ".join(re.sub(rf"\b{WAKE}\b", " ", text).split())
        if text in CANCEL:
            return "cancel"
        rest = f" {text} "
        for phrase in sorted(ASKING, key=len, reverse=True):
            if phrase != "station":  # as in "battersea power station"
                rest = rest.replace(f" {phrase} ", " ")
        rest = rest.strip()
        if not rest or not self._heard:
            return None
        if rest in self._heard:
            return self._heard[rest]
        # Something very close to a name: "clapton junction" can only be Clapham's.
        best = max(self._heard, key=lambda n: SequenceMatcher(None, n, rest).ratio())
        if SequenceMatcher(None, best, rest).ratio() >= 0.8:
            return self._heard[best]
        # A name among other words. If people correct themselves, the last one. But
        # not if some of it makes no sense: better to ask again than to guess.
        left, found = f" {rest} ", {}
        for name in sorted(self._heard, key=len, reverse=True):
            if f" {name} " in left:
                found[name] = rest.rfind(name)
                left = left.replace(f" {name} ", "  ")
        if found and set(left.split()) <= _ASKING_WORDS:
            return self._heard[max(found, key=found.get)]
        return None


# --------------------------------------------------------------- the answer


def say_number(n: int) -> str:
    if n < 20:
        return _NUMBERS[n]
    if n < 60:
        return _TENS[n // 10] + (f" {_NUMBERS[n % 10]}" if n % 10 else "")
    return str(n)


def say_time(clock: str) -> str:
    """"08:05" -> "eight oh five"; "17:00" -> "five o'clock"."""
    hour, minute = map(int, clock.split(":"))
    said = say_number((hour - 1) % 12 + 1)
    if minute == 0:
        return "midnight" if hour == 0 else "midday" if hour == 12 else f"{said} o'clock"
    return f"{said} oh {say_number(minute)}" if minute < 10 else f"{said} {say_number(minute)}"


def say_minutes(n: int) -> str:
    if n >= 60:
        hours, rest = divmod(n, 60)
        text = "an hour" if hours == 1 else f"{say_number(hours)} hours"
        return f"{text} and {say_minutes(rest)}" if rest else text
    return "one minute" if n == 1 else f"{say_number(n)} minutes"


def say_name(name: str) -> str:
    name = re.sub(r"\s*\([^)]*\)", "", name)
    name = re.sub(r"\bSt\.? ?(?=[A-Z])", "Saint ", name)
    return name.replace("&", "and")


def say_line(step: dict) -> str:
    name = step["line_name"]
    if step["mode"] == "tram":
        return "the tram"
    return f"the {name}" if name.endswith("line") or name == "DLR" else f"the {name} line"


def answer(plan: dict) -> str:
    """The first way of getting there, as something to listen to."""
    way = plan["options"][0]
    if way["day"]:
        said = [f"The next journey is {way['day']}. Leave at {say_time(way['leave'])}."]
    elif way["leave_in"] < 1:
        said = ["Leave now."]
    elif way["leave_in"] < 60:
        said = [f"Leave in {say_minutes(way['leave_in'])}, at {say_time(way['leave'])}."]
    else:
        said = [f"Leave at {say_time(way['leave'])}."]
    trains = 0
    for step in way["steps"]:
        to = say_name(step["to"])
        if step["kind"] == "walk":
            said.append(f"{'Then walk' if trains else 'Walk'} {say_minutes(step['minutes'])} to {to}.")
            continue
        towards = f" towards {say_name(step['towards'])}" if step["towards"] and step["towards"] != step["to"] else ""
        stops = f", {say_number(step['stops'])} {'stop' if step['stops'] == 1 else 'stops'}," if step["stops"] else ""
        said.append(f"{'Change to' if trains else 'Take'} {say_line(step)}{towards}{stops} to {to}.")
        trains += 1
    problems = {say_line(s): s["problem"] for s in way["steps"] if s.get("problem")}
    for line, problem in problems.items():
        said.append(f"Watch out: {problem.lower()} on {line}.")
    said.append(f"You'll arrive at {say_time(way['arrive'])}.")
    return " ".join(said)
