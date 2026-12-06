"""Find writes to a RAM address in a pic18dis listing, with the value when it's a literal.

Tracks MOVLB (bank) and the last MOVLW per straight-line block, so it catches both
`MOVLB b / MOVWF f,BANKED` and `MOVFF x, addr`.
Usage: python tools/find_writes.py analysis/block2.asm 0xA76 [0xA78 ...]
"""
import re
import sys

LINE = re.compile(r"^\s+([0-9A-F]{5})\s+[0-9A-F ]+?\s{2,}(\S+)\s*(.*?)\s*(;.*)?$")


def main():
    path, addrs = sys.argv[1], [int(a, 16) for a in sys.argv[2:]]
    bank, w = None, None
    hits = {a: [] for a in addrs}
    for raw in open(path, encoding="utf-8"):
        if raw.startswith("L_") or raw.strip().startswith("L_"):
            bank, w = None, None  # a label: state unknown on entry
            continue
        m = LINE.match(raw)
        if not m:
            continue
        pc, op, arg = m.group(1), m.group(2), m.group(3)
        if op == "MOVLB":
            bank = int(arg)
        elif op == "MOVLW":
            w = int(arg, 16)
        elif op in ("MOVWF", "CLRF", "SETF") and arg.endswith(",BANKED") and bank is not None:
            addr = (bank << 8) | int(arg.split(",")[0], 16)
            if addr in hits:
                val = {"MOVWF": f"0x{w:02X}" if w is not None else "W(?)", "CLRF": "0x00", "SETF": "0xFF"}[op]
                hits[addr].append((pc, op, val))
        elif op == "MOVFF":
            src, dst = [s.strip() for s in arg.split(",")]
            try:
                d = int(dst, 16)
            except ValueError:
                continue
            if d in hits:
                hits[d].append((pc, "MOVFF", f"from {src}"))
        if op in ("CALL", "RCALL", "GOTO", "BRA", "RETURN"):
            w = None
    for a in addrs:
        print(f"== 0x{a:03X}: {len(hits[a])} writes")
        for pc, op, val in hits[a]:
            print(f"   {pc}  {op:6} {val}")


main()
