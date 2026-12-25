"""The microphone and the speaker, through ALSA's command-line tools."""

from __future__ import annotations

import array
import logging
import math
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from collections import deque
from pathlib import Path
from typing import Iterator

log = logging.getLogger(__name__)
RATE = 16000  # samples a second, 16-bit mono: what the recogniser wants
CHUNK_SECONDS = 0.1
CHUNK_BYTES = int(RATE * CHUNK_SECONDS) * 2
_CARD = re.compile(r"^card \d+: (\w+) \[([^\]]*)\], device (\d+):", re.MULTILINE)


def find_card(listing: str, avoid: str = "") -> str | None:
    """Pick a sound card from `arecord -l` or `aplay -l`: USB first, never HDMI."""
    cards = [(name, label, device) for name, label, device in _CARD.findall(listing)]
    usable = [c for c in cards if not (avoid and re.search(avoid, " ".join(c[:2]), re.IGNORECASE))]
    usable.sort(key=lambda c: "usb" not in f"{c[0]} {c[1]}".lower())
    return f"plughw:CARD={usable[0][0]},DEV={usable[0][2]}" if usable else None


def _listing(tool: str) -> str:
    if not shutil.which(tool):
        return ""
    return subprocess.run([tool, "-l"], capture_output=True, text=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}).stdout


def find_microphone() -> str | None:
    return find_card(_listing("arecord"))


def find_speaker() -> str | None:
    return find_card(_listing("aplay"), avoid="hdmi")


def loudness(chunk: bytes) -> float:
    samples = array.array("h", chunk[: len(chunk) // 2 * 2])
    if not samples:
        return 0.0
    mean = sum(samples) / len(samples)  # cheap microphones often sit off centre
    return math.sqrt(sum((s - mean) ** 2 for s in samples[::4]) / len(samples[::4]))


class Microphone:
    """Chunks of sound from `arecord`, for as long as it runs."""

    def __init__(self, device: str) -> None:
        self.device = device
        self._process: subprocess.Popen | None = None

    def __iter__(self) -> Iterator[bytes]:
        self._process = subprocess.Popen(
            ["arecord", "-q", "-D", self.device, "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw"],
            stdout=subprocess.PIPE,
        )
        try:
            while len(chunk := self._process.stdout.read(CHUNK_BYTES)) == CHUNK_BYTES:
                yield chunk
        finally:
            self.close()

    def close(self) -> None:
        if self._process:
            self._process.kill()
            self._process.wait()
            self._process = None


def read_wav(path: str | Path) -> Iterator[bytes]:
    """A recording, in the same chunks, for trying things without a microphone."""
    with wave.open(str(path)) as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (RATE, 1, 2):
            raise SystemExit(f"{path} must be a 16kHz, 16-bit, mono WAV file")
        sound = f.readframes(f.getnframes()) + bytes(CHUNK_BYTES * 20)  # two seconds of silence after it
    for i in range(0, len(sound) - CHUNK_BYTES + 1, CHUNK_BYTES):
        yield sound[i : i + CHUNK_BYTES]


class Gate:
    """Lets sound through only when somebody might be talking.

    Recognising speech all day would keep a Pi 3B busy and warm. Rooms are mostly
    quiet, and telling that is nearly free. It follows the room's background noise,
    and hands over the half second before the sound too, so no word is clipped.
    """

    LOUDER = 2.0  # times the background
    QUIETEST = 60.0  # below this it's never speech
    HOLD = int(1.2 / CHUNK_SECONDS)

    def __init__(self) -> None:
        self._floor = 150.0
        self._before: deque[bytes] = deque(maxlen=int(0.5 / CHUNK_SECONDS))
        self._open = 0

    def __call__(self, chunk: bytes) -> list[bytes]:
        """What to listen to: nothing while it is quiet."""
        level = loudness(chunk)
        loud = level > max(self.QUIETEST, self._floor * self.LOUDER)
        # Quick to follow a room getting quieter, slow to accept it's louder.
        self._floor += (level - self._floor) * (0.2 if level < self._floor else 0.005)
        was_open, self._open = self._open > 0, self.HOLD if loud else max(0, self._open - 1)
        if not self._open:
            self._before.append(chunk)
            return []
        if was_open:
            return [chunk]
        waiting = [*self._before, chunk]
        self._before.clear()
        return waiting


class Speaker:
    """Speaks with Piper if it and a voice are installed, else with espeak-ng."""

    def __init__(self, device: str | None, voice: Path | None = None) -> None:
        self.device = device
        self._piper = None
        if voice and voice.exists():
            try:
                try:
                    from piper_tts import PiperVoice
                except ImportError:  # its name before 1.9
                    from piper import PiperVoice

                self._piper = PiperVoice.load(str(voice))
            except Exception as exc:  # e.g. no build of it for a 32-bit Pi
                log.warning("Piper can't be used, so espeak-ng will speak: %s", exc)

    def make(self, text: str, path: Path) -> bool:
        """Write `text` as a WAV file."""
        if self._piper:
            with wave.open(str(path), "wb") as f:
                self._piper.synthesize_wav(text, f)
            return True
        if not shutil.which("espeak-ng"):
            log.error("nothing to speak with: install espeak-ng")
            return False
        subprocess.run(["espeak-ng", "-v", "en-gb", "-s", "155", "-w", str(path), "--", text], check=True)
        return True

    def say(self, text: str) -> None:
        """Speak, preparing each sentence while the one before is being said: a Pi 3B
        needs a while for a whole answer."""
        if not self.device:
            return
        ready: queue.Queue[Path | None] = queue.Queue()
        with tempfile.TemporaryDirectory() as folder:

            def prepare() -> None:
                try:
                    for n, sentence in enumerate(re.split(r"(?<=[.!?])\s+", text.strip())):
                        path = Path(folder) / f"{n}.wav"
                        if self.make(sentence, path):
                            ready.put(path)
                except Exception:
                    log.exception("couldn't make speech")
                finally:
                    ready.put(None)

            worker = threading.Thread(target=prepare, daemon=True)
            worker.start()
            while path := ready.get():
                self.play(path)
            worker.join()

    def play(self, path: Path) -> None:
        if not self.device:
            return
        result = subprocess.run(["aplay", "-q", "-D", self.device, str(path)], capture_output=True, text=True)
        if result.returncode:
            log.error("couldn't play sound: %s", result.stderr.strip())

    def chime(self) -> None:
        """A short rising note: "I'm listening"."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chime.wav"
            samples = array.array("h")
            for pitch in (660, 880):
                n = int(RATE * 0.09)
                samples.extend(
                    int(6000 * math.sin(math.pi * i / n) * math.sin(2 * math.pi * pitch * i / RATE)) for i in range(n)
                )
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, RATE, 0, "NONE", ""))
                f.writeframes(samples.tobytes())
            self.play(path)
