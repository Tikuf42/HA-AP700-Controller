"""The Kessil AP700 integration: local control of AP700 reef lights over TCP 8899."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store

from .const import CONF_KIND, DEFAULT_PORT, DOMAIN, KIND_SCHEDULE
from .coordinator import AP700ConfigEntry, AP700Coordinator
from .protocol import AP700Client, AP700Error, ClientOptions
from .protocol import color as colormodel

_LOGGER = logging.getLogger(__name__)
PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.LIGHT, Platform.NUMBER, Platform.SENSOR]
SCHEDULE_PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.EVENT, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD_FILE = Path(__file__).parent / "frontend" / "ap700-schedule-card.js"
CARD_URL = f"/{DOMAIN}/ap700-schedule-card.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the schedule card and load it on every dashboard (custom:ap700-schedule-card)."""
    digest = await hass.async_add_executor_job(lambda: hashlib.sha256(CARD_FILE.read_bytes()).hexdigest()[:8])
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), True)])
    add_extra_js_url(hass, f"{CARD_URL}?v={digest}")  # the hash: a new card version is fetched, not cached
    return True


def is_schedule(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_KIND) == KIND_SCHEDULE


def calibration_store(hass: HomeAssistant, serial: str) -> Store[dict]:
    return Store(hass, 1, f"{DOMAIN}.calibration.{serial}")


async def async_read_calibration(hass: HomeAssistant, client: AP700Client, serial: str) -> colormodel.Calibration:
    """Read all 66 patterns from the lamp and cache them. Raises AP700Error."""
    cal = await client.read_calibration()
    await calibration_store(hass, serial).async_save({"rows_1_to_66": cal})
    return cal


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if is_schedule(entry):
        return await _async_setup_schedule(hass, entry)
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

    # The calibration never changes, so it's read once and cached. "Reload calibration" re-reads it.
    saved = await calibration_store(hass, info.serial).async_load()
    if saved and len(saved.get("rows_1_to_66", [])) == 66:
        cal = saved["rows_1_to_66"]
    else:
        try:
            cal = await async_read_calibration(hass, client, info.serial)
        except AP700Error as err:
            raise ConfigEntryNotReady(f"Could not read the calibration from {client.host}: {err}") from err
        _LOGGER.info("Read and cached the calibration of %s", info.serial)

    coordinator = AP700Coordinator(hass, entry, client, info, cal)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # Keep the lamp's clock right (the app normally does this when it opens): now, and daily at 03:00.
    await coordinator.async_sync_clock()
    entry.async_on_unload(async_track_time_change(hass, coordinator.async_sync_clock, hour=3, minute=0, second=0))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_setup_schedule(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from .schedule_runner import ScheduleRunner

    runner = ScheduleRunner(hass, entry)
    await runner.async_start()
    entry.runtime_data = runner
    entry.async_on_unload(runner.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_reload))  # options saved: apply them
    await hass.config_entries.async_forward_entry_setups(entry, SCHEDULE_PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(
        entry, SCHEDULE_PLATFORMS if is_schedule(entry) else PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if is_schedule(entry):
        from .schedule_runner import ScheduleRunner

        await ScheduleRunner(hass, entry).async_remove()
        return
    if entry.unique_id:
        await calibration_store(hass, entry.unique_id).async_remove()
