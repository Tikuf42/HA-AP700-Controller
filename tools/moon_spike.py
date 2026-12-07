"""Stage-1 spikes for the schedule work (writes to the lamps).

  moon   --kind red|blue --scale 0..1 [--byte N] [--gamma G] [--lamp Right]
         Moonlight row scaled toward dark: ch = 1 + (low - 1) * scale**gamma, with intensity byte N (default 0).
  marker [--lamp Right] [--set a,b,c]
         Read status bytes 14-16 (stored by 0x0F) and the lamp clock (0x6D); --set writes a nonce with 0x0F first.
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
from protocol import frames as fr  # noqa: E402


async def moon(c: AP700Client, a) -> None:
    cal = await c.read_calibration()
    low, _ = color.ios_moonlight(a.kind, cal)
    if a.cycle:  # power off/on first: once dark, the driver may not relight from a channel change alone
        await c.set_power(False)
        await asyncio.sleep(1.5)
        await c.set_power(True)
        await asyncio.sleep(1.5)
    if a.kick:  # full moonlight first: the LED driver may need it before holding a low level
        await c.set_channels([a.kick_value if v > 1 else v for v in low] if a.kick_value else list(low), 0)
        await asyncio.sleep(a.kick)
    f = a.scale ** a.gamma
    ch = [max(v, 1 + int((v - 1) * f)) if v <= 1 else 1 + int((v - 1) * f) for v in low]
    if a.value is not None:
        ch = [a.value if v > 1 else v for v in low]
    await c.set_channels(ch, a.byte)
    st = await c.get_status()
    print(f"low row={low}\nsent    ={ch} byte={a.byte} -> mode=0x{st.raw[1]:02X} b3={st.raw[3]} b5={st.raw[5]}")


async def marker(c: AP700Client, a) -> None:
    if a.set:
        args = [int(x) for x in a.set.split(",")]
        try:
            print("0x0F reply:", (await c.exchange([fr.build(0x0F, args)]))[0].hex(" "))
        except Exception as err:  # reply format unknown
            print("0x0F:", err)
    st = await c.get_status()
    (rtc,) = await c.exchange([fr.query(fr.CMD_GET_RTC)])
    print(f"status raw={st.raw.hex(' ')}\nbytes14-16={list(st.raw[14:17])} clock={list(fr.args_of(rtc))}")


async def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("moon")
    m.add_argument("--kind", choices=["red", "blue"], default="red")
    m.add_argument("--scale", type=float, default=1.0)
    m.add_argument("--gamma", type=float, default=1.0)
    m.add_argument("--byte", type=int, default=0)
    m.add_argument("--value", type=int, help="set every lit channel to this raw value (other channels unchanged)")
    m.add_argument("--kick", type=float, default=0.0, help="seconds at full moonlight before the target")
    m.add_argument("--kick-value", type=int, help="raw value of the lit channel during the kick (default: full moonlight)")
    m.add_argument("--cycle", action="store_true", help="power off and on before the kick")
    k = sub.add_parser("marker")
    k.add_argument("--set")
    for p in (m, k):
        p.add_argument("--lamp", default="Right")
    a = ap.parse_args()
    c = AP700Client(require_local_lamps()[a.lamp], ClientOptions(retry_delays=(0.5, 1.0, 2.0, 3.0)))
    await (moon if a.cmd == "moon" else marker)(c, a)


asyncio.run(main())
