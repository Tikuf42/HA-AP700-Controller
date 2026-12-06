"""Minimal PIC18 disassembler for reading the AP700 firmware. Offline only: reads a .hex file, writes text.

Covers the standard PIC18 instruction set (not the extended set). Annotations:
  - SFR names for the access bank (0xF80-0xFFF)
  - branch/call targets, with labels
  - compiler switch chains: XORLW a / BZ / XORLW b ... are annotated with the value being matched
    (the running XOR), because compilers emit `XORLW case_n ^ case_(n-1)`.

Usage:
  python tools/pic18dis.py block2.hex -o analysis/block2.asm
  python tools/pic18dis.py block2.hex --from 0x4400 --to 0x4480
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from hexinfo import parse_hex  # noqa: E402

SFR = {
    0xFFF: "TOSU", 0xFFE: "TOSH", 0xFFD: "TOSL", 0xFFC: "STKPTR", 0xFFB: "PCLATU", 0xFFA: "PCLATH",
    0xFF9: "PCL", 0xFF8: "TBLPTRU", 0xFF7: "TBLPTRH", 0xFF6: "TBLPTRL", 0xFF5: "TABLAT", 0xFF4: "PRODH",
    0xFF3: "PRODL", 0xFF2: "INTCON", 0xFF1: "INTCON2", 0xFF0: "INTCON3",
    0xFEF: "INDF0", 0xFEE: "POSTINC0", 0xFED: "POSTDEC0", 0xFEC: "PREINC0", 0xFEB: "PLUSW0",
    0xFEA: "FSR0H", 0xFE9: "FSR0L", 0xFE8: "WREG", 0xFE7: "INDF1", 0xFE6: "POSTINC1", 0xFE5: "POSTDEC1",
    0xFE4: "PREINC1", 0xFE3: "PLUSW1", 0xFE2: "FSR1H", 0xFE1: "FSR1L", 0xFE0: "BSR", 0xFDF: "INDF2",
    0xFDE: "POSTINC2", 0xFDD: "POSTDEC2", 0xFDC: "PREINC2", 0xFDB: "PLUSW2", 0xFDA: "FSR2H",
    0xFD9: "FSR2L", 0xFD8: "STATUS", 0xFD7: "TMR0H", 0xFD6: "TMR0L", 0xFD5: "T0CON",
    0xFD0: "RCON", 0xFCF: "TMR1H", 0xFCE: "TMR1L", 0xFCD: "T1CON", 0xFCC: "TMR2", 0xFCB: "PR2",
    0xFCA: "T2CON", 0xFC4: "ADRESH", 0xFC3: "ADRESL", 0xFC2: "ADCON0", 0xFC1: "ADCON1", 0xFC0: "ADCON2",
    0xFAF: "SPBRG1", 0xFAE: "RCREG1", 0xFAD: "TXREG1", 0xFAC: "TXSTA1", 0xFAB: "RCSTA1",
    0xFA9: "EEADR", 0xFA8: "EEDATA", 0xFA7: "EECON2", 0xFA6: "EECON1",
    0xFA2: "IPR2", 0xFA1: "PIR2", 0xFA0: "PIE2", 0xF9F: "IPR1", 0xF9E: "PIR1", 0xF9D: "PIE1",
    0xF94: "TRISC", 0xF93: "TRISB", 0xF92: "TRISA", 0xF8B: "LATC", 0xF8A: "LATB", 0xF89: "LATA",
    0xF82: "PORTC", 0xF81: "PORTB", 0xF80: "PORTA",
}

BYTE_OPS = {  # top 6 bits -> mnemonic (d, a, f)
    0b001001: "ADDWF", 0b001000: "ADDWFC", 0b000101: "ANDWF", 0b000111: "COMF", 0b000001: "DECF",
    0b001011: "DECFSZ", 0b010011: "DCFSNZ", 0b001010: "INCF", 0b001111: "INCFSZ", 0b010010: "INFSNZ",
    0b000100: "IORWF", 0b010100: "MOVF", 0b001101: "RLCF", 0b010001: "RLNCF", 0b001100: "RRCF",
    0b010000: "RRNCF", 0b010101: "SUBFWB", 0b010111: "SUBWF", 0b010110: "SUBWFB", 0b001110: "SWAPF",
    0b000110: "XORWF",
}
BYTE_OPS_A = {  # top 7 bits -> mnemonic (a, f)
    0b0110101: "CLRF", 0b0110001: "CPFSEQ", 0b0110010: "CPFSGT", 0b0110000: "CPFSLT", 0b0110111: "MOVWF",
    0b0000001: "MULWF", 0b0110110: "NEGF", 0b0110100: "SETF", 0b0110011: "TSTFSZ",
}
BIT_OPS = {0b1001: "BCF", 0b1000: "BSF", 0b1011: "BTFSC", 0b1010: "BTFSS", 0b0111: "BTG"}
LIT_OPS = {0x0F: "ADDLW", 0x0B: "ANDLW", 0x09: "IORLW", 0x0E: "MOVLW", 0x0D: "MULLW", 0x0C: "RETLW",
           0x08: "SUBLW", 0x0A: "XORLW"}
COND_BR = {0xE0: "BZ", 0xE1: "BNZ", 0xE2: "BC", 0xE3: "BNC", 0xE4: "BOV", 0xE5: "BNOV", 0xE6: "BN", 0xE7: "BNN"}
SINGLE = {0x0000: "NOP", 0x0003: "SLEEP", 0x0004: "CLRWDT", 0x0005: "PUSH", 0x0006: "POP", 0x0007: "DAW",
          0x0008: "TBLRD*", 0x0009: "TBLRD*+", 0x000A: "TBLRD*-", 0x000B: "TBLRD+*", 0x000C: "TBLWT*",
          0x000D: "TBLWT*+", 0x000E: "TBLWT*-", 0x000F: "TBLWT+*", 0x0010: "RETFIE", 0x0011: "RETFIE FAST",
          0x0012: "RETURN", 0x0013: "RETURN FAST", 0x00FF: "RESET"}


def freg(f: int, a: int) -> str:
    if a == 0:
        if f >= 0x60:  # access bank SFR region (0xF60-0xFFF)
            addr = 0xF00 | f
            return SFR.get(addr, f"0x{addr:03X}")
        return f"0x{f:02X}"  # access RAM
    return f"0x{f:02X},BANKED"


def s8(n):
    return n - 0x100 if n & 0x80 else n


def s11(n):
    return n - 0x800 if n & 0x400 else n


def decode(words: list[int], i: int, pc: int):
    """Return (mnemonic text, size in words, branch target or None, kind)."""
    w = words[i]
    w2 = words[i + 1] if i + 1 < len(words) else 0
    hi = w >> 8
    if w in SINGLE:
        return SINGLE[w], 1, None, "ret" if w in (0x0012, 0x0013, 0x0010, 0x0011) else None
    if (w & 0xFFF0) == 0x0100:
        return f"MOVLB {w & 0xF}", 1, None, None
    if hi in LIT_OPS:
        kind = "ret" if hi == 0x0C else ("xor" if hi == 0x0A else None)
        return f"{LIT_OPS[hi]} 0x{w & 0xFF:02X}", 1, None, kind
    if hi in COND_BR:
        t = pc + 2 + 2 * s8(w & 0xFF)
        return f"{COND_BR[hi]} L_{t:05X}", 1, t, "cond"
    if (w & 0xF800) == 0xD000:
        t = pc + 2 + 2 * s11(w & 0x7FF)
        return f"BRA L_{t:05X}", 1, t, "bra"
    if (w & 0xF800) == 0xD800:
        t = pc + 2 + 2 * s11(w & 0x7FF)
        return f"RCALL L_{t:05X}", 1, t, "call"
    if (w & 0xFE00) == 0xEC00 and (w2 & 0xF000) == 0xF000:
        t = (((w2 & 0xFFF) << 8) | (w & 0xFF)) << 1
        return f"CALL L_{t:05X}{', FAST' if w & 0x100 else ''}", 2, t, "call"
    if (w & 0xFF00) == 0xEF00 and (w2 & 0xF000) == 0xF000:
        t = (((w2 & 0xFFF) << 8) | (w & 0xFF)) << 1
        return f"GOTO L_{t:05X}", 2, t, "bra"
    if (w & 0xFFC0) == 0xEE00 and (w2 & 0xFF00) == 0xF000:
        return f"LFSR {(w >> 4) & 3}, 0x{((w & 0xF) << 8) | (w2 & 0xFF):03X}", 2, None, None
    if (w & 0xF000) == 0xC000 and (w2 & 0xF000) == 0xF000:
        s, d = w & 0xFFF, w2 & 0xFFF
        return f"MOVFF {SFR.get(s, f'0x{s:03X}')}, {SFR.get(d, f'0x{d:03X}')}", 2, None, None
    if (w & 0xF000) == 0xF000:
        return f"NOP ; (2nd word 0x{w:04X})", 1, None, None
    top4 = w >> 12
    if top4 in BIT_OPS:
        b, a, f = (w >> 9) & 7, (w >> 8) & 1, w & 0xFF
        return f"{BIT_OPS[top4]} {freg(f, a)}, {b}", 1, None, None
    top7 = w >> 9
    if top7 in BYTE_OPS_A:
        a, f = (w >> 8) & 1, w & 0xFF
        return f"{BYTE_OPS_A[top7]} {freg(f, a)}", 1, None, None
    top6 = w >> 10
    if top6 in BYTE_OPS:
        d, a, f = (w >> 9) & 1, (w >> 8) & 1, w & 0xFF
        return f"{BYTE_OPS[top6]} {freg(f, a)}, {'F' if d else 'W'}", 1, None, None
    return f"DW 0x{w:04X}", 1, None, None


def disassemble(img: bytes, start: int = 0, end: int | None = None):
    words = [img[i] | (img[i + 1] << 8) for i in range(0, len(img) - 1, 2)]
    end = len(img) if end is None else end
    rows = []
    i = start // 2
    while i * 2 < end:
        pc = i * 2
        text, size, target, kind = decode(words, i, pc)
        raw = " ".join(f"{words[j]:04X}" for j in range(i, min(i + size, len(words))))
        rows.append([pc, raw, text, target, kind, ""])
        i += size
    # labels
    targets = {r[3] for r in rows if r[3] is not None}
    callers = {}
    for r in rows:
        if r[4] == "call":
            callers.setdefault(r[3], []).append(r[0])
    # Switch-chain annotation. Compilers emit either
    #   XORLW a; BZ case_a; XORLW a^b; BZ case_b ...            (fall-through chain)
    #   XORLW a; BNZ next; GOTO case_a; next: XORLW a^b; ...    (skip chain)
    # In both, W keeps the running XOR, so each test matches value = XOR of all literals so far.
    by_pc = {r[0]: i for i, r in enumerate(rows)}
    carried: dict[int, int] = {}  # pc of the next test -> running value of W before it
    acc = None
    for idx, r in enumerate(rows):
        if r[4] == "xor":
            k = int(r[2].split()[1], 16)
            prev = rows[idx - 1] if idx else None
            if r[0] in carried:
                acc = carried[r[0]] ^ k
            elif prev is not None and prev[4] == "cond" and acc is not None:
                acc ^= k
            else:
                acc = k
            r[5] = f"; case W == 0x{acc:02X}"
            nxt = rows[idx + 1] if idx + 1 < len(rows) else None
            if nxt is not None and nxt[2].startswith("BNZ") and nxt[3] in by_pc:
                carried[nxt[3]] = acc
                # name the handler that the skipped-over GOTO/BRA jumps to
                after = rows[idx + 2] if idx + 2 < len(rows) else None
                if after is not None and after[4] == "bra":
                    after[5] = f"; -> handler for 0x{acc:02X}"
        elif r[4] != "cond":
            acc = None
    return rows, targets, callers


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("hex")
    ap.add_argument("-o", "--out")
    ap.add_argument("--from", dest="start", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--to", dest="end", type=lambda s: int(s, 0), default=None)
    args = ap.parse_args()
    mem = parse_hex(args.hex)
    img = bytes(mem.get(a, 0xFF) for a in range(0, max(mem) + 1))
    used = len(img.rstrip(b"\xff"))
    end = min(args.end or used + 1, len(img))
    rows, targets, callers = disassemble(img, 0, end)
    lines = []
    for pc, raw, text, _, _, note in rows:
        if pc < args.start:
            continue
        if pc in targets:
            c = callers.get(pc)
            lines.append(f"\nL_{pc:05X}:" + (f"    ; called from {len(c)} place(s)" if c else ""))
        lines.append(f"  {pc:05X}  {raw:<10}  {text:<28} {note}".rstrip())
    out = "\n".join(lines) + "\n"
    if args.out:
        pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.out).write_text(out, encoding="utf-8")
        print(f"wrote {len(lines)} lines to {args.out}")
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    main()
