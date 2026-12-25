"""Speech recognition with Vosk, which runs entirely on this computer."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .phrases import WAKE, WAKE_DECOYS, Target, Vocabulary
from .sound import CHUNK_SECONDS, RATE

log = logging.getLogger(__name__)
CERTAIN = round(0.4 / CHUNK_SECONDS)  # chunks in a row that sound like the wake phrase

# How station names are respelled in words the recogniser knows.
RESPELL: dict[str, tuple[str, ...]] = {
    "addiscombe": ("addis comb", "add is come", "addis come",),
    "alperton": ("al pert on", "alper ton", "our button", "al putin",),
    "anerley": ("an early", "anna lee",),
    "barnsbury": ("barns bury", "barns berry",),
    "becontree": ("beck on tree", "beacon tree",),
    "blackhorse": ("black horse",),
    "blackwall": ("black wall",),
    "bois": ("boys",),
    "brondesbury": ("bronze bury", "bronze berry",),
    "canonbury": ("canon bury", "cannon berry",),
    "carpenders": ("carpenters",),
    "chalfont": ("chow font",),
    "cheshunt": ("chess on", "chess hunt",),
    "chorleywood": ("chorley wood",),
    "clapham": ("clapton",),
    "cockfosters": ("cock fosters",),
    "colindale": ("colin dale",),
    "croxley": ("rocks lee", "crocs lee", "cross lee", "crossley",),
    "debden": ("deb den",),
    "devons": ("devon",),
    "dollis": ("dollars", "doll is",),
    "eastcote": ("east coat", "east cote",),
    "elmers": ("elmer",),
    "elverson": ("elvis on",),
    "fairlop": ("fair lop",),
    "fieldway": ("field way", "feel way", "fill way",),
    "frognal": ("frog null",),
    "gallions": ("galleons", "gallons",),
    "gants": ("grants",),
    "gidea": ("giddy a", "gideon", "guy deer", "guide your", "guy the a",),
    "goldhawk": ("gold hawk", "gold hook",),
    "goodmayes": ("good maize", "good mays",),
    "gunnersbury": ("gunners bury", "gunners berry", "gonna spree", "come as bree",),
    "haggerston": ("haggard stan", "hagerstown", "haggis done", "hackers done",),
    "hainault": ("hay nolt", "hey no",),
    "hanwell": ("han well",),
    "harringay": ("herring gay", "haring gay",),
    "heathway": ("heath way",),
    "highams": ("high hams",),
    "highgate": ("high gate",),
    "ickenham": ("icky num", "ick in ham", "i can him", "i can them", "i kenton",),
    "merton": ("merson",),
    "mornington": ("morning ton", "morning tin",),
    "mudchute": ("mud shoot", "mud chute",),
    "northfields": ("north fields",),
    "osterley": ("oyster lee", "oster lee",),
    "penge": ("pen j", "penn",),
    "perivale": ("perry vale",),
    "ravenscourt": ("ravens court",),
    "rayners": ("rain is", "reign as", "rain as", "rayner", "rainer",),
    "regent's": ("regents",),
    "rickmansworth": ("rick man's worth",),
    "roding": ("roading", "road in", "rodin",),
    "rotherhithe": ("rather high", "rather height", "rather hi",),
    "silvertown": ("silver town",),
    "slough": ("slow",),
    "taplow": ("tap low",),
    "theobalds": ("theobald", "the bulls", "the balls",),
    "therapia": ("therapy a",),
    "theydon": ("they done", "they don", "fade on", "say them", "say dem",),
    "totteridge": ("totter ridge", "tottered",),
    "upminster": ("up minster",),
    "upney": ("up knee", "up nee",),
    "waddon": ("wad on", "wadden",),
    "wandle": ("wand all", "wan doll",),
    "wapping": ("whopping",),
    "westferry": ("west ferry",),
    "whitechapel": ("white chapel",),
    "woodgrange": ("wood grange",),
}


class Ears:
    def __init__(self, model_folder: Path) -> None:
        import vosk  # only installed with the assistant

        vosk.SetLogLevel(-1)
        self._vosk = vosk
        self._model = vosk.Model(str(model_folder))
        self._wake = self._recogniser([WAKE, *WAKE_DECOYS, "[unk]"])
        self._request = None
        self._matches = 0
        self.vocabulary = Vocabulary([])

    def _recogniser(self, phrases: list[str]):
        return self._vosk.KaldiRecognizer(self._model, RATE, json.dumps(phrases))

    def knows(self, word: str) -> bool:
        return self._model.vosk_model_find_word(word) >= 0

    def learn(self, targets: list[Target]) -> None:
        """Set the places that can be asked for."""
        self.vocabulary = Vocabulary(targets, self.knows, RESPELL)
        self._request = self._recogniser(self.vocabulary.grammar())
        for name in self.vocabulary.unknown:
            log.warning('can\'t listen for "%s": give it a name made of ordinary words', name)

    def heard_wake(self, chunk: bytes) -> bool:
        """Feed sound while waiting. True once "hey tube" has been said."""
        if self._wake.AcceptWaveform(chunk):
            text = json.loads(self._wake.Result()).get("text", "")
            self._matches = 0
            found = WAKE in text
        else:
            text = json.loads(self._wake.PartialResult()).get("partial", "")
            # The first guess is often wrong ("hey tube" turns into "hey tuesday"),
            # so wait until it has settled.
            self._matches = self._matches + 1 if f" {WAKE} " in f" {text} " else 0
            found = self._matches >= CERTAIN
        if found:
            self.forget_wake()
        return found

    def forget_wake(self) -> None:
        self._wake.Reset()
        self._matches = 0

    def start_request(self) -> None:
        self._request.Reset()

    def request(self, chunk: bytes) -> str | None:
        """Feed sound after the wake phrase. The words, at the end of a sentence."""
        if self._request.AcceptWaveform(chunk):
            return json.loads(self._request.Result()).get("text", "")
        return None

    def talking(self) -> bool:
        """Whether part of a request has been heard."""
        partial = json.loads(self._request.PartialResult()).get("partial", "")
        return bool(partial.replace(WAKE, "").replace("[unk]", "").strip())
