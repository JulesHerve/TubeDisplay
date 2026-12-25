from __future__ import annotations

import array
import json
import math
import wave

import httpx
import pytest

from tubedisplay.journeys import catalogue
from tubedisplay.voice.assistant import Assistant, Display, all_targets
from tubedisplay.voice.phrases import (
    Vocabulary,
    answer,
    place_targets,
    say_minutes,
    say_name,
    say_time,
    spoken_form,
    station_targets,
)
from tubedisplay.voice.sound import CHUNK_BYTES, CHUNK_SECONDS, Gate, Speaker, find_card, read_wav

PLACES = [
    {"id": "place:Work", "name": "Work", "kind": "place"},
    {"id": "place:Grandma's", "name": "Grandma's", "kind": "place"},
    {"id": "HUBSRA", "name": "Stratford", "kind": "station"},
]
VOCABULARY = Vocabulary(all_targets(PLACES, catalogue()))


@pytest.mark.parametrize(
    "said, wanted",
    [
        ("take me to oxford circus", "Oxford Circus"),
        ("hey tube how do i get to king's cross please", "King's Cross St. Pancras"),
        ("[unk] tottenham court road [unk]", "Tottenham Court Road"),
        ("take me to battersea power station", "Battersea Power Station"),
        ("go to angel no oxford circus", "Oxford Circus"),
        ("take me to shepherd's bush market", "Shepherd's Bush Market"),
        ("when should i leave for work", "Work"),
        ("take me to my work", "Work"),
        ("directions to grandma's", "Grandma's"),
        ("take me to heathrow terminal five", "Heathrow Terminal 5"),
    ],
)
def test_understands(said, wanted):
    assert VOCABULARY.understand(said).name == wanted


def test_half_heard_names():
    clapham = Vocabulary(station_targets(catalogue()))
    assert clapham.understand("take me to clapton junction").name == "Clapham Junction"
    assert clapham.understand("take me to arena lane") is None  # not Arena


def test_does_not_guess():
    assert VOCABULARY.understand("never mind") == "cancel"
    for nonsense in ("", "hey tube", "[unk]", "take me to", "take me to the moon"):
        assert VOCABULARY.understand(nonsense) is None


def test_every_station_can_be_asked_for():
    missed = []
    for s in catalogue():
        found = VOCABULARY.understand(f"take me to {spoken_form(s['name'])}")
        if found is None or found.name != s["name"]:
            missed.append(s["name"])
    # Two stations with the same name on the signs; the Bakerloo one answers to it,
    # and "edgware road circle line" gets the other.
    assert missed in ([], ["Stratford"], ["Edgware Road (Circle Line)"], ["Edgware Road (Circle Line)", "Stratford"])


def test_unknown_words_are_respelled():
    targets = station_targets([{"id": "a", "name": "Cockfosters"}, {"id": "b", "name": "Uxbridge"}])
    v = Vocabulary(targets, lambda w: w in {"cock", "fosters"}, {"cockfosters": ("cock fosters",)})
    assert v.understand("take me to cock fosters").name == "Cockfosters"
    assert v.unknown == ["Uxbridge"]
    assert "uxbridge" not in v.grammar()


def test_saying_things():
    assert [say_time(t) for t in ("08:05", "17:30", "12:00", "00:00", "00:07", "21:00")] == [
        "eight oh five", "five thirty", "midday", "midnight", "twelve oh seven", "nine o'clock",
    ]
    assert say_minutes(1) == "one minute"
    assert say_minutes(65) == "an hour and five minutes"
    assert say_minutes(120) == "two hours"
    assert say_name("King's Cross St. Pancras") == "King's Cross Saint Pancras"
    assert say_name("Paddington (H&C Line)") == "Paddington"


