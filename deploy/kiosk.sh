#!/usr/bin/env bash
# Opens the TubeDisplay UI full screen once the backend is up.
# Start it from the desktop's autostart (see README, "Running on a Raspberry Pi").
set -u

URL="${TUBEDISPLAY_URL:-http://127.0.0.1:8000}"
PAGE="${TUBEDISPLAY_PAGE:-/display?kiosk=1}"

# Wait up to two minutes for the backend.
for _ in $(seq 1 120); do
  curl -fsS "$URL/api/health" >/dev/null 2>&1 && break
  sleep 1
done

BROWSER="$(command -v chromium || command -v chromium-browser)"
if [ -z "$BROWSER" ]; then
  echo "Chromium not found; install it with: sudo apt install chromium" >&2
  exit 1
fi

exec "$BROWSER" \
  --kiosk \
  --noerrdialogs \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --disable-pinch \
  --overscroll-history-navigation=0 \
  --password-store=basic \
  --incognito \
  "$URL$PAGE"
