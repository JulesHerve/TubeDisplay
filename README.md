# TubeDisplay

Backend for a home TfL display. It polls the [TfL Unified API](https://api.tfl.gov.uk)
and serves a small JSON API that any display can read: an e-ink panel, an LED matrix,
an LCD on a Raspberry Pi, a browser kiosk or a Wi-Fi microcontroller.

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

In another terminal, see what a display would show:

```bash
python -m tubedisplay.preview --watch 30
```

Interactive API docs are at <http://127.0.0.1:8000/docs>.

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
| GET | `/api/health` | Liveness and last status refresh time |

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

`deploy/tubedisplay.service` is a systemd unit. Edit the paths and user in it, then:

```bash
sudo cp deploy/tubedisplay.service /etc/systemd/system/
sudo systemctl enable --now tubedisplay
```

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
  preview.py     terminal preview client
```
