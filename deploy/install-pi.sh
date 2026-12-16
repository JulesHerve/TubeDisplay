#!/usr/bin/env bash
# Sets up TubeDisplay on a Raspberry Pi in one go:
#   1. installs the system packages it needs
#   2. installs the Python app into .venv
#   3. starts the backend at boot (systemd service "tubedisplay")
#   4. opens the display full screen at boot
#
# Run it from the cloned repo on the Pi, as your normal user (not with sudo):
#   bash deploy/install-pi.sh            # Pi OS Lite + small SPI screen (bare X11 kiosk)
#   bash deploy/install-pi.sh --desktop  # Pi OS with desktop + HDMI screen
# It is safe to run again, e.g. after a `git pull`.
set -euo pipefail

MODE=lite
case "${1:-}" in
  "" | --lite) MODE=lite ;;
  --desktop) MODE=desktop ;;
  *) echo "usage: $0 [--lite | --desktop]" >&2; exit 2 ;;
esac

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo (it asks for sudo when needed)." >&2
  exit 1
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ME="$(id -un)"
KIOSK="$REPO/deploy/kiosk.sh"

step() { printf '\n==> %s\n' "$*"; }

# --------------------------------------------------------------- packages
step "Installing system packages (this can take a while on a Pi 3)"
sudo apt-get update
# The Pi's own Chromium build is "chromium-browser" on older releases, "chromium" on newer.
if apt-cache show chromium-browser >/dev/null 2>&1; then CHROMIUM=chromium-browser; else CHROMIUM=chromium; fi
PACKAGES=(python3-venv python3-pip git curl "$CHROMIUM")
if [ "$MODE" = lite ]; then
  # A bare X server just for the browser: no desktop needed.
  PACKAGES+=(xserver-xorg xserver-xorg-video-fbdev xserver-xorg-input-libinput xinit x11-xserver-utils xinput)
fi
sudo apt-get install -y "${PACKAGES[@]}"
# For buttons; fine if unavailable.
for pkg in python3-gpiozero python3-lgpio; do
  sudo apt-get install -y "$pkg" || echo "   (skipped $pkg)"
done

# ------------------------------------------------------------- python app
step "Installing TubeDisplay into $REPO/.venv"
cd "$REPO"
[ -d .venv ] || python3 -m venv --system-site-packages .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e .

if [ ! -f .env ]; then
  cp .env.example .env
  echo "   Created .env. Add your key to it: nano $REPO/.env"
fi

# ---------------------------------------------------------------- backend
step "Starting the backend at boot (service: tubedisplay)"
sudo tee /etc/systemd/system/tubedisplay.service >/dev/null <<EOF
[Unit]
Description=TubeDisplay TfL backend
After=network-online.target
Wants=network-online.target

[Service]
User=$ME
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/python -m tubedisplay
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable tubedisplay
sudo systemctl restart tubedisplay

# ------------------------------------------------------------------ kiosk
step "Opening the display at boot"
chmod +x "$KIOSK"
if [ "$MODE" = desktop ]; then
  mkdir -p "$HOME/.config/labwc"
  touch "$HOME/.config/labwc/autostart"
  grep -qF "$KIOSK" "$HOME/.config/labwc/autostart" || echo "$KIOSK &" >>"$HOME/.config/labwc/autostart"
  sudo raspi-config nonint do_boot_behaviour B4 # desktop, logged in automatically
else
  sudo raspi-config nonint do_boot_behaviour B2 # console, logged in automatically
  cat >"$HOME/.xinitrc" <<EOF
#!/bin/sh
# Started by startx: no desktop, just the browser. Keep the screen on.
xset s off
xset s noblank
xset -dpms
exec "$KIOSK" --force-device-scale-factor=1
EOF
  # Start X on the Pi's own screen (tty1) after login; SSH logins are unaffected.
  PROFILE="$HOME/.profile"
  [ -f "$HOME/.bash_profile" ] && PROFILE="$HOME/.bash_profile"
  if ! grep -qF "# tubedisplay-kiosk" "$PROFILE" 2>/dev/null; then
    cat >>"$PROFILE" <<'EOF'

# tubedisplay-kiosk: start the display when logging in on the Pi's own screen
if [ -z "${DISPLAY:-}" ] && [ "$(tty)" = /dev/tty1 ]; then
  startx -- -nocursor
fi
EOF
  fi
fi

# ------------------------------------------------------------------- done
step "Checking the backend"
for _ in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break
  sleep 1
done
if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  echo "   Backend is running."
else
  echo "   Backend didn't answer yet. Check: journalctl -u tubedisplay -n 50"
fi

cat <<EOF

All done. Restart the Pi to start the display:
    sudo reboot

Useful commands:
    systemctl status tubedisplay           # is the backend running?
    journalctl -u tubedisplay -f           # its log
    sudo systemctl restart tubedisplay     # after editing config.yaml or .env
EOF
