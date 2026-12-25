#!/usr/bin/env bash
# Adds the "Hey Tube" voice assistant to a Pi that already runs TubeDisplay.
# Plug in the USB microphone and the speaker first, then:
#   bash deploy/install-voice.sh
# It is a separate service (tubedisplay-voice), so the display works the same
# without it. To remove it again:
#   sudo systemctl disable --now tubedisplay-voice
# Safe to run again. Full guide: docs/VOICE.md.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo (it asks for sudo when needed)." >&2
  exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ME="$(id -un)"
cd "$REPO"
[ -x .venv/bin/python ] || { echo "Set up the display first: bash deploy/install-pi.sh" >&2; exit 1; }

MODEL=vosk-model-small-en-us-0.15
MODEL_URL="https://alphacephei.com/vosk/models/$MODEL.zip"
MODEL_SHA=30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498
VOICE=en-gb-southern_english_female-low
VOICE_URL="https://github.com/rhasspy/piper/releases/download/v0.0.2/voice-$VOICE.tar.gz"
VOICE_SHA=7c1bbe23e61a57bdb450b137f69a83ff5358159262e1ed7d2308fa14f4924da9

step() { printf '\n==> %s\n' "$*"; }

# fetch URL SHA256 FILE: download, and refuse anything but the file we tested.
fetch() {
  curl -fL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum --check --quiet
}

step "Installing sound tools"
sudo apt-get update
sudo apt-get install -y alsa-utils espeak-ng unzip curl
sudo usermod -aG audio "$ME"

step "Installing speech recognition"
.venv/bin/pip install -e ".[voice]"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p voice

if [ ! -d voice/model ]; then
  step "Downloading the speech model (about 40MB)"
  fetch "$MODEL_URL" "$MODEL_SHA" "$TMP/model.zip"
  unzip -q "$TMP/model.zip" -d "$TMP"
  mv "$TMP/$MODEL" voice/model
fi

# A natural voice needs 64-bit Raspberry Pi OS; otherwise espeak-ng speaks.
if [ "$(dpkg --print-architecture)" != armhf ] && .venv/bin/pip install "piper-tts>=1.3,<2"; then
  if [ ! -f voice/voice.onnx ]; then
    step "Downloading the voice (about 58MB)"
    fetch "$VOICE_URL" "$VOICE_SHA" "$TMP/voice.tar.gz"
    mkdir "$TMP/voice"
    tar -xzf "$TMP/voice.tar.gz" -C "$TMP/voice"
    mv "$TMP/voice/$VOICE.onnx.json" voice/voice.onnx.json
    mv "$TMP/voice/$VOICE.onnx" voice/voice.onnx
  fi
else
  echo "   (no natural voice for this system: a robotic one will speak)"
fi

step "Starting the assistant at boot (service: tubedisplay-voice)"
sudo tee /etc/systemd/system/tubedisplay-voice.service >/dev/null <<UNIT
[Unit]
Description=TubeDisplay voice assistant ("Hey Tube")
After=tubedisplay.service sound.target
Wants=tubedisplay.service

[Service]
User=$ME
SupplementaryGroups=audio
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/python -m tubedisplay.voice
Restart=on-failure
RestartSec=10
# The display comes first.
Nice=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable tubedisplay-voice
sudo systemctl restart tubedisplay-voice

echo
echo "Microphones found:"
arecord -l | grep '^card' || echo "   none: plug in the USB microphone"
echo "Speakers found:"
aplay -l | grep '^card' || echo "   none"
cat <<'DONE'

Done. Say "Hey Tube", then "take me to Oxford Circus".

Useful commands:
    journalctl -u tubedisplay-voice -f        # its log
    alsamixer                                 # microphone and speaker volume
    sudo systemctl stop tubedisplay-voice     # stop listening
DONE
