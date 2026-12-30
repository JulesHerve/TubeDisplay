# Setting up a Pi 3B with the OSOYOO 3.5" screen

Step by step, from an empty microSD card to a working display. It takes about an hour,
mostly waiting for installs. Steps 1 to 4 are one-off Pi setup; steps 5 to 10 set up
TubeDisplay (including the screen's driver, which the install script does for you).

**You need:** Raspberry Pi 3B · **OSOYOO 3.5" 480×320 SPI touch screen** (model 2022013800) ·
microSD card (16GB+) · 5V 2.5A **micro-USB** power supply · your Windows PC on the same Wi-Fi.
A USB keyboard and HDMI monitor are *not* needed.

The screen setup follows OSOYOO's own guide for the Pi 3 on current Raspberry Pi OS:
<https://osoyoo.com/?p=60956>.

## 1. Put Raspberry Pi OS on the card

1. On your PC, install and open [Raspberry Pi Imager](https://www.raspberrypi.com/software/).
2. **Device:** Raspberry Pi 3.
   **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)**, the current release
   (Trixie; Bookworm works too). Lite has no desktop, which suits a small screen and leaves
   more memory for the browser. Don't use an image older than October 2025: OSOYOO's
   instructions are for the releases since then.
   **Storage:** your microSD card.
3. When asked about OS customisation, choose **Edit settings** and set:
   - hostname: `tubedisplay`
   - a username and password (remember them)
   - your Wi-Fi name, password and country
   - under **Services**: enable SSH with password authentication
4. Write the card. Don't put it in the Pi yet.

## 2. Attach the screen (no wires)

The screen plugs straight onto the Pi's pin header. With the Pi **unplugged**:

1. Find **pin 1**: the 40-pin header runs along one long edge of the Pi. Pin 1 is at the end
   **furthest from the USB ports** (the microSD card end). It has a square solder pad on the
   underside of the board.
2. The screen's socket has 26 holes. Push it onto **pins 1–26**, the half of the header at
   the microSD end, so the screen lies **over the Pi** rather than hanging off the edge.
   Pins 27–40 (by the USB ports) stay uncovered.
3. Press down evenly until it's fully seated. Check that no pins are skipped or showing at the
   microSD end. The screen's HDMI-side edge should sit above the Pi's HDMI port.

If the screen overhangs the board, it's the wrong way round or on the wrong pins: unplug and
check before powering up.

Now put the microSD card in and plug in the power. The screen stays **white** until its
driver is installed (step 8); that's normal. The first boot takes a few minutes.

## 3. Connect from your PC

Open Command Prompt on your PC (replace `jules` with the username you chose):

```bat
ssh jules@tubedisplay.local
```

Type `yes` the first time, then your password (nothing shows as you type it). You're now
typing commands on the Pi. If `tubedisplay.local` isn't found, wait another minute; or find
the Pi's IP address in your router's list of devices and use `ssh jules@192.168.x.x`.

## 4. Update the Pi

Update everything **before** installing the screen driver, as OSOYOO's guide does:

```bash
sudo apt update && sudo apt full-upgrade -y && sudo reboot
```

Wait a minute, then `ssh` in again.

## 5. Get the code onto the Pi

Your GitHub repository is private, so the Pi needs a read-only access token to download it:

1. On GitHub: your profile picture → **Settings** → **Developer settings** →
   **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
   Give it a name, choose **Only select repositories** → `tubedisplay`, and under
   **Permissions** set **Contents: Read-only**. Generate it and copy it.
2. On the Pi (over SSH):
   ```bash
   sudo apt install -y git
   cd ~
   git clone -b singapore https://github.com/julesherve/tubedisplay.git TubeDisplay
   ```
   Username: your GitHub username. Password: **paste the token** (not your GitHub password;
   right-click pastes in Command Prompt).
3. So you don't have to paste it again for updates:
   `git -C ~/TubeDisplay config credential.helper store` (saved on the first `git pull`).

Each city has its own branch: `-b singapore` is what makes this one show Singapore. If the Pi
already has another city's TubeDisplay, see "Switching to another city" below.

## 6. Add your API key

Copy the `.env` file from your PC rather than retyping the key. In Command Prompt **on your
PC** (not the SSH window):

```bat
scp C:\Users\Jules\TubeDisplay\.env jules@tubedisplay.local:~/TubeDisplay/.env
```

(Or on the Pi: `nano ~/TubeDisplay/.env`, type `LTA_ACCOUNT_KEY=your-key`, then Ctrl+O, Enter, Ctrl+X.)
Never put the key in `config.yaml` or `.env.example`; `.env` is the only file that isn't
uploaded to GitHub.

## 7. Choose your stations

Nothing to do yet: you'll add them from your phone once it's running (step 10).

## 8. Install TubeDisplay and the screen driver

```bash
bash ~/TubeDisplay/deploy/install-pi.sh
sudo reboot
```

Run it as your normal user (not with `sudo`); it asks for your password when it needs it.
It takes 10–20 minutes on a Pi 3B. It:

1. installs Python, Chromium and a minimal X11 graphics server (no desktop);
2. sets up the screen the way OSOYOO's guide does:
   - downloads OSOYOO's driver (`osoyoo35b.dtbo`) into the boot partition's `overlays` folder;
   - edits `/boot/firmware/config.txt`: turns off the KMS graphics driver (`vc4-kms-v3d`) and
     adds the screen's settings at the end (a backup is kept as
     `config.txt.before-tubedisplay`);
   - points X11 at the screen (`/dev/fb1`, 16-bit colour, 480×320) and sets up touch with
     OSOYOO's calibration;
