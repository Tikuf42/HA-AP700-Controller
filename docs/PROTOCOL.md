# Kessil AP700 local protocol

Documented for interoperability from packet captures of the official Kessil app driving real lamps, tests on
the lamps themselves, and the lamp firmware's command table. Firmware **V420**, model string `AP700`.
Unconfirmed points are marked as such.

## Transport
- Plain TCP on port **8899**, no authentication and no encryption. The Wi-Fi module is a serial-to-Wi-Fi bridge.
- **No discovery protocol.** The app finds lamps by connecting to every address in the subnet and asking for the
  serial number. Give each lamp a fixed address (DHCP reservation).
- Several commands can share one connection. The app does this, e.g. when it starts up.
- **The lamp serves one client at a time.** While the app holds a connection, other clients can get a connect
  timeout or refusal. Retry with backoff.
- The lamp can't keep up with a fast stream. While a slider is dragged, the app sends up to ~70 frames/s per lamp
  and about 40 % of the echoes never arrive. Space frames out.

## Frame
```
A9 | LEN | 01 00 CMD [args...] | CHK | 5C
LEN = len(01 00 CMD args) + 1
CHK = (256 - (LEN + sum(01 00 CMD args))) & 0xFF
```
Example, power on: `A9 05 01 00 27 01 D2 5C`.
Replies use the same framing. A reply can arrive as several frames in one TCP segment, and the lamp sometimes
sends the same reply twice, so split the stream on frame boundaries.

**Writes are acknowledged by an exact echo of the frame.** Queries are answered with a frame carrying the same command byte.

## Commands
The firmware handles these command bytes:
`01 02 03 05 08 09 0A 0F 10 15 16 17 18 19 1A 1B 20 22 27 28 29 30 31 32 6D 6E 71 72 75 76 78 79 7B 7C 7D 7E 82`.

| CMD | Name | Args / reply | Status |
|---|---|---|---|
| 0x01 | Set all channels | 12 × uint16 LE channel values (0–4095), 5 × `00`, intensity byte | verified |
| 0x03 | Read calibration pattern | pattern 1–66 → reply: pattern, 12 × uint16 LE | verified |
| 0x08 | Firmware version | → ASCII, e.g. `V420` | verified |
| 0x09 | Serial number | → ASCII, e.g. `KD…` | verified |
| 0x0F | Store 3 bytes | 3 args, reported back in status bytes 14–16 | meaning unknown |
| 0x10 | (intensity, color) | **no-op**: acknowledged, but the firmware ignores it | verified |
| 0x18 | Run preset / program | code: 30 Storm, 31 Rainbow, 32 Aurora, 33 Cloud, 99 stop effect, 100 "effects screen", 7 lamp program (as sent by the app) | verified on the lamps |
| 0x20 | Model | → ASCII `AP700` | verified |
| 0x27 | Power | `01` on, `00` off | verified |
| 0x28 | Query | → `01`. Sent by the app on start-up | meaning unknown |
| 0x29 | Status | → 23 bytes, see below | verified |
| 0x6D | Read clock | → 4 bytes: day of month, hour, minute, second (e.g. `06 11 11 27` = 6th, 17:17:39) | verified |
| 0x6E | Set clock | `00` + ASCII `yyyyMMddHHmmss` | verified (app sends it on start-up) |
| 0x76 | Find me | lamp blinks | |
| 0x15 / 0x16 / 0x19 / 0x1A / 0x1B | Program storage | see "Saving a program" below | partly decoded |
| 0x71–0x82 | Wi-Fi setup (SSID, password, mode, scan) | | not used here |

## Status reply (0x29)
23 payload bytes. Verified on two lamps by reading the status after actions in the app:

| byte | meaning |
|---|---|
| 0 | **power**: 1 on, 0 off |
| 1 | **mode**: `0x02` manual color (after 0x01), `0x09` the lamp's stored program, `0x0B` Storm, `0x0C` Rainbow, `0x0D` Aurora, `0x0E` Cloud |
| 2, 4 | stored program data (constant per lamp) |
| 3 | **intensity currently in use**: percent for a manual color; while the program runs (mode `0x09`) its current level on a **0–255** scale (program points store percent × 2.55) |
| 5 | intensity of the **last manual** 0x01 frame |
| 7–8 | `00 01` in every reading so far |
| 9–12 | `00` in every reading so far |
| 14–16 | the three bytes stored by 0x0F |
| 6, 13, 17–22 | always `00` |

