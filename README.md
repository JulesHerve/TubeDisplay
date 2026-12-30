# TubeDisplay: Boston

A home departures display for **Boston's subway (the T)**, on a **Raspberry Pi 3B with an OSOYOO 3.5"
480×320 touch screen**. A Python backend polls [the MBTA's API](https://api-v3.mbta.com), and a full-screen
web page shows the next trains, the walk from home, the weather and a ticker of disruptions.

![The Boston display at 480×320, with sample data](docs/screenshots/display-480x320.png)

- **Signs like the T's**: the next train on a band of its line's colour, with Green Line branches lettered B, C, D and E.
- **Where the train is**, how full it is where the train reports it, and whether it runs inbound or outbound.
- **Next stops**: hold a finger on a train to see where it calls and when.
- **Phone page**: add stations, set your home address, control the display and change its Wi-Fi
  from your phone, at `http://<the Pi's address>:8000/settings`.
- **Keeps working through outages**: the last good data stays up, marked as delayed.

**Other cities** are on their own branches: `london`, `washington`, `boston`, `paris`,
`singapore` and `sydney`. The screen, the Pi set-up and the phone page are the same.

See [docs/PI-SETUP.md](docs/PI-SETUP.md) to set up the Pi and
[docs/HARDWARE.md](docs/HARDWARE.md) for what to buy.

## Your API key

Get one from <https://api-v3.mbta.com>. It works without a key at 20 requests a minute; with one the limit is 1,000. Then:

```bash
cp .env.example .env
```

and put the key after `MBTA_API_KEY=` in `.env`. That file is git-ignored; never put the key in
`config.yaml`.

## Quick start on a computer

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m tubedisplay
```

Open <http://127.0.0.1:8000/display>. The page is the same 480×320 layout, scaled up to fit the
window. There is also a text version for the terminal, `python -m tubedisplay.preview --watch 30`,
and API docs at <http://127.0.0.1:8000/docs>.

## Using the display

The coloured band is the next train; the rows below are the ones after it. The dots at the top right are the station's lines.

Tap the next train for the one after it, a row to show that train, the station name for the next
station, and the top right corner to show one line at a time. **Hold** a train for half a second to
see its next stops. After 30 seconds the display goes back to the next train. Keyboard: ← → trains,
↑ ↓ stations, Enter for line. Optional GPIO buttons are in [docs/HARDWARE.md](docs/HARDWARE.md).

`/display?kiosk=1` hides the mouse cursor; `?poll=5` sets the seconds between screen updates.

## Where everything comes from

| | Source | Limits |
| --- | --- | --- |
| Departures, ARR/BRD, positions | MBTA predictions and vehicles | Minutes are rounded as the MBTA asks apps to |
| Disruptions | MBTA alerts, now and in the next 7 days | This station's lines only; lifts and escalators are left out |
| Next stops | This train's own predictions |  |
| Crowding | How full the next train is | Only lines whose trains report it; hidden otherwise |
| Walking time | US Census Bureau address finder, then an estimate | A straight line plus 30%, at 80 metres a minute |
| Weather | [Open-Meteo](https://open-meteo.com), given your area to the nearest km or so | `weather: false` in `config.yaml` turns it off |

The backend refreshes every 15s for departures, 60s for alerts, and only for the station on screen.

## Stations

The easiest way is the phone page (**Stations**, then search and **Add**). What you set there is
saved in `settings.json`, and from then on the list in `config.yaml` is ignored; delete
`settings.json` to go back to it. In `config.yaml`, give an `id:` (find one with
`/api/stations/search?q=…`) or a `name:`, and optionally a `label:` and `lines:`
(Red, Mattapan, Orange, Blue, Green-B, Green-C, Green-D, Green-E).

There is no password: **anyone on your Wi-Fi can open the phone page**, including your address.
Don't forward its port on your router.

## API

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/api/display` | **Everything a display needs in one call**. `?limit=8` |
| GET | `/api/status` · `/api/lines` | Disruptions now · the selected station's lines and how each is running |
| GET | `/api/stations` · `/search?q=…` · `/{id}` | Your stations · find one · one station |
| GET | `/api/arrivals` · `/{id}` | Departures here · at any station. `?line=…&limit=5` |
| GET | `/api/trains/{id}/stops` | Next stops of a train on the current board |
| GET, PUT | `/api/selection` | `{"station_id": "…", "line": "…"}` or `{"favourite": 1}` |
| POST | `/api/selection/station/next` · `/line/next` | Cycle stations or lines (or `/prev`) |
| POST | `/api/input/{action}` | A button press: `page-`, `station-` or `line-`, then `next` or `prev` |
| GET, PUT | `/api/settings` · `/stations` · `/home` | What the phone page saves |
| GET, POST | `/api/wifi` · `/networks` · `/connect` | Wi-Fi set-up (Pi only) |
| GET | `/api/events` · `/api/health` | Server-sent events for open displays · liveness |

A departure:

```json
{
  "id": "prediction-…", "line_id": "Red", "line_name": "Red Line", "short": "",
  "colour": "#DA291C", "text_colour": "#FFFFFF", "destination": "Alewife",
  "direction": "Outbound", "location": "At Downtown Crossing",
  "seconds": 118, "minutes": 2, "word": null, "live": true
}
```

## Development

```bash
pip install -e ".[dev]"
pytest
```

Tests run offline, on made-up responses in the shape the API documents.

```
tubedisplay/
  city.py        Boston: its API, lines and wording
  census.py      finds US addresses, for walking times
  provider.py    what a city has to supply
  service.py     polling, caching, stations and selection
  weather.py     Open-Meteo
  api.py         FastAPI routes; models.py has the JSON shapes
  config.py, user_settings.py   config.yaml + .env, and what the phone page saves
  wifi.py, buttons.py, preview.py
  static/        city.js, city.css, fonts.css: this city's look
                 display.*, settings.*: shared by every city
deploy/          Pi installer (screen driver, service, kiosk)
docs/            hardware and Pi set-up guides
```

Everything except `city.*`, `fonts.css`, the fonts, `census.py` and the settings files is the same on the
`washington`, `boston`, `paris`, `singapore` and `sydney` branches, so a fix to a shared file can be
cherry-picked across. `london` is the original app, with its own backend.
