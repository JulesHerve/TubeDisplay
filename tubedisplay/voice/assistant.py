"""Waits for "hey tube", works out where you want to go, and tells you how."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable, Iterable

import httpx

from .phrases import Target, Vocabulary, answer, place_targets, station_targets
from .sound import CHUNK_SECONDS, Gate

log = logging.getLogger(__name__)
LISTEN_SECONDS = 8
CHIME_AFTER = 0.5  # of saying nothing more; "hey tube take me to..." needs no chime
REFRESH_SECONDS = 60


class Display:
    """The main program, over HTTP."""

    def __init__(self, url: str, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(base_url=url, timeout=30, transport=transport)

    def places(self) -> list[dict] | None:
        """What is set up on the display, or None if it can't say just now."""
        try:
            r = self._http.get("/api/journeys/destinations")
            return r.json() if r.status_code == 200 else None
        except httpx.HTTPError:
            return None

    def tell(self, state: str, text: str = "") -> None:
        """Show what the assistant is doing."""
        try:
            self._http.post("/api/voice", json={"state": state, "text": text})
        except httpx.HTTPError:
            pass  # it can still speak

    def go(self, target: Target) -> tuple[bool, str]:
        """Put a journey on the screen. (worked, what to say about it)"""
        try:
            r = self._http.post("/api/journeys/show", json={"to": target.id})
        except httpx.HTTPError:
            return False, "I can't reach the display."
        if r.status_code == 200:
            return True, answer(r.json())
        if r.status_code == 409:
            return False, f"{r.json()['detail']}."
        return False, "I can't get an answer from TfL just now."


def all_targets(places: list[dict], stations: list[dict]) -> list[Target]:
    """Saved places first, so "work" is yours, then every station."""
    return [*place_targets(places), *station_targets(stations)]


class Assistant:
    def __init__(self, ears, display: Display, speaker, stations: list[dict], clock: Callable[[], float] = time.monotonic) -> None:
        self.ears = ears
        self.display = display
        self.speaker = speaker
        self.stations = stations
        self._clock = clock
        self._places: list[dict] | None = None
        self._refreshed = float("-inf")

    @property
    def vocabulary(self) -> Vocabulary:
        return self.ears.vocabulary

    def refresh(self) -> None:
        """Pick up places added on the phone page."""
        if self._clock() - self._refreshed < REFRESH_SECONDS:
            return
        self._refreshed = self._clock()
        places = self.display.places()
        if places is None:
            places = self._places or []
        if places != self._places:
            self._places = places
            self.ears.learn(all_targets(places, self.stations))

    def run(self, open_microphone: Callable[[], Iterable[bytes]], once: bool = False) -> None:
        """Listen for ever. The microphone is reopened after each answer, so the
        assistant never listens to itself."""
        warned = False
        while True:
            self.refresh()
            started = self._clock()
            sound = iter(open_microphone())
            try:
                handled = self._listen(sound)
            finally:
                if hasattr(sound, "close"):
                    sound.close()
            if once:
                return
            if not handled:  # the microphone stopped
                if not warned or self._clock() - started > 60:
                    log.error("no sound from the microphone; is it plugged in?")
                warned = True
                time.sleep(5)

    def _listen(self, sound: Iterable[bytes]) -> bool:
        """Wait for one request and deal with it. False if the sound ran out first."""
        gate = Gate()
        recent: deque[bytes] = deque(maxlen=int(2.5 / CHUNK_SECONDS))
        self.ears.forget_wake()
        for chunk in sound:
            recent.append(chunk)
            wanted = gate(chunk)
            if not wanted:
                self.refresh()
                continue
            if any([self.ears.heard_wake(c) for c in wanted]):
                log.info("heard the wake phrase")
                # "Hey tube" and the request can come in one breath, so start with
                # the last moments again.
                self._request(sound, list(recent))
                return True
        return False

    def _request(self, sound: Iterable[bytes], start: list[bytes]) -> None:
        self.display.tell("listening")
        tries = 0
        while True:
            text = self._hear(sound, start)
            target = self.vocabulary.understand(text) if text else None
            if target == "cancel":
                self.display.tell("idle")
                return
            if isinstance(target, Target):
                self.answer(target)
                return
            tries += 1
            if tries == 2 or not text:
                self.display.tell("message", "Sorry, I didn't catch that")
                self.speaker.say("Sorry, I didn't catch that.")
                self.display.tell("idle")
                return
            self.display.tell("listening", "")
            start = []

    def _hear(self, sound: Iterable[bytes], start: list[bytes]) -> str:
        """The words of one request, or "" if there were none."""
        self.ears.start_request()
        for chunk in start:
            self.ears.request(chunk)
        chimed = not start  # a second try has had its chime
        for n, chunk in enumerate(sound, 1):
            text = self.ears.request(chunk)
            if text is not None and self._words(text):
                return text
            if not chimed and n * CHUNK_SECONDS >= CHIME_AFTER:
                chimed = True
                if not self.ears.talking():
                    threading.Thread(target=self.speaker.chime, daemon=True).start()
            if n * CHUNK_SECONDS >= LISTEN_SECONDS:
                break
        return ""

    @staticmethod
    def _words(text: str) -> bool:
        return bool(text.replace("hey tube", "").replace("[unk]", "").strip())

    def answer(self, target: Target) -> str:
        log.info("asked for a journey")  # not where to: that's nobody else's business
        self.display.tell("thinking", target.name)
        worked, words = self.display.go(target)
        if not worked:
            self.display.tell("message", words)
        self.speaker.say(words)
        if not worked:
            self.display.tell("idle")
        return words
