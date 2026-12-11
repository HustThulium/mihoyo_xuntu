"""Categorized program preferences; persistence stays in MainWindow."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, Qt, QSize, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPainter, QPalette
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
                              QListWidget, QListWidgetItem, QProgressBar, QPushButton,
                              QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from . import APP_DESCRIPTION, APP_NAME, __version__
from .settings import DEFAULT_THEME, THEME_CHOICES
from .theme import ICONS
from .update_packages import PERSONAL_RELEASE_URL, PROJECT_URL, RELEASES_URL
from .updates import UpdatePhase


class SettingsSwitch(QCheckBox):
    """A keyboard-accessible checkbox painted as a compact switch."""

    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.setAccessibleName(label)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.sizeHint())

    def sizeHint(self):
        return QSize(50, 30)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        palette = self.palette()
        roles = QPalette.ColorRole
        active = self.isChecked() and self.isEnabled()
        painter.setBrush(palette.color(roles.Highlight if active else roles.Mid))
        painter.drawRoundedRect(3, 4, 44, 22, 11, 11)
        painter.setBrush(palette.color(roles.HighlightedText if active else roles.Base))
        painter.drawEllipse(27 if self.isChecked() else 6, 7, 16, 16)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(palette.color(roles.Link))
            painter.drawRoundedRect(0, 1, 49, 28, 14, 14)


class AboutLink(QLabel):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setOpenExternalLinks(True)
        self.setWordWrap(True)
        self.update_link()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and self.text():
            self.update_link()

    def update_link(self):
        color = self.palette().color(QPalette.ColorRole.Link).name()
        url = escape(self.url)
        self.setText(f'<a href="{url}" style="color:{color}">{url}</a>')


def add_release_sources(column, github_url):
    for name, url in (("GitHub 发布页", github_url), ("作者个人站", PERSONAL_RELEASE_URL)):
        title = QLabel(name)
        title.setObjectName("panelHeading")
        column.addWidget(title)
        column.addWidget(AboutLink(url))


def release_dialog(parent, github_url, *, notes=False):
    dialog = QDialog(parent)
    dialog.setWindowTitle("查看发布说明" if notes else "前往发布页")
    dialog.setMinimumWidth(400)
    column = QVBoxLayout(dialog)
    column.addWidget(SettingsDialog.description(
        "选择一个来源查看更新说明和下载信息。" if notes else "可在发布页下载 Windows x64 更新包。"))
    add_release_sources(column, github_url)
    close = QPushButton("返回")
    close.clicked.connect(dialog.reject)
    column.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
    dialog.exec()


def confirm_update(parent, release):
    dialog = QDialog(parent)
    dialog.setWindowTitle("循图更新")
    dialog.setMinimumWidth(420)
    column = QVBoxLayout(dialog)
    title = QLabel(f"发现新版本 v{release.version}")
    title.setObjectName("dialogHeading")
    column.addWidget(title)
    column.addWidget(SettingsDialog.description(
        f"是否下载并安装？更新包{size_label(release.asset.size)}。校验通过后，循图将自动重启。"))
    column.addWidget(QLabel("查看发布说明"))
    add_release_sources(column, release.page)
    buttons = QHBoxLayout()
    buttons.addStretch()
    later = QPushButton("稍后")
    later.setDefault(True)
    later.clicked.connect(dialog.reject)
    download = QPushButton("下载并安装")
    download.setObjectName("primary")
    download.setAutoDefault(False)
    download.clicked.connect(dialog.accept)
    buttons.addWidget(later)
    buttons.addWidget(download)
    column.addLayout(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted


def size_label(size):
    return f"约 {size / 1_000_000:.0f} MB" if size >= 1_000_000 else f"约 {max(1, size // 1_000)} KB"


class UpdateCard(QFrame):
    def __init__(self, updates):
        super().__init__()
        self.updates = updates
        self.setObjectName("settingsCard")
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 14, 20, 14)
        column.setSpacing(8)
        top = QHBoxLayout()
        title = QLabel("软件更新")
        title.setObjectName("panelHeading")
        top.addWidget(title, 1)
        self.check = self.add_button(top, "检查更新", updates.check)
        self.check.setObjectName("checkForUpdates")
        column.addLayout(top)

        self.install_notice = self.add_text(column)
        self.install_notice.setObjectName("updateStatus")
        self.status = self.add_text(column)
        self.status.setObjectName("updateStatus")
        self.detail = self.add_text(column, muted=True)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("更新包下载进度")
        column.addWidget(self.progress)

        actions = QHBoxLayout()
        self.download = self.add_button(actions, "下载并安装", updates.download)
        self.download.setObjectName("primary")
        self.cancel = self.add_button(actions, "取消下载", updates.cancel_download)
        self.resume = self.add_button(actions, "重启并更新", updates.install_ready.emit)
        self.resume.setObjectName("primary")
        self.release = self.add_button(actions, "前往发布页", self.show_release_pages)
        self.logs = self.add_button(actions, "查看更新日志", self.open_log)
        actions.addStretch()
        column.addLayout(actions)
        self.checked_at = self.add_text(column, muted=True)
        updates.changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def add_button(row, title, callback):
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        row.addWidget(button)
        return button

    @staticmethod
    def add_text(column, *, muted=False):
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if muted:
            label.setObjectName("muted")
        column.addWidget(label)
        return label

    @staticmethod
    def set_status_tone(label, tone):
        if label.property("tone") != tone:
            label.setProperty("tone", tone)
            label.style().unpolish(label)
            label.style().polish(label)

    def refresh(self):
        updates = self.updates
        phase = updates.phase
        release = updates.release
        version = f"v{release.version}" if release else ""
        status = {
            UpdatePhase.IDLE: "尚未检查更新",
            UpdatePhase.CHECKING: "正在查询 GitHub 发布信息…",
            UpdatePhase.CURRENT: "已是最新版本",
            UpdatePhase.AVAILABLE: f"发现新版本 {version}",
            UpdatePhase.MANUAL_ONLY: f"发现 {version}，暂无法自动更新",
            UpdatePhase.CHECK_FAILED: "检查失败",
            UpdatePhase.DOWNLOADING: "正在下载更新包…",
            UpdatePhase.VERIFYING: "正在校验更新包…",
            UpdatePhase.DOWNLOAD_FAILED: "下载失败",
            UpdatePhase.INVALID_PACKAGE: "更新包校验失败",
            UpdatePhase.CANCELLED: "已取消下载",
            UpdatePhase.READY: "更新包已下载",
            UpdatePhase.HANDOFF: "正在准备安装…",
        }[phase]
        detail = updates.detail
        if phase == UpdatePhase.AVAILABLE:
            status += f" · {size_label(release.asset.size)}"
            detail = "校验通过后，循图将自动重启完成更新。"
        elif phase in {UpdatePhase.DOWNLOAD_FAILED, UpdatePhase.INVALID_PACKAGE}:
            detail += "\n请重试，或到发布页手动下载更新包。"
        self.status.setText(status)
        self.set_status_tone(self.status, {
            UpdatePhase.AVAILABLE: "link", UpdatePhase.CURRENT: "success",
            UpdatePhase.CHECK_FAILED: "error", UpdatePhase.DOWNLOAD_FAILED: "error",
            UpdatePhase.INVALID_PACKAGE: "error",
        }.get(phase, "normal"))
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.checked_at.setText(updates.last_checked)
        self.checked_at.setVisible(bool(updates.last_checked))
        self.check.setEnabled(updates.can_check)
        self.check.setText({
            UpdatePhase.CHECKING: "检查中…", UpdatePhase.CHECK_FAILED: "重试检查",
        }.get(phase, "检查更新"))
        self.progress.setVisible(phase in {UpdatePhase.DOWNLOADING, UpdatePhase.VERIFYING})
        self.progress.setRange(0, 0 if phase == UpdatePhase.VERIFYING else 100)
        self.progress.setValue(updates.progress)

        retry = phase in {UpdatePhase.DOWNLOAD_FAILED, UpdatePhase.INVALID_PACKAGE}
        notes = phase in {UpdatePhase.AVAILABLE, UpdatePhase.CANCELLED}
        result = updates.install_result
        failed = result is not None and result.status == "failed"
        notice = ""
        if failed:
            notice = f"安装失败，当前版本 v{updates.version}。{result.detail}"
        elif result is not None:
            notice = f"已升级至 v{updates.version}。"
        self.install_notice.setText(notice)
        self.set_status_tone(self.install_notice, "error" if failed else "success")
        self.install_notice.setVisible(bool(notice))
        self.download.setVisible(notes or retry)
        self.download.setText("重试下载" if retry else "下载并安装")
        self.cancel.setVisible(phase == UpdatePhase.DOWNLOADING)
        self.resume.setVisible(phase == UpdatePhase.READY)
        self.release.setText("查看发布说明" if notes and not failed else "前往发布页")
        self.release.setVisible(notes or retry or phase in {UpdatePhase.MANUAL_ONLY, UpdatePhase.CHECK_FAILED}
                                or (failed and updates.can_check))
        self.logs.setVisible(failed and updates.log_path is not None and updates.log_path.is_file())

    def show_release_pages(self):
        release = self.updates.release
        result = self.updates.install_result
        github_url = release.page if release else RELEASES_URL
        if release is None and result is not None and result.status == "failed":
            github_url = f"{RELEASES_URL}/tag/v{result.version}"
        release_dialog(self, github_url, notes=self.release.text() == "查看发布说明")

    def open_log(self):
        path = self.updates.log_path
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class SettingsDialog(QDialog):
    def __init__(self, preview_enabled, parent=None, *, minimize_on_tracking=True, theme=DEFAULT_THEME, updates=None):
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setWindowTitle(f"设置 · {APP_NAME}")
        self.resize(780, 490)
        self.setMinimumSize(620, 390)
        self.category_indexes = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("settingsSidebar")
        sidebar.setFixedWidth(153)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(14, 24, 14, 18)
        navigation.setSpacing(18)
        title = QLabel("设置")
        title.setObjectName("dialogHeading")
        navigation.addWidget(title)
        self.categories = QListWidget()
        self.categories.setObjectName("settingsCategories")
        self.categories.setAccessibleName("设置分类")
        navigation.addWidget(self.categories, 1)
        layout.addWidget(sidebar)

        content = QWidget()
        content.setObjectName("settingsContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        footer = QWidget()
        footer.setObjectName("settingsFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(28, 14, 28, 18)
        saved_hint = QLabel("更改后立即生效并自动保存")
        saved_hint.setObjectName("muted")
        footer_layout.addWidget(saved_hint)
        footer_layout.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("settingsClose")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        footer_layout.addWidget(close)
        body.addWidget(footer)
        layout.addWidget(content, 1)

        general = self.add_category("general", "通用")
        self.add_section(general, "窗口行为")
        self.minimize_toggle = self.add_switch(
            general, "开始叠加后自动最小化",
            "开启后最小化程序并切回游戏。\n"
            "关闭后保留当前窗口，手动切回游戏即可显示叠加层。", minimize_on_tracking)
        self.add_section(general, "实时预览")
        self.preview_toggle = self.add_switch(
            general, "实时同步小地图",
            "自动更新主界面的小地图预览，每秒最多 3 次。\n"
            "仅截取画面；关闭后保留最后画面，不影响路线叠加。", preview_enabled)
        general.addStretch()

        appearance = self.add_category("appearance", "外观")
        card = self.add_card(appearance)
        row = QHBoxLayout()
        name = QLabel("外观模式")
        name.setObjectName("panelHeading")
        row.addWidget(name, 1)
        self.theme_picker = QComboBox()
        self.theme_picker.setAccessibleName("外观模式")
        self.theme_picker.setMinimumWidth(106)
        for key, label in THEME_CHOICES:
            self.theme_picker.addItem(label, key)
        self.theme_picker.setCurrentIndex(self.theme_picker.findData(theme))
        row.addWidget(self.theme_picker)
        card.addLayout(row)
        appearance.addStretch()

        about = self.add_category("about", "关于")
        self.add_about_details(about, updates)
        about.addStretch()

        self.categories.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.pages.currentChanged.connect(
            lambda index: saved_hint.setVisible(index != self.category_indexes["about"]))
        self.select_category("general")

    def add_about_details(self, column, updates):
        summary = self.add_card(column)
        row = QHBoxLayout()
        row.setSpacing(16)
        icon = QLabel()
        icon.setPixmap(self.windowIcon().pixmap(QSize(52, 52), self.devicePixelRatioF()))
        row.addWidget(icon)
        details = QVBoxLayout()
        details.setSpacing(4)
        name = QLabel(APP_NAME)
        name.setObjectName("aboutAppName")
        details.addWidget(name)
        details.addWidget(self.description(f"{APP_DESCRIPTION} · 版本 {__version__}"))
        row.addLayout(details, 1)
        summary.addLayout(row)

        if updates is not None:
            column.addWidget(UpdateCard(updates))

        links = self.add_card(column)
        self.add_about_link(links, "github", "项目 GitHub", PROJECT_URL)
        self.add_about_link(links, "bilibili", "作者 B 站", "https://space.bilibili.com/603381")
        self.add_about_link(links, "globe", "作者个人站", PERSONAL_RELEASE_URL)

    def add_about_link(self, column, icon_name, title, url):
        row = QHBoxLayout()
        row.setSpacing(12)
        icon = QLabel()
        icon.setObjectName("aboutLinkIcon")
        icon.setFixedSize(36, 36)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(QIcon(f"{ICONS}/{icon_name}.svg").pixmap(QSize(19, 19), self.devicePixelRatioF()))
        row.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        details = QVBoxLayout()
        details.setSpacing(4)
        name = QLabel(title)
        name.setObjectName("panelHeading")
        details.addWidget(name)
        details.addWidget(AboutLink(url))
        row.addLayout(details, 1)
        column.addLayout(row)

    def add_category(self, key, title):
        """Register a navigation entry and its scrollable page together."""
        self.category_indexes[key] = self.pages.count()
        item = QListWidgetItem(title)
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setSizeHint(QSize(0, 38))
        self.categories.addItem(item)
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("settingsPage")
        column = QVBoxLayout(page)
        column.setContentsMargins(28, 26, 28, 20)
        column.setSpacing(16)
        heading = QLabel(title)
        heading.setObjectName("dialogHeading")
        column.addWidget(heading)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)
        return column

    def select_category(self, key):
        self.categories.setCurrentRow(self.category_indexes[key])

    def add_switch(self, column, title, description, enabled):
        card = self.add_card(column)
        row = QHBoxLayout()
        text = QVBoxLayout()
        name = QLabel(title)
        name.setObjectName("panelHeading")
        text.addWidget(name)
        text.addWidget(self.description(description))
        row.addLayout(text, 1)
        toggle = SettingsSwitch(title)
        toggle.setToolTip(description)
        toggle.setAccessibleDescription(description)
        toggle.setChecked(enabled)
        row.addWidget(toggle)
        card.addLayout(row)
        return toggle

    @staticmethod
    def description(text):
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    @staticmethod
    def add_section(column, title):
        label = QLabel(title)
        label.setObjectName("section")
        column.addWidget(label)

    @staticmethod
    def add_card(column):
        frame = QFrame()
        frame.setObjectName("settingsCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        column.addWidget(frame)
        return layout