| action in the app | power | mode | b3 | b5 |
|---|---|---|---|---|
| lamp program running | 1 | 0x09 | 77 (= 30 %) | 0 |
| blue at 50 % | 1 | 0x02 | 50 | 50 |
| brightness 80 % | 1 | 0x02 | 80 | 80 |
| Storm | 1 | 0x0B | 80 | 80 |
| stop effect | 1 | 0x09 | 77 (= 30 %) | 80 |
| moonlight blue | 1 | 0x02 | 0 | 0 |
| power off | 0 | 0x09 | 77 (= 30 %) | 0 |

**Power off, and stopping an effect, both return the lamp to its stored program**, not to the last manual color.
The status doesn't report channel values, so a controller must remember the color it set.

### Manual / Automatic (an app setting, not a lamp setting)
The app's **Manual / Automatic** switch sends nothing to the lamp. On **Automatic**, the app itself sends `18 07`
(run the lamp's program) when it opens, and again **2 minutes after the last change** while it stays open
(captured 2026-12-06: color at 17:26:07.97, `18 07` at 17:28:07.98). With the app closed, a manual color stays
indefinitely. The lamp has no fallback timer of its own.

With the app on Manual, power off kept mode `0x02` and power on brought back the last manual color. On Automatic,
power off returned the lamp to its program (mode `0x09`).

A color (0x01) sent while an effect runs ends the effect (mode `0x02`). Stopping an effect with `18 99`
and then sending the color shows no visible step through the program.

**A color (0x01) sent while the lamp is off is echoed but not kept**: after power on, the lamp shows its previous
color. To turn on with a new color, send power on first, then the color.

## Saving a program (the app's schedule)
Captured when the app re-saves its schedule, per lamp (all writes are echoed):
`1A 04`, then `15 04 01 02 14 1E 09 00 01 02`, then six `19` frames (one per time point), then `16 04 01 01 01 0C 00 00 00`,
then `18 07` to start the program. A `19` frame: `04 00 06 <point 1-6> <hour> <minute> 14 0E 00`, then 24 bytes of channel
data (two groups of six uint16, each lamp's own calibrated values), then 2 more bytes (`03 00`, `0D 00`, `4D 00`).
The 24 channel bytes are the app's color at the point's slider position, and the byte after them is the point's level
as percent × 2.55 (0–255). The lamp ramps linearly between points. Decoded example (both lamps):
09:00 Deep Ocean Blue 1 %, 11:00 Deep Ocean Blue 5 %, 13:00 Ocean Blue 2 30 %, 17:00 Ocean Blue 3 30 %,
19:00 Deep Ocean Blue 1 %, 21:30 dark (all channels 1).
The meaning of the other fields isn't known yet.

## Color (cmd 0x01)
Each lamp stores 66 calibration patterns of 12 channels (cmd 0x03). The tables differ between lamps (34 of 66
patterns differed between two units, by up to 545), so **always use the lamp's own table**.

The app's color wheel is split into named bands, each with high / mid / low calibration patterns
(`custom_components/kessil_ap700/protocol/color.py`). The model below reproduces **all 8,473 color frames**
captured from the iOS app (`tests/test_color_ios.py`):

- **Intensity byte** = the slider percentage (0–100), rounded up.
- Band value `V(band, p)` = trunc(lerp(low, mid, p/50)) for p < 50 %, else trunc(lerp(mid, high, (p − 50)/50)).
  The slider position p is continuous.
- **Blue side (90° < angle < 270°):** channels = `V(band)`. Every angle within a band gives the same color.
  Red/green overrides replace channels 11/5.
- **Warm side:** channels = trunc(lerp(V(band), V(neighbour), r)), blending linearly between neighbouring bands.
  The angle→r mapping can't be seen in captures, so linear is assumed.
- **0 %:** all channels 1.
- **Moonlight:** the low pattern of Mood Blue (pattern 33) or Moon Red (pattern 30), intensity byte 0.
- During fast drags, the app's intensity byte can lag the channels by a few steps.

Checked by eye against the app on real lamps: Ocean Blue 3 at 50 %, Deep Ocean Blue at 80 %, Sky Blue at 30 % and
pure red all matched. The moonlight frames are byte-identical to the app's.

The app wraps some buttons in extra commands: opening the effects screen sends `18 100` (and re-sends the stored
group color), and it starts the lamp program with `18 07` at times. Those extra commands cause visible changes
that aren't part of the color itself.

### Moonlight sits at the LED floor (seen on the lamps 2026-12-06, tools/moon_spike.py)
These were watched by eye on Right (KD00000001), with Left at normal moonlight as the reference.
- **The intensity byte has no visible effect.** The Moon Red row sent with byte 0 and with byte 100 looked the same. The channels alone set the output.
- **Moon Red is one channel:** channel 12 = 499 on Right, 509 on Left. Moon Blue is channel 5 = 576 and channel 11 = 597 (Right).
- **There's a hold threshold just below the app's moonlight.** Lit at 499, channel 12 stays lit. At 470, 440, 375, 250 and 99 it goes **dark**.
- **Relight level, from dark, straight to the value:**
  - Right: 540, 600 and 700 relight; 499 does not.
  - Left (row 509): 509 does not relight, 550 does. Once lit, Left holds at 509 and is dark at 480.
  - So a kick of about **row × 1.1 for 2 s** is enough. It doesn't need to be Red 1 %.
  - **2026-12-08, on the tank:** a schedule ramp from Deep Ocean Blue 1 % into Moonlight Red kicked at 490
    (the hold edge) to 560 and the red still never lit. The integration now kicks only from 495, to at least
    650 (`KICK_FROM` / `KICK_LEVEL`). It also kicks once more on arriving at moonlight, and on every
    moonlight pick in HA, whatever its lit tracking says.
  - **2026-12-09:** still dark at night. The real gap was the ramp: blending Deep Ocean Blue straight into the
    Moon Red row leaves channel 12 under its turn-on level until the last minute, while the blue is gone ~50 min
    earlier. A ramp into moonlight now blends to the moonlight's color at ~1 % (Red 1 % = 907; Moon Blue x 1.3),
    then settles to the moonlight level over the last 60 s. The kick level is now 907, as seen on 2026-12-06.
  - **2026-12-10:** the same dead zone in the morning. A straight blend from Moon Red into the sunrise left the
    blue channels under their turn-on level, and the kick at 495 only flashed blue: 495 doesn't hold a blue
    channel. A ramp out of moonlight now crossfades to the color at 1 % within the first 60 s (the app's dimmest,
    which lights), then ramps up from there. Blue hold floors are unmeasured.
  - **2026-12-11:** the first morning back from off (bedtime) looked like brightness shifting around: a 60 s
    fade in from dark plus the 60 s crossfade crawled every channel through the dead zone, and each channel
    reaching 495 got its own 2 s kick to 907. Now: a lamp that is off comes straight back at the schedule's
    frame; leaving moonlight switches straight to the color at 1 %; the kick only runs when arriving at steady
    moonlight (or a moonlight pick in HA), never on a step partway through a fade.
- **Moon Blue** (channels 5 and 11 at 576 / 597 on Right) lights straight from dark. Only Moon Red needs the kick.
- 0x0F with `07 2A 63` was echoed as `b2 b2 a7`, and status bytes 14–16 then read `178 178 167`. A following `00 00 00` did not change them. Meaning still unknown.
- **There's hysteresis: once dark, 499 does not relight it.** Neither does a power off/on followed by 499.
  - A **kick** to 907 (Red 1 %) for 2 s, then 499, relights it and holds.
  - This explains a lamp going dark after a fade *into* moonlight: channel 12 rises from 0 and never passes the turn-on level. The turn-on level is between 499 and 907; the exact value isn't measured yet.
- **Above the floor, output is steep.** 540 is a clearly brighter "full moon" (user's pick for now). 600 is already much brighter.
- So moonlight can only be made *brighter* than the app's button, not dimmer. The app's moon phases are not captured yet (TODO).

## Captures in this repo
`docs/captures/` holds anonymised fixtures: lamp addresses are `192.0.2.12` / `192.0.2.13`, the phone is
`192.0.2.50`, and the serials are `KD00000001` / `KD00000002`.
- `matrix1.frames.jsonl`: test matrix from the iOS app (power, wheel and slider sweeps, overrides, moonlight, effects)
- `verify3.frames.jsonl`: app start-up and a power tap
- `moonlight.frames.jsonl`: the app's moonlight buttons
- `calibration_*.json`: two lamps' calibration tables
- `status_log.jsonl`: the status readings above

Capture setup: a switch port mirror of the AP's uplink, with the phone on a different AP than the lamps, and the
capture NIC in promiscuous mode (`tools/capture.ps1`, Windows NetEventPacketCapture).
