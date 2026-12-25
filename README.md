# TubeDisplay

A home TfL departures display for a **Raspberry Pi 3B with an OSOYOO 3.5" 480×320 touch
screen**. A Python
backend polls the [TfL Unified API](https://api.tfl.gov.uk), and a full-screen web page
shows the next train with a big countdown, the trains after it, and a scrolling ticker of
line disruptions. Control it by touch (or optional buttons).
See [docs/HARDWARE.md](docs/HARDWARE.md) for what to buy and
[docs/PI-SETUP.md](docs/PI-SETUP.md) to set it up.

![The display at 480×320](docs/screenshots/display-480x320.png)

The JSON API can also drive other displays (e-ink, LED matrix, microcontrollers).

- **Line status** for the Tube, Elizabeth line, Overground (all six named lines), DLR and Trams,
  refreshed every 60s. Each line includes a simple `good` / `minor` / `severe` / `closed` category,
  the TfL wording, the disruption reason and the line colour.
- **Live departures** for a selected station, refreshed every 30s. Multi-mode hubs such as
  Stratford or Canary Wharf merge Tube, DLR, Elizabeth line and Overground into one board.
- **Switch station and line** from the display: keep a list of stations in `config.yaml` and cycle
  through them (and through the lines at each one) with simple POST calls, e.g. wired to buttons.
  The choice survives restarts.
- **At a glance**: each train's platform, how busy the station is, the weather, the walk from
  home, and closures planned for the coming week.
- **Next stops**: hold a finger on a train to see where it calls and when.
- **Journey planner**: tap the arrow at the top right and pick a place for the best trains from
  home, and when to leave.
- **"Hey Tube"** (optional): ask for a journey out loud. Needs a USB microphone and a speaker; see
  [docs/VOICE.md](docs/VOICE.md).
- **Phone page**: add stations, set your home postcode, control the display and change its
  Wi-Fi from your phone, at `http://<the Pi's address>:8000/settings`.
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

On a computer the page shows the same 480×320 layout, scaled up to fit the window.

### Display options

Add these to the `/display` URL, e.g. `/display?kiosk=1`:

| Option | Default | Effect |
| --- | --- | --- |
| `poll` | 5 | Seconds between refreshes (the backend still only asks TfL every 30s; this keeps countdowns current) |
| `kiosk` | off | `1` hides the mouse cursor |

**What's on screen.** The station name and line filter at the top. Under them the walk from
home, how busy the station is and the weather. Then a big card in the line's colour for the next train, the
trains after it, and the ticker: line problems now, then closures coming up this week on this
station's lines. Tap the card for the next train, a list row to show that train, the station
name for the next station, and the line chip to filter by line. **Hold** a train for about half
a second to see its next stops. Keyboard: ← → trains, ↑ ↓ stations, Enter for line.
Optional GPIO buttons are described in [docs/HARDWARE.md](docs/HARDWARE.md).

## The phone page

Open `/settings` on a phone on the same Wi-Fi. It has four tabs:

<img src="docs/screenshots/phone-remote.png" width="260" alt="The phone page's remote control">

- **Remote** picks the station and line on the display, and steps through its trains.
- **Journey** plans a journey from home to any station or postcode, puts it on the display, and
  saves places you go often.
- **Stations** adds (by searching), renames, reorders and removes stations, and picks which lines
  to show at each.
- **Set-up** takes your home postcode, for walking times and the weather, and changes the Pi's
  Wi-Fi.

What you set there is saved in `settings.json`, which is git-ignored. Once you have changed the
stations on your phone, the list in `config.yaml` is no longer used; delete `settings.json` to go
back to it.

There is no password: **anyone on your Wi-Fi can open the page**, including the postcode. Don't
forward its port on your router.

**Wi-Fi set-up.** With `--wifi-setup` (the Pi installer turns it on), the Pi opens its own
hotspot, `TubeDisplay`, after two minutes with no network. The screen shows the password and the
address to open. It looks for the usual Wi-Fi again every five minutes, so a router restart sorts
itself out.

## Journeys

<img src="docs/screenshots/journey-480x320.png" width="480" alt="A journey on the display: when to leave, each train, and when you arrive">

Tap the arrow at the top right, then a place. Each tap shows more of the journey, then another way
of getting there. Add places on the phone page's **Journey** tab.

### Where the extras come from

| | Source | Limits |
| --- | --- | --- |
| Platforms, next stops | TfL arrivals, filled in with timetabled journey times | Some trains have no platform until they are close |
| Walking times | TfL Journey Planner; walks too long for it are estimated from the distance | Needs a home postcode |
| Journeys | TfL Journey Planner, without buses or National Rail | Needs a home postcode. Up to three ways are shown |
| Crowding | TfL, compared with the station's usual peak | Mostly Tube stations |
| Planned closures | TfL, for the next 7 days | This station's lines only |
| Weather | [Open-Meteo](https://open-meteo.com), given your area to the nearest km or so | `weather: false` in `config.yaml` turns it off |

## Configuration

`config.yaml` holds the modes, refresh intervals, host/port and a starting list of stations (the
phone page is the easier way to change those). To find a station's ID:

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
| GET | `/api/trains/{id}/stops` | Next stops of a train on the current board (`id` from its departure entry) |
| GET | `/api/journeys/destinations` | Saved places and stations to plan journeys to |
| GET | `/api/journeys?to=…` | Ways there from home: a destination's `id`, a station ID or a postcode |
| POST | `/api/journeys/show` | The same, and shows it on the display: `{"to": "…"}` |
| GET, PUT | `/api/settings` · `/stations` · `/places` · `/home` | What the phone page saves. PUT the whole station list, or `{"postcode": "…"}` |
| GET, POST | `/api/wifi` · `/networks` · `/connect` | Wi-Fi status, scan and connect (Pi only) |
| GET | `/api/selection` | What's currently selected |
| PUT | `/api/selection` | `{"station_id": "HUBSRA", "line": "dlr"}` or `{"favourite": 1}`; omit `line` for all lines |
| POST | `/api/selection/station/next` · `/prev` | Cycle configured stations (resets the line filter) |
| POST | `/api/selection/line/next` · `/prev` | Cycle the line filter: all lines → each line → all lines |
| POST | `/api/input/{action}` | Simulate a button: `page-next`, `page-prev`, `station-next`, `station-prev`, `line-next`, `line-prev` |
| GET | `/api/events` | Server-sent events that tell open displays to page or refresh |
| GET | `/api/health` | Liveness and last status refresh time |
| GET | `/display` | The display UI |
| GET | `/settings` | The phone page |

Example departure entry:

```json
{
  "id": "-1438441699", "line_id": "jubilee", "line_name": "Jubilee", "mode": "tube",
  "colour": "#A0A5A9", "text_colour": "#000000",
  "destination": "Stanmore", "platform": "Westbound - Platform 13", "platform_number": "13",
  "direction": "outbound", "current_location": "At North Greenwich",
  "expected": "2026-11-12T20:58:10Z", "seconds": 95, "minutes": 1, "due": false
}
```

Countdowns (`seconds`, `minutes`, `due`) are recalculated on every request, so a display can
poll the backend more often than the backend polls TfL. They are based on TfL's own
countdown, so they stay correct even if the device's clock is wrong.

## Running on a Raspberry Pi

Follow [docs/PI-SETUP.md](docs/PI-SETUP.md): it covers the SD card, attaching the screen,
and `deploy/install-pi.sh`, which sets up the screen's driver, installs TubeDisplay, starts
the backend at boot and opens the display full screen.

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
  extras.py      walking, crowding, weather, closures, next stops
  background.py  cache that refreshes without making the display wait
  journeys.py    journeys from home; stations.json lists every station
  voice/         the "Hey Tube" assistant, a separate program
  user_settings.py  what the phone page saves (settings.json)
  wifi.py        Wi-Fi set-up and hotspot, through NetworkManager
  names.py       tidies TfL's station and platform names
  api.py         FastAPI routes
  models.py      JSON response shapes (the contract for the display)
  lines.py       line colours, mode names, status categories
  buttons.py     Raspberry Pi GPIO buttons
  preview.py     terminal preview client
  static/        display UI (HTML/CSS/JS, bundled DotGothic16 font, SIL OFL)
deploy/          Pi installer (screen driver, service, kiosk) and Chromium launcher
docs/            hardware and Pi setup guides
```
