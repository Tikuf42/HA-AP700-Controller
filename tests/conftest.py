"""Test setup: import the protocol package without Home Assistant, plus a fake AP700 lamp."""

import asyncio
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Import as top-level `protocol`, so tests keep working once the integration's __init__.py imports HA.
sys.path.insert(0, str(ROOT / "custom_components" / "kessil_ap700"))
sys.path.insert(0, str(ROOT / "tools"))

from protocol import frames as fr  # noqa: E402

CAPTURES = ROOT / "docs" / "captures"


@pytest.fixture(autouse=True)
def _allow_local_sockets(request):
    """The fake lamp listens on 127.0.0.1. Home Assistant's harness blocks sockets unless a test asks for
    `socket_enabled` (as HA's own network tests do), so request it whenever the harness is loaded."""
    if request.config.pluginmanager.hasplugin("homeassistant"):
        request.getfixturevalue("socket_enabled")
    yield


def pytest_ignore_collect(collection_path, config):
    """Skip the Home Assistant tests when HA's harness isn't loaded (Windows; see pyproject.toml)."""
    if collection_path.name == "test_integration.py" and not config.pluginmanager.hasplugin("homeassistant"):
        return True
    return None


def load_calibration(serial="KD00000001"):
    return json.loads((CAPTURES / f"calibration_{serial}.json").read_text())["rows_1_to_66"]


class FakeLamp:
    """In-process stand-in for an AP700 on 127.0.0.1, with the failure modes seen on the real lamps.

    refuse_connections: close the next N connections immediately (lamp busy with the app)
    drop_echoes:        swallow the reply to the next N write frames
    duplicate_replies:  send every reply twice in one TCP segment (the real Left lamp did this to 0x6E)
    """

    def __init__(self, serial="KD00000001", calibration=None):
        self.serial = serial
        self.calibration = calibration or load_calibration(serial)
        self.power = True
        self.received: list[bytes] = []
        self.connections = 0
        self.refuse_connections = 0
        self.drop_echoes = 0
        self.duplicate_replies = False
        self.short_calibration = set()  # patterns answered once with a short frame (no data), as the Left lamp did
        self._server = None
        self.port = None

    async def start(self):
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self._server.close()
        await self._server.wait_closed()

    def _reply(self, f: bytes) -> bytes | None:
        cmd, a = fr.command_of(f), fr.args_of(f)
        if cmd in fr.ECHO_COMMANDS:
            if cmd == fr.CMD_POWER:
                self.power = a[0] == 1
            if self.drop_echoes:
                self.drop_echoes -= 1
                return None
            return f
        if cmd == fr.CMD_SERIAL:
            return fr.build(cmd, self.serial.encode())
        if cmd == fr.CMD_FIRMWARE:
            return fr.build(cmd, b"V420")
        if cmd == fr.CMD_MODEL:
            return fr.build(cmd, b"AP700")
        if cmd == fr.CMD_STATUS:
            return fr.build(cmd, bytes([1 if self.power else 0, 0x09, 0x55, 0x02, 0x7B, 0x2D, 0, 0, 1]) + bytes(14))
        if cmd == fr.CMD_READ_CALIBRATION:
            n = a[0]
            if n in self.short_calibration:
                self.short_calibration.discard(n)
                return fr.build(cmd, bytes([n]))
            body = bytes([n]) + b"".join(v.to_bytes(2, "little") for v in self.calibration[n - 1])
            return fr.build(cmd, body)
        return None

    async def _handle(self, reader, writer):
        self.connections += 1
        if self.refuse_connections:
            self.refuse_connections -= 1
            writer.close()
            return
        buf = fr.FrameBuffer()
        try:
            while data := await reader.read(512):
                for f in buf.feed(data):
                    self.received.append(f)
                    r = self._reply(f)
                    if r is None:
                        continue
                    writer.write(r + r if self.duplicate_replies else r)
                    await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
