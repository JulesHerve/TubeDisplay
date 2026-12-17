# Hardware guide

The UI is designed for a **16:10 landscape screen at 1280×800**. It scales to any
size and also works on 16:9 (1920×1080), where the layout gets a little wider.

## What to buy

| Part | Pick | Approx. price | Notes |
| --- | --- | --- | --- |
| Computer | Raspberry Pi 5, 2GB | ~£70 | Prices rose in Oct 2026 (memory shortages). A Pi 4 2GB also works. 1GB is possible but tight for Chromium; use `?lite=1`. |
| Power | Official 27W USB-C PSU | ~£12 | Pi 5 needs a proper 5V/5A supply. |
| Storage | 32GB microSD (A1/A2) | ~£8 | |
| Cable | Micro-HDMI to HDMI (short) | ~£5 | Pi 4/5 have micro-HDMI ports. |

### Screens

| Option | Screen | Approx. price | Input |
| --- | --- | --- | --- |
| **A. Recommended** | 10.1" IPS **HDMI** capacitive touch, 1280×800 (Waveshare, sold by The Pi Hut) | £76 (bare) – £107 (with case, stand, cables) | Touch over USB, no drivers needed |
| B. Bigger touch | 13.3" IPS HDMI capacitive touch, 1920×1080 (Waveshare 13.3" HDMI LCD (H)) | ~$145–210 | Touch over USB |
| C. Biggest for the money | 13.3"–15.6" 1080p portable USB-C/HDMI monitor, non-touch | ~£60–90 | Add buttons (below) |

Option A matches the design exactly (1280×800) and the on-screen controls are made
for touch, so nothing else is needed. Buttons save about £30–50 over a touch panel
at the same size, so they mostly make sense with option C.

> When buying a 10.1" Waveshare, check it says **HDMI**. A similar-looking **DSI** version
> plugs into the Pi's ribbon connector instead and is a different setup.

## Controls

Everything can be done by touch, keyboard or physical buttons:

| Action | Touch | Keyboard / USB keypad | Button action |
| --- | --- | --- | --- |
| Next / previous train | ‹ › on the card, or swipe | → / ← | `page-next` / `page-prev` |
| Next station | Tap the station name | ↓ (↑ for previous) | `station-next` (hold: previous) |
| Next line filter | Tap the line pill or the "All lines" hint | Enter | `line-next` (hold: previous) |
| Departures ↔ line map (small screen only) | Tap **MAP**, tap the map to go back | M | `view-next` |

## Option 1: GPIO buttons (cheapest, a little wiring)

### Parts (~£10–15)

- 4 × momentary push buttons. Either:
  - **16mm metal panel buttons** ("anti-vandal", momentary, normally open): neat and flat, or
  - **24mm or 30mm arcade buttons**: chunky and satisfying, with spade terminals.
- Female-to-female jumper (Dupont) wires, ~20cm.
- For arcade buttons: 2.8mm or 4.8mm female spade connectors (match the switch) so you don't
  need to solder.
- Something to mount them in: a small ABS project box (~£5) or a 3D-printed/wooden strip.

No resistors are needed: the Pi's internal pull-ups are used.

### Wiring

Each button has two terminals. One goes to a GPIO pin; the other goes to ground.
Chain the ground side of all four buttons together with one wire, then to a GND pin.
These pins are all on the outer row of the header, next to each other:

```
Pi 40-pin header (outer row, bottom end)       button
  pin 29  GPIO5  ─────────────────────────── [ ‹ prev train  ] ─┐
  pin 31  GPIO6  ─────────────────────────── [ › next train  ] ─┤
  pin 33  GPIO13 ─────────────────────────── [ station       ] ─┤
  pin 35  GPIO19 ─────────────────────────── [ line          ] ─┤
  pin 39  GND    ───────────────────────────────────────────────┘ (shared ground)
```

Arcade-button microswitches have three terminals: use **COM** and **NO**
(normally open), not NC.

Then enable them in `config.yaml`:

```yaml
buttons:
  page-prev: 5
  page-next: 6
  station-next: 13
  line-next: 19
button_hold_time: 1.0   # hold station/line for 1s to go backwards
```

### Attaching them to the screen

1. **Button bar under the screen (easiest).** Drill four holes in the lid of a slim
   project box (a step drill bit makes clean 16mm holes). Fix the box to the bottom
   bezel or the stand with 3M VHB tape or heavy-duty velcro. Run the jumper wires
   round the back to the Pi.
2. **Line them up with the UI.** Put ‹ › on the right, under the departure card, and
   Station / Line on the left, under the line diagram, so each button sits near what
   it changes.
3. **Pi on the back of the screen.** Most 10–15" panels have VESA holes or the Pi
   mounting holes on the back; otherwise velcro it. Keep the HDMI, touch USB and
   button wires short and tidy.
4. **Frame it (optional).** A simple wooden picture-frame-style surround with the
   buttons in its lower edge makes it look like a finished sign.

## Option 2: USB macro keypad (no wiring at all)

A 3- or 4-key programmable USB keypad (~£10–20) acts as a keyboard. Program the keys
to **←, →, ↓ and Enter** and plug it into the Pi. The UI already responds to those
keys. Stick it to the bezel with VHB tape. This also works if you use a mini PC
instead of a Pi.

## Small screen: 3.2" Pi LCD

For a small, cheap build, the **Waveshare 3.2inch RPi LCD (B)** (320×240, resistive
touch) plugs straight onto the GPIO header of a Pi 3B, 4 or 5. The display switches to
its compact layout automatically at this size.

> Don't confuse it with the **3.2inch 320x240 Touch LCD (D)**: that one is a parallel-bus
> module for microcontrollers and isn't practical to use with a Pi.

Things to know:

- **Setup is manual on current Raspberry Pi OS.** Waveshare's one-step `LCD32-show`
  script is for older releases; follow their
  [manual configuration guide](https://www.waveshare.com/wiki/3.2inch_RPi_LCD_(B)_Manual_Configuration)
  (a device-tree overlay plus `fbcp`, which copies the HDMI picture onto the small screen).
  Set the desktop resolution to 320×240 as the guide describes, so the picture isn't
  scaled down.
- **Full step-by-step guide:** [PI-3B-SMALL-SCREEN.md](PI-3B-SMALL-SCREEN.md), from
  attaching the screen to a working display. The display picks its compact layout by itself.
- **Controls:** use the touchscreen, or the screen's three side keys, which TubeDisplay
  can use (see the guide). Resistive touch needs a firm press; a fingernail works well.
- **Pi 3B:** it has 1GB of memory, which is enough for this, but the browser starts slowly.
  The compact layout already uses the plain ticker, which is easier on slower Pis.
