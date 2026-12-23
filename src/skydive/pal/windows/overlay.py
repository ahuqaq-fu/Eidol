"""Windows PAL #4: Click-through localized transparent overlay via PyQt6 + Win32.

Renders ONLY a tight localized transparent window around the target hint box
(instead of a full-screen window) so Windows DWM and taskbar are never disturbed.
"""

from __future__ import annotations

import ctypes
from typing import Callable

from PyQt6.QtCore import QObject, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from skydive.core.coords import NormBox, VirtualBounds, norm_box_to_pixel_rect
from skydive.pal.interfaces import TransparentOverlay

_user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


def apply_click_through_style(hwnd: int) -> int:
    """Apply Win32 layered + click-through + no-activate extended window styles."""
    if not hwnd:
        return 0
    ex_style = int(_user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
    new_style = ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    return int(_user32.GetWindowLongW(hwnd, GWL_EXSTYLE))


class _OverlayBridge(QObject):
    show_signal = pyqtSignal(object, str, int)
    clear_signal = pyqtSignal()
    close_signal = pyqtSignal()


class _OverlayWindow(QWidget):
    def __init__(self, get_bounds: Callable[[], VirtualBounds]) -> None:
        super().__init__(None)
        self._get_bounds = get_bounds
        self._box_rect = QRect()
        self._label = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.resize(1, 1)

        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self.clear_hints)

    def ensure_native_click_through(self) -> int:
        return apply_click_through_style(int(self.winId()))

    def show_hint_box(self, box: NormBox, label: str, duration_ms: int) -> None:
        bounds = self._get_bounds()
        px, py, pw, ph = norm_box_to_pixel_rect(box, bounds)
        dpr = max(1.0, float(self.devicePixelRatioF()))

        bx = round(px / dpr)
        by = round(py / dpr)
        bw = max(12, round(pw / dpr))
        bh = max(12, round(ph / dpr))

        pad = 6
        label_extra_h = 34 if label else 0
        win_x = bx - pad
        win_y = by - pad - label_extra_h
        win_w = max(bw + pad * 2, 160 if label else bw + pad * 2)
        win_h = bh + pad * 2 + label_extra_h

        self.setGeometry(win_x, win_y, win_w, win_h)
        self._box_rect = QRect(pad, pad + label_extra_h, bw, bh)
        self._label = label

        self.show()
        self.ensure_native_click_through()
        self.update()

        self._clear_timer.stop()
        if duration_ms > 0:
            self._clear_timer.start(duration_ms)

    def clear_hints(self) -> None:
        self._clear_timer.stop()
        self._box_rect = QRect()
        self._label = ""
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._box_rect.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        painter.setPen(QPen(QColor(0, 210, 255, 235), 3))
        painter.setBrush(QColor(0, 210, 255, 36))
        painter.drawRoundedRect(self._box_rect, 6, 6)

        if self._label:
            font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text = metrics.elidedText(self._label, Qt.TextElideMode.ElideRight, max(120, self.width() - 16))
            text_rect = metrics.boundingRect(text)
            pill_w = min(self.width() - 4, text_rect.width() + 16)
            pill_h = text_rect.height() + 8
            pill_rect = QRect(self._box_rect.left(), max(2, self._box_rect.top() - pill_h - 4), pill_w, pill_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(12, 20, 32, 220))
            painter.drawRoundedRect(pill_rect, 5, 5)
            painter.setPen(QColor(245, 250, 255, 255))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, text)


class WinTransparentOverlay(TransparentOverlay):
    """Thread-safe Windows TransparentOverlay using a localized click-through window."""

    def __init__(self, get_bounds: Callable[[], VirtualBounds]) -> None:
        self._window = _OverlayWindow(get_bounds)
        self._bridge = _OverlayBridge()
        self._bridge.show_signal.connect(self._window.show_hint_box)
        self._bridge.clear_signal.connect(self._window.clear_hints)
        self._bridge.close_signal.connect(self._window.close)

    @property
    def window(self) -> _OverlayWindow:
        return self._window

    def show_hint(
        self,
        box: NormBox,
        label: str = "",
        *,
        duration_ms: int = 1500,
    ) -> None:
        self._bridge.show_signal.emit(box, label, int(duration_ms))

    def clear(self) -> None:
        self._bridge.clear_signal.emit()

    def close(self) -> None:
        self._bridge.close_signal.emit()
