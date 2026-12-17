# Hardware guide

TubeDisplay is made for a **3.2" 320×240 screen on a Raspberry Pi**. Setting it up step
by step: [PI-3B-SMALL-SCREEN.md](PI-3B-SMALL-SCREEN.md).

## What to buy

| Part | Pick | Notes |
| --- | --- | --- |
| Computer | Raspberry Pi 3B (or 3B+, 4, 5) | 1GB is enough. The browser starts slowly on a 3B, then runs fine. |
| Screen | **Waveshare 3.2inch RPi LCD (B)**, 320×240, resistive touch | Plugs straight onto the GPIO header. Has three side keys TubeDisplay uses. |
| Power | Official 5V 2.5A micro-USB supply (Pi 3B) | A weak phone charger causes freezes and SD-card corruption. |
| Storage | 16–32GB microSD (A1) | |

> Don't confuse the screen with the **3.2inch 320x240 Touch LCD (D)**: that one is a
> parallel-bus module for microcontrollers and isn't practical to use with a Pi.

Things to know:

- **Setup is manual on current Raspberry Pi OS.** Waveshare's one-step `LCD32-show`
  script is for older releases; the guide follows their
  [manual configuration](https://www.waveshare.com/wiki/3.2inch_RPi_LCD_(B)_Manual_Configuration)
  (a device-tree overlay plus `fbcp`, which copies the HDMI picture onto the small screen).
- **Touch** is resistive: it needs a firm press, and a fingernail works well.

## Controls

| Action | Touch | Side key | Keyboard / USB keypad | Button action |
| --- | --- | --- | --- | --- |
| Next train | Tap the big card | KEY2 (hold: previous) | → (← previous) | `page-next` / `page-prev` |
| Show a later train | Tap it in the list | | | |
| Next station | Tap the station name | KEY1 (hold: previous) | ↓ (↑ previous) | `station-next` / `station-prev` |
| Next line filter | Tap the line chip | KEY3 (hold: previous) | Enter | `line-next` / `line-prev` |

The side keys work once their block in `config.yaml` is uncommented (see the guide,
step 7). After 30 seconds without a press the card goes back to the next train.

## Extra buttons (optional)

The screen covers only pins 1–26 of the Pi's 40-pin header, so pins 27–40 are free for
bigger buttons, e.g. in a box under the screen.

### Parts (~£10)

- Momentary push buttons: **16mm metal panel buttons** (normally open) or **24/30mm arcade
  buttons** (use the **COM** and **NO** terminals, not NC).
- Female-to-female jumper (Dupont) wires, ~20cm. For arcade buttons, female spade
  connectors that match the switch, so you don't need to solder.

No resistors are needed: the Pi's internal pull-ups are used.

### Wiring

One terminal of each button goes to a GPIO pin; chain the other terminals together and
take them to a GND pin:

```
Pi 40-pin header (outer row, bottom end)       button
  pin 29  GPIO5  ─────────────────────────── [ ‹ prev train  ] ─┐
  pin 31  GPIO6  ─────────────────────────── [ › next train  ] ─┤
  pin 33  GPIO13 ─────────────────────────── [ station       ] ─┤
  pin 35  GPIO19 ─────────────────────────── [ line          ] ─┤
  pin 39  GND    ───────────────────────────────────────────────┘ (shared ground)
```

Then add them to the `buttons:` block in `config.yaml`, alongside the side keys if you use
them (each pin can be used once):

```yaml
buttons:
  page-prev: 5
  page-next: 6
  station-next: 13
  line-next: 19
button_hold_time: 1.0   # hold a button for 1s to go the other way
```

## USB macro keypad (no wiring)

A 3- or 4-key programmable USB keypad (~£10–20) acts as a keyboard. Program the keys to
**←, →, ↓ and Enter** and plug it into the Pi; the display already responds to those keys.
