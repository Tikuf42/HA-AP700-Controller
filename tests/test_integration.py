"""Home Assistant integration tests against the fake lamp (pytest-homeassistant-custom-component)."""

import socket

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, STATE_OFF, STATE_ON
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import FakeLamp

DOMAIN = "kessil_ap700"
SERIAL = "KD00000001"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def lamp():
    fake = await FakeLamp(serial=SERIAL).start()
    yield fake
    await fake.stop()


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def entity_id(hass, platform: str, key: str) -> str:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")


async def setup_entry(hass, port: int, unique_id: str = SERIAL) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=unique_id, data={CONF_HOST: "127.0.0.1", CONF_PORT: port})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


# ------------------------------------------------------------------ config flow

async def test_user_flow_creates_entry(hass, lamp):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: lamp.port})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["result"].unique_id == SERIAL
    assert r["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: lamp.port}


async def test_user_flow_cannot_connect(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: closed_port()})
    assert r["type"] is FlowResultType.FORM
    assert r["errors"] == {"base": "cannot_connect"}


async def test_user_flow_same_lamp_twice_aborts(hass, lamp):
    MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data={CONF_HOST: "10.0.0.9", CONF_PORT: 8899}).add_to_hass(hass)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: lamp.port})
    assert r["type"] is FlowResultType.ABORT
    assert r["reason"] == "already_configured"


# ------------------------------------------------------------------ setup and entities

async def test_setup_creates_entities_from_status(hass, lamp):
    entry = await setup_entry(hass, lamp.port)
    assert entry.state is ConfigEntryState.LOADED
    light = hass.states.get(entity_id(hass, "light", "light"))
    assert light.state == STATE_ON
    assert light.attributes["mode"] == "program"  # fake lamp reports mode 0x09
    assert hass.states.get(entity_id(hass, "sensor", "mode")).state == "program"
    assert hass.states.get(entity_id(hass, "sensor", "intensity")).state == str(0x02)
    assert hass.states.get(entity_id(hass, "button", "find_me")) is not None


async def test_light_turn_off_and_on(hass, lamp):
    await setup_entry(hass, lamp.port)
    light_id = entity_id(hass, "light", "light")
    await hass.services.async_call("light", "turn_off", {"entity_id": light_id}, blocking=True)
    await hass.async_block_till_done()
    assert lamp.power is False
    assert hass.states.get(light_id).state == STATE_OFF
    await hass.services.async_call("light", "turn_on", {"entity_id": light_id}, blocking=True)
    await hass.async_block_till_done()
    assert lamp.power is True
    assert hass.states.get(light_id).state == STATE_ON


async def test_find_me_sends_command(hass, lamp):
    await setup_entry(hass, lamp.port)
    await hass.services.async_call("button", "press", {"entity_id": entity_id(hass, "button", "find_me")}, blocking=True)
    assert any(f[4] == 0x76 for f in lamp.received)


async def test_unreachable_lamp_retries_setup(hass):
    entry = await setup_entry(hass, closed_port())
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_different_lamp_on_same_ip_is_not_attached(hass, lamp):
    entry = await setup_entry(hass, lamp.port, unique_id="KD99999999")
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass, lamp):
    entry = await setup_entry(hass, lamp.port)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
