"""AP700 wire format: frame building, validation, stream splitting, command builders and reply parsers.

Frame: A9 | LEN | 01 00 CMD args... | CHK | 5C
  LEN = len(01 00 CMD args) + 1
  CHK = (256 - (LEN + sum(payload))) & 0xFF
Verified on firmware V420 (see docs/PROTOCOL.md). No I/O here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

START = 0xA9
STOP = 0x5C

# Commands (byte after 01 00)
CMD_SET_CHANNELS = 0x01
CMD_READ_CALIBRATION = 0x03
CMD_FIRMWARE = 0x08
CMD_SERIAL = 0x09
CMD_PRESET = 0x18
CMD_MODEL = 0x20
CMD_POWER = 0x27
CMD_QUERY_28 = 0x28  # sent by the iOS app on open; replies 01. Meaning not yet known.
CMD_STATUS = 0x29
CMD_GET_RTC = 0x6D
CMD_SET_RTC = 0x6E
CMD_FIND_ME = 0x76

# Writes are confirmed by an exact echo of the sent frame.
ECHO_COMMANDS = frozenset({CMD_SET_CHANNELS, CMD_PRESET, CMD_POWER, CMD_SET_RTC, CMD_FIND_ME})

# 0x18 preset codes seen in the apps
PRESET_STORM = 30
PRESET_RAINBOW = 31
PRESET_AURORA = 32
PRESET_CLOUD = 33
PRESET_STOP_EFFECT = 99
PRESET_EFFECTS_SCREEN = 100

CALIBRATION_PATTERNS = 66
CHANNELS = 12
CHANNEL_MAX = 4095


class FrameError(ValueError):
    """A frame or reply that doesn't follow the protocol."""


def build(cmd: int, args: bytes | list[int] = b"") -> bytes:
    payload = bytes([0x01, 0x00, cmd & 0xFF]) + bytes(args)
    length = len(payload) + 1
    if length > 0xFF:
        raise FrameError(f"frame too long ({length})")
    chk = (256 - (length + sum(payload))) & 0xFF
    return bytes([START, length]) + payload + bytes([chk, STOP])


def checksum_ok(frame: bytes) -> bool:
    return (
        len(frame) >= 6
        and frame[0] == START
        and frame[-1] == STOP
        and len(frame) == frame[1] + 3
        and (frame[1] + sum(frame[2:-2]) + frame[-2]) & 0xFF == 0
    )


def command_of(frame: bytes) -> int:
    return frame[4]


def args_of(frame: bytes) -> bytes:
    return frame[5:-2]


class FrameBuffer:
    """Reassemble frames from a TCP byte stream.

    Handles several frames in one segment (seen from the lamp) and frames split across segments.
    Bytes before a start marker, and frames with a bad checksum, are dropped and counted.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped_bytes = 0
        self.bad_frames = 0

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        out: list[bytes] = []
        while True:
            if not self._buf:
                break
            if self._buf[0] != START:
                nxt = self._buf.find(bytes([START]), 1)
                cut = len(self._buf) if nxt < 0 else nxt
                self.dropped_bytes += cut
                del self._buf[:cut]
                continue
            if len(self._buf) < 2:
                break
            total = self._buf[1] + 3
            if len(self._buf) < total:
                break
            frame = bytes(self._buf[:total])
            if checksum_ok(frame):
                out.append(frame)
                del self._buf[:total]
            else:
                # Resync: skip this start byte and look for the next one.
                self.bad_frames += 1
                self.dropped_bytes += 1
                del self._buf[:1]
        return out


# ---------------------------------------------------------------------------------------------
# Command builders
# ---------------------------------------------------------------------------------------------


def power(on: bool) -> bytes:
    return build(CMD_POWER, [1 if on else 0])


def set_channels(channels: list[int], intensity: int) -> bytes:
    """cmd 0x01: 12 x uint16 LE channel values, 5 zero bytes, then the intensity byte (iOS app: 0-100)."""
    if len(channels) != CHANNELS:
        raise FrameError(f"need {CHANNELS} channels, got {len(channels)}")
    body = bytearray()
    for v in channels:
        v = int(v)
        if not 0 <= v <= CHANNEL_MAX:
            raise FrameError(f"channel value {v} out of range 0-{CHANNEL_MAX}")
        body += v.to_bytes(2, "little")
    if not 0 <= int(intensity) <= 0xFF:
        raise FrameError(f"intensity byte {intensity} out of range")
    body += bytes(5) + bytes([int(intensity)])
    return build(CMD_SET_CHANNELS, body)


def preset(code: int) -> bytes:
    return build(CMD_PRESET, [code & 0xFF])


def read_calibration(pattern: int) -> bytes:
    if not 1 <= pattern <= CALIBRATION_PATTERNS:
        raise FrameError(f"calibration pattern {pattern} out of range 1-{CALIBRATION_PATTERNS}")
    return build(CMD_READ_CALIBRATION, [pattern])


def set_rtc(when: datetime) -> bytes:
    """cmd 0x6E: 00 + ASCII yyyyMMddHHmmss (as captured from the iOS app)."""
    return build(CMD_SET_RTC, b"\x00" + when.strftime("%Y%m%d%H%M%S").encode("ascii"))


def query(cmd: int) -> bytes:
    return build(cmd)


# ---------------------------------------------------------------------------------------------
# Reply parsers
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Status:
    power: bool
    raw: bytes  # the full 23-byte payload; only byte 0 (power) is understood so far


def _checked(reply: bytes) -> bytes:
    if not checksum_ok(reply):
        raise FrameError(f"malformed frame: {reply.hex(' ')}")
    return reply


def parse_ascii(reply: bytes) -> str:
    """Serial (0x09), firmware (0x08) and model (0x20) replies: ASCII after the command byte."""
    return args_of(_checked(reply)).decode("ascii", "replace").strip("\x00 ")


def parse_status(reply: bytes) -> Status:
    a = args_of(_checked(reply))
    if command_of(reply) != CMD_STATUS or len(a) < 1:
        raise FrameError(f"not a status reply: {reply.hex(' ')}")
    return Status(power=a[0] == 1, raw=bytes(a))


def parse_calibration(reply: bytes, pattern: int) -> list[int]:
    a = args_of(_checked(reply))
    if command_of(reply) != CMD_READ_CALIBRATION or len(reply) != 32 or a[0] != pattern:
        raise FrameError(f"bad calibration reply for pattern {pattern}: {reply.hex(' ')}")
    return [int.from_bytes(a[1 + 2 * i : 3 + 2 * i], "little") for i in range(CHANNELS)]