def plan(**way):
    walk = {"kind": "walk", "to": "Canary Wharf", "minutes": 9}
    train = {
        "kind": "train", "to": "Green Park", "minutes": 13, "line_name": "Jubilee", "mode": "tube",
        "towards": "Stanmore", "stops": 7, "problem": None,
    }  # fmt: skip
    change = {**train, "to": "Oxford Circus", "line_name": "Victoria", "towards": "Oxford Circus", "stops": 1}
    way = {"leave": "08:34", "arrive": "09:03", "day": None, "leave_in": 6, "steps": [walk, train, change], **way}
    return {"name": "Work", "options": [way]}


def test_answer():
    assert answer(plan()) == (
        "Leave in six minutes, at eight thirty four. Walk nine minutes to Canary Wharf. "
        "Take the Jubilee line towards Stanmore, seven stops, to Green Park. "
        "Change to the Victoria line, one stop, to Oxford Circus. You'll arrive at nine oh three."
    )
    assert answer(plan(leave_in=0)).startswith("Leave now.")
    assert answer(plan(leave_in=90)).startswith("Leave at eight thirty four.")
    assert answer(plan(day="tomorrow", leave_in=700)).startswith("The next journey is tomorrow. Leave at")
    late = plan()
    late["options"][0]["steps"][1]["problem"] = "Severe Delays"
    assert "Watch out: severe delays on the Jubilee line." in answer(late)


# ------------------------------------------------------------------- sound


def tone(level: int, chunks: int) -> list[bytes]:
    n = CHUNK_BYTES // 2
    wave_ = array.array("h", (int(level * math.sin(i / 5)) for i in range(n))).tobytes()
    return [wave_] * chunks


def test_gate_passes_speech_with_the_moment_before_it():
    gate = Gate()
    assert not any(gate(c) for c in tone(20, 50))
    passed = gate(tone(3000, 1)[0])
    assert len(passed) == 6  # the half second before, too
    assert all(gate(c) == [c] for c in tone(3000, 10))
    quiet = [gate(c) for c in tone(20, 30)]
    assert quiet[5] and not quiet[-1]  # a pause for breath doesn't close it


def test_gate_gets_used_to_a_noisy_room():
    gate = Gate()
    opened = [bool(gate(c)) for c in tone(600, 3000)]  # five minutes of a fan
    assert not any(opened[-600:])
    assert gate(tone(6000, 1)[0])


def test_find_card():
    listing = (
        "**** List of PLAYBACK Hardware Devices ****\n"
        "card 0: vc4hdmi [vc4-hdmi], device 0: MAI PCM [MAI PCM]\n"
        "card 1: Headphones [bcm2835 Headphones], device 0: bcm2835 Headphones [bcm2835 Headphones]\n"
    )
    assert find_card(listing, avoid="hdmi") == "plughw:CARD=Headphones,DEV=0"
    usb = listing + "card 2: Device [USB Audio Device], device 0: USB Audio [USB Audio]\n"
    assert find_card(usb, avoid="hdmi") == "plughw:CARD=Device,DEV=0"
    assert find_card("") is None


def test_recordings(tmp_path):
    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(b"".join(tone(1000, 5)))
    assert len(list(read_wav(path))) == 25  # and two seconds of silence


def test_speaks_a_sentence_at_a_time():
    speaker = Speaker("somewhere")
    made, played = [], []
    speaker.make = lambda text, path: made.append(text) or True
    speaker.play = lambda path: played.append(path.name)
    speaker.say("Leave now. Take the DLR to Bank.")
    assert made == ["Leave now.", "Take the DLR to Bank."] and played == ["0.wav", "1.wav"]


# --------------------------------------------------------------- the whole thing


class FakeEars:
    """Hears chunks that are words written as bytes."""

    def __init__(self) -> None:
        self.vocabulary = Vocabulary([])
        self.lessons = 0

    def learn(self, targets) -> None:
        self.vocabulary = Vocabulary(targets)
        self.lessons += 1

    def heard_wake(self, chunk):
        return self._said(chunk) == "hey tube"

    def request(self, chunk):
        return self._said(chunk) or None

    @staticmethod
    def _said(chunk):
        return chunk.rstrip(b"\0").removeprefix(LOUD).decode() if chunk.startswith(LOUD) else ""

    def talking(self):
        return False

    def forget_wake(self): ...
    def start_request(self): ...


