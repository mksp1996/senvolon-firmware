"""HTTPS manufacturer downloads and the KL MZ's verified local two-stage upload."""
from __future__ import annotations

import asyncio
from urllib.parse import urljoin

import aiohttp

from .protocol import (
    DOWNLOADS_URL, PRODUCT_URL, MAX_ARCHIVE, MAX_PAGE, Firmware,
    ProtocolError, Release, extract_firmware, find_release, vendor_url,
    verify_update_page, upload_headers, local_ip, version_key,
)


class ClientError(RuntimeError):
    """A network/protocol failure."""


class UploadUncertain(ClientError):
    """Trigger may have reached device; never retry the write automatically."""


async def read_limited(response: aiohttp.ClientResponse, maximum: int) -> bytes:
    if response.content_length is not None and response.content_length > maximum:
        raise ClientError("Response exceeds size limit")
    data = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        data.extend(chunk)
        if len(data) > maximum:
            raise ClientError("Response exceeds size limit")
    return bytes(data)


class FirmwareClient:
    def __init__(self, cloud: aiohttp.ClientSession, local: aiohttp.ClientSession, ip: str):
        self.cloud = cloud
        self.local = local
        self.base = f"http://{local_ip(ip)}"

    async def _public_get(self, url: str, *, archive: bool) -> tuple[bytes, str]:
        limit = MAX_ARCHIVE if archive else MAX_PAGE
        try:
            for _ in range(5):
                vendor_url(url, archive=archive)
                async with self.cloud.get(
                    url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=70)
                ) as response:
                    if response.status in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location")
                        if not location:
                            raise ClientError("Missing redirect location")
                        url = urljoin(url, location)
                        continue
                    if response.status != 200:
                        raise ClientError(f"Manufacturer HTTP {response.status}")
                    return await read_limited(response, limit), url
            raise ClientError("Too many manufacturer redirects")
        except (aiohttp.ClientError, asyncio.TimeoutError, ProtocolError) as err:
            raise ClientError("Manufacturer download failed or location not allowed") from err

    async def latest(self) -> Release:
        releases = []
        # The product page currently advertises newer releases than the downloads
        # overview. Do not select an older version simply because it occurs first.
        for url in (PRODUCT_URL, DOWNLOADS_URL):
            try:
                raw, page = await self._public_get(url, archive=False)
                releases.append(find_release(raw.decode("utf-8", errors="replace"), page))
            except (ClientError, ProtocolError):
                continue
        if not releases:
            raise ClientError("No verifiable KL MZ firmware release found")
        return max(releases, key=lambda x: version_key(x.version))

    async def firmware(self, release: Release) -> Firmware:
        raw, _ = await self._public_get(release.url, archive=True)
        try:
            return await asyncio.to_thread(extract_firmware, raw, release.version)
        except ProtocolError as err:
            raise ClientError(str(err)) from err

    async def verify_device(self) -> None:
        try:
            async with self.local.get(
                self.base + "/update", allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as response:
                if response.status != 200:
                    raise ClientError(f"Update page HTTP {response.status}; check login and IP")
                raw = await read_limited(response, MAX_PAGE)
                verify_update_page(raw.decode("utf-8", errors="replace"))
        except (aiohttp.ClientError, asyncio.TimeoutError, ProtocolError) as err:
            raise ClientError("KL MZ update page could not be verified; no upload performed") from err

    async def upload(self, firmware: Firmware) -> None:
        """Same raw octet-stream POST and Content-Disposition as the actual web UI."""
        await self.verify_device()
        try:
            async with self.local.post(
                self.base + "/update_save", data=firmware.content,
                headers=upload_headers(firmware.filename), allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=180),
            ) as response:
                if not 200 <= response.status < 300:
                    raise ClientError(f"Firmware upload rejected (HTTP {response.status}); not triggered")
                await read_limited(response, MAX_PAGE)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ClientError("Upload outcome unclear; the update trigger was not called. Check the sensor manually.") from err

    async def trigger(self) -> None:
        """Only after a successful upload, follow the web UI's next navigation."""
        try:
            async with self.local.get(
                self.base + "/update_fw", allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=180),
            ) as response:
                if not 200 <= response.status < 300 and response.status not in (301, 302, 303):
                    raise UploadUncertain(f"Update trigger returned HTTP {response.status}")
                # No redirect following or second update trigger. MQTT must confirm.
                await read_limited(response, MAX_PAGE)
        except (aiohttp.ClientError, asyncio.TimeoutError, ClientError) as err:
            raise UploadUncertain("The update may be running; wait for MQTT confirmation.") from err
