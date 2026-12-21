"""One native Home Assistant update entity per existing MQTT KL MZ."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging
from time import monotonic

import aiohttp

from homeassistant.components import mqtt
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .client import ClientError, FirmwareClient, UploadUncertain, VerificationError
from .const import CONF_DEVICE_ID, CONF_TOPIC, CONF_IP, CONF_ENABLE_INSTALL
from .protocol import MANUAL_URL, PRODUCT_URL, ProtocolError, Release, parse_version, version_key
from .registry import get_device

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(minutes=5)
RELEASE_INTERVAL = 6 * 60 * 60
MAX_STATE_AGE = 20 * 60
CONFIRM_TIMEOUT = 10 * 60


async def async_setup_entry(hass, config_entry, async_add_entities):
    dev = get_device(hass, config_entry.data[CONF_DEVICE_ID])
    if dev is None:
        raise HomeAssistantError("Senvolon MQTT device not found")
    async_add_entities([SenvolonFirmwareUpdate(config_entry, dev)])


class SenvolonFirmwareUpdate(UpdateEntity):
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_has_entity_name = True
    _attr_name = "Firmware"
    _attr_should_poll = True
    _attr_release_url = PRODUCT_URL
    _attr_title = "Senvolon KL MZ"

    def __init__(self, entry, dev):
        self._entry = entry
        self._dev_id = dev.id
        data = {**entry.data, **entry.options}
        self._topic = data[CONF_TOPIC]
        self._ip = data[CONF_IP]
        self._write_enabled = data[CONF_ENABLE_INSTALL]
        self._attr_unique_id = f"{dev.id}_firmware"
        # Reuse the MQTT device's identifying fields without overwriting its metadata.
        self._attr_device_info = DeviceInfo(
            identifiers=set(dev.identifiers), connections=set(dev.connections)
        )
        self._version = None
        self._full_version = None
        if dev.sw_version:
            try:
                self._version = parse_version(dev.sw_version)
                self._full_version = dev.sw_version
            except ProtocolError:
                pass
        self._release: Release | None = None
        self._last_source_check = 0.0
        self._last_live_state = 0.0
        self._online = False
        self._ip_matches = False
        self._upload_ready = False
        self._verification_error = None
        self._status = "waiting_for_mqtt"
        self._event = asyncio.Event()
        self._lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._session = None
        self._client = None
        self._initial_task = None

    @property
    def installed_version(self):
        return self._version

    @property
    def latest_version(self):
        return self._release.version if self._release else None

    @property
    def release_url(self):
        return self._release.page if self._release else PRODUCT_URL

    @property
    def available(self):
        return bool(self._release and self._version and self._online and self._ip_matches
                    and monotonic() - self._last_live_state < MAX_STATE_AGE)

    @property
    def supported_features(self):
        features = UpdateEntityFeature.RELEASE_NOTES
        if self._write_enabled:
            features |= UpdateEntityFeature.INSTALL
        return features

    @property
    def extra_state_attributes(self):
        return {
            "device_reported_version": self._full_version,
            "mqtt_main_topic": self._topic,
            "upload_enabled": self._write_enabled,
            "upload_protocol_verified": self._upload_ready,
            "upload_verification_error": self._verification_error,
            "status": self._status,
        }

    def version_is_newer(self, latest_version, installed_version):
        try:
            return version_key(latest_version) > version_key(installed_version)
        except ProtocolError:
            return False

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(force_close=True, limit=1),
            cookie_jar=aiohttp.CookieJar(unsafe=True),
        )
        self._client = FirmwareClient(async_get_clientsession(self.hass), self._session, self._ip)
        try:
            self.async_on_remove(await mqtt.async_subscribe(
                self.hass, f"tele/{self._topic}/STATE", self._on_state, qos=0
            ))
            self.async_on_remove(await mqtt.async_subscribe(
                self.hass, f"tele/{self._topic}/LWT", self._on_lwt, qos=0
            ))
        except Exception:
            await self._session.close()
            raise
        self._initial_task = self.hass.async_create_task(self._initial_refresh())

    async def _initial_refresh(self):
        # Let HA finish adding the entity before writing its state.
        await asyncio.sleep(0)
        await self.async_update()
        if self.hass is not None:
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self):
        if self._initial_task and not self._initial_task.done():
            self._initial_task.cancel()
            await asyncio.gather(self._initial_task, return_exceptions=True)
        if self._session:
            await self._session.close()
        await super().async_will_remove_from_hass()

    @callback
    def _on_state(self, msg):
        try:
            data = json.loads(msg.payload)
            if not isinstance(data, dict):
                return
            ip = data.get("ip")
            if ip is None:
                return
            if str(ip).strip() != self._ip:
                self._ip_matches = False
                self._status = "mqtt_ip_mismatch"
                self.async_write_ha_state()
                return
            version = parse_version(data.get("version"))
        except (ValueError, TypeError, ProtocolError):
            return
        if msg.retain:
            # Retained packets are not proof that the device is live.
            return
        self._ip_matches = True
        self._full_version = data["version"]
        self._version = version
        self._last_live_state = monotonic()
        self._online = True
        self._event.set()
        self.async_write_ha_state()

    @callback
    def _on_lwt(self, msg):
        payload = str(msg.payload).strip().lower()
        if payload == "offline":
            self._online = False
            self.async_write_ha_state()
        # A retained "Online" alone is not treated as fresh device identity.

    async def _request_state(self):
        # This documented command only requests measurements and status, not firmware.
        await mqtt.async_publish(self.hass, f"cmnd/{self._topic}/UPDATE", "", qos=0, retain=False)

    async def _fresh_state(self, seconds=15):
        started = monotonic()
        self._event.clear()
        await self._request_state()
        until = monotonic() + seconds
        while monotonic() < until:
            if self._online and self._ip_matches and self._last_live_state >= started and self._version:
                return self._version
            remaining = until - monotonic()
            if remaining <= 0:
                break
            try:
                await asyncio.wait_for(self._event.wait(), remaining)
            except asyncio.TimeoutError:
                break
            self._event.clear()
        raise HomeAssistantError("No fresh MQTT STATE with the configured sensor IP. Check MQTT main topic, IP and WLAN.")

    async def async_update(self):
        if self._client is None or self._lock.locked() or self._refresh_lock.locked():
            return
        async with self._refresh_lock:
            try:
                await self._fresh_state(seconds=12)
            except (HomeAssistantError, asyncio.TimeoutError):
                self._status = "waiting_for_mqtt" if self._ip_matches else "check_mqtt_ip_and_topic"
            if self._release is None or monotonic() - self._last_source_check >= RELEASE_INTERVAL:
                try:
                    self._release = await self._client.latest()
                    self._last_source_check = monotonic()
                except ClientError as err:
                    self._release = None
                    self._status = "manufacturer_unavailable"
                    _LOGGER.debug("Firmware catalog unavailable: %s", err)
                    return
            if self._online and self._ip_matches:
                if self._write_enabled:
                    await self._verify_upload_ready()
                self._status = ("ready" if self._upload_ready else
                                "unsupported_update_page" if self._write_enabled else "monitor_only")

    async def _verify_upload_ready(self):
        """Expose precise, privacy-safe diagnostics, without disabling a retry."""
        try:
            await self._client.verify_device()
        except ClientError as err:
            self._upload_ready = False
            message = str(err)
            if self._verification_error != message:
                _LOGGER.warning("Senvolon Update-Prüfung: %s", message)
            self._verification_error = message
            return False
        self._upload_ready = True
        self._verification_error = None
        return True

    async def async_release_notes(self):
        if self._release is None:
            return None
        note = (
            f"Firmware **{self._release.version}** – ausschließlich für SEN185-KL-MZ.\n\n"
            "Vor Installation: Gerätekonfiguration im Sensor-Webinterface unter System sichern, "
            "stabile Stromversorgung gewährleisten und laufende Automationen berücksichtigen. "
            "Nicht ausschalten oder neu starten, solange die Aktualisierung läuft. "
            "Die Integration prüft den Erfolg anhand der gemeldeten MQTT-Version.\n\n"
            f"[Herstelleranleitung]({MANUAL_URL})"
        )
        try:
            fw = await self._client.firmware(self._release)
        except ClientError:
            return note + "\n\nREADME konnte nicht abgerufen werden. Bitte Hersteller-ZIP manuell prüfen."
        if fw.readme:
            note += "\n\n**README des Herstellers:**\n\n```text\n" + fw.readme.replace("```", "'''") + "\n```"
        return note

    async def async_install(self, version, backup, **kwargs):
        if backup:
            raise HomeAssistantError("Automatic configuration backup is not supported; use the sensor's System page first.")
        if not self._write_enabled:
            raise HomeAssistantError("Firmware-Installation ist in den Optionen nicht aktiviert.")
        if self._lock.locked():
            raise HomeAssistantError("An installation is already running.")
        if self._release is None:
            raise HomeAssistantError("No verified manufacturer release available.")
        target = self._release
        if version is not None and version != target.version:
            raise HomeAssistantError("Only the currently advertised version can be installed.")

        async with self._lock, self._refresh_lock:
            try:
                self._status = "checking_release"
                self.async_write_ha_state()
                if get_device(self.hass, self._dev_id) is None:
                    raise HomeAssistantError("Original MQTT device no longer exists.")
                # Check the device before doing the slower external download.
                # A failed polling check never authorizes or prevents a fresh check.
                await self._fresh_state()
                if not await self._verify_upload_ready():
                    raise VerificationError(self._verification_error or 'Update-Prüfung fehlgeschlagen.')
                current_release = await self._client.latest()
                if current_release != target:
                    self._release = current_release
                    raise HomeAssistantError("Manufacturer release changed; review the new version before installing.")
                self._status = "downloading"
                self.async_write_ha_state()
                firmware = await self._client.firmware(target)
                installed = await self._fresh_state()
                if not self.version_is_newer(target.version, installed):
                    raise HomeAssistantError("Update is not newer than the sensor firmware; downgrade/reinstall blocked.")
                self._status = "uploading"
                self.async_write_ha_state()
                await self._client.upload(firmware)
                self._status = "awaiting_reboot"
                self.async_write_ha_state()
                try:
                    await self._client.trigger()
                except UploadUncertain:
                    # A dropped connection is normal during reboot. Never retry
                    # the write or trigger; only check read-only device status.
                    _LOGGER.warning("KL MZ update trigger response uncertain; checking MQTT version")
                until = monotonic() + CONFIRM_TIMEOUT
                while monotonic() < until:
                    # Reboot can disconnect both HTTP and MQTT for several minutes.
                    try:
                        reported = await self._fresh_state(seconds=10)
                        if reported == target.version:
                            self._status = "installed"
                            self.async_write_ha_state()
                            return
                    except (HomeAssistantError, asyncio.TimeoutError):
                        pass
                    await asyncio.sleep(10)
                raise HomeAssistantError(
                    "Update not confirmed after 10 minutes. Do not retry blindly; "
                    "check the sensor's local web interface and MQTT firmware version."
                )
            except VerificationError as err:
                self._upload_ready = False
                self._verification_error = str(err)
                self._status = "unsupported_update_page"
                _LOGGER.debug("Senvolon Update-Prüfung vor Upload: %s", err)
                raise HomeAssistantError(str(err)) from err
            except ClientError as err:
                self._status = "installation_failed"
                raise HomeAssistantError(str(err)) from err
            except HomeAssistantError:
                self._status = "installation_not_confirmed"
                raise
            finally:
                self.async_write_ha_state()
