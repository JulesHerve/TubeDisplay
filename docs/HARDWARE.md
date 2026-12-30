# Hardware guide

TubeDisplay is made for the **OSOYOO 3.5" 480×320 touch screen on a Raspberry Pi 3B**.
Setting it up step by step: [PI-SETUP.md](PI-SETUP.md).

## What to buy

| Part | Pick | Notes |
| --- | --- | --- |
| Computer | Raspberry Pi 3B (or 3B+) | 1GB is enough. The browser starts slowly on a 3B, then runs fine. |
| Screen | **OSOYOO 3.5" 480×320 SPI touch screen** (model 2022013800) | Plugs straight onto the GPIO header (pins 1–26). Resistive touch, no side keys. |
| Power | Official 5V 2.5A micro-USB supply (Pi 3B) | A weak phone charger causes freezes and SD-card corruption. |
| Storage | 16–32GB microSD (A1) | |

Things to know:

- **Setup:** `deploy/install-pi.sh` follows OSOYOO's own instructions for the Pi 3 on
  current Raspberry Pi OS ([osoyoo.com/?p=60956](https://osoyoo.com/?p=60956)): a
  device-tree overlay (`osoyoo35b`) for the screen's ILI9486 panel and ADS7846 touch chip,
  with the KMS graphics driver turned off and X11 drawing straight to the screen
  (`/dev/fb1`). The older one-step `LCD35-show` scripts are for releases before Bookworm:
  don't use them.
- **Speed:** the screen is fed over SPI, about 20 frames a second at most. Fine for
  TubeDisplay, which only changes a few small areas at a time.
- **Touch** is resistive: it needs a firm press, and a fingernail works well.
- **HDMI:** the Pi's HDMI port still works, but X11 uses only the small screen.

## Controls

| Action | Touch | Keyboard / USB keypad | Button action |
| --- | --- | --- | --- |
| Next train | Tap the big card | → (← previous) | `page-next` / `page-prev` |
| Show a later train | Tap it in the list | | |
| A train's next stops | Hold the card or a row for half a second | | |
| Next station | Tap the station name | ↓ (↑ previous) | `station-next` / `station-prev` |
| Next line filter | Tap the top right corner | Enter | `line-next` / `line-prev` |

After 30 seconds without a press the card goes back to the next train.

## Extra buttons (optional)

The touch screen does everything, but physical buttons are handy on a shelf. The screen
covers only pins 1–26 of the Pi's 40-pin header, so pins 27–40 are free for buttons, e.g.
in a box under the screen. Reach them from the side of the screen, by the USB ports.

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

Then uncomment the `buttons:` block in `config.yaml` (remove the `# ` from each line) and
run `sudo systemctl restart tubedisplay`:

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