3. installs TubeDisplay and starts its backend at boot (the `tubedisplay` service);
4. lets TubeDisplay change the Wi-Fi, so you can do that from your phone;
5. sets the Pi to log in by itself on the screen and open the display full screen.

After the reboot the display appears about a minute after power-on. Until the browser
starts, the screen may stay white or blank: the Pi's text console goes to the HDMI port,
not to this screen.

## 9. Check the touch

Tap the big train for the one after it, a row to show that train, the station name for the
next station, and the top right corner to filter by line. After 30 seconds the card goes back to the
next train. **Hold** a train for half a second to see its next stops. The touch is resistive, so press firmly (a fingernail works well).

If taps land in the wrong place, calibrate. Over SSH:

```bash
DISPLAY=:0 xinput_calibrator
```

Tap the four crosses on the screen as they appear. It then prints a block that starts
`Section "InputClass"`. Open the calibration file:

```bash
sudo nano /usr/share/X11/xorg.conf.d/99-calibration.conf
```

Replace its contents with the printed block, add the line `# tubedisplay: calibrated` at the
top (so re-running the installer keeps your calibration), save, and `sudo reboot`.

## 10. Add your stations from your phone

On a phone on the same Wi-Fi, open `http://` + the Pi's IP address + `:8000/settings`, e.g.
`http://192.168.0.130:8000/settings` (the installer prints it; `hostname -I` shows the address).
Under **Stations**, search for each station and tap **Add**. Under **Set-up**, enter your
address for walking times and the weather. Add the page to your home screen to keep it handy.

**Moving house, or a new router?** After two minutes with no network, the screen shows a Wi-Fi
name, a password and an address. Join that Wi-Fi on your phone, open the address, and pick your
new network. If your phone says there's no internet, choose to stay connected.

## Later

- **Update to the latest code:** `cd ~/TubeDisplay && git pull && bash deploy/install-pi.sh && sudo reboot`
  (the screen setup is only done once; re-running is safe).
