"""Read-only: query 0x29 status from the lamps and print the decoded bytes. Sends nothing else.

Usage: python tools/read_status.py [--label TEXT] [ip ...]   (default: lamps from tools/lamps.py)
Appends each reading to docs/captures/raw/status_log.jsonl (gitignored) for later comparison.
"""
import argparse
import asyncio
import datetime
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components" / "kessil_ap700"))
sys.path.insert(0, str(ROOT / "tools"))

from lamps import require_local_lamps  # noqa: E402
from protocol import AP700Client, AP700Error, ClientOptions  # noqa: E402
LOG = ROOT / "docs" / "captures" / "raw" / "status_log.jsonl"  # gitignored: holds your real IPs


def describe(raw: bytes) -> str:
    b = list(raw)
    return (f"power={b[0]}  mode=0x{b[1]:02X}  b2=0x{b[2]:02X}({b[2]})  b3={b[3]}  b4=0x{b[4]:02X}({b[4]})  b5={b[5]}"
            f"  b7-8={b[7]:02X} {b[8]:02X}  b9-12={bytes(b[9:13]).hex(' ')}  b14-16={bytes(b[14:17]).hex(' ')}"
            + ("  (unexpected non-zero in 'always 0' bytes!)" if any(b[i] for i in (6, 13, *range(17, 23))) else ""))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="")
    ap.add_argument("ips", nargs="*")
    a = ap.parse_args()
    named = {ip: name for name, ip in require_local_lamps().items()} if not a.ips else {}
    ips = a.ips or list(named)
    opts = ClientOptions(retry_delays=(0.5, 1.0, 2.0, 3.0))
    now = datetime.datetime.now().isoformat(timespec="seconds")
    for ip in ips:
        client = AP700Client(ip, opts)
        try:
            st = await client.get_status()
        except AP700Error as e:
            print(f"{named.get(ip, ip):5} {ip}: ERROR {e}")
            continue
        print(f"{named.get(ip, ip):5} {ip}: {describe(st.raw)}"
              + (f"   [retries {client.stats.retries}]" if client.stats.retries else ""))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": now, "label": a.label, "ip": ip, "raw": st.raw.hex()}) + "\n")


asyncio.run(main())
