"""Pure, deliberately strict parsing and validation of Senvolon data."""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
from ipaddress import IPv4Address, IPv4Network
from pathlib import PurePosixPath
import re
from urllib.parse import unquote, urljoin, urlsplit
from zipfile import BadZipFile, ZipFile

PRODUCT_URL = ("https://senvolon.de/products/"
               "senvolon-praesenzmelder-60-ghz-wlan-mehrzonen-erkennung-klima-sirene-fuer-smart-home-ha-mqtt")
DOWNLOADS_URL = "https://senvolon.de/pages/downloads-firmware-updates"
MANUAL_URL = "https://senvolon.de/pages/anleitung-kl-mz"
MAX_PAGE = 4 * 1024 * 1024
MAX_ARCHIVE = 24 * 1024 * 1024
MAX_FIRMWARE = 16 * 1024 * 1024
VERSION = r"\d{1,4}\.\d{1,4}\.\d{1,4}"
VERSION_RE = re.compile(rf"^\s*({VERSION})(?:\s*/\s*{VERSION})?\s*$")
PRIVATE_NETS = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
LABEL_RE = re.compile(
    rf"(?:Präsenzmelder\s+KL\s+MZ|Presence\s+Sensor\s+KL\s+MZ|"
    rf"Multi[ -]?(?:Zonen\s+Präsenzmelder|zone\s+Presence\s+Sensor))"
    rf"\s+v?({VERSION})(?:\s*\(ZIP\))?\s*$", re.I
)


class ProtocolError(ValueError):
    """Unsafe or unsupported device or firmware response."""


def parse_version(value: object) -> str:
    if not isinstance(value, str) or not (match := VERSION_RE.fullmatch(value)):
        raise ProtocolError("Invalid firmware version")
    return ".".join(str(int(x)) for x in match.group(1).split("."))


def version_key(version: str) -> tuple[int, ...]:
    return tuple(map(int, parse_version(version).split(".")))


def local_ip(value: str) -> str:
    try:
        addr = IPv4Address(value.strip())
    except (ValueError, AttributeError) as err:
        raise ProtocolError("Use a local IPv4 address") from err
    if not any(addr in net for net in PRIVATE_NETS):
        raise ProtocolError("Use an RFC1918 private IPv4 address")
    return str(addr)


def main_topic(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value) or len(value) > 160:
        raise ProtocolError("Invalid MQTT main topic")
    if any(part in (".", "..") for part in value.split("/")):
        raise ProtocolError("Invalid MQTT main topic")
    return value


def vendor_url(value: str, *, archive: bool) -> str:
    """Only manufacturer website and its known Shopify store file directory."""
    p = urlsplit(value)
    try:
        valid = p.scheme == "https" and p.port in (None, 443) and not p.username and not p.password
    except ValueError as err:
        raise ProtocolError("Invalid manufacturer URL") from err
    path = unquote(p.path)
    if not valid or p.fragment or any(x in (".", "..") for x in path.split("/")):
        raise ProtocolError("Invalid manufacturer URL")
    if archive:
        if p.hostname == "cdn.shopify.com":
            valid = path.startswith("/s/files/1/0797/9273/4533/files/")
        else:
            valid = p.hostname in ("senvolon.de", "www.senvolon.de") and path.startswith("/cdn/shop/files/")
        valid = valid and path.lower().endswith(".zip")
    else:
        valid = p.hostname in ("senvolon.de", "www.senvolon.de") and path.startswith(("/products/", "/collections/", "/pages/"))
    if not valid:
        raise ProtocolError("Unknown manufacturer download location")
    return value


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    page: str


class AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self.current: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = (dict(attrs).get("href") or "", [])

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            href, parts = self.current
            self.anchors.append((href, " ".join("".join(parts).split())))
            self.current = None


def find_release(html: str, page: str) -> Release:
    parser = AnchorParser()
    parser.feed(html)
    releases: dict[str, set[str]] = {}
    for href, label in parser.anchors:
        match = LABEL_RE.fullmatch(label)
        if not match:
            continue
        version = parse_version(match.group(1))
        url = vendor_url(urljoin(page, href), archive=True)
        # When the archive name embeds a version, it must agree with the label.
        versions = re.findall(VERSION, unquote(urlsplit(url).path))
        if versions and version not in [parse_version(v) for v in versions]:
            raise ProtocolError("Archive filename and advertised version disagree")
        releases.setdefault(version, set()).add(url)
    if not releases:
        raise ProtocolError("No matching KL MZ firmware link on manufacturer page")
    version = max(releases, key=version_key)
    if len(releases[version]) != 1:
        raise ProtocolError("Ambiguous firmware download")
    return Release(version, next(iter(releases[version])), page)


@dataclass(frozen=True)
class Firmware:
    filename: str
    content: bytes
    readme: str | None


