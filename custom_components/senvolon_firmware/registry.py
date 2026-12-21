"""Attach to a pre-existing MQTT-discovered KL MZ."""
from homeassistant.helpers import device_registry as dr
from homeassistant.components import mqtt


def get_device(hass, device_id):
    dev = dr.async_get(hass).async_get(device_id)
    if dev is None:
        return None
    if (dev.manufacturer or "").strip().casefold() != "senvolon":
        return None
    model = " ".join((dev.model or "").casefold().replace("-", " ").split())
    if model not in ("presence sensor kl mz", "präsenzmelder kl mz", "kl mz", "sen185 kl mz"):
        return None
    if not any((entry := hass.config_entries.async_get_entry(eid)) is not None
               and entry.domain == mqtt.DOMAIN for eid in dev.config_entries):
        return None
    if not dev.identifiers and not dev.connections:
        return None
    return dev
