# Kessil AP700 for Home Assistant

Local control of **Kessil AP700** reef lights from Home Assistant, over the lamp's own TCP protocol.
No cloud, no Kessil app, and no extra hardware.

> **Status: early development.** Stage 1 (on/off, status, find-me) is in place. Color and brightness control
> come next. See the roadmap below.

## Features
- Setup in the UI: add a lamp by its IP address. The lamp's serial number identifies it, so re-adding the
  same lamp is caught, and you can change the IP later.
- **Light** entity per lamp (on/off for now).
- **Mode** sensor: whether the lamp is showing a manual color, running its own stored program, or an effect
  (Storm, …). This shows when the Kessil app or the lamp's schedule has taken over.
- **Intensity** sensor: the intensity the lamp is currently using.
- **Find me** button, which makes the lamp blink.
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
- Turning a lamp off and on, or stopping an effect, makes the lamp return to its own stored program. The
  **Mode** sensor shows this.

## Roadmap
1. ~~Protocol library, color model, transport~~
2. ~~Home Assistant integration: setup, on/off, status sensors~~ ← current
3. Color and brightness, matching the Kessil app's color wheel and each lamp's own calibration
4. Moonlight and the built-in effects (Storm, Cloud, Aurora, Rainbow)
5. Smooth transitions (`transition:`)
6. Lamp clock sync, and the lamp's own programs / lunar cycle

## How it works
The protocol, status layout and color model are documented in [docs/PROTOCOL.md](docs/PROTOCOL.md). They were
worked out from packet captures of the official app, tests on real lamps and the lamp firmware's command table.
The color model reproduces every color frame captured from the Kessil iOS app.

## Development
```
python -m venv .venv && .venv/Scripts/pip install pytest      # protocol + color tests (any OS)
pytest
pip install pytest-homeassistant-custom-component             # Home Assistant tests (Linux only)
pytest -o addopts=""
```
CI runs the full suite when the integration, tests or workflow change. Developer tools for captures and lamp tests are in `tools/`. They read
your lamp addresses from `tools/lamps.local.json` (gitignored), so no addresses are committed.

## Disclaimer
This is an unofficial, community project. It is not affiliated with, endorsed by or supported by Kessil.
"Kessil" and "AP700" are trademarks of their owner. Use it at your own risk: you are responsible for your
livestock, so test color and brightness changes carefully.

## License
[MIT](LICENSE)
