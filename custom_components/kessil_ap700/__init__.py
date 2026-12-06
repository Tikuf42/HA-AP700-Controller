"""The Kessil AP700 integration: local control of AP700 reef lights over TCP 8899."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import DEFAULT_PORT
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .protocol import AP700Client, AP700Error, ClientOptions

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.LIGHT, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: AP700ConfigEntry) -> bool:
    client = AP700Client(entry.data[CONF_HOST], ClientOptions(port=entry.data.get(CONF_PORT, DEFAULT_PORT)))
    try:
        info = await client.get_info()
    except AP700Error as err:
        raise ConfigEntryNotReady(f"AP700 at {client.host} not reachable: {err}") from err
    if entry.unique_id and info.serial != entry.unique_id:
        # A different lamp now answers on this IP: don't attach it to the wrong device.
        raise ConfigEntryNotReady(
            f"{client.host} answered with serial {info.serial}, expected {entry.unique_id}; check the IP"
        )
    coordinator = AP700Coordinator(hass, entry, client, info)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AP700ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
