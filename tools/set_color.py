"""Set a color on the lamps using the library (iOS model + each lamp's own calibration), then read status back.

This WRITES to the lamps (cmd 0x01). Lamps come from tools/lamps.py.
Usage:
  python tools/set_color.py --region "Ocean Blue 3" --percent 50
  python tools/set_color.py --angle 300 --percent 60
  python tools/set_color.py --moonlight blue
"""
import argparse
import asyncio
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components" / "kessil_ap700"))
sys.path.insert(0, str(ROOT / "tools"))

from lamps import require_local_lamps  # noqa: E402
from protocol import AP700Client, ClientOptions  # noqa: E402
from protocol import color  # noqa: E402


async def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--region")
    g.add_argument("--angle", type=float)
    g.add_argument("--moonlight", choices=["blue", "red"])
    ap.add_argument("--percent", type=float, default=50)
    a = ap.parse_args()
    opts = ClientOptions(retry_delays=(0.5, 1.0, 2.0, 3.0))
    for name, ip in require_local_lamps().items():
        c = AP700Client(ip, opts)
        cal = await c.read_calibration()  # each lamp's own table, read live
        if a.moonlight:
            ch, ib = color.ios_moonlight(a.moonlight, cal)
            what = f"moonlight {a.moonlight}"
        else:
            angle = a.angle
            if a.region:
                r = color.REGIONS[a.region]
                angle = (r.high_angle + r.low_angle) / 2
            ch, ib = color.ios_color(angle, a.percent, cal)
            what = f"{a.region or ''} angle {angle:g} at {a.percent:g} %"
        await c.set_channels(ch, ib)
        st = await c.get_status()
        print(f"{name:5}: set {what}: ch={ch} byte={ib} -> status mode=0x{st.raw[1]:02X} b3={st.raw[3]} b5={st.raw[5]}"
              + (f" [retries {c.stats.retries}]" if c.stats.retries else ""))


asyncio.run(main())
