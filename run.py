from __future__ import annotations

import sys
from pathlib import Path
import traceback

if sys.platform != "win32":
    raise SystemExit("循图仅支持 Windows。")

from map_overlay.native import enable_dpi_awareness
enable_dpi_awareness()

from PySide6.QtCore import QLibraryInfo, QTimer, QTranslator
from PySide6.QtWidgets import QApplication, QMessageBox
from map_overlay import APP_NAME
from map_overlay.app import MainWindow
from map_overlay.update_packages import INSTALL_JOURNAL, INSTALL_LOCK
from map_overlay.updates import portable_install_dir


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("LocalRouteOverlay")
    app.setStyle("Fusion")
    translator = QTranslator(app)
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)

    install_dir = portable_install_dir()
    if install_dir is not None and (install_dir / INSTALL_LOCK).exists():
        QMessageBox.information(None, "循图正在更新", "升级程序正在更新此目录。请稍后再打开循图。")
        return
    if install_dir is not None and (install_dir / INSTALL_JOURNAL).exists():
        QMessageBox.warning(None, "循图更新中断", "请对原目录重新运行循图离线升级器，以恢复程序文件。")
        return

    def report_exception(kind, value, trace):
        folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        log = folder / "logs" / "crash.log"
        try:
            log.parent.mkdir(exist_ok=True)
            with log.open("a", encoding="utf-8") as file:
                traceback.print_exception(kind, value, trace, file=file)
            message = f"{value}\n\n错误详情：{log}"
        except OSError:
            message = str(value)
        QMessageBox.critical(None, "循图发生错误", message)

    sys.excepthook = report_exception
    window = MainWindow()
    # Delete both top-level widgets while Qt can still process deferred deletes.
    app.aboutToQuit.connect(window.updates.shutdown)
    app.aboutToQuit.connect(window.overlay.deleteLater)
    app.aboutToQuit.connect(window.deleteLater)
    window.show()
    QTimer.singleShot(0, window, lambda: window.updates.check(startup=True))
    if len(sys.argv) > 1 and Path(sys.argv[1]).suffix.lower() == ".routepack":
        QTimer.singleShot(100, lambda: window.open_project(sys.argv[1]))
    exit_code = app.exec()
    app.shutdown()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
