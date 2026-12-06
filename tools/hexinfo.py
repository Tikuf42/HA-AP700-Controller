"""Summarise Intel HEX firmware images: address ranges, size, vector table guess and printable strings.

Usage: python tools/hexinfo.py file.hex [--strings N] [--bin out.bin]
Read-only analysis; never sends anything to a device.
"""
import re
import struct
import sys


def parse_hex(path):
    mem = {}
    base = 0
    for n, line in enumerate(open(path, encoding="ascii", errors="replace"), 1):
        line = line.strip()
        if not line.startswith(":"):
            continue
        raw = bytes.fromhex(line[1:])
        ln, addr, rtype = raw[0], (raw[1] << 8) | raw[2], raw[3]
        data = raw[4:4 + ln]
        if (sum(raw) & 0xFF) != 0:
            print(f"  checksum error line {n}")
        if rtype == 0:
            for i, b in enumerate(data):
                mem[base + addr + i] = b
        elif rtype == 2:
            base = ((data[0] << 8) | data[1]) << 4
        elif rtype == 4:
            base = ((data[0] << 8) | data[1]) << 16
        elif rtype == 1:
            break
    return mem


def ranges(mem):
    out, start, prev = [], None, None
    for a in sorted(mem):
        if start is None:
            start = prev = a
        elif a != prev + 1:
            out.append((start, prev))
            start = a
        prev = a
    if start is not None:
        out.append((start, prev))
    return out


def main():
    path = sys.argv[1]
    mem = parse_hex(path)
    rs = ranges(mem)
    print(f"{path}: {len(mem)} bytes in {len(rs)} range(s)")
    for s, e in rs[:10]:
        print(f"  0x{s:08X} - 0x{e:08X}  ({e - s + 1} bytes)")
    lo = min(mem)
    img = bytes(mem.get(a, 0xFF) for a in range(lo, max(mem) + 1))
    sp, reset = struct.unpack_from("<II", img, 0)
    print(f"  first words: SP=0x{sp:08X} reset=0x{reset:08X}  (Cortex-M if SP in 0x2000xxxx and reset odd near base)")
    nstr = int(sys.argv[sys.argv.index("--strings") + 1]) if "--strings" in sys.argv else 40
    strs = [(m.start() + lo, m.group().decode()) for m in re.finditer(rb"[\x20-\x7e]{5,}", img)]
    print(f"  printable strings (>=5 chars): {len(strs)}; first {nstr}:")
    for a, s in strs[:nstr]:
        print(f"    0x{a:08X}  {s[:80]}")
    if "--bin" in sys.argv:
        open(sys.argv[sys.argv.index("--bin") + 1], "wb").write(img)


if __name__ == "__main__":
    main()

