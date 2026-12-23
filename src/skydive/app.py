"""Main desktop application entry point with single-instance guard."""

from __future__ import annotations

import ctypes
import sys

from PyQt6.QtWidgets import QApplication, QMessageBox

from skydive.ui.console import MinimalConsoleWindow

_ERROR_ALREADY_EXISTS = 183
_SINGLE_INSTANCE_MUTEX = None


def _acquire_single_instance() -> bool:
    """Ensure only one SkydiveLocal instance runs so mic/hooks never conflict."""
    global _SINGLE_INSTANCE_MUTEX
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\SkydiveLocalSingleInstanceMutex")
    if not handle:
        return True
    _SINGLE_INSTANCE_MUTEX = handle
    return kernel32.GetLastError() != _ERROR_ALREADY_EXISTS


def main() -> int:
    if sys.platform == "win32":
        from skydive.pal.windows.capture import ensure_dpi_aware

        ensure_dpi_aware()
    app = QApplication(sys.argv)
    if not _acquire_single_instance():
        QMessageBox.information(
            None,
            "SkydiveLocal 已在运行",
            "SkydiveLocal 已在后台运行，请查看屏幕右上角悬浮条或右下角系统托盘图标。",
        )
        return 0
    app.setQuitOnLastWindowClosed(False)
    window = MinimalConsoleWindow()
    window.show_with_floating_bar()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
