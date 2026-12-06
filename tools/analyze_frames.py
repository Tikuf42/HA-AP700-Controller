"""Split captured TCP payloads (frames.jsonl from export_frames.ps1) into AP700 frames and summarise them.

Usage: python tools/analyze_frames.py <frames.jsonl> [--timeline] [--cmd 01] [--dump]
"""
import collections
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from lamps import ip_to_label  # noqa: E402

LAMPS = ip_to_label()


def split_frames(buf):
    """Yield complete A9..5C frames from a byte buffer and return the leftover bytes."""
    out = []
    while len(buf) >= 2:
        if buf[0] != 0xA9:
            nxt = buf.find(b"\xa9", 1)
            if nxt < 0:
                return out, b""
            buf = buf[nxt:]
            continue
        total = buf[1] + 3
        if len(buf) < total:
            break
        out.append(buf[:total])
        buf = buf[total:]
    return out, buf


def checksum_ok(f):
    return f[-1] == 0x5C and (f[1] + sum(f[2:-2]) + f[-2]) & 0xFF == 0


def load(path):
    streams = collections.defaultdict(bytes)
    frames = []
    for line in open(path, encoding="utf-8-sig"):
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        src_ip = r["src"].rsplit(":", 1)[0]
        dst_ip = r["dst"].rsplit(":", 1)[0]
        direction = "rx" if src_ip in LAMPS else "tx"
        lamp = LAMPS.get(src_ip if direction == "rx" else dst_ip, "?")
        key = (r["src"], r["dst"])
        got, rest = split_frames(streams[key] + bytes.fromhex(r["hex"]))
        streams[key] = rest
        for f in got:
            frames.append({"t": r["t"], "dir": direction, "lamp": lamp, "conn": key, "f": f})
    return frames


def main():
    path = sys.argv[1]
    frames = load(path)
    tx = [x for x in frames if x["dir"] == "tx"]
    bad = [x for x in frames if not checksum_ok(x["f"])]
    print(f"frames: {len(frames)}  tx: {len(tx)}  rx: {len(frames) - len(tx)}  bad checksum: {len(bad)}")
    by_cmd = collections.Counter((x["f"][4], x["lamp"]) for x in tx)
    print("tx by cmd/lamp:", {f"{c:02x}/{l}": n for (c, l), n in sorted(by_cmd.items())})

    # ACK check: every tx frame should get an identical echo on the same connection
    pending = collections.defaultdict(list)
    unacked = 0
    for x in frames:
        conn = x["conn"] if x["dir"] == "tx" else (x["conn"][1], x["conn"][0])
        if x["dir"] == "tx":
            pending[conn].append(x["f"])
        elif x["f"] in pending[conn]:
            pending[conn].remove(x["f"])
    unacked = sum(len(v) for v in pending.values())
    print("tx frames without an identical echo:", unacked)

    if "--timeline" in sys.argv:
        # collapse runs of the same command per lamp into segments
        seg = None
        for x in tx:
            c = x["f"][4]
            key = (c, x["f"][5] if c in (0x18, 0x27) else None)
            if seg and seg["key"] == key and x["t"][:16] == seg["last"][:16]:
                seg["n"] += 1
                seg["last"] = x["t"]
                seg["lamps"].add(x["lamp"])
                continue
            if seg:
                print(f"{seg['first'][11:23]} - {seg['last'][11:23]}  cmd {seg['key'][0]:02x}"
                      + (f" arg {seg['key'][1]}" if seg["key"][1] is not None else "")
                      + f"  x{seg['n']}  lamps {''.join(sorted(seg['lamps']))}")
            seg = {"key": key, "first": x["t"], "last": x["t"], "n": 1, "lamps": {x["lamp"]}}
        if seg:
            print(f"{seg['first'][11:23]} - {seg['last'][11:23]}  cmd {seg['key'][0]:02x}  x{seg['n']}")

    if "--cmd" in sys.argv:
        want = int(sys.argv[sys.argv.index("--cmd") + 1], 16)
        for x in tx:
            if x["f"][4] == want:
                print(x["t"][11:23], x["lamp"], x["f"].hex(" "))


if __name__ == "__main__":
    main()
