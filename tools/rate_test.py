"""Measure how fast a lamp confirms color frames: ramps intensity down and back up on one blue band.

Usage: python tools/rate_test.py Right [band] [low%] [high%]
Mode "conn":  a new TCP connection per frame (as each HA command does today).
Mode "keep":  one connection for the whole ramp, waiting for each echo before the next frame.
"""
import asyncio
import statistics
import sys
import time

sys.path.insert(0, "custom_components/kessil_ap700")
sys.path.insert(0, "tools")
from lamps import require_local_lamps  # noqa: E402
from protocol import AP700Client, ClientOptions  # noqa: E402
from protocol import color, frames as fr  # noqa: E402

ECHO_TIMEOUT = 0.5


def ramp(cal, band, lo, hi, steps):
    pcts = [hi - (hi - lo) * i / steps for i in range(steps + 1)]
    pcts += pcts[-2::-1]
    return [fr.set_channels(*color.named_color(band, p, cal)) for p in pcts]


async def run_conn(host, frames, rate):
    c = AP700Client(host, ClientOptions(retry_delays=(), reply_timeout=ECHO_TIMEOUT, min_frame_interval=0))
    lat, miss = [], 0
    t_next = time.perf_counter()
    for f in frames:
        await asyncio.sleep(max(0.0, t_next - time.perf_counter()))
        t_next += 1 / rate
        t0 = time.perf_counter()
        try:
            await c.exchange([f])
            lat.append(time.perf_counter() - t0)
        except Exception:
            miss += 1
    return lat, miss


async def run_keep(host, frames, rate):
    reader, writer = await asyncio.open_connection(host, 8899)
    buf = fr.FrameBuffer()
    lat, miss = [], 0
    t_next = time.perf_counter()
    try:
        for f in frames:
            await asyncio.sleep(max(0.0, t_next - time.perf_counter()))
            t_next += 1 / rate
            t0 = time.perf_counter()
            writer.write(f)
            await writer.drain()
            got = False
            deadline = t0 + ECHO_TIMEOUT
            while not got and time.perf_counter() < deadline:
                try:
                    data = await asyncio.wait_for(reader.read(512), deadline - time.perf_counter())
                except asyncio.TimeoutError:
                    break
                if not data:
                    raise ConnectionError("lamp closed the connection")
                got = any(x == f for x in buf.feed(data))
            if got:
                lat.append(time.perf_counter() - t0)
            else:
                miss += 1
    finally:
        writer.close()
    return lat, miss


async def main():
    label = sys.argv[1]
    band = sys.argv[2] if len(sys.argv) > 2 else "Ocean Blue 3"
    lo, hi = (float(sys.argv[3]), float(sys.argv[4])) if len(sys.argv) > 4 else (20.0, 30.0)
    host = require_local_lamps()[label]
    cal = await AP700Client(host).read_calibration()
    for mode, fn in (("conn", run_conn), ("keep", run_keep)):
        for rate in (2, 4, 8, 15):
            frames = ramp(cal, band, lo, hi, steps=max(4, rate * 3))  # ~6 s per ramp
            t0 = time.perf_counter()
            lat, miss = await fn(host, frames, rate)
            took = time.perf_counter() - t0
            med = statistics.median(lat) * 1000 if lat else float("nan")
            p95 = sorted(lat)[int(len(lat) * 0.95) - 1] * 1000 if lat else float("nan")
            print(f"{mode} {rate:>2}/s: {len(frames)} frames in {took:4.1f} s, confirmed {len(lat)}, missed {miss}, "
                  f"echo median {med:.0f} ms, p95 {p95:.0f} ms", flush=True)
            await asyncio.sleep(1.5)
    await AP700Client(host).set_channels(*color.named_color(band, hi, cal))  # leave it at the start level


asyncio.run(main())
