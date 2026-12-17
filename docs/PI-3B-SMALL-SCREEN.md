# Setting up a Pi 3B with the 3.2" screen

Step by step, from an empty microSD card to a working display. It takes about an hour,
mostly waiting for installs. Steps 2 to 4 are one-off Pi setup; steps 5 to 8 set up TubeDisplay.

**You need:** Raspberry Pi 3B · Waveshare **3.2inch RPi LCD (B)** · microSD card (16GB+) ·
5V 2.5A **micro-USB** power supply · your Windows PC on the same Wi-Fi.

## 1. Attach the screen (no wires)

The screen plugs straight onto the Pi's pin header. With the Pi **unplugged**:

1. Find **pin 1**: the 40-pin header runs along one long edge of the Pi. Pin 1 is at the end
   **furthest from the USB ports** (the microSD card end).
2. The screen's socket has 26 holes. Push it onto **pins 1–26**, the half of the header at
   the microSD end, so the screen lies **over the Pi** rather than hanging off the edge.
   Pins 27–40 (by the USB ports) stay uncovered.
3. Press down evenly until it's fully seated. Check that no pins are skipped or showing at the
   microSD end.

If the screen overhangs the board, it's the wrong way round or on the wrong pins: unplug and
check before powering up.

The three small keys on the side of the screen are already connected to the Pi (pins 12, 16
and 18), and TubeDisplay can use them (step 7).

## 2. Put Raspberry Pi OS on the card

Waveshare's driver instructions are for **Raspberry Pi OS Lite, Bookworm** (Lite has no
desktop, which suits a small screen and leaves more memory for the browser).

