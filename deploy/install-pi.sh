#!/usr/bin/env bash
# Sets up TubeDisplay on a Raspberry Pi in one go:
#   1. installs the system packages it needs
#   2. sets up the OSOYOO 3.5" 480x320 SPI screen (driver, X11, touch)
#   3. installs the Python app into .venv
#   4. starts the backend at boot (systemd service "tubedisplay")
#   5. opens the display full screen at boot
#
# Run it from the cloned repo on the Pi, as your normal user (not with sudo):
#   bash deploy/install-pi.sh
# It expects Raspberry Pi OS Lite (Bookworm or Trixie) and follows OSOYOO's own
# setup for the Pi 3 (https://osoyoo.com/?p=60956). Full guide: docs/PI-SETUP.md.
# It is safe to run again, e.g. after a `git pull`. Set SKIP_SCREEN=1 to leave
# the screen setup alone (e.g. if you have set the screen up yourself).
set -euo pipefail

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
# Plus a bare X server just for the browser: no desktop needed.
# The screen is driven through the framebuffer (fbdev), with evdev for touch.
sudo apt-get install -y python3-venv python3-pip git curl unzip "$CHROMIUM" \
  xserver-xorg xserver-xorg-legacy xserver-xorg-video-fbdev xserver-xorg-input-libinput \
  xserver-xorg-input-evdev xinput-calibrator xinit x11-xserver-utils xinput
# For buttons, and for Wi-Fi set-up from a phone; fine if unavailable.
for pkg in python3-gpiozero python3-lgpio dnsmasq-base polkitd; do
  sudo apt-get install -y "$pkg" || echo "   (skipped $pkg)"
done

# ----------------------------------------------------------------- screen
if [ "${SKIP_SCREEN:-0}" != 1 ]; then
  step "Setting up the OSOYOO 3.5\" screen"
  BOOT=/boot/firmware
  [ -f "$BOOT/config.txt" ] || BOOT=/boot
  CONFIG="$BOOT/config.txt"

  # The driver: a device-tree overlay for the ILI9486 panel and ADS7846 touch chip.
  if [ ! -f "$BOOT/overlays/osoyoo35b.dtbo" ]; then
    tmp="$(mktemp -d)"
    curl -fsSL -o "$tmp/osoyoo35b.zip" https://osoyoo.com/driver/osoyoo35b.zip
    unzip -o -q "$tmp/osoyoo35b.zip" -d "$tmp"
    sudo cp "$tmp/osoyoo35b.dtbo" "$BOOT/overlays/"
    rm -rf "$tmp"
  fi
  # OSOYOO's guide copies it to /boot/overlays too; harmless where that exists.
  # (On some systems the two are the same folder.)
  if [ -d /boot/overlays ] && [ ! "$BOOT/overlays/osoyoo35b.dtbo" -ef /boot/overlays/osoyoo35b.dtbo ]; then
    sudo cp "$BOOT/overlays/osoyoo35b.dtbo" /boot/overlays/
  fi

  # config.txt: turn off KMS (the screen needs the old framebuffer) and add the screen.
  if ! grep -q "^dtoverlay=osoyoo35b" "$CONFIG"; then
    [ -f "$CONFIG.before-tubedisplay" ] || sudo cp "$CONFIG" "$CONFIG.before-tubedisplay"
    sudo sed -i -E 's/^(dtoverlay=vc4-f?kms-v3d.*)$/#\1/; s/^(display_auto_detect=1)$/#\1/' "$CONFIG"
    sudo tee -a "$CONFIG" >/dev/null <<'EOF'

[all]
# ========== SPI Screen Configuration (OSOYOO 3.5", added by TubeDisplay) ==========
gpu_mem=64
display_auto_detect=0
disable_fw_kms_setup=1
max_framebuffers=2
dtparam=spi=on
dtoverlay=osoyoo35b:speed=20000000
hdmi_force_hotplug=1
max_usb_current=1
hdmi_group=2
hdmi_mode=1
hdmi_mode=87
hdmi_cvt 480 320 60 6 0 0 0
hdmi_drive=2
display_rotate=2
EOF
    echo "   Updated $CONFIG (backup: $CONFIG.before-tubedisplay)"
  fi

  # X11 on the screen's framebuffer (/dev/fb1), started from the console.
  sudo tee /etc/X11/Xwrapper.config >/dev/null <<'EOF'
allowed_users=anybody
needs_root_rights=yes
EOF
  if [ -f /usr/share/X11/xorg.conf.d/20-noglamor.conf ]; then
    sudo mv /usr/share/X11/xorg.conf.d/20-noglamor.conf /usr/share/X11/xorg.conf.d/20-noglamor.conf.bak
  fi
  sudo rm -f /usr/share/X11/xorg.conf.d/99-fbturbo.conf
  sudo mkdir -p /etc/X11/xorg.conf.d
  sudo tee /etc/X11/xorg.conf.d/99-fbdev.conf >/dev/null <<'EOF'
Section "ServerLayout"
    Identifier "SPI Layout"
    Screen "SPI Screen"
EndSection

