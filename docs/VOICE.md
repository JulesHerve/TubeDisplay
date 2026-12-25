# "Hey Tube": the voice assistant

Say **"Hey Tube, take me to Oxford Circus"**. The display shows the journey from your home, and
a voice tells you when to leave and which trains to take.

It's an optional extra on the `voice-assistant` branch. The display works the same without it.

## What to buy

| Part | Notes |
| --- | --- |
| USB microphone | Any plug-in USB microphone Linux knows as a sound card, which is nearly all of them. One made for conference calls hears you better from across a room than a tiny plug-in stub. |
| Speaker | One with its own power and a 3.5mm plug, for the Pi 3B's headphone socket. Or a USB speaker. |

A USB speakerphone does both jobs in one.

## Try it without them

The journey planner needs nothing extra. On the display, tap the arrow at the top right. On the
phone page, use the **Journey** tab.

You can also type what you would say. With TubeDisplay running, in another terminal:

```bash
python -m tubedisplay.voice --text "take me to oxford circus"
```

This prints what it would say, and shows the journey on the display.

## Set it up on the Pi

Do this once the microphone and speaker are plugged in:

```bash
cd ~/TubeDisplay
git fetch && git switch voice-assistant
bash deploy/install-pi.sh
bash deploy/install-voice.sh
sudo reboot
```

Then set your home postcode on the phone page, if you haven't already.

To go back: `sudo systemctl disable --now tubedisplay-voice`, then
`git switch claude/laughing-bohr-301bmd` and reboot.

## What you can say

Start with **"Hey Tube"**. Carry on in one breath, or wait for the chime.

- "Take me to Stratford"
- "How do I get to King's Cross?"
- "When should I leave for work?" (for a place you saved in the phone page's **Journey** tab)
- "Never mind"

It knows every Tube, Overground, Elizabeth line, DLR and tram station, and your saved places. It
doesn't know addresses or postcodes: save those as places first,
with names made of ordinary words ("Work", "Football"). Its log says if it can't listen for a name.

There are two Edgware Road stations. "Edgware Road" gets the Bakerloo line one; say "Edgware Road
Circle line" for the other.

## Privacy

Everything you say is recognised on the Pi by [Vosk](https://alphacephei.com/vosk/). No sound is
saved or sent anywhere. TfL is sent your home location and where you're going, as for any journey.

To stop it listening: `sudo systemctl stop tubedisplay-voice`, or unplug the microphone.

## How well it works

Tested with computer-made British voices, not yet with a real microphone or on a Pi:

- **Stations:** all 456, said 5 ways each (3 voices, some faster or slower with background noise).
  About 97% were right. Most of the rest got "Sorry, I didn't catch that".
- **Wake phrase:** 48 out of 48 heard. No false alarms in 11 minutes of other talk, including
  "hey dude" and "hey, Tuesday".

Real rooms, a television and other accents will do worse. If it doesn't hear you, raise the
microphone level with `alsamixer` (F4 shows it).

It uses about 400MB of memory with the natural voice, which is a lot of a Pi 3B's 1GB, next to the
browser. If the Pi struggles, use the lighter robotic voice (about 200MB):
`rm ~/TubeDisplay/voice/voice.onnx*`, then restart the service. A Pi 4 or 5 has room to spare. The
natural voice also needs 64-bit Raspberry Pi OS; the installer checks.

## If something's wrong

| Problem | Try |
| --- | --- |
| Nothing happens | `journalctl -u tubedisplay-voice -f`, then say "Hey Tube". It logs when it hears you |
| "no sound from the microphone" | `arecord -l` should list it. Try another USB socket |
| No voice | `aplay -l` should list the speaker. `speaker-test -c1 -t wav` should talk |
| Wrong microphone or speaker | Add `--mic plughw:CARD=...` or `--speaker plughw:CARD=...` to the `ExecStart` line in `/etc/systemd/system/tubedisplay-voice.service`, using the names those commands show |

Credits: speech model by Alpha Cephei (Apache 2.0); voice from
[Piper](https://github.com/rhasspy/piper), trained on [OpenSLR 83](http://www.openslr.org/83/)
(CC BY-SA 4.0).
