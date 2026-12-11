"""Asynchronous release checks, downloads and handoff to the offline updater."""
from __future__ import annotations

from concurrent.futures import Future
import ctypes
from datetime import datetime
from enum import Enum, auto
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from threading import Thread
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__
from .update_packages import (LATEST_URL, UPDATER_EXE, allowed_download_redirect,
                              parse_release, prepare_updater, read_install_result)


class UpdatePhase(Enum):
    IDLE = auto()
    CHECKING = auto()
    CURRENT = auto()
    AVAILABLE = auto()
    MANUAL_ONLY = auto()
    CHECK_FAILED = auto()
    DOWNLOADING = auto()
    VERIFYING = auto()
    DOWNLOAD_FAILED = auto()
    INVALID_PACKAGE = auto()
    CANCELLED = auto()
    READY = auto()
    HANDOFF = auto()


class UpdateController(QObject):
    changed = Signal()
    startup_update_available = Signal()
    install_ready = Signal()
    handoff_ready = Signal()

    def __init__(self, parent=None, *, install_dir=None, version=__version__):
        super().__init__(parent)
        self.install_dir = install_dir
        self.version = version
        self.phase = UpdatePhase.IDLE
        self.release = None
        self.detail = ""
        self.progress = 0
        self.last_checked = ""
        self.install_result = read_install_result(install_dir) if install_dir is not None else None
        if self.install_result and self.install_result.status == "success" and self.install_result.version != version:
            self.install_result = None
        self._startup_checked = False
        self._checking_at_startup = False
        self._retry_after = 0.0
        self._network = QNetworkAccessManager(self)
        self._reply = None
        self._bytes = bytearray()
        self._received = 0
        self._redirects = 0
        self._stage = None
        self._output = None
        self._verification = None
        self._handoff = None
        self._handoff_token = ""
        self._handoff_deadline = 0.0
        self._handoff_committed = False
        self._transfer_deadline = QTimer(self, singleShot=True)
        self._transfer_deadline.timeout.connect(self._network_timeout)
        self._poll = QTimer(self, interval=100)
        self._poll.timeout.connect(self._poll_work)

    @property
    def can_check(self):
        return self.phase not in {UpdatePhase.CHECKING, UpdatePhase.DOWNLOADING, UpdatePhase.VERIFYING,
                                  UpdatePhase.READY, UpdatePhase.HANDOFF}

    @property
    def log_path(self):
        return self.install_dir / "logs" / "update.log" if self.install_dir is not None else None

    def _set_phase(self, phase, detail=""):
        self.phase = phase
        self.detail = detail
        self.changed.emit()

    def check(self, *, startup=False):
        if startup:
            if self._startup_checked:
                return
            self._startup_checked = True
        if not self.can_check or time.time() < self._retry_after:
            return
        self._checking_at_startup = startup
        self._bytes.clear()
        self._set_phase(UpdatePhase.CHECKING)
        self._request(LATEST_URL)

    def download(self):
        if self.phase not in {UpdatePhase.AVAILABLE, UpdatePhase.DOWNLOAD_FAILED,
                              UpdatePhase.INVALID_PACKAGE, UpdatePhase.CANCELLED}:
            return
        if self.install_dir is None or self.release is None or self.release.asset is None:
            return
        try:
            self._stage = Path(mkdtemp(prefix="routeoverlay-update-"))
            self._output = (self._stage / "download.part").open("xb")
        except OSError as exc:
            self._discard_stage()
            self._set_phase(UpdatePhase.DOWNLOAD_FAILED, f"无法写入更新暂存目录：{exc}")
            return
        self._received = self._redirects = self.progress = 0
        self._set_phase(UpdatePhase.DOWNLOADING)
        self._request(self.release.asset.url)

    def cancel_download(self):
        if self.phase == UpdatePhase.DOWNLOADING:
            self._close_reply()
            self._discard_stage()
            self._set_phase(UpdatePhase.CANCELLED)

    def _request(self, url):
        request = QNetworkRequest(QUrl(url))
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setRawHeader(b"User-Agent", f"RouteOverlay/{self.version}".encode("ascii"))
        if self.phase == UpdatePhase.CHECKING:
            request.setRawHeader(b"Accept", b"application/vnd.github+json")
            request.setRawHeader(b"X-GitHub-Api-Version", b"2026-03-10")
            self._transfer_deadline.start(10_000)
        else:
            request.setRawHeader(b"Accept-Encoding", b"identity")
            self._transfer_deadline.start(30_000)
        reply = self._network.get(request)
        self._reply = reply
        reply.setReadBufferSize(256 * 1024)
        reply.readyRead.connect(lambda: self._read_reply(reply))
        reply.finished.connect(lambda: self._finish_reply(reply))

    def _read_reply(self, reply):
        if reply is not self._reply:
            return
        data = bytes(reply.readAll())
        if reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200:
            return
        if self.phase == UpdatePhase.CHECKING:
            if len(self._bytes) + len(data) > 1024**2:
                self._failed("GitHub 发布响应过大")
            else:
                self._bytes.extend(data)
            return

        if data:
            self._transfer_deadline.start(30_000)
        asset = self.release.asset
        self._received += len(data)
        if self._received > asset.size:
            self._failed("下载大小与发布信息不符")
            return
        try:
            self._output.write(data)
        except OSError as exc:
            self._failed(f"写入更新包失败：{exc}")
            return
        progress = 100 * self._received // asset.size
        if self.progress != progress:
            self.progress = progress
            self.changed.emit()

    def _finish_reply(self, reply):
        if reply is not self._reply:
            return
        checking = self.phase == UpdatePhase.CHECKING
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        redirect = reply.attribute(QNetworkRequest.Attribute.RedirectionTargetAttribute)
        if redirect and not checking and self._redirects < 5:
            target = reply.url().resolved(redirect).toString(QUrl.ComponentFormattingOption.FullyEncoded)
            if allowed_download_redirect(target, self.release.asset):
                self._redirects += 1
                self._close_reply()
                self._request(target)
                return
        if checking and self._rate_limited(reply, status):
            self._failed("GitHub 请求受限，请稍后重试")
            return
        if status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
            if redirect:
                message = "GitHub 返回了意外的下载地址"
            elif reply.error() == QNetworkReply.NetworkError.TimeoutError:
                message = "连接 GitHub 超时" if checking else "下载超时"
            else:
                message = f"GitHub 返回 HTTP {status}" if status and status != 200 else reply.errorString()
            self._failed(message)
            return
        self._read_reply(reply)
        if reply is not self._reply:
            return
        self._close_reply()
        if checking:
            self._complete_check()
        else:
            self._verify_download()

    def _rate_limited(self, reply, status):
        retry = bytes(reply.rawHeader("Retry-After"))
        remaining = bytes(reply.rawHeader("X-RateLimit-Remaining"))
        if status != 429 and not (status == 403 and (retry or remaining == b"0")):
            return False
        reset = bytes(reply.rawHeader("X-RateLimit-Reset"))
        now = time.time()
        if retry.isdigit():
            self._retry_after = now + int(retry)
        elif reset.isdigit():
            self._retry_after = max(now + 1, int(reset))
        else:
            self._retry_after = now + 60
        return True

    def _close_reply(self):
        self._transfer_deadline.stop()
        reply, self._reply = self._reply, None
        if reply is not None:
            if not reply.isFinished():
                reply.abort()
            reply.deleteLater()

    def _network_timeout(self):
        if self._reply is not None:
            self._failed("连接 GitHub 超时" if self.phase == UpdatePhase.CHECKING else "下载超时")

    def _mark_checked(self):
        source = "启动时检查" if self._checking_at_startup else "手动检查"
        self.last_checked = f"{source} · {datetime.now():%H:%M}"

    def _complete_check(self):
        try:
            self.release = parse_release(json.loads(self._bytes), self.version)
        except ValueError as exc:
            self._failed(str(exc))
            return
        self._bytes.clear()
        self._mark_checked()
        if self.release is None:
            self._set_phase(UpdatePhase.CURRENT)
        elif self.release.asset is None or self.install_dir is None:
            detail = "该版本缺少可验证的 Windows x64 更新包。" if self.release.asset is None else "请使用 Windows 便携发布包进行自动更新。"
            self._set_phase(UpdatePhase.MANUAL_ONLY, detail)
        else:
            self._set_phase(UpdatePhase.AVAILABLE)
            failed_restart = (self.install_result is not None and self.install_result.status == "failed"
                              and self.install_result.version == self.release.version)
            if self._checking_at_startup and not failed_restart:
                self.startup_update_available.emit()

    def _failed(self, message):
        self._close_reply()
        if self.phase == UpdatePhase.CHECKING:
            self.release = None
            self._bytes.clear()
            self._mark_checked()
            self._set_phase(UpdatePhase.CHECK_FAILED, message)
        else:
            self._discard_stage()
            self._set_phase(UpdatePhase.DOWNLOAD_FAILED, message)

    def _discard_stage(self):
        if self._output is not None:
            try:
                self._output.close()
            except OSError:
                pass
            self._output = None
        stage, self._stage = self._stage, None
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)

    def _verify_download(self):
        try:
            self._output.close()
        except OSError as exc:
            self._failed(f"写入更新包失败：{exc}")
            return
        self._output = None
        self._set_phase(UpdatePhase.VERIFYING)
        future = self._verification = Future()
        stage, release = self._stage, self.release

        def verify():
            try:
                prepare_updater(stage, release)
            except Exception as exc:
                future.set_exception(exc)
            else:
                future.set_result(None)

        Thread(target=verify, name="Verify update package", daemon=True).start()
        self._poll.start()

    def start_handoff(self):
        if self.phase != UpdatePhase.READY:
            return
        self._handoff_token = uuid4().hex
        self._set_phase(UpdatePhase.HANDOFF)
        try:
            self._handoff = _launch_updater(
                [str(self._stage / UPDATER_EXE), "--online", str(self.install_dir),
                 str(os.getpid()), self._handoff_token, self.release.version],
                self._stage,
            )
        except OSError as exc:
            self.defer_install(f"无法启动升级器：{exc}")
            return
        self._handoff_deadline = time.monotonic() + 20
        self._poll.start()

    def _handoff_file(self, extension):
        return self._stage / f"handoff-{self._handoff_token}.{extension}"

    def defer_install(self, message="保存修改后可继续更新。"):
        self._poll.stop()
        if self._handoff is not None:
            try:
                self._handoff_file("cancel").touch()
            except OSError:
                pass
            self._handoff = None
        self._set_phase(UpdatePhase.READY, message)

    def commit_handoff(self):
        if self._handoff is None or self._handoff.poll() is not None:
            raise OSError("升级器已退出，请稍后重试。")
        self._handoff_file("commit").touch(exist_ok=False)
        self._handoff_committed = True

    def _poll_work(self):
        if self._verification is not None:
            if not self._verification.done():
                return
            self._poll.stop()
            verification, self._verification = self._verification, None
            try:
                verification.result()
            except Exception as exc:
                self._discard_stage()
                self._set_phase(UpdatePhase.INVALID_PACKAGE, str(exc))
            else:
                self._set_phase(UpdatePhase.READY)
                self.install_ready.emit()
            return

        if self._handoff is None:
            self._poll.stop()
        elif self._handoff.poll() is not None:
            try:
                detail = self._handoff_file("error").read_text(encoding="utf-8-sig").strip()[:2000]
            except OSError:
                detail = "升级器未能启动本次安装，请稍后重试。"
            self.defer_install(detail)
        elif self._handoff_file("ready").is_file():
            self._poll.stop()
            self.handoff_ready.emit()
        elif time.monotonic() >= self._handoff_deadline:
            self.defer_install("等待升级器就绪超时，请稍后重试。")

    def shutdown(self):
        self._poll.stop()
        self._close_reply()
        if self._handoff_committed:
            return
        if self._verification is not None:
            stage, self._stage = self._stage, None
            verification, self._verification = self._verification, None
            verification.add_done_callback(lambda _: shutil.rmtree(stage, ignore_errors=True))
        else:
            self._discard_stage()


def portable_install_dir():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None


def _launch_updater(arguments, directory):
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled is None:
        return subprocess.Popen(arguments, cwd=directory, creationflags=subprocess.CREATE_NEW_CONSOLE)

    # The independent updater must be able to move the entire old runtime directory.
    # It must not inherit the bootloader's DLL lookup or PySide's PATH prefix.
    root = os.path.normcase(os.path.normpath(bundled))
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(
        entry for entry in env.get("PATH", "").split(os.pathsep)
        if entry and os.path.normcase(os.path.normpath(entry)) != root
    )
    set_dll_directory = ctypes.WinDLL("kernel32", use_last_error=True).SetDllDirectoryW
    set_dll_directory.argtypes = [ctypes.c_wchar_p]
    if not set_dll_directory(None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return subprocess.Popen(arguments, cwd=directory, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    finally:
        set_dll_directory(bundled)
