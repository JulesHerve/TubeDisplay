# TubeDisplay

A home TfL departures display. A Python backend polls the
[TfL Unified API](https://api.tfl.gov.uk), and a full-screen web UI shows a strip map
of your line with approaching trains, a big countdown card, and a scrolling
dot-matrix ticker of disruptions. It's made for a Raspberry Pi and a 10–15" screen,
with touch or physical buttons. See [docs/HARDWARE.md](docs/HARDWARE.md) for what to buy.

The JSON API can also drive other displays (e-ink, LED matrix, microcontrollers).

- **Line status** for the Tube, Elizabeth line, Overground (all six named lines), DLR and Trams,
  refreshed every 60s. Each line includes a simple `good` / `minor` / `severe` / `closed` category,
  the TfL wording, the disruption reason and the line colour.
- **Live departures** for a selected station, refreshed every 30s. Multi-mode hubs such as
  Stratford or Canary Wharf merge Tube, DLR, Elizabeth line and Overground into one board.
- **Switch station and line** from the display: keep a list of stations in `config.yaml` and cycle
  through them (and through the lines at each one) with simple POST calls, e.g. wired to buttons.
  The choice survives restarts.
- **Keeps working through outages**: if TfL can't be reached, the last good data is served and
  flagged as `stale`.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m tubedisplay              # serves on http://127.0.0.1:8000
```

Open <http://127.0.0.1:8000/display> for the display UI. Interactive API docs are at
<http://127.0.0.1:8000/docs>, and there's a text preview for the terminal:

```bash
python -m tubedisplay.preview --watch 30
```

### Display UI options

Add these to the `/display` URL, e.g. `/display?kiosk=1&cards=5`:

| Option | Default | Effect |
| --- | --- | --- |
| `cards` | 3 | How many departures the card pages through |
| `span` | 2 | Stations shown either side of yours on the line diagram |
| `poll` | 5 | Seconds between refreshes (the backend still only asks TfL every 30s) |
| `kiosk` | off | `1` hides the mouse cursor |
| `lite` | off | `1` turns off the LED ticker effect, for slower hardware |
| `layout` | auto | `compact` or `full` to force a layout. Screens 480px wide or less get the compact layout automatically |
| `view` | departures | Compact layout only: `map` starts on the line map |
| `cycle` | off | Compact layout only: swap between departures and the line map every this many seconds (pauses for 30s after a button press) |

**Compact layout (small screens).** On screens 480px wide or less, such as a 3.2" 320×240
Pi LCD or a phone, the display switches to a simpler layout: the station name, a big card for
the next train, a list of the trains after it, and the ticker. Tap the card for the next train,
a list row to show that train, the station name for the next station, and the line chip to
filter by line. Tap **MAP** (or press `m`) for a shrunk version of the line diagram, with
the trains on it; tap the map to go back. See [docs/HARDWARE.md](docs/HARDWARE.md#small-screen-32-pi-lcd).

![Compact layout at 320×240](docs/screenshots/display-compact-320x240.png)
![Compact line map at 320×240](docs/screenshots/display-compact-map-320x240.png)

Touch: tap ‹ › or swipe the card for other trains, tap the station name for the next
station, and tap the line pill for the next line filter. Keyboard: ← → trains,
↑ ↓ stations, Enter for line.

## Configuration

Everything lives in [`config.yaml`](config.yaml): modes, refresh intervals, host/port and your
stations. To find a station's ID:

```bash
curl "http://127.0.0.1:8000/api/stations/search?q=oxford%20circus"
```

Then add it under `stations:`. Use `id:` (exact), or `name:` (the first search match is used),
an optional `label:` and an optional `lines:` filter:

```yaml
stations:
  - id: HUBSRA
    label: Stratford
  - name: Highbury & Islington
    lines: [victoria, windrush, mildmay]
```

**API key (optional).** TfL works without one, but a free key from
<https://api-portal.tfl.gov.uk> raises the rate limit. Copy `.env.example` to `.env` and set
`TFL_APP_KEY`. `.env` is git-ignored.

If the display is a separate device on your network, set `host: 0.0.0.0` in `config.yaml`.

## API

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/api/display` | **Everything a display needs in one call**: status, current selection, departures. `?limit=8&disrupted=true` |
| GET | `/api/status` | All lines. `?mode=tube` to filter by mode, `?disrupted=true` to show only problems |
| GET | `/api/status/{line_id}` | One line, e.g. `/api/status/northern` |
| GET | `/api/stations` | Your configured stations (with any errors resolving them) |
| GET | `/api/stations/search?q=…` | Find stations by name |
| GET | `/api/stations/{id}` | A station's lines and the TfL stop IDs behind it |
| GET | `/api/arrivals` | Departures for the current selection |
| GET | `/api/arrivals/{id}` | Departures for any station. `?line=victoria&limit=5` |
| GET | `/api/selection` | What's currently selected |
| PUT | `/api/selection` | `{"station_id": "HUBSRA", "line": "dlr"}` or `{"favourite": 1}`; omit `line` for all lines |
| POST | `/api/selection/station/next` · `/prev` | Cycle configured stations (resets the line filter) |
| POST | `/api/selection/line/next` · `/prev` | Cycle the line filter: all lines → each line → all lines |
| POST | `/api/input/{action}` | Simulate a button: `page-next`, `page-prev`, `station-next`, `station-prev`, `line-next`, `line-prev`, `view-next` (small screen: departures ↔ map) |
| GET | `/api/events` | Server-sent events that tell open displays to page or refresh |
| GET | `/api/health` | Liveness and last status refresh time |
| GET | `/display` | The display UI |

Example departure entry:

```json
{
  "line_id": "jubilee", "line_name": "Jubilee", "mode": "tube",
  "colour": "#A0A5A9", "text_colour": "#000000",
  "destination": "Stanmore", "platform": "Westbound - Platform 13",
  "direction": "outbound", "current_location": "At North Greenwich",
  "expected": "2026-11-12T20:58:10Z", "seconds": 95, "minutes": 1, "due": false
}
```

Countdowns (`seconds`, `minutes`, `due`) are recalculated on every request, so a display can
poll the backend more often than the backend polls TfL. They are based on TfL's own
countdown, so they stay correct even if the device's clock is wrong.

## Running on a Raspberry Pi

Using the small 3.2" screen on a Pi 3B? Follow
[docs/PI-3B-SMALL-SCREEN.md](docs/PI-3B-SMALL-SCREEN.md) instead: it covers attaching the screen,
its driver, and `deploy/install-pi.sh`, which does steps 2–4 below in one go.

1. Flash **Raspberry Pi OS (64-bit, with desktop)** with Raspberry Pi Imager, then
   set it to log in to the desktop automatically (`sudo raspi-config` → System
   Options → Boot / Auto Login → Desktop Autologin). Turn off screen blanking
   (Display Options → Screen Blanking → No).
2. Install TubeDisplay. `--system-site-packages` lets it use the Pi's preinstalled
   `gpiozero` for buttons:
   ```bash
   git clone <this repo> ~/TubeDisplay && cd ~/TubeDisplay
   python3 -m venv --system-site-packages .venv
   .venv/bin/pip install -e .
   ```
3. Run the backend at boot. Edit the user and paths in `deploy/tubedisplay.service`, then:
   ```bash
   sudo cp deploy/tubedisplay.service /etc/systemd/system/
   sudo systemctl enable --now tubedisplay
   ```
4. Open the display full screen at login: add this line to `~/.config/labwc/autostart`
   (create it if needed):
   ```
   /home/pi/TubeDisplay/deploy/kiosk.sh &
   ```
5. Optional: wire up buttons ([docs/HARDWARE.md](docs/HARDWARE.md)) and uncomment
   `buttons:` in `config.yaml`, then `sudo systemctl restart tubedisplay`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests run offline against recorded TfL responses in `tests/fixtures/`.

## Layout

```
tubedisplay/
  config.py      settings from config.yaml + .env
  tfl_client.py  async TfL API client
  service.py     polling, caching, station resolution, selection state
  api.py         FastAPI routes
  models.py      JSON response shapes (the contract for the display)
  lines.py       line colours, mode names, status categories
  diagram.py     line strip map + placing trains from their reported location
  buttons.py     Raspberry Pi GPIO buttons
  preview.py     terminal preview client
  static/        display UI (HTML/CSS/JS, bundled DotGothic16 font, SIL OFL)
deploy/          systemd unit and Chromium kiosk launcher
docs/            hardware guide
```