LOUD = b"\xff\x7f\x00\x80" * 40
SILENCE = bytes(CHUNK_BYTES)


def said(text: str) -> bytes:
    return (LOUD + text.encode()).ljust(CHUNK_BYTES, b"\0")


class FakeSpeaker:
    def __init__(self) -> None:
        self.words: list[str] = []

    def say(self, text):
        self.words.append(text)

    def chime(self): ...


@pytest.fixture
def screen():
    return {"calls": [], "show": httpx.Response(200, json=plan()), "places": PLACES}


@pytest.fixture
def assistant(screen):
    def handler(request):
        if request.url.path == "/api/journeys/destinations":
            return httpx.Response(200, json=screen["places"])
        body = json.loads(request.content)
        screen["calls"].append(body.get("state") or body["to"])
        return screen["show"] if request.url.path == "/api/journeys/show" else httpx.Response(204)

    display = Display("http://display", transport=httpx.MockTransport(handler))
    return Assistant(FakeEars(), display, FakeSpeaker(), catalogue())


def listen(assistant, *chunks):
    assistant.run(lambda: iter([SILENCE] * 5 + list(chunks) + [SILENCE] * 200), once=True)


def test_asking_for_a_journey(assistant, screen):
    listen(assistant, said("hey tube"), SILENCE, said("take me to work"))
    assert screen["calls"] == ["listening", "thinking", "place:Work"]
    assert assistant.speaker.words[0].startswith("Leave in six minutes")


def test_nothing_without_the_wake_phrase(assistant, screen):
    listen(assistant, said("take me to work"), said("hey you"))
    assert screen["calls"] == [] and assistant.speaker.words == []


def test_one_more_try_then_gives_up(assistant, screen):
    listen(assistant, said("hey tube"), said("take me to the moon"), said("oxford circus"))
    assert screen["calls"][-1] == "940GZZLUOXC"
    screen["calls"].clear()
    listen(assistant, said("hey tube"), said("the moon"), said("the moon"), said("oxford circus"))
    assert screen["calls"] == ["listening", "listening", "message", "idle"]
    assert "didn't catch" in assistant.speaker.words[-1]


def test_silence_and_cancel(assistant, screen):
    listen(assistant, said("hey tube"))
    assert screen["calls"] == ["listening", "message", "idle"]
    screen["calls"].clear()
    words = len(assistant.speaker.words)
    listen(assistant, said("hey tube"), said("never mind"))
    assert screen["calls"] == ["listening", "idle"] and len(assistant.speaker.words) == words


def test_problems_are_explained(assistant, screen):
    screen["show"] = httpx.Response(409, json={"detail": "Set your home postcode on the phone page first"})
    listen(assistant, said("hey tube"), said("oxford circus"))
    assert assistant.speaker.words == ["Set your home postcode on the phone page first."]
    screen["show"] = httpx.Response(503, json={"detail": "HTTP 500 for /Journey/..."})
    listen(assistant, said("hey tube"), said("oxford circus"))
    assert assistant.speaker.words[-1] == "I can't get an answer from TfL just now."


def test_picks_up_new_places(assistant, screen):
    now = [0.0]
    assistant._clock = lambda: now[0]
    listen(assistant)
    listen(assistant)
    assert assistant.ears.lessons == 1
    screen["places"] = [*PLACES, {"id": "place:Gym", "name": "Gym", "kind": "place"}]
    now[0] = 61
    listen(assistant)
    assert assistant.ears.lessons == 2 and assistant.vocabulary.understand("take me to the gym").name == "Gym"


def test_places_win_over_stations():
    v = Vocabulary(all_targets([{"id": "place:Bank", "name": "Bank", "kind": "place"}], catalogue()))
    assert v.understand("take me to bank").id == "place:Bank"
    assert place_targets([{"id": "x", "name": "!!"}]) == []


def test_chunks_are_a_tenth_of_a_second():
    assert CHUNK_BYTES == 3200 and CHUNK_SECONDS == 0.1
