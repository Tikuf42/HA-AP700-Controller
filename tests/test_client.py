import asyncio
from datetime import datetime

import pytest

from conftest import FakeLamp, load_calibration
from protocol import AP700Client, AP700ConnectionError, AP700ReplyError, ClientOptions
from protocol import frames as fr

FAST = ClientOptions(connect_timeout=0.5, reply_timeout=0.3, retry_delays=(0.02, 0.05), min_frame_interval=0.0)


def run(coro):
    return asyncio.run(coro)


async def with_lamp(fn, **lamp_kw):
    lamp = await FakeLamp(**lamp_kw).start()
    try:
        client = AP700Client("127.0.0.1", ClientOptions(**{**FAST.__dict__, "port": lamp.port}))
        return await fn(lamp, client)
    finally:
        await lamp.stop()


def test_info_and_status():
    async def go(lamp, c):
        info = await c.get_info()
        assert (info.serial, info.model, info.firmware) == ("KD00000001", "AP700", "V420")
        assert lamp.connections == 1  # three queries over one connection, like the app
        assert (await c.get_status()).power is True
        await c.set_power(False)
        assert (await c.get_status()).power is False
    run(with_lamp(go))


def test_write_is_confirmed_by_echo():
    async def go(lamp, c):
        await c.set_channels([100] * 12, 50)
        await c.run_preset(fr.PRESET_STOP_EFFECT)
        await c.set_clock(datetime(2026, 12, 5, 21, 0, 0))
        assert [fr.command_of(f) for f in lamp.received] == [fr.CMD_SET_CHANNELS, fr.CMD_PRESET, fr.CMD_SET_RTC]
    run(with_lamp(go))


def test_retries_when_lamp_is_busy():
    async def go(lamp, c):
        lamp.refuse_connections = 2  # e.g. the Kessil app is holding the lamp
        await c.set_power(True)
        assert lamp.connections == 3 and c.stats.retries == 2
    run(with_lamp(go))


def test_gives_up_after_all_attempts():
    async def go(lamp, c):
        lamp.refuse_connections = 99
        with pytest.raises(AP700ConnectionError):
            await c.set_power(True)
        assert lamp.connections == 3 and c.stats.failures == 1
    run(with_lamp(go))


def test_missing_echo_is_retried_then_reported():
    async def go(lamp, c):
        lamp.drop_echoes = 1
        await c.set_power(False)  # first echo lost, retry succeeds
        assert c.stats.retries == 1
        lamp.drop_echoes = 99
        with pytest.raises(AP700ReplyError):
            await c.set_power(True)
    run(with_lamp(go))


def test_duplicate_replies_do_not_confuse_the_next_command():
    async def go(lamp, c):
        lamp.duplicate_replies = True
        await c.exchange([fr.set_channels([1] * 12, 0), fr.set_channels([2] * 12, 1), fr.power(True)])
        assert c.stats.retries == 0
    run(with_lamp(go))


def test_reads_full_calibration_in_chunks():
    async def go(lamp, c):
        rows = await c.read_calibration()
        assert rows == load_calibration("KD00000001")
        assert lamp.connections == 6  # 66 patterns / 11 per connection
    run(with_lamp(go))


def test_short_calibration_reply_is_retried():
    async def go(lamp, c):
        lamp.short_calibration = {56, 3}  # what the real Left lamp did for pattern 56
        rows = await c.read_calibration()
        assert rows == load_calibration("KD00000001")
        assert c.stats.retries == 2
    run(with_lamp(go))


def test_persistent_short_calibration_reply_raises():
    async def go(lamp, c):
        orig = lamp._reply

        def always_short(f):
            if fr.command_of(f) == fr.CMD_READ_CALIBRATION and fr.args_of(f)[0] == 10:
                return fr.build(fr.CMD_READ_CALIBRATION, bytes([10]))
            return orig(f)
        lamp._reply = always_short
        with pytest.raises(AP700ReplyError):
            await c.read_calibration()
    run(with_lamp(go))


def test_one_connection_at_a_time_per_lamp():
    async def go(lamp, c):
        active = 0
        peak = 0
        orig = lamp._handle

        async def tracking(reader, writer):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await orig(reader, writer)
            finally:
                active -= 1

        lamp._handle = tracking
        lamp._server.close()
        await lamp._server.wait_closed()
        lamp._server = await asyncio.start_server(tracking, "127.0.0.1", lamp.port)
        await asyncio.gather(*(c.set_channels([i] * 12, i) for i in range(8)))
        assert peak == 1
    run(with_lamp(go))


def test_frames_are_paced():
    async def go(lamp, c):
        c.options.min_frame_interval = 0.05
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        await c.exchange([fr.power(True)] * 5)
        assert loop.time() - t0 >= 0.2
    run(with_lamp(go))
