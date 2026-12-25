"""Run the voice assistant: `python -m tubedisplay.voice`.

Without a microphone or speaker, try it with typed words, or a recording:

    python -m tubedisplay.voice --text "take me to oxford circus"
    python -m tubedisplay.voice --wav recording.wav
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from ..journeys import catalogue
from .assistant import Assistant, Display, all_targets
from .phrases import Target, Vocabulary
from .sound import Microphone, Speaker, find_microphone, find_speaker, read_wav

FOLDER = Path("voice")  # where deploy/install-voice.sh puts the model and the voice


def main() -> None:
    parser = argparse.ArgumentParser(description='The "Hey Tube" voice assistant for TubeDisplay')
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="where TubeDisplay is running")
    parser.add_argument("--model", type=Path, default=FOLDER / "model", help="folder of the Vosk model")
    parser.add_argument("--voice", type=Path, default=FOLDER / "voice.onnx", help="Piper voice (else espeak-ng)")
    parser.add_argument("--mic", help="ALSA device, e.g. plughw:CARD=Device,DEV=0 (default: the first USB one)")
    parser.add_argument("--speaker", help="ALSA device (default: USB, else the headphone socket)")
    parser.add_argument("--text", help="act as if this had been said, print the answer, and stop")
    parser.add_argument("--wav", type=Path, help="listen to a recording instead of a microphone, and stop")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    display = Display(args.url)
    if args.text:
        asked = Vocabulary(all_targets(display.places() or [], catalogue())).understand(args.text)
        if not isinstance(asked, Target):
            sys.exit("Cancelled." if asked else "Sorry, I didn't catch that.")
        print(display.go(asked)[1])
        return

    speaker = Speaker(args.speaker or find_speaker(), args.voice)
    if not speaker.device:
        logging.warning("no speaker found: answers will only be on the screen")
    if not args.model.is_dir():
        sys.exit(f"No speech model in {args.model}. Run: bash deploy/install-voice.sh")
    from .ears import Ears

    assistant = Assistant(Ears(args.model), display, speaker, catalogue())
    if args.wav:
        assistant.run(lambda: read_wav(args.wav), once=True)
        return

    def open_microphone():
        # Looked for each time, so it can be plugged in later.
        device = args.mic or find_microphone()
        return iter(Microphone(device)) if device else iter(())

    try:
        assistant.run(open_microphone)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