def extract_firmware(archive: bytes, release_version: str) -> Firmware:
    """No filesystem extraction; reject ambiguous, oversized or encrypted ZIPs."""
    if len(archive) > MAX_ARCHIVE:
        raise ProtocolError("ZIP too large")
    try:
        with ZipFile(BytesIO(archive)) as zf:
            members = zf.infolist()
            if len(members) > 40 or sum(m.file_size for m in members) > 2 * MAX_FIRMWARE:
                raise ProtocolError("Unexpected ZIP contents")
            fw = [m for m in members if not m.is_dir() and m.filename.lower().endswith(".fwz")
                  and not m.filename.startswith("__MACOSX/")]
            if len(fw) != 1:
                raise ProtocolError("Expected exactly one FWZ file")
            member = fw[0]
            filename = PurePosixPath(member.filename).name
            if (not re.fullmatch(r"[A-Za-z0-9_.-]+\.fwz", filename, re.I)
                    or not 1 <= member.file_size <= MAX_FIRMWARE or member.flag_bits & 1
                    or any(p in (".", "..") for p in member.filename.split("/"))
                    or member.filename.startswith("/") or "\\" in member.filename
                    or (member.external_attr >> 16) & 0o170000 == 0o120000):
                raise ProtocolError("Unsafe firmware member")
            versions = re.findall(VERSION, filename)
            if versions and release_version not in [parse_version(v) for v in versions]:
                raise ProtocolError("FWZ version does not match release")
            content = zf.read(member)  # CRC checked by zipfile
            readme = None
            for m in members:
                if PurePosixPath(m.filename).name.lower() == "readme.txt" and 0 < m.file_size <= 64 * 1024:
                    readme = zf.read(m).decode("utf-8-sig", errors="replace")
                    break
            return Firmware(filename, content, readme)
    except (BadZipFile, RuntimeError, NotImplementedError, OSError) as err:
        raise ProtocolError("Invalid or corrupt ZIP") from err



class UpdatePageParser(HTMLParser):
    """Recognize the protocol from the user's KL MZ 1.4.5 source."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.scripts = []
        self.in_title = False
        self.in_script = False
        self.file_count = 0
        self.root_path_count = 0

    def handle_starttag(self, tag, raw):
        attrs = dict(raw)
        if tag == "title":
            self.in_title = True
        elif tag == "script":
            self.in_script = True
        elif tag == "input":
            if attrs.get("type") == "file" and attrs.get("id") == "file" and attrs.get("name") == "file":
                self.file_count += 1
            if (attrs.get("type") == "hidden" and attrs.get("id") == "path"
                    and attrs.get("name") == "path" and attrs.get("value") == "/"):
                self.root_path_count += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.in_script:
            self.scripts.append(data)


def verify_update_page(html: str) -> None:
    """Fail closed if the UI no longer matches the known raw-upload protocol."""
    parser = UpdatePageParser()
    parser.feed(html)
    title = " ".join("".join(parser.title).split()).casefold()
    # Firmware 1.4.3 uses the legacy model-specific German title.
    # Both titles were checked against actual KL MZ update-page source.
    if title not in (
        "präsenzmelder kl mz",
        "presence sensor kl mz",
        "multi zonen präsenzmelder",
    ):
        raise ProtocolError(
            "Gerätetitel nicht als KL MZ erkannt (falsche IP, Login-Seite oder abweichende Firmware)"
        )
    js = re.sub(r"\s+", "", "".join(parser.scripts)).replace('"', "'")
    # Keep endpoints fixed; don't execute or interpret arbitrary remote JS.
    required = {
        "Upload-Endpunkt": "fetch('/update_save',{",
        "POST": "method:'POST'",
        "Dateiinhalt": "body:file",
        "Content-Type": "'Content-Type':'application/octet-stream'",
        "Content-Disposition": "'Content-Disposition':`attachment;path='${path}';filename='${file.name}'`",
        "Firmware-Dateityp": "file.name.endsWith('.fwz')",
        "Firmware-Endpunkt": "location='/update_fw'",
        "Formular-Ereignis": "document.getElementById('form').addEventListener('submit',upload)",
        "Weiterleitung": "window.location.href=location",
        "Upload-Erfolgsprüfung": "if(!res.ok)",
    }
    missing = [name for name, marker in required.items() if marker not in js]
    if parser.file_count != 1:
        missing.append("Dateifeld")
    if parser.root_path_count != 1:
        missing.append("Firmware-Pfad")
    if missing:
        raise ProtocolError(
            "Update-Protokoll abweichend: " + ", ".join(missing)
        )



def upload_headers(filename: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.fwz", filename, re.I):
        raise ProtocolError("Invalid firmware filename")
    return {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f'attachment; path="/"; filename="{filename}"',
    }