Section "Device"
    Identifier "SPI Display"
    Driver "fbdev"
    Option "fbdev" "/dev/fb1"
    Option "ShadowFB" "on"
EndSection

Section "Monitor"
    Identifier "SPI Monitor"
EndSection

Section "Screen"
    Identifier "SPI Screen"
    Monitor "SPI Monitor"
    Device "SPI Display"
    DefaultDepth 16
    SubSection "Display"
        Depth 16
        Modes "480x320"
        Virtual 480 320
    EndSubSection
EndSection
EOF

  # Touch: use evdev (not libinput) for the touch chip, with OSOYOO's calibration.
  if [ -f /usr/share/X11/xorg.conf.d/10-evdev.conf ]; then
    sudo cp -f /usr/share/X11/xorg.conf.d/10-evdev.conf /usr/share/X11/xorg.conf.d/45-evdev.conf
  fi
  # Keep a calibration you have made with xinput_calibrator (see docs/PI-SETUP.md).
  if ! grep -q "# tubedisplay: calibrated" /usr/share/X11/xorg.conf.d/99-calibration.conf 2>/dev/null; then
    sudo tee /usr/share/X11/xorg.conf.d/99-calibration.conf >/dev/null <<'EOF'
Section "InputClass"
    Identifier "calibration"
    MatchProduct "ADS7846 Touchscreen"
    Option "Calibration" "241 3854 3885 240"
    Option "SwapAxes" "1"
EndSection
EOF
  fi
fi

# ------------------------------------------------------------- python app
step "Installing TubeDisplay into $REPO/.venv"
cd "$REPO"
[ -d .venv ] || python3 -m venv --system-site-packages .venv
.venv/bin/pip install --quiet -e .
CITY="$(.venv/bin/python -c 'from tubedisplay.city import City; print(City.city)')"
echo "   This branch shows: $CITY"

if [ ! -f .env ]; then
  cp .env.example .env
  echo "   Created .env. Add your key to it: nano $REPO/.env"
fi

# ------------------------------------------------------------------ Wi-Fi
# Lets the backend (which runs as you, not as root) change the Wi-Fi and open
# its set-up hotspot.
if command -v nmcli >/dev/null; then
  step "Allowing Wi-Fi set-up from your phone"
  sudo mkdir -p /etc/polkit-1/rules.d
  sudo tee /etc/polkit-1/rules.d/50-tubedisplay-wifi.rules >/dev/null <<EOF
polkit.addRule(function (action, subject) {
  if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 && subject.user === "$ME") {
    return polkit.Result.YES;
  }
});
EOF
fi

# ---------------------------------------------------------------- backend
step "Starting the backend at boot (service: tubedisplay)"
sudo tee /etc/systemd/system/tubedisplay.service >/dev/null <<EOF
[Unit]
Description=TubeDisplay backend
After=network-online.target
Wants=network-online.target

[Service]
User=$ME
WorkingDirectory=$REPO
ExecStart=$REPO/.venv/bin/python -m tubedisplay --host 0.0.0.0 --wifi-setup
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
sudo raspi-config nonint do_boot_behaviour B2 # console, logged in automatically
cat >"$HOME/.xinitrc" <<EOF
#!/bin/sh
# Started by startx: no desktop, just the browser. Keep the screen on.
xset s off
xset s noblank
xset -dpms
# The screen is 480x320. With no window manager, Chromium needs to be told
# where its window goes and how big it is.
exec "$KIOSK" --force-device-scale-factor=1 --window-position=0,0 --window-size=480,320
EOF
# Start X on the Pi's own screen (tty1) after login; SSH logins are unaffected.
PROFILE="$HOME/.profile"
[ -f "$HOME/.bash_profile" ] && PROFILE="$HOME/.bash_profile"
# Another startx line (e.g. from OSOYOO's guide) would start X without the display, and
# stop ours from running: comment it out, keeping a backup.
if grep -qE "^[^#]*startx" "$PROFILE" 2>/dev/null && ! grep -qF "# tubedisplay-kiosk" "$PROFILE"; then
  cp "$PROFILE" "$PROFILE.before-tubedisplay"
  sed -i -E '/startx/ s/^([^#])/# \1/' "$PROFILE"
  echo "   Commented out the existing startx line in $PROFILE (backup: $PROFILE.before-tubedisplay)"
fi
if ! grep -qF "# tubedisplay-kiosk" "$PROFILE" 2>/dev/null; then
  cat >>"$PROFILE" <<'EOF'

# tubedisplay-kiosk: start the display when logging in on the Pi's own screen
if [ -z "${DISPLAY:-}" ] && [ "$(tty)" = /dev/tty1 ]; then
  export FRAMEBUFFER=/dev/fb1
  startx -- -nocursor 2>/tmp/xorg_errors
fi
EOF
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

Then, on a phone on the same Wi-Fi, open this to add stations and control it:
    http://$(hostname -I | awk '{print $1}'):8000/settings

Useful commands:
    systemctl status tubedisplay           # is the backend running?
    journalctl -u tubedisplay -f           # its log
    sudo systemctl restart tubedisplay     # after editing config.yaml or .env
    cat /tmp/xorg_errors                   # if the screen stays white or blank
EOF
