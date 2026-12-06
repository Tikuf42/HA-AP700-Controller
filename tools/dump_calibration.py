"""Read all 66 calibration patterns (cmd 0x03, rows 1..66) from AP700 lamps. Read-only.

Usage: python tools/dump_calibration.py <lamp ip> [<lamp ip> ...]
Writes docs/captures/raw/calibration_<serial>.json (gitignored). Each row is 12 channel values, from bytes 6.. of the reply as uint16 LE.
"""
import json
import pathlib
import socket
import sys
import time

PORT = 8899
OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "captures" / "raw"  # gitignored: real serials


def frame(cmd, args=b""):
    payload = bytes([0x01, 0x00, cmd]) + bytes(args)
    ln = len(payload) + 1
    return bytes([0xA9, ln]) + payload + bytes([(256 - (ln + sum(payload))) & 0xFF, 0x5C])


def query(ip, f, tries=4):
    for attempt in range(tries):
        try:
            with socket.create_connection((ip, PORT), timeout=2) as s:
                s.settimeout(2)
                s.sendall(f)
                buf = b""
                while True:
                    chunk = s.recv(256)
                    if not chunk:
                        break
                    buf += chunk
                    if len(buf) >= 2 and buf[0] == 0xA9 and len(buf) >= buf[1] + 3:
                        return buf[: buf[1] + 3]
        except OSError:
            pass
        time.sleep(0.5 * (attempt + 1))
    return None


def main():
    for ip in sys.argv[1:]:
        r = query(ip, frame(0x09))
        if not r:
            print(f"{ip}: no reply to serial query")
            continue
        serial = r[5:-2].decode("ascii", "replace")
        rows, bad = [], []
        for n in range(1, 67):
            r = query(ip, frame(0x03, [n]))
            ok = r is not None and len(r) == 32 and r[4] == 0x03 and r[5] == n
            if not ok:
                bad.append(n)
                rows.append(None)
                continue
            rows.append([r[6 + 2 * i] | (r[7 + 2 * i] << 8) for i in range(12)])
            time.sleep(0.05)
        out = OUT / f"calibration_{serial}.json"
        out.write_text(json.dumps({"ip": ip, "serial": serial, "rows_1_to_66": rows}, indent=1))
        print(f"{ip} {serial}: {66 - len(bad)}/66 rows -> {out.name}" + (f"  missing {bad}" if bad else ""))


main()
