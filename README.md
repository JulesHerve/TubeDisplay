# TubeDisplay: Singapore

A home departures display for **Singapore's MRT**, on a **Raspberry Pi 3B with an OSOYOO 3.5"
480×320 touch screen**. A Python backend polls [LTA DataMall's API](https://datamall.lta.gov.sg), and a full-screen
web page shows the next trains, the walk from home, the weather and a ticker of disruptions.

![The Singapore display at 480×320, with sample data](docs/screenshots/display-480x320.png)

- **Signs like the MRT's**: station codes in their line's colour, English and Chinese names, *Towards …*.
- **Timetable plus live changes**: LTA publishes the MRT timetable and a feed of changes to it. Trains without a live time say *Scheduled*. The first start takes a minute or so longer, while the timetable is imported.
- **Next stops**: hold a finger on a train to see where it calls and when.
- **Phone page**: add stations, set your home address, control the display and change its Wi-Fi
  from your phone, at `http://<the Pi's address>:8000/settings`.
- **Keeps working through outages**: the last good data stays up, marked as delayed.

**Other cities** are on their own branches: `london`, `washington`, `boston`, `paris`,
`singapore` and `sydney`. The screen, the Pi set-up and the phone page are the same.

See [docs/PI-SETUP.md](docs/PI-SETUP.md) to set up the Pi and
[docs/HARDWARE.md](docs/HARDWARE.md) for what to buy.

## Your API key

Get one from <https://datamall.lta.gov.sg>. Use **Request for API access**; the account key comes by email. Then:

```bash
cp .env.example .env
```

and put the key after `LTA_ACCOUNT_KEY=` in `.env`. That file is git-ignored; never put the key in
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

The coloured card is the next train; the rows below are the ones after it. The badges before the station's name are its codes.

Tap the next train for the one after it, a row to show that train, the station name for the next
station, and the top right corner to show one line at a time. **Hold** a train for half a second to
see its next stops. After 30 seconds the display goes back to the next train. Keyboard: ← → trains,
↑ ↓ stations, Enter for line. Optional GPIO buttons are in [docs/HARDWARE.md](docs/HARDWARE.md).

`/display?kiosk=1` hides the mouse cursor; `?poll=5` sets the seconds between screen updates.

## Where everything comes from

| | Source | Limits |
| --- | --- | --- |
| Departures | LTA's GTFS timetable, corrected by its GTFS-Realtime trip updates | LTA has no "next train" feed like the ones on the platforms, so trains are as good as the timetable unless a live update covers them |
| Where the train is, platform | Worked out from the trip updates; platform from the timetable | Hidden when there is nothing live |
| Disruptions | LTA train service alerts | Major disruptions |
| Next stops | The timetable, with live changes |  |
| Station codes, Chinese names | A table in `stations.py` | Four Sengkang LRT stations have no Chinese name there yet |
| Crowding | LTA station crowd density | Low, moderate or high, every 10 minutes |
| Walking time | Your home's coordinates, then an estimate | A straight line plus 30%, at 80 metres a minute |
| Weather | [Open-Meteo](https://open-meteo.com), given your area to the nearest km or so | `weather: false` in `config.yaml` turns it off |

The backend refreshes every 60s for live updates and alerts, 5 minutes for crowding, once a day for the timetable, and only for the station on screen.

## Stations

The easiest way is the phone page (**Stations**, then search and **Add**). What you set there is
saved in `settings.json`, and from then on the list in `config.yaml` is ignored; delete
`settings.json` to go back to it. In `config.yaml`, give an `id:` (find one with
`/api/stations/search?q=…`) or a `name:`, and optionally a `label:` and `lines:`
(NSL, EWL, CGL, NEL, CCL, DTL, TEL, BPL, SLRT, PLRT).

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
  "id": "…", "line_id": "EWL", "line_name": "East West Line", "short": "EWL",
  "colour": "#009645", "text_colour": "#FFFFFF", "destination": "Pasir Ris",
  "platform": "B", "seconds": 131, "minutes": 2, "word": null, "live": false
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
  city.py        Singapore: its API, lines and wording
  gtfs.py        the timetable, kept in a small database (gtfs.sqlite)
  stations.py    station codes and Chinese names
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

Everything except `city.*`, `fonts.css`, the fonts, `gtfs.py` and the settings files is the same on the
`washington`, `boston`, `paris`, `singapore` and `sydney` branches, so a fix to a shared file can be
cherry-picked across. `london` is the original app, with its own backend.
