"""Summarise a pktmon pcapng: per-interface packet counts and the top destination MACs and IP conversations.

Usage: python tools/pcap_summary.py <file.pcapng> [--port 8899]
"""
import collections
import struct
import sys


def read_blocks(data):
    off = 0
    endian = "<"
    while off + 12 <= len(data):
        btype, blen = struct.unpack_from(endian + "II", data, off)
        if btype == 0x0A0D0D0A:  # section header: read the byte-order magic
            magic = data[off + 8:off + 12]
            endian = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">"
            btype, blen = struct.unpack_from(endian + "II", data, off)
        if blen < 12:
            break
        yield btype, data[off + 8:off + blen - 4], endian
        off += blen


def idb_name(body, endian):
    opts = body[8:]
    i = 0
    while i + 4 <= len(opts):
        code, ln = struct.unpack_from(endian + "HH", opts, i)
        if code == 0:
            break
        val = opts[i + 4:i + 4 + ln]
        if code in (2, 3):  # if_name / if_description
            return val.decode("utf-8", "replace")
        i += 4 + ((ln + 3) & ~3)
    return "?"


def main():
    path = sys.argv[1]
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else None
    data = open(path, "rb").read()
    ifaces, per_if, dst_macs, convs = [], collections.Counter(), collections.Counter(), collections.Counter()
    for btype, body, e in read_blocks(data):
        if btype == 1:
            ifaces.append(idb_name(body, e))
        elif btype == 6:
            if_id, _, _, cap_len, _ = struct.unpack_from(e + "IIIII", body, 0)
            pkt = body[20:20 + cap_len]
            name = ifaces[if_id] if if_id < len(ifaces) else str(if_id)
            per_if[name] += 1
            if len(pkt) < 14:
                continue
            dst = pkt[0:6].hex(":")
            ethertype = struct.unpack_from(">H", pkt, 12)[0]
            dst_macs[(name[:30], dst)] += 1
            if ethertype == 0x0800 and len(pkt) >= 34:
                ihl = (pkt[14] & 0x0F) * 4
                proto = pkt[23]
                src_ip = ".".join(map(str, pkt[26:30]))
                dst_ip = ".".join(map(str, pkt[30:34]))
                sport = dport = 0
                if proto in (6, 17) and len(pkt) >= 14 + ihl + 4:
                    sport, dport = struct.unpack_from(">HH", pkt, 14 + ihl)
                if port is None or port in (sport, dport):
                    convs[(name[:30], proto, f"{src_ip}:{sport}", f"{dst_ip}:{dport}")] += 1
    print("interfaces:", ifaces)
    print("packets per interface:", dict(per_if))
    print("top dst MACs:")
    for k, v in dst_macs.most_common(12):
        print("  ", v, k)
    print("top IPv4 conversations:")
    for k, v in convs.most_common(15):
        print("  ", v, k)


main()
