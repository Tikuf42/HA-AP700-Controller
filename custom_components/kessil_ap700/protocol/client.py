"""Asyncio client for one AP700 lamp.

Behaviour, from what the real lamps do (docs/PROTOCOL.md):
  - Plain TCP 8899. Several commands can share one connection, as the iOS app does.
  - Writes are confirmed by an exact echo. Queries are answered with a frame carrying the same command byte.
  - While another client (the Kessil app) holds the lamp, connects can time out or be refused, so retry with backoff.
  - The lamp can't keep up with a fast stream (the app lost ~40 % of echoes while dragging), so frames are spaced.
  - One lock per lamp: this client never opens two connections to the same lamp at once.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime

from . import frames as fr

_LOGGER = logging.getLogger(__name__)


class AP700Error(Exception):
    """Base error for AP700 communication."""


class AP700ConnectionError(AP700Error):
    """The lamp could not be reached or dropped the connection."""


class AP700ReplyError(AP700Error):
    """The lamp did not confirm a command, or replied with something unexpected."""


@dataclass
class ClientOptions:
    port: int = 8899
    connect_timeout: float = 2.0
    reply_timeout: float = 2.0
    # Delays before each retry; the number of attempts is len(retry_delays) + 1.
    retry_delays: tuple[float, ...] = (0.3, 0.8, 1.5)
    # Minimum gap between frames sent to this lamp. To be tuned on the real lamps (Stage 4).
    min_frame_interval: float = 0.05
    # Calibration patterns read per connection.
    calibration_chunk: int = 11


@dataclass
class LampInfo:
    serial: str
    model: str
    firmware: str


@dataclass
class _Stats:
    attempts: int = 0
    retries: int = 0
    failures: int = 0
    frames_sent: int = 0
    last_error: str | None = None


class AP700Client:
    def __init__(self, host: str, options: ClientOptions | None = None) -> None:
        self.host = host
        self.options = options or ClientOptions()
        self._lock = asyncio.Lock()
        self._last_frame_at = 0.0
        self.stats = _Stats()

    # ------------------------------------------------------------------ core

    async def exchange(self, requests: list[bytes]) -> list[bytes]:
        """Send frames over one connection and return one confirmed reply per frame.

        If anything fails, the whole batch is retried on a new connection. Every command used here is
        idempotent (it sets a value), so a repeat is harmless.
        """
        if not requests:
            return []
        async with self._lock:
            delays = (0.0, *self.options.retry_delays)
            last_exc: Exception | None = None
            for attempt, delay in enumerate(delays):
                if delay:
                    self.stats.retries += 1
                    await asyncio.sleep(delay)
                self.stats.attempts += 1
                try:
                    return await self._exchange_once(requests)
                except (AP700Error, OSError, asyncio.TimeoutError) as exc:
                    last_exc = exc
                    self.stats.last_error = f"{type(exc).__name__}: {exc}"
                    _LOGGER.debug("%s attempt %d failed: %s", self.host, attempt + 1, exc)
            self.stats.failures += 1
            if isinstance(last_exc, AP700ReplyError):
                raise AP700ReplyError(f"{self.host}: {last_exc}") from last_exc
            raise AP700ConnectionError(f"{self.host}: {last_exc}") from last_exc

    async def _exchange_once(self, requests: list[bytes]) -> list[bytes]:
        opts = self.options
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, opts.port), opts.connect_timeout
            )
        except (OSError, asyncio.TimeoutError) as exc:
            raise AP700ConnectionError(f"connect failed: {exc!r}") from exc
        buf = fr.FrameBuffer()
        pending: list[bytes] = []  # frames received but not yet matched
        replies: list[bytes] = []
        try:
            for req in requests:
                await self._pace()
                writer.write(req)
                await writer.drain()
                self.stats.frames_sent += 1
                replies.append(await self._await_reply(req, reader, buf, pending))
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1.0)
            except (OSError, asyncio.TimeoutError):
                pass
        return replies

    async def _await_reply(self, req: bytes, reader: asyncio.StreamReader, buf: fr.FrameBuffer,
                           pending: list[bytes]) -> bytes:
        cmd = fr.command_of(req)
        echo = cmd in fr.ECHO_COMMANDS
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.options.reply_timeout
        while True:
            # Frames for other commands, or stale duplicates of an earlier reply, are discarded.
            # (The real lamp sometimes sends the same reply twice in one segment.)
            match = None
            for f in pending:
                if fr.command_of(f) == cmd and (not echo or f == req):
                    match = f
                    break
            pending.clear()
            if match is not None:
                return match
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AP700ReplyError(f"no reply to cmd 0x{cmd:02x}")
            try:
                data = await asyncio.wait_for(reader.read(512), remaining)
            except asyncio.TimeoutError:
                raise AP700ReplyError(f"no reply to cmd 0x{cmd:02x}") from None
            if not data:
                raise AP700ConnectionError(f"connection closed while waiting for cmd 0x{cmd:02x}")
            pending.extend(buf.feed(data))

    async def _pace(self) -> None:
        loop = asyncio.get_running_loop()
        wait = self._last_frame_at + self.options.min_frame_interval - loop.time()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_frame_at = loop.time()

    # ------------------------------------------------------------------ writes

    async def set_power(self, on: bool) -> None:
        await self.exchange([fr.power(on)])

    async def set_channels(self, channels: list[int], intensity: int) -> None:
        await self.exchange([fr.set_channels(channels, intensity)])

    async def run_preset(self, code: int) -> None:
        await self.exchange([fr.preset(code)])

    async def find_me(self) -> None:
        await self.exchange([fr.query(fr.CMD_FIND_ME)])

    async def set_clock(self, when: datetime) -> None:
        await self.exchange([fr.set_rtc(when)])

    # ------------------------------------------------------------------ queries

    async def get_info(self) -> LampInfo:
        serial, model, firmware = await self.exchange(
            [fr.query(fr.CMD_SERIAL), fr.query(fr.CMD_MODEL), fr.query(fr.CMD_FIRMWARE)]
        )
        return LampInfo(fr.parse_ascii(serial), fr.parse_ascii(model), fr.parse_ascii(firmware))

    async def get_status(self) -> fr.Status:
        (reply,) = await self.exchange([fr.query(fr.CMD_STATUS)])
        return fr.parse_status(reply)

    async def read_calibration(self) -> list[list[int]]:
        """All 66 patterns. Result index 0 is pattern 1, which is how protocol.color indexes regions."""
        rows: list[list[int]] = []
        step = max(1, self.options.calibration_chunk)
        for start in range(1, fr.CALIBRATION_PATTERNS + 1, step):
            patterns = list(range(start, min(start + step, fr.CALIBRATION_PATTERNS + 1)))
            rows += await self._read_calibration_chunk(patterns)
        return rows

    async def _read_calibration_chunk(self, patterns: list[int]) -> list[list[int]]:
        # The real lamp sometimes answers a calibration read with a short frame (pattern number, no data),
        # seen on the Left lamp 2026-12-06. Re-read just the patterns that came back short.
        result: dict[int, list[int]] = {}
        todo = list(patterns)
        for attempt in range(len(self.options.retry_delays) + 1):
            if attempt:
                self.stats.retries += 1
                await asyncio.sleep(self.options.retry_delays[attempt - 1])
            replies = await self.exchange([fr.read_calibration(p) for p in todo])
            failed = []
            for reply, p in zip(replies, todo):
                try:
                    result[p] = fr.parse_calibration(reply, p)
                except fr.FrameError:
                    failed.append(p)
            if not failed:
                return [result[p] for p in patterns]
            _LOGGER.debug("%s: short calibration reply for pattern(s) %s, retrying", self.host, failed)
            todo = failed
        raise AP700ReplyError(f"{self.host}: no valid calibration for pattern(s) {todo}")
