"""Windows PAL #4: Skydive-style AI virtual cursor + action tag bubble + click ripple.

Uses a compact localized click-through PyQt6 window (never fullscreen, never steals
focus or disturbs taskbar) to display a distinct glowing AI cursor showing exactly
where the AI is pointing and what it is doing.
"""

from __future__ import annotations

import ctypes
from typing import Callable

from PyQt6.QtCore import QObject, QPoint, QPointF, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from skydive.core.coords import NormBox, VirtualBounds, norm_box_to_pixel_rect, norm_to_pixel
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
    cursor_signal = pyqtSignal(float, float, str, int, bool)
    clear_signal = pyqtSignal()
    close_signal = pyqtSignal()


class _AICursorWindow(QWidget):
    """Localized transparent window drawing a glowing cyan AI cursor + action tag."""

    def __init__(self, get_bounds: Callable[[], VirtualBounds]) -> None:
        super().__init__(None)
        self._get_bounds = get_bounds
        self._label = ""
        self._ripple_phase = 0.0
        self._show_ripple = False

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
        self._clear_timer.timeout.connect(self.clear_cursor)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(35)
        self._anim_timer.timeout.connect(self._tick_ripple)

    def ensure_native_click_through(self) -> int:
        return apply_click_through_style(int(self.winId()))

    def _tick_ripple(self) -> None:
        if not self._show_ripple:
            self._anim_timer.stop()
            return
        self._ripple_phase += 0.12
        if self._ripple_phase >= 1.0:
            self._show_ripple = False
            self._anim_timer.stop()
        self.update()

    def show_cursor_at(
        self,
        nx: float,
        ny: float,
        label: str,
        duration_ms: int,
        ripple: bool,
    ) -> None:
        bounds = self._get_bounds()
        px, py = norm_to_pixel(nx, ny, bounds)
        dpr = max(1.0, float(self.devicePixelRatioF()))

        # Place the pointer tip at (22, 22) inside the compact localized overlay window.
        tip_offset = 22
        lx = round(px / dpr) - tip_offset
        ly = round(py / dpr) - tip_offset

        self._label = (label or "AI 操作中").strip()
        win_w = 270
        win_h = 74
        self.setGeometry(lx, ly, win_w, win_h)

        self._show_ripple = bool(ripple)
        self._ripple_phase = 0.0
        if self._show_ripple:
            self._anim_timer.start()

        self.show()
        self.ensure_native_click_through()
        self.update()

        self._clear_timer.stop()
        if duration_ms > 0:
            self._clear_timer.start(duration_ms)

    def clear_cursor(self) -> None:
        self._clear_timer.stop()
        self._anim_timer.stop()
        self._show_ripple = False
        self._label = ""
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        tip_x, tip_y = 22.0, 22.0

        # 1) Expanding click ripple around cursor tip
        if self._show_ripple:
            radius = 6.0 + 16.0 * self._ripple_phase
            alpha = int(220 * (1.0 - self._ripple_phase))
            painter.setPen(QPen(QColor(0, 229, 255, alpha), 2.5))
            painter.setBrush(QColor(0, 229, 255, int(alpha * 0.25)))
            painter.drawEllipse(QPointF(tip_x, tip_y), radius, radius)

        # 2) Distinct glowing Skydive-style cyan AI pointer arrow
        arrow = QPolygonF(
            [
                QPointF(tip_x, tip_y),
                QPointF(tip_x, tip_y + 24),
                QPointF(tip_x + 7, tip_y + 18),
                QPointF(tip_x + 12, tip_y + 27),
                QPointF(tip_x + 16, tip_y + 25),
                QPointF(tip_x + 11, tip_y + 16),
                QPointF(tip_x + 19, tip_y + 16),
            ]
        )
        painter.setPen(QPen(QColor(255, 255, 255, 245), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(0, 212, 255, 245))
        painter.drawPolygon(arrow)

        # 3) Action badge next to AI cursor
        if self._label:
            font = QFont("Microsoft YaHei UI", 9, QFont.Weight.DemiBold)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text = metrics.elidedText(f"AI · {self._label}", Qt.TextElideMode.ElideRight, 200)
            tr = metrics.boundingRect(text)
            pill_w = min(216, tr.width() + 18)
            pill_h = tr.height() + 10
            pill_rect = QRect(44, 24, pill_w, pill_h)

            painter.setPen(QPen(QColor(0, 229, 255, 190), 1.4))
            painter.setBrush(QColor(13, 19, 32, 232))
            painter.drawRoundedRect(pill_rect, 8, 8)
            painter.setPen(QColor(238, 248, 255, 255))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, text)


class WinTransparentOverlay(TransparentOverlay):
    """Thread-safe Windows AI virtual cursor overlay (no obstructive boxes)."""

    def __init__(self, get_bounds: Callable[[], VirtualBounds]) -> None:
        self._window = _AICursorWindow(get_bounds)
        self._bridge = _OverlayBridge()
        self._bridge.cursor_signal.connect(self._window.show_cursor_at)
        self._bridge.clear_signal.connect(self._window.clear_cursor)
        self._bridge.close_signal.connect(self._window.close)

    @property
    def window(self) -> _AICursorWindow:
        return self._window

    def show_cursor(
        self,
        nx: float,
        ny: float,
        label: str = "",
        *,
        duration_ms: int = 2500,
        ripple: bool = True,
    ) -> None:
        """Display the AI virtual cursor at normalized (0~1000) coordinates."""
        self._bridge.cursor_signal.emit(float(nx), float(ny), label, int(duration_ms), bool(ripple))

    def show_hint(
        self,
        box: NormBox,
        label: str = "",
        *,
        duration_ms: int = 2500,
    ) -> None:
        """Compatibility method: points the AI virtual cursor at the center of box."""
        nb = box.normalized()
        cx = (nb.x1 + nb.x2) / 2.0
        cy = (nb.y1 + nb.y2) / 2.0
        self.show_cursor(cx, cy, label, duration_ms=duration_ms, ripple=True)

    def clear(self) -> None:
        self._bridge.clear_signal.emit()

    def close(self) -> None:
        self._bridge.close_signal.emit()
