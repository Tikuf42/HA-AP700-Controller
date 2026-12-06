from datetime import datetime

import pytest

from protocol import frames as fr


# Frames captured from the real lamps / iOS app (docs/PROTOCOL.md, verify3, probe)
def test_build_matches_captured_frames():
    assert fr.power(False).hex() == "a90501002700d35c"
    assert fr.power(True).hex() == "a90501002701d25c"
    assert fr.preset(7).hex() == "a90501001807db5c"
    assert fr.query(fr.CMD_SERIAL).hex() == "a904010009f25c"
    assert fr.query(fr.CMD_QUERY_28).hex() == "a904010028d35c"
    assert fr.set_rtc(datetime(2026, 12, 5, 21, 18, 43)).hex() == \
        "a91301006e003230323631323035323131383433b95c"


def test_checksum_ok_and_bad():
    f = fr.power(True)
    assert fr.checksum_ok(f)
    assert not fr.checksum_ok(f[:-2] + bytes([(f[-2] + 1) & 0xFF]) + f[-1:])
    assert not fr.checksum_ok(f[:-1])


def test_set_channels_layout():
    ch = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 4095]
    f = fr.set_channels(ch, 42)
    a = fr.args_of(f)
    assert fr.command_of(f) == fr.CMD_SET_CHANNELS
    assert [int.from_bytes(a[2 * i:2 * i + 2], "little") for i in range(12)] == ch
    assert a[24:29] == bytes(5) and a[29] == 42
    assert fr.checksum_ok(f)


@pytest.mark.parametrize("bad", [[0] * 11, [0] * 11 + [4096], [-1] + [0] * 11])
def test_set_channels_rejects_bad_input(bad):
    with pytest.raises(fr.FrameError):
        fr.set_channels(bad, 50)


def test_buffer_splits_coalesced_and_fragmented_frames():
    a, b = fr.power(True), fr.set_rtc(datetime(2026, 12, 5, 21, 18, 43))
    buf = fr.FrameBuffer()
    assert buf.feed(b + b) == [b, b]  # duplicate reply in one segment, as the Left lamp sent
    assert buf.feed(a[:3]) == []
    assert buf.feed(a[3:]) == [a]


def test_buffer_resyncs_after_garbage_and_bad_checksum():
    good = fr.power(False)
    corrupt = bytearray(fr.power(True))
    corrupt[-2] ^= 0xFF
    buf = fr.FrameBuffer()
    assert buf.feed(b"\x00\x13" + bytes(corrupt) + good) == [good]
    assert buf.bad_frames == 1 and buf.dropped_bytes > 0


def test_parsers_on_real_replies():
    assert fr.parse_ascii(fr.build(fr.CMD_SERIAL, b"KD00000001")) == "KD00000001"
    assert fr.parse_ascii(bytes.fromhex("a9090100204150373030ae5c")) == "AP700"
    st = fr.parse_status(bytes.fromhex(
        "a91b010029010955027b2d0000010000000000000000000000000000b15c"))
    assert st.power is True and len(st.raw) == 23
    off = fr.build(fr.CMD_STATUS, bytes([0]) + st.raw[1:])
    assert fr.parse_status(off).power is False


def test_parsers_reject_malformed_frames():
    short = bytes.fromhex("a91b010029010955027b2d00000100000000000000000000000000b15c")  # one byte missing
    with pytest.raises(fr.FrameError):
        fr.parse_status(short)
    with pytest.raises(fr.FrameError):
        bad = bytearray(fr.build(fr.CMD_SERIAL, b"KD00000001"))
        bad[-2] ^= 0x01
        fr.parse_ascii(bytes(bad))  # bad checksum


def test_parse_calibration_checks_pattern():
    body = bytes([5]) + b"".join(v.to_bytes(2, "little") for v in range(12))
    reply = fr.build(fr.CMD_READ_CALIBRATION, body)
    assert fr.parse_calibration(reply, 5) == list(range(12))
    with pytest.raises(fr.FrameError):
        fr.parse_calibration(reply, 6)
