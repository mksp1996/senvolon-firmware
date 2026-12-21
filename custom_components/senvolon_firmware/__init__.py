"""Senvolon firmware companion integration."""
from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady
from .const import CONF_DEVICE_ID
from .registry import get_device

PLATFORMS = [Platform.UPDATE]


async def async_setup_entry(hass, entry):
    if get_device(hass, entry.data[CONF_DEVICE_ID]) is None:
        raise ConfigEntryNotReady("Existing Senvolon KL MZ MQTT device not found")
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
