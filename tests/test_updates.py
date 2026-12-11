import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from map_overlay.update_packages import (Asset, LATEST_URL, RELEASES_URL, Release, UPDATER_EXE,
                                         allowed_download_redirect, parse_release, prepare_updater)
from map_overlay.updates import UpdateController, UpdatePhase


def update_zip(*, extra=None):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, content in {
            UPDATER_EXE: b"updater",
            "payload.zip": b"payload",
            "payload.txt": "0.10.0\n" + sha256(b"payload").hexdigest() + "\n",
            "online-v1": b"",
        }.items():
            archive.writestr("RouteOverlay-Updater/" + name, content)
        if extra:
            archive.writestr(extra, b"unexpected")
    return buffer.getvalue()


def release_json(package):
    name = "RouteOverlay-Update-v0.10.0-windows-x64.zip"
    asset = {"name": name, "state": "uploaded", "size": len(package),
             "digest": "sha256:" + sha256(package).hexdigest(),
             "browser_download_url": f"{RELEASES_URL}/download/v0.10.0/{name}"}
    return {"tag_name": "v0.10.0", "draft": False, "prerelease": False, "assets": [asset]}


class UpdatePackageTests(unittest.TestCase):
    def test_stable_release_uses_numeric_versions_and_exact_asset(self):
        release = release_json(update_zip())
        self.assertIsNone(parse_release(release, "0.10.0"))
        self.assertEqual(parse_release(release, "0.9.0").version, "0.10.0")
        release["prerelease"] = True
        with self.assertRaises(ValueError):
            parse_release(release, "0.9.0")
        release["prerelease"] = False
        del release["assets"][0]["digest"]
        self.assertIsNone(parse_release(release, "0.9.0").asset)
        release["assets"][0]["digest"] = "sha256:" + "0" * 64
        release["assets"][0]["browser_download_url"] = "https://example.org/incorrect.zip"
        self.assertIsNone(parse_release(release, "0.9.0").asset)

    def test_redirects_require_https_and_github_release_hosts(self):
        asset = parse_release(release_json(update_zip()), "0.9.0").asset
        self.assertTrue(allowed_download_redirect("https://release-assets.githubusercontent.com/a?sig=b", asset))
        self.assertFalse(allowed_download_redirect("https://github.com@release-assets.githubusercontent.com/a", asset))
        self.assertFalse(allowed_download_redirect("http://release-assets.githubusercontent.com/a", asset))
        self.assertFalse(allowed_download_redirect("https://github.com/different/repo", asset))

    def test_package_verifies_before_extracting_updater(self):
        for extra in (None, "RouteOverlay-Updater/../escape.exe"):
            with self.subTest(extra=extra), TemporaryDirectory() as temporary:
                stage = Path(temporary)
                data = update_zip(extra=extra)
                package = stage / "download.part"
                package.write_bytes(data)
                release = Release("0.10.0", Asset("", len(data), "0" * 64))
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    prepare_updater(stage, release)
                self.assertFalse((stage / UPDATER_EXE).exists())
                release = parse_release(release_json(data), "0.9.0")
                if extra:
                    with self.assertRaises(ValueError):
                        prepare_updater(stage, release)
                    self.assertFalse((stage / UPDATER_EXE).exists())
                else:
                    prepare_updater(stage, release)
                    self.assertEqual((stage / UPDATER_EXE).read_bytes(), b"updater")
                    self.assertFalse(package.exists())


class UpdateControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.package = update_zip()
        self.data = release_json(self.package)
        self.metadata_status = 200
        self.download_status = 200
        self.requests = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.requests.append(self.path)
                if self.path == "/latest":
                    self.respond(fixture.metadata_status, json.dumps(fixture.data).encode("utf-8"))
                else:
                    self.respond(fixture.download_status, fixture.package)

            def respond(self, status, body):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server_thread = Thread(target=http.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        server_thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(server_thread.join)
        self.addCleanup(http.shutdown)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.updates = UpdateController(install_dir=Path(directory.name), version="0.9.0")
        self.addCleanup(self.updates.shutdown)
        request = self.updates._request
        base = f"http://127.0.0.1:{http.server_port}"
        mocked = patch.object(self.updates, "_request",
                               side_effect=lambda url: request(base + ("/latest" if url == LATEST_URL else "/asset")))
        mocked.start()
        self.addCleanup(mocked.stop)

    def wait_for(self, phase):
        deadline = time.monotonic() + 5
        while self.updates.phase != phase and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertEqual(self.updates.phase, phase, self.updates.detail)

    def test_startup_checks_once_and_verified_download_dispatches_install(self):
        notifications = []
        self.updates.startup_update_available.connect(lambda: notifications.append("startup"))
        self.updates.install_ready.connect(lambda: notifications.append("ready"))
        self.updates.check(startup=True)
        self.updates.check()
        self.wait_for(UpdatePhase.AVAILABLE)
        self.updates.check(startup=True)
        self.assertEqual(self.requests, ["/latest"])
        self.assertEqual(notifications, ["startup"])
        self.assertIn("启动时检查", self.updates.last_checked)
        self.updates.download()
        self.wait_for(UpdatePhase.READY)
        self.assertEqual(notifications, ["startup", "ready"])
        self.assertEqual(self.requests, ["/latest", "/asset"])
        self.assertEqual((self.updates._stage / UPDATER_EXE).read_bytes(), b"updater")

    def test_check_and_download_failures_are_retryable(self):
        self.metadata_status = 503
        self.updates.check(startup=True)
        self.wait_for(UpdatePhase.CHECK_FAILED)
        self.assertIn("503", self.updates.detail)
        self.metadata_status = 200
        self.updates.check()
        self.wait_for(UpdatePhase.AVAILABLE)
        self.assertIn("手动检查", self.updates.last_checked)
        self.download_status = 503
        self.updates.download()
        self.wait_for(UpdatePhase.DOWNLOAD_FAILED)
        self.assertIsNone(self.updates._stage)
        self.assertEqual(self.updates.release.version, "0.10.0")
        self.download_status = 200
        self.package = b"!" + self.package[1:]
        self.updates.download()
        self.wait_for(UpdatePhase.INVALID_PACKAGE)
        self.assertIsNone(self.updates._stage)
        self.assertIn("SHA-256", self.updates.detail)
