"""The release and package formats shared by the update workflow."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from hashlib import file_digest
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile


PROJECT_URL = "https://github.com/HustThulium/mihoyo_xuntu"
RELEASES_URL = PROJECT_URL + "/releases"
PERSONAL_RELEASE_URL = "https://www.mihomo.com/mihoyo_xuntu"
LATEST_URL = "https://api.github.com/repos/HustThulium/mihoyo_xuntu/releases/latest"
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
INSTALL_LOCK = ".routeoverlay-update.lock"
INSTALL_JOURNAL = ".routeoverlay-update-state"
UPDATER_EXE = "RouteOverlay-Updater.exe"
ONLINE_MARKER = "online-v1"
MAX_PACKAGE_BYTES = 2 * 1024**3
_VERSION = re.compile(r"(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})", re.ASCII)
_HASH = re.compile(r"[0-9a-f]{64}", re.IGNORECASE | re.ASCII)


def version_key(version: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(version)
    if match is None:
        raise ValueError("无法识别发布版本。")
    return tuple(map(int, match.groups()))


@dataclass(frozen=True)
class Asset:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    asset: Asset | None = None

    @property
    def page(self):
        return f"{RELEASES_URL}/tag/v{self.version}"


def parse_release(data: object, installed_version: str) -> Release | None:
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("没有取到正式发布信息。")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("无法识别发布版本。")
    version = tag[1:]
    if version_key(version) <= version_key(installed_version):
        return None

    name = f"RouteOverlay-Update-v{version}-windows-x64.zip"
    url = f"{RELEASES_URL}/download/{tag}/{name}"
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise ValueError("发布附件信息无效。")
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name]
    if len(matches) == 1:
        asset = matches[0]
        size = asset.get("size")
        digest = asset.get("digest")
        if (asset.get("state") == "uploaded" and asset.get("browser_download_url") == url
                and type(size) is int and 0 < size <= MAX_PACKAGE_BYTES
                and isinstance(digest, str) and digest.startswith("sha256:")
                and _HASH.fullmatch(digest[7:])):
            return Release(version, Asset(url, size, digest[7:].lower()))
    return Release(version)


def allowed_download_redirect(url: str, asset: Asset) -> bool:
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.netloc in DOWNLOAD_HOSTS
            and not parts.fragment and (parts.netloc != "github.com" or url == asset.url))


def prepare_updater(directory: Path, release: Release) -> None:
    package = directory / "download.part"
    asset = release.asset
    with package.open("rb") as stream:
        if package.stat().st_size != asset.size or file_digest(stream, "sha256").hexdigest() != asset.sha256:
            raise ValueError("更新包大小或 SHA-256 不符，请重新下载。")
    prefix = "RouteOverlay-Updater/"
    with ZipFile(package) as archive:
        entries = {}
        for entry in archive.infolist():
            if entry.filename == prefix and entry.is_dir():
                continue
            name = entry.filename.removeprefix(prefix)
            if (entry.filename != prefix + name or name in entries
                    or name not in {UPDATER_EXE, "payload.zip", "payload.txt", "README.md", ONLINE_MARKER}):
                raise ValueError("更新包内容不符合预期。")
            entries[name] = entry
        if ONLINE_MARKER not in entries:
            raise ValueError("该更新包仅支持手动更新。")
        for name, limit in ((UPDATER_EXE, 16 * 1024**2), ("payload.zip", MAX_PACKAGE_BYTES), ("payload.txt", 256)):
            if name not in entries or not 0 < entries[name].file_size <= limit:
                raise ValueError("更新包缺少所需文件或文件大小异常。")
        manifest = archive.read(entries["payload.txt"]).decode("ascii").splitlines()
        if len(manifest) != 2 or manifest[0] != release.version or not _HASH.fullmatch(manifest[1]):
            raise ValueError("更新包版本或清单无效。")
        for name in (UPDATER_EXE, "payload.zip", "payload.txt"):
            with archive.open(entries[name]) as source, (directory / name).open("xb") as destination:
                shutil.copyfileobj(source, destination)
    package.unlink()


@dataclass(frozen=True)
class InstallResult:
    status: str
    version: str
    detail: str


def read_install_result(install_dir: Path) -> InstallResult | None:
    result_path = install_dir / "logs" / "update-result.txt"
    try:
        with result_path.open("r", encoding="utf-8-sig") as stream:
            status, version, detail = stream.read(8192).splitlines()
        version_key(version)
        if status not in {"success", "failed"}:
            return None
        result = InstallResult(status, version, base64.b64decode(detail, validate=True).decode("utf-8"))
    except (OSError, ValueError):
        return None
    try:
        result_path.unlink()
    except OSError:
        pass
    return result
