"""UI setup: select the existing MQTT device and explicitly pair its topic and IP."""
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, CONF_DEVICE_ID, CONF_TOPIC, CONF_IP, CONF_ENABLE_INSTALL
from .protocol import local_ip, main_topic, ProtocolError
from .registry import get_device


class SenvolonFirmwareConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            dev = get_device(self.hass, user_input[CONF_DEVICE_ID])
            if dev is None:
                errors[CONF_DEVICE_ID] = "invalid_device"
            try:
                user_input[CONF_IP] = local_ip(user_input[CONF_IP])
            except ProtocolError:
                errors[CONF_IP] = "invalid_ip"
            try:
                user_input[CONF_TOPIC] = main_topic(user_input[CONF_TOPIC])
            except ProtocolError:
                errors[CONF_TOPIC] = "invalid_topic"
            if not errors:
                await self.async_set_unique_id(dev.id)
                self._abort_if_unique_id_configured()
                if any(
                    e.options.get(CONF_TOPIC, e.data.get(CONF_TOPIC)) == user_input[CONF_TOPIC]
                    or e.options.get(CONF_IP, e.data.get(CONF_IP)) == user_input[CONF_IP]
                    for e in self._async_current_entries()
                ):
                    return self.async_abort(reason="duplicate_target")
                name = dev.name_by_user or dev.name or "Presence Sensor KL MZ"
                return self.async_create_entry(
                    title=f"{name} – Firmware", data={**user_input, CONF_NAME: name}
                )

        fields = user_input or {}
        schema = vol.Schema({
            vol.Required(CONF_DEVICE_ID, default=fields.get(CONF_DEVICE_ID, vol.UNDEFINED)): selector.DeviceSelector(),
            vol.Required(CONF_IP, default=fields.get(CONF_IP, vol.UNDEFINED)): str,
            vol.Required(CONF_TOPIC, default=fields.get(CONF_TOPIC, vol.UNDEFINED)): str,
            vol.Required(CONF_ENABLE_INSTALL, default=fields.get(CONF_ENABLE_INSTALL, False)): bool,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SenvolonOptionsFlow()


class SenvolonOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                user_input[CONF_IP] = local_ip(user_input[CONF_IP])
            except ProtocolError:
                errors[CONF_IP] = "invalid_ip"
            try:
                user_input[CONF_TOPIC] = main_topic(user_input[CONF_TOPIC])
            except ProtocolError:
                errors[CONF_TOPIC] = "invalid_topic"
            if not errors and any(
                other.entry_id != self.config_entry.entry_id and (
                    other.options.get(CONF_IP, other.data[CONF_IP]) == user_input[CONF_IP]
                    or other.options.get(CONF_TOPIC, other.data[CONF_TOPIC]) == user_input[CONF_TOPIC]
                ) for other in self.hass.config_entries.async_entries(DOMAIN)
            ):
                errors["base"] = "duplicate_target"
            if not errors:
                return self.async_create_entry(title="", data=user_input)
        values = {**self.config_entry.data, **self.config_entry.options, **(user_input or {})}
        return self.async_show_form(
            step_id="init", errors=errors,
            data_schema=vol.Schema({
                vol.Required(CONF_IP, default=values[CONF_IP]): str,
                vol.Required(CONF_TOPIC, default=values[CONF_TOPIC]): str,
                vol.Required(CONF_ENABLE_INSTALL, default=values[CONF_ENABLE_INSTALL]): bool,
            }),
        )
