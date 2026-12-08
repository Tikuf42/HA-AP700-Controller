# Kessil AP700 for Home Assistant

Local control of **Kessil AP700** reef lights from Home Assistant, over the lamp's own TCP protocol.
No cloud, no Kessil app, and no extra hardware.

> **Status: early development.** On/off, status, color, brightness, moonlight, the built-in effects and smooth
> transitions are in place. See the roadmap below.

## Features
- Setup in the UI: add a lamp by its IP address. The lamp's serial number identifies it, so re-adding the
  same lamp is caught, and you can change the IP later.
- **Light** entity per lamp with color and brightness, computed from each lamp's own calibration the way the
  Kessil iOS app does it:
  - **Hue = the app's color-wheel angle** (0° right, counter-clockwise, as in the app). Saturation is ignored.
  - **Brightness = the app's intensity slider.**
  - **Effects:** Moonlight Blue and Moonlight Red (the app's moonlight buttons), **Program** (the lamp's own stored
    schedule), the lamp's Storm, Cloud, Aurora and Rainbow, and the app's named colors (Sky Blue, Ocean Blue 1–7, Deep Ocean Blue, Indigo, Purple, Red, …).
    Setting the effect to "off" stops a running effect and goes back to the last color.
  - **Moonlight brightness:** while moonlight shows, brightness sets the moon level, from the app's moonlight
    (lowest) up to "full moon" (about 8 % brighter). The app's moonlight is already the LEDs' lowest stable level,
    so it can't go dimmer. To leave moonlight, pick a color or set the effect to "off".
  - **Moonlight kick** (lamp option, on by default): an LED that is dark doesn't light up again at moonlight level,
    so when moonlight starts the lamp briefly goes a little brighter (about 2 s), then settles.
  - **Transitions** (`transition:`) for brightness, color, moonlight and turning off, at up to 8 steps per second,
    each confirmed by the lamp. A new command stops a running fade. After a fade to off, a plain "turn on" brings
    the color back.
  - **`kessil_ap700.fade`** action: the same as `light.turn_on` / `light.turn_off` with a transition, but for up to
    24 hours (Home Assistant caps `transition` at about 1 h 49 min). For light schedules:
    ```yaml
    action: kessil_ap700.fade
    target:
      entity_id: [light.reef_kessil_ap700_right, light.reef_kessil_ap700_left]
    data:
      effect: Ocean Blue 3
      brightness_pct: 30
      duration: 14400   # 4 hours
    ```
  - Plain "turn on" just powers the lamp on, so it resumes its own program, like the app's power button.
- **Red / Green override** numbers: the app's R/G sliders, +0 to +100 % (0 = off). Used on the blue
  side of the wheel only, as in the app.
- **Mode** sensor: whether the lamp is showing a manual color, running its own stored program, or an effect
  (Storm, …). This shows when the Kessil app or the lamp's schedule has taken over.
- **Intensity** sensor: the intensity the lamp is currently using.
- **Find me** button, which makes the lamp blink.
- **Sync clock** button. The lamp's clock is also set when Home Assistant starts and daily at 03:00 (the lamp's
  own program runs on it).
- **Reload calibration** button (disabled by default). The calibration is read once and cached.
- Commands are confirmed by the lamp (each write is echoed back) and retried when the lamp is busy, e.g. while
  the Kessil app is connected.
- Diagnostics download.

## Requirements
- Home Assistant 2026.10 or newer.
- AP700 lamps on your network, each with a **fixed IP address** (DHCP reservation). The lamps have no discovery,
  so the integration needs the address.
- Tested with firmware **V420**.

## Installation
### Marketplace (HACS)
1. In Home Assistant open **Marketplace** → ⋮ → **Custom repositories**.
2. Add `https://github.com/Tikuf42/HA-AP700-Controller` as type **Integration**.
3. Find **Kessil AP700** in the Marketplace, download it, and restart Home Assistant.

### Manual
Copy `custom_components/kessil_ap700` into your Home Assistant `config/custom_components/` folder and restart.

## Setup
**Settings → Devices & services → Add integration → Kessil AP700**, then enter the lamp's IP address.
Repeat for each lamp. To control several lamps together, create a light group in Home Assistant.

Notes:
- The lamp serves one connection at a time. If the Kessil app is open and connected, Home Assistant's commands
  may need a moment (the integration retries automatically).
- The app's **Manual / Automatic** switch is an app setting. On Automatic, the app restarts the lamp's program
  when it opens and 2 minutes after any change, while it stays open. If Home Assistant runs your schedule, set the
  app to Manual (or keep it closed).
- The **Mode** sensor shows when the lamp's program or an effect has taken over.

### Light schedule and dashboard card
**Add integration → Kessil AP700 → A light schedule** creates a schedule for some of your lamps. The integration
ships a dashboard card that shows the day as a chart and edits it in place; it loads automatically, no resource
to add. On a dashboard: **Add card → Manual**:

```yaml
type: custom:ap700-schedule-card
```

It finds the schedule and its lamps itself. Optional: `entry_id` (with several schedules), `title`, `lights`
(`[{entity, name, mode}]`), `old_automation` (an older automation that would fight the schedule: the card offers
to turn it off).

## Roadmap
1. ~~Protocol library, color model, transport~~
2. ~~Home Assistant integration: setup, on/off, status sensors~~
3. ~~Color and brightness, matching the Kessil app's color wheel and each lamp's own calibration~~
4. ~~Moonlight and the built-in effects (Storm, Cloud, Aurora, Rainbow)~~
5. ~~Smooth transitions (`transition:`)~~
6. Lamp clock sync and the lamp's own program ← current (writing programs to the lamp: not planned yet)

## How it works
The protocol, status layout and color model are documented in [docs/PROTOCOL.md](docs/PROTOCOL.md). They were
worked out from packet captures of the official app, tests on real lamps and the lamp firmware's command table.
The color model reproduces every color frame captured from the Kessil iOS app.

## Development
```
python -m venv .venv && .venv/Scripts/pip install pytest
pytest
```
The tests check frame building and the color model against frames captured from real lamps and the iOS app.
Lamp behaviour is tested on real lamps. Developer tools for captures and lamp tests are in `tools/`. They read
your lamp addresses from `tools/lamps.local.json` (gitignored), so no addresses are committed.

## Disclaimer
This is an unofficial, community project. It is not affiliated with, endorsed by or supported by Kessil.
"Kessil" and "AP700" are trademarks of their owner. Use it at your own risk: you are responsible for your
livestock, so test color and brightness changes carefully.

## License
[MIT](LICENSE)