1. On your PC, install and open [Raspberry Pi Imager](https://www.raspberrypi.com/software/).
2. **Device:** Raspberry Pi 3.
   **OS:** Raspberry Pi OS (other) → the **Lite 64-bit Bookworm** version. Since the newer
   Trixie release it's listed as "Legacy".
   **Storage:** your microSD card.
3. When asked about OS customisation, choose **Edit settings** and set:
   - hostname: `tubedisplay`
   - a username and password (remember them)
   - your Wi-Fi name, password and country (GB)
   - under **Services**: enable SSH with password authentication
4. Write the card, put it in the Pi and power it on. The first boot takes a few minutes.

## 3. Connect from your PC and update

Open Command Prompt on your PC (replace `jules` with the username you chose):

```bat
ssh jules@tubedisplay.local
```

Type `yes` the first time, then your password. You're now typing commands on the Pi. Update
everything **before** installing the screen driver. Waveshare warns that upgrading afterwards
can stop the screen working.

```bash
sudo apt update && sudo apt full-upgrade -y && sudo reboot
```

Wait a minute, then `ssh` in again.

## 4. Install the screen driver

Follow the **Bookworm** section of Waveshare's
[3.2inch RPi LCD (B) manual configuration](https://www.waveshare.com/wiki/3.2inch_RPi_LCD_(B)_Manual_Configuration)
page, in order. It installs the screen's driver file (`waveshare32b.dtbo`), turns off the
newer graphics driver (`vc4-kms-v3d`) and sets up `fbcp`, which copies the Pi's picture onto
the small screen. Things to watch:

- Where it sets the screen size (an `hdmi_cvt ...` line), use **`hdmi_cvt 320 240 60 6 0 0 0`**
  to match this screen.
- **Screen stays white:** the connection speed is too fast. Add a lower speed to the driver
  line, e.g. `dtoverlay=waveshare32b,speed=16000000`.
- **Picture sideways or upside down:** add a rotation, e.g. `dtoverlay=waveshare32b,rotate=270`
  (try 90 or 270).

When it's working, the Pi's text login screen appears on the 3.2" display after a reboot.
**Don't run `apt full-upgrade` after this point.** If an upgrade ever blanks the screen,
repeat this step.

## 5. Get the code onto the Pi

Your GitHub repository is private, so the Pi needs a read-only access token to download it:

1. On GitHub: your profile picture → **Settings** → **Developer settings** →
   **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
   Give it a name, choose **Only select repositories** → `tubedisplay`, and under
   **Permissions** set **Contents: Read-only**. Generate it and copy it.
2. On the Pi (over SSH):
   ```bash
   cd ~
   git clone https://github.com/julesherve/tubedisplay.git TubeDisplay
   ```
   Username: your GitHub username. Password: **paste the token** (not your GitHub password).

## 6. Add your API key

Copy the `.env` file from your PC rather than retyping the key. In Command Prompt **on your
PC** (not the SSH window):

```bat
scp C:\Users\Jules\TubeDisplay\.env jules@tubedisplay.local:~/TubeDisplay/.env
```

(Or on the Pi: `nano ~/TubeDisplay/.env`, type `TFL_APP_KEY=your-key`, then Ctrl+O, Enter, Ctrl+X.)

## 7. Choose stations and turn on the side keys

On the Pi:

```bash
nano ~/TubeDisplay/config.yaml
```

- Under `stations:`, list your stations (see the README for finding IDs).
- To use the screen's side keys, find the block that starts
  `# Waveshare 3.2inch RPi LCD (B)` and remove the `# ` from its `buttons:` line and the three
  lines under it. The keys then do:

  | Key | Press | Hold for 1 second |
  | --- | --- | --- |
  | KEY1 | Next station | Previous station |
  | KEY2 | Next train | Previous train |
  | KEY3 | Next line filter | Previous line filter |

  If you'd rather have a key that shows the line map, change one of the three to
  `view-next`, e.g. `line-next: 24` becomes `view-next: 24`.

Save with Ctrl+O, Enter, Ctrl+X.

**Line map.** The small screen has a second view: a shrunk line diagram with the trains on
it. Tap **MAP** in the top corner to see it and tap the map to go back. To have the screen
swap between the two by itself, run `nano ~/.xinitrc` and put
`TUBEDISPLAY_PAGE="/display?kiosk=1&cycle=15"` at the start of the last line (the one
starting `exec`), so it reads `TUBEDISPLAY_PAGE="/display?kiosk=1&cycle=15" exec ...`.
That swaps every 15 seconds.

## 8. Install TubeDisplay

```bash
bash ~/TubeDisplay/deploy/install-pi.sh
sudo reboot
```

The script installs everything, starts the backend at boot, and sets the Pi to log in by
itself and open the display full screen. After the reboot, the display appears on the 3.2"
screen after about a minute. It picks the compact layout automatically.

Touch: tap the card for the next train, a row to show that train, the station name for the
next station, and the line chip to filter by line. The touch is resistive, so press firmly
(a fingernail works well).

## Later

- **Update to the latest code:** `cd ~/TubeDisplay && git pull && bash deploy/install-pi.sh && sudo reboot`
- **After changing `config.yaml` or `.env`:** `sudo systemctl restart tubedisplay`
- **Is the backend running?** `systemctl status tubedisplay`, or its log: `journalctl -u tubedisplay -f`

## If something's wrong

| Problem | Fix |
| --- | --- |
| Screen white or blank | Step 4: lower the speed, and check the screen is fully seated on pins 1–26 |
| Text console shows but no display | `journalctl -u tubedisplay -n 50` for backend errors; check the Pi has internet |
| Display shows but says "LOADING" or "CONNECTION LOST" | The backend isn't answering: `sudo systemctl restart tubedisplay` and check its log |
| Taps land in the wrong place | See "Fixing touch" below |
| Side keys do nothing | Check the `buttons:` block is uncommented and properly indented, then restart the service |

### Fixing touch

If taps are mirrored or swapped, create a touch settings file:

```bash
sudo mkdir -p /etc/X11/xorg.conf.d
sudo nano /etc/X11/xorg.conf.d/99-touch.conf
```

Paste this, choosing the `TransformationMatrix` line for your problem (keep only one):

```
Section "InputClass"
    Identifier "SPI touchscreen"
    MatchIsTouchscreen "on"
    # Left and right swapped:
    Option "TransformationMatrix" "-1 0 1 0 1 0 0 0 1"
    # Up and down swapped:
    # Option "TransformationMatrix" "1 0 0 0 -1 1 0 0 1"
    # Both swapped:
    # Option "TransformationMatrix" "-1 0 1 0 -1 1 0 0 1"
    # Moving across goes up/down (axes swapped):
    # Option "TransformationMatrix" "0 1 0 1 0 0 0 0 1"
EndSection
```

Save, then `sudo reboot`. If it's still off, try another line.
