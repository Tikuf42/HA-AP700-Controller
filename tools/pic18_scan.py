"""Quick look at PIC18 firmware images: reset/interrupt vectors, how much the images differ, and where
literal compares against protocol bytes happen (XORLW k = 0x0Akk, MOVLW k = 0x0Ekk; words are little-endian).

Usage: python tools/pic18_scan.py block1.hex block2.hex
"""
import collections
import sys

sys.path.insert(0, __import__("pathlib").Path(__file__).parent.as_posix())
from hexinfo import parse_hex  # noqa: E402


def image(path):
    mem = parse_hex(path)
    return bytes(mem.get(a, 0xFF) for a in range(0, max(mem) + 1))


def words(img):
    return [img[i] | (img[i + 1] << 8) for i in range(0, len(img) - 1, 2)]


def goto_target(w1, w2):
    if (w1 & 0xFF00) == 0xEF00 and (w2 & 0xF000) == 0xF000:
        return (((w2 & 0x0FFF) << 8) | (w1 & 0xFF)) << 1
    return None


def main():
    imgs = [image(p) for p in sys.argv[1:]]
    for p, img in zip(sys.argv[1:], imgs):
        w = words(img)
        used = len(img.rstrip(b"\xff"))
        print(f"{p.split(chr(92))[-1]}: last non-blank byte at 0x{used:05X}")
        for name, at in (("reset", 0x00), ("high-prio IRQ", 0x08), ("low-prio IRQ", 0x18)):
            t = goto_target(w[at // 2], w[at // 2 + 1])
            print(f"  {name:14} @0x{at:02X}: " + (f"GOTO 0x{t:05X}" if t is not None else f"{w[at // 2]:04X}"))
        interesting = {0xA9: "frame start", 0x5C: "frame stop", 0x01: "set channels", 0x03: "read calib",
                       0x18: "preset", 0x27: "power", 0x28: "cmd 28", 0x29: "status", 0x6E: "set rtc",
                       0x76: "find me", 0x64: "100 (percent?)"}
        hits = collections.defaultdict(list)
        for i, x in enumerate(w):
            op, k = x >> 8, x & 0xFF
            if op == 0x0A and k in interesting:  # XORLW k (compare)
                hits[k].append(i * 2)
        print("  XORLW (compare) against protocol bytes:")
        for k, locs in sorted(hits.items()):
            print(f"    0x{k:02X} {interesting[k]:15} x{len(locs):3}  first at " + ", ".join(f"0x{a:05X}" for a in locs[:6]))
    if len(imgs) == 2:
        a, b = imgs
        n = min(len(a), len(b))
        diff = sum(1 for i in range(n) if a[i] != b[i])
        print(f"bytes that differ between images: {diff} of {n}")


main()
