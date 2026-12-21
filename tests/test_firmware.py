"""Offline tests: no Home Assistant instance or physical device needed."""
import asyncio
from io import BytesIO
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
# Import protocol/client only, bypassing HA integration import when HA isn't installed.
pkg = types.ModuleType("senvolon_firmware")
pkg.__path__ = [str(ROOT / "custom_components" / "senvolon_firmware")]
sys.modules["senvolon_firmware"] = pkg

from senvolon_firmware.protocol import (
    PRODUCT_URL, ProtocolError, Firmware, extract_firmware, find_release, local_ip,
    main_topic, parse_version, upload_headers, verify_update_page, version_key,
    vendor_url,
)
from senvolon_firmware.client import ClientError, FirmwareClient

FIXTURE = (Path(__file__).parent / "fixtures" / "update.html").read_text()
CDN = "https://cdn.shopify.com/s/files/1/0797/9273/4533/files/"


def archive(*names):
    data = BytesIO()
    with ZipFile(data, "w") as z:
        for name in names:
            z.writestr(name, b"simulated firmware data")
    return data.getvalue()


class ProtocolTests(unittest.TestCase):
    def test_version(self):
        self.assertEqual(parse_version("1.4.5 / 1.26.1"), "1.4.5")
        self.assertGreater(version_key("1.10.0"), version_key("1.9.9"))
        with self.assertRaises(ProtocolError):
            parse_version("x1.4.5")

    def test_ip_topic(self):
        self.assertEqual(local_ip(" 192.168.1.25 "), "192.168.1.25")
        self.assertEqual(main_topic("office/presence"), "office/presence")
        for invalid in ("8.8.8.8", "127.0.0.1", "169.254.169.254", "example.com"):
            with self.assertRaises(ProtocolError):
                local_ip(invalid)
        with self.assertRaises(ProtocolError):
            main_topic("room/#")

    def test_latest_model_specific(self):
        html = (f'<a href="{CDN}FW_PT_v1.4.5.zip">Präsenzmelder KL MZ v1.4.5 (ZIP)</a>'
                f'<a href="{CDN}FW_PT_v1.4.12.zip">Präsenzmelder KL MZ v1.4.12 (ZIP)</a>'
                f'<a href="{CDN}FW_LD_v9.9.9.zip">Präsenzmelder KL LD v9.9.9 (ZIP)</a>')
        self.assertEqual(find_release(html, PRODUCT_URL).version, "1.4.12")

    def test_wrong_version_link(self):
        html = f'<a href="{CDN}FW_PT_v1.4.1.zip">Präsenzmelder KL MZ v1.4.5 (ZIP)</a>'
        with self.assertRaises(ProtocolError):
            find_release(html, PRODUCT_URL)

    def test_wrong_cdn(self):
        for url in ("http://senvolon.de/cdn/shop/files/a.zip",
                    "https://evil.example/firmware.zip",
                    "https://cdn.shopify.com/s/files/1/1111/1111/1111/files/a.zip"):
            with self.assertRaises(ProtocolError):
                vendor_url(url, archive=True)

    def test_legacy_label(self):
        html = f'<a href="{CDN}FW_PT_v1.3.7.zip">Multi Zonen Präsenzmelder v1.3.7</a>'
        self.assertEqual(find_release(html, PRODUCT_URL).version, "1.3.7")

    def test_extract(self):
        fw = extract_firmware(archive("folder/FW_PT_v1.4.5.fwz", "README.txt"), "1.4.5")
        self.assertEqual(fw.filename, "FW_PT_v1.4.5.fwz")
        self.assertEqual(fw.content, b"simulated firmware data")
        self.assertTrue(fw.readme)

    def test_bad_zip(self):
        for content in (b"not a zip", archive("a.bin"), archive("a.fwz", "b.fwz"),
                        archive("../bad.fwz"), archive("FW_PT_v1.0.0.fwz")):
            with self.subTest(content=content[:15]), self.assertRaises(ProtocolError):
                extract_firmware(content, "1.4.5")

    def test_header_and_source(self):
        verify_update_page(FIXTURE)
        self.assertEqual(
            upload_headers("a.fwz"),
            {"Content-Type": "application/octet-stream",
             "Content-Disposition": 'attachment; path="/"; filename="a.fwz"'},
        )
        with self.assertRaises(ProtocolError):
            upload_headers('bad"\r\n.fwz')

    def test_changed_ui(self):
        for invalid in (FIXTURE.replace("/update_save", "/other"),
                        FIXTURE.replace("/update_fw", "/restart"),
                        FIXTURE.replace("application/octet-stream", "multipart/form-data"),
                        FIXTURE.replace("Präsenzmelder KL MZ", "Präsenzmelder KL LD")):
            with self.assertRaises(ProtocolError):
                verify_update_page(invalid)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.page = FIXTURE
        self.post_status = 200
        self.received = None

        async def page(request):
            self.calls.append("GET /update")
            return web.Response(text=self.page)

        async def upload(request):
            self.calls.append("POST /update_save")
            self.received = (await request.read(), request.headers["Content-Type"],
                             request.headers["Content-Disposition"])
            return web.Response(status=self.post_status)

        async def trigger(request):
            self.calls.append("GET /update_fw")
            return web.Response(text="Updating")

        app = web.Application()
        app.router.add_get("/update", page)
        app.router.add_post("/update_save", upload)
        app.router.add_get("/update_fw", trigger)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.session = aiohttp.ClientSession()
        self.client = FirmwareClient(self.session, self.session, "192.168.1.10")
        # Only the test injects a loopback address. Production validates private IPs.
        self.client.base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        self.fw = Firmware("FW_PT_v1.4.6.fwz", b"firmware-bytes", None)

    async def asyncTearDown(self):
        await self.session.close()
        await self.runner.cleanup()

    async def test_complete_protocol(self):
        await self.client.upload(self.fw)
        await self.client.trigger()
        self.assertEqual(self.calls, ["GET /update", "POST /update_save", "GET /update_fw"])
        self.assertEqual(self.received, (
            b"firmware-bytes", "application/octet-stream",
            'attachment; path="/"; filename="FW_PT_v1.4.6.fwz"'
        ))

    async def test_bad_page_no_post(self):
        self.page = "<html><title>Login</title></html>"
        with self.assertRaises(ClientError):
            await self.client.upload(self.fw)
        self.assertEqual(self.calls, ["GET /update"])

    async def test_rejected_post_no_trigger(self):
        self.post_status = 403
        with self.assertRaises(ClientError):
            await self.client.upload(self.fw)
            await self.client.trigger()
        self.assertEqual(self.calls, ["GET /update", "POST /update_save"])


if __name__ == "__main__":
    unittest.main()