- **Switching to another city:** the branches are `london`, `washington`, `boston`, `paris`,
  `singapore` and `sydney`. Stations belong to a city, so clear the saved ones:
  ```bash
  cd ~/TubeDisplay && git fetch && git switch paris && rm -f settings.json state.json
  ```
  Then add that city's key to `.env` (`.env.example` shows its name; keys for several cities can
  sit side by side) and run `SKIP_SCREEN=1 bash deploy/install-pi.sh && sudo reboot`.
- **After changing `config.yaml` or `.env`:** `sudo systemctl restart tubedisplay`
- **Is the backend running?** `systemctl status tubedisplay`, or its log: `journalctl -u tubedisplay -f`
- **Turn it off safely:** `sudo poweroff`, wait for the green light to stop flashing, then unplug.
  Pulling the power while it's running can corrupt the SD card.

## If something's wrong

| Problem | Fix |
| --- | --- |
| "Unavailable", with a message about the API key | Check `LTA_ACCOUNT_KEY` in `~/TubeDisplay/.env`, then `sudo systemctl restart tubedisplay` |
| Screen still white 3 minutes after the install and reboot | Unplug the power for 10 seconds and plug it in again. Check the screen is fully seated on pins 1–26. Then the checks below. |
| Display shows but stays on "Loading" or "Connection lost" | The backend isn't answering: `sudo systemctl restart tubedisplay` and check its log; check the Pi has internet |
| Picture flickers, has stripes, or the Pi is unstable | Lower the screen's speed: in `/boot/firmware/config.txt` change `speed=20000000` to `speed=16000000`, then reboot |
| Picture upside down (or you want it turned round) | See "Turning the screen upside down" below |
| Taps land in the wrong place | Step 9 |
| The phone page won't open | Check the phone is on the same Wi-Fi (not a guest network or mobile data), and use `http://`, not `https://` |
| Lightning bolt icon or random freezes | The power supply is too weak: use a 5V 2.5A supply |

Checks for a white screen, over SSH:

```bash
ls /dev/fb*                          # should list /dev/fb0 and /dev/fb1 (the screen)
dmesg | grep -i -E "ili9486|ads7846|fbtft"   # driver messages
grep -E "kms|spi|osoyoo" /boot/firmware/config.txt
```

`/dev/fb1` missing means the driver didn't load: check that the `dtoverlay=osoyoo35b...` line
is in `config.txt` and `ls /boot/firmware/overlays/osoyoo35b.dtbo` finds the file. If the
`dtoverlay=vc4-kms-v3d` line isn't commented out (`#` in front), the screen can't be used.
If `/dev/fb1` is there, `cat /tmp/xorg_errors` shows why the graphics didn't start, and
`journalctl -u tubedisplay -n 50` shows backend errors.

To undo the screen setup (e.g. to use an HDMI monitor instead):
`sudo cp /boot/firmware/config.txt.before-tubedisplay /boot/firmware/config.txt`,
`sudo rm /etc/X11/xorg.conf.d/99-fbdev.conf`, and reboot.

### Turning the screen upside down

The driver draws at `rotate=270` unless told otherwise; `rotate=90` turns the picture
round 180°. Touch has to be flipped to match. Over SSH:

```bash
sudo sed -i -E '/^dtoverlay=osoyoo35b/{s/,rotate=[0-9]+//; s/$/,rotate=90/}' /boot/firmware/config.txt
sudo tee /usr/share/X11/xorg.conf.d/99-calibration.conf >/dev/null <<'EOF'
# tubedisplay: calibrated (screen turned upside down with rotate=90)
Section "InputClass"
    Identifier "calibration"
    MatchProduct "ADS7846 Touchscreen"
    Option "Calibration" "241 3854 3885 240"
    Option "SwapAxes" "1"
    Option "InvertX" "1"
    Option "InvertY" "1"
EndSection
EOF
sudo reboot
```

To turn it back, run the same `sed` line with `rotate=270`, delete the two `Invert` lines
from the calibration file, and reboot.
