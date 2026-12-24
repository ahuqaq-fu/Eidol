"""Lively cartoon AI mascot orb with auto-retracting toolbar & comic speech bubble.

- Idle & Listening footprint: ONLY the expressive cartoon mascot on screen.
- When listening / speaking: glowing headset waves + floating musical notes (♪ ♫) + head nod.
- When recognizing speech or performing actions: pops a lightweight speech bubble next to
  the mascot ("talking to you"), WITHOUT opening the heavy control toolbar.
- Clicking the mascot opens the compact button toolbar, which automatically retracts back
  into the mascot after brief inactivity (or right after toggling mic on).
- Excluded from screen capture (WDA_EXCLUDEFROMCAPTURE) so AI never clicks it.
"""

from __future__ import annotations

import ctypes
import math
import random
import time

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QCursor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class _MascotOrbWidget(QWidget):
    """Expressive 76x72 vector AI mascot with cursor tracking, drag physics, notes & nap mode."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(76, 72)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

        self._active = False
        self._listening = False
        self._speaking_until = 0.0
        self._error_flash = 0.0
        self._level = 0.0
        self._phase = 0.0
        self._spin_angle = 0.0
        self._style = "aurora_core"  # "aurora_core" | "winged_pet"

        # Blink & sleep timers
        self._blink_counter = 0
        self._blinking = False
        self._last_interact_ts = time.monotonic()
        self._sleeping = False

        # Eye gaze (smoothed toward global cursor)
        self._gaze_x = 0.0
        self._gaze_y = 0.0
        self._hover_near = 0.0

        # Physics for directional drag & click jelly bounce
        self._dragging = False
        self._tilt = 0.0
        self._tilt_vel = 0.0
        self._squash_x = 1.0
        self._squash_y = 1.0
        self._bounce_vel = 0.0
        self._happy_until = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_style(self, style: str) -> None:
        self._style = "winged_pet" if style == "winged_pet" else "aurora_core"
        self.wake_up()
        self.trigger_click_bounce()
        self.update()

    def wake_up(self) -> None:
        self._last_interact_ts = time.monotonic()
        self._sleeping = False

    def trigger_click_bounce(self) -> None:
        self.wake_up()
        self._bounce_vel = 0.24
        self._squash_x = 1.14
        self._squash_y = 0.88
        self._happy_until = time.monotonic() + 0.65

    def trigger_speaking_pulse(self, duration: float = 1.2) -> None:
        self.wake_up()
        self._speaking_until = max(self._speaking_until, time.monotonic() + duration)

    def set_drag_motion(self, dragging: bool, dx: float = 0.0, dy: float = 0.0) -> None:
        self._dragging = dragging
        self.wake_up()
        if dragging:
            target_tilt = max(-22.0, min(22.0, -dx * 1.15))
            self._tilt += (target_tilt - self._tilt) * 0.45
            speed = math.hypot(dx, dy)
            stretch = min(0.16, speed * 0.008)
            if abs(dy) > abs(dx):
                self._squash_x = 1.0 - stretch * 0.6
                self._squash_y = 1.0 + stretch
            else:
                self._squash_x = 1.0 + stretch
                self._squash_y = 1.0 - stretch * 0.55

    def set_state(
        self,
        *,
        active: bool,
        listening: bool | None = None,
        level: float | None = None,
        error: bool = False,
    ) -> None:
        if active or listening:
            self.wake_up()
        self._active = active
        if listening is not None:
            self._listening = listening
        if level is not None:
            lvl = max(0.0, min(1.0, float(level)))
            self._level = lvl
            if lvl > 0.07:
                self._speaking_until = max(self._speaking_until, time.monotonic() + 0.9)
        if error:
            self._error_flash = 1.0
            self.wake_up()

    def _tick(self) -> None:
        now = time.monotonic()
        is_speaking = now < self._speaking_until
        self._phase += 0.19 if (self._active or is_speaking) else (0.10 if self._listening else 0.055)
        if self._active:
            self._spin_angle = (self._spin_angle + 6.5) % 360.0
        if not self._active and not self._listening:
            self._level *= 0.85
        elif not is_speaking:
            self._level *= 0.90

        if self._error_flash > 0.01:
            self._error_flash *= 0.90
        else:
            self._error_flash = 0.0

        # Track global cursor for lively eyes & wake-up on hover
        center_global = self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2))
        cursor_pos = QCursor.pos()
        vx = float(cursor_pos.x() - center_global.x())
        vy = float(cursor_pos.y() - center_global.y())
        dist = math.hypot(vx, vy)
        if dist < 95.0:
            self._hover_near += (1.0 - self._hover_near) * 0.2
            if self._sleeping and dist < 72.0:
                self.wake_up()
        else:
            self._hover_near *= 0.88

        if dist > 1.0:
            max_shift = 3.2
            factor = min(1.0, dist / 220.0) * max_shift
            tx = (vx / dist) * factor
            ty = (vy / dist) * factor
        else:
            tx, ty = 0.0, 0.0
        self._gaze_x += (tx - self._gaze_x) * 0.22
        self._gaze_y += (ty - self._gaze_y) * 0.22

        # Spring rebound when not actively dragging
        if not self._dragging:
            self._tilt_vel += (-self._tilt) * 0.24
            self._tilt_vel *= 0.72
            self._tilt += self._tilt_vel

            self._bounce_vel += (1.0 - self._squash_y) * 0.28
            self._bounce_vel *= 0.70
            self._squash_y += self._bounce_vel
            self._squash_x = 1.0 + (1.0 - self._squash_y) * 0.85

        # Idle nap mode after 22s untouched (never naps while listening or acting)
        if not self._active and not self._listening and not self._dragging:
            self._sleeping = (now - self._last_interact_ts) > 22.0
        else:
            self._sleeping = False

        # Natural blink every ~3.8s
        self._blink_counter += 1
        cycle = self._blink_counter % 116
        self._blinking = cycle in (112, 113, 114)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._style == "aurora_core":
            self._paint_aurora_core()
            return
        self._paint_winged_pet()

    @staticmethod
    def _sample_icon_palette(t: float) -> QColor:
        """Smoothly interpolate strictly within the 4 flagship swoop-wing icon colors."""
        palette = (
            QColor("#38bdf8"),  # Sky Blue
            QColor("#2dd4bf"),  # Mint Teal
            QColor("#fb923c"),  # Warm Coral-Amber
            QColor("#c084fc"),  # Soft Violet-Pink
        )
        n = len(palette)
        pos = (t % 1.0) * n
        idx = int(pos) % n
        nxt = (idx + 1) % n
        frac = pos - int(pos)
        a, b = palette[idx], palette[nxt]
        return QColor(
            int(a.red() + (b.red() - a.red()) * frac),
            int(a.green() + (b.green() - a.green()) * frac),
            int(a.blue() + (b.blue() - a.blue()) * frac),
        )

    def _paint_aurora_core(self) -> None:
        """Sleek futuristic minimalist AI light-core cycling strictly within icon brand colors."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()
        is_speaking = now < self._speaking_until
        cx, cy = 38.0, 38.0

        bob_y = math.sin(self._phase * (1.8 if is_speaking else 0.9)) * (1.6 if self._sleeping else 1.1)
        bob_x = math.sin(now * 45.0) * 2.5 * self._error_flash if self._error_flash > 0.15 else 0.0

        # Smooth color morph strictly across the 4 icon colors as it rotates
        spin = self._spin_angle if self._active else (self._phase * 24.0)
        t = (spin / 360.0) % 1.0
        c0 = self._sample_icon_palette(t)
        c1 = self._sample_icon_palette(t + 0.25)
        c2 = self._sample_icon_palette(t + 0.50)
        c3 = self._sample_icon_palette(t + 0.75)

        # Ambient halo softly morphing within the icon's own palette
        glow = QRadialGradient(QPointF(cx + bob_x, cy + bob_y), 33.0)
        if self._error_flash > 0.15:
            glow.setColorAt(0.0, QColor(251, 113, 133, 140))
            glow.setColorAt(0.6, QColor(244, 63, 94, 40))
        else:
            a_center = int(95 + 115 * self._level) if self._listening else (120 if self._active else (35 if self._sleeping else 72))
            glow.setColorAt(0.0, QColor(c0.red(), c0.green(), c0.blue(), min(225, a_center)))
            glow.setColorAt(0.58, QColor(c1.red(), c1.green(), c1.blue(), 34 if not self._sleeping else 12))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx + bob_x, cy + bob_y), 33.0, 33.0)

        p.save()
        p.translate(cx + bob_x, cy + bob_y)
        p.rotate(self._tilt)
        p.scale(self._squash_x, self._squash_y)

        # 1) Outer segmented rotating ring transitioning softly through the 4 icon colors
        ring_r = 22.5 + (3.2 * self._level if self._listening else 0.7 * math.sin(self._phase))
        conic = QConicalGradient(QPointF(0.0, 0.0), -spin)
        if self._error_flash > 0.15:
            conic.setColorAt(0.0, QColor("#fb7185"))
            conic.setColorAt(0.5, QColor("#f43f5e"))
            conic.setColorAt(1.0, QColor("#fb7185"))
        else:
            conic.setColorAt(0.0, c0)
            conic.setColorAt(0.32, c1)
            conic.setColorAt(0.65, c2)
            conic.setColorAt(0.88, c3)
            conic.setColorAt(1.0, c0)

        p.setBrush(Qt.BrushStyle.NoBrush)
        outer_pen = QPen(QBrush(conic), 2.4 if not self._sleeping else 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(outer_pen)
        outer_rect = QRectF(-ring_r, -ring_r, ring_r * 2, ring_r * 2)
        p.drawArc(outer_rect, int(-spin * 16), 115 * 16)
        p.drawArc(outer_rect, int((-spin + 180) * 16), 115 * 16)

        # 2) Dark crystal lens core
        lens = QRadialGradient(QPointF(-4.0, -5.0), 22.0)
        lens.setColorAt(0.0, QColor(24, 36, 62, 238))
        lens.setColorAt(0.75, QColor(10, 15, 28, 244))
        lens.setColorAt(1.0, QColor(5, 8, 16, 248))
        p.setPen(QPen(QColor(c0.red(), c0.green(), c0.blue(), 82), 1.0))
        p.setBrush(QBrush(lens))
        p.drawEllipse(QPointF(0.0, 0.0), 17.5, 17.5)

        # 3) Inner voice-reactive equalizer / optical iris (strictly icon colors)
        gx = 0.0 if self._sleeping else self._gaze_x * 0.9
        gy = 0.0 if self._sleeping else self._gaze_y * 0.9

        if self._listening and (is_speaking or self._level > 0.05):
            for i, bx in enumerate((-8.0, -4.0, 0.0, 4.0, 8.0)):
                bar_col = self._sample_icon_palette(t + i * 0.12)
                p.setPen(QPen(bar_col, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                weight = 1.0 - abs(i - 2) * 0.24
                h = 2.8 + (8.5 * max(self._level, 0.32) * weight) * (0.55 + 0.45 * abs(math.sin(self._phase * 2.4 + i * 1.1)))
                p.drawLine(QPointF(bx, -h), QPointF(bx, h))
        elif self._active:
            p.setPen(QPen(QBrush(conic), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            ir = 9.5 + 1.4 * math.sin(self._phase * 2.2)
            p.drawArc(QRectF(-ir, -ir, ir * 2, ir * 2), int(spin * 2.0 * 16), 210 * 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c1)
            p.drawEllipse(QPointF(gx * 0.4, gy * 0.4), 3.6, 3.6)
        elif self._sleeping:
            p.setPen(QPen(QColor(c0.red(), c0.green(), c0.blue(), 135), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(-6.5, 0.0), QPointF(6.5, 0.0))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QBrush(conic), 2.6))
            p.drawEllipse(QPointF(gx * 0.45, gy * 0.45), 9.2, 9.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f8fafc"))
            p.drawEllipse(QPointF(gx * 1.15, gy * 1.15), 3.3, 3.3)

        p.restore()

    def _paint_winged_pet(self) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()
        is_speaking = now < self._speaking_until
        cx, cy = 38.0, 38.0

        # Aurora mesh palette matching the flagship swoop-wing app icon
        if self._error_flash > 0.15:
            accent = QColor("#fb7185")
        elif self._active:
            accent = QColor("#c084fc")
        elif self._listening:
            accent = QColor("#2dd4bf")
        else:
            accent = QColor("#38bdf8")

        # Gentle floating bobbing (lively rhythm nod while listening/speaking)
        if is_speaking and self._listening:
            bob_y = math.sin(self._phase * 1.9) * (2.0 + self._level * 2.0)
        else:
            bob_y = math.sin(self._phase) * (1.8 if self._sleeping else 1.2)
        bob_x = math.sin(now * 45.0) * 2.5 * self._error_flash if self._error_flash > 0.15 else 0.0

        # Soft multi-color aurora aura behind mascot
        pulse = 0.5 + 0.5 * math.sin(self._phase * 1.4)
        base_r = 23.5 + (2.2 * max(self._level, pulse * 0.55) if (self._active or self._listening) else 0.6 * pulse)
        aura = QRadialGradient(QPointF(cx + bob_x + 4.0, cy + bob_y - 4.0), 31.0)
        aura.setColorAt(0.0, QColor(45, 212, 191, 88 if (self._active or self._listening) else 48))
        aura.setColorAt(0.5, QColor(251, 146, 60, 42 if (self._active or self._listening) else 22))
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(aura))
        p.drawEllipse(QPointF(cx + bob_x, cy + bob_y), 31.0, 31.0)

        if self._listening:
            wave_alpha = int(130 + 110 * max(self._level, 0.35 if is_speaking else 0.15))
            wave_pen = QPen(QColor(45, 212, 191, min(255, wave_alpha)), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(wave_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for idx, spread in enumerate((28.5, 33.0)):
                if idx == 1 and not is_speaking and self._level < 0.12:
                    continue
                dyn = spread + (2.0 * math.sin(self._phase * 2.0 - idx))
                rect = QRectF(cx + bob_x - dyn, cy + bob_y - dyn * 0.70, dyn * 2, dyn * 1.40)
                p.drawArc(rect, 152 * 16, 56 * 16)
                p.drawArc(rect, -28 * 16, 56 * 16)

        if self._active:
            # Spinning aurora-gradient halo ring while executing
            conic = QConicalGradient(QPointF(cx + bob_x, cy + bob_y), -self._spin_angle)
            conic.setColorAt(0.0, QColor("#38bdf8"))
            conic.setColorAt(0.30, QColor("#2dd4bf"))
            conic.setColorAt(0.60, QColor("#fb923c"))
            conic.setColorAt(0.85, QColor("#c084fc"))
            conic.setColorAt(1.0, QColor("#38bdf8"))
            p.setPen(QPen(QBrush(conic), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx + bob_x, cy + bob_y), base_r, base_r)

        # Physics transform for mascot body + aurora swoop wings
        p.save()
        p.translate(cx + bob_x, cy + bob_y)
        rhythm_tilt = math.sin(self._phase * 1.2) * 4.5 if (is_speaking and self._listening and not self._dragging) else 0.0
        p.rotate(self._tilt + rhythm_tilt)
        p.scale(self._squash_x, self._squash_y)

        # Flutter angle for the iconic side aurora wings
        flap = math.sin(self._phase * (2.6 if (is_speaking or self._active) else 1.0)) * (10.0 if (is_speaking or self._active) else 3.5)

        # Left swooping aurora wing (blue -> mint -> violet)
        p.save()
        p.translate(-18.5, 0.0)
        p.rotate(-flap)
        lw = QPainterPath()
        lw.moveTo(2.0, -7.0)
        lw.cubicTo(-9.0, -14.0, -15.5, -8.5, -11.0, 0.5)
        lw.cubicTo(-13.5, 7.0, -7.0, 12.5, 2.0, 6.5)
        lw.closeSubpath()
        lw_grad = QLinearGradient(QPointF(-13.0, -11.0), QPointF(2.0, 9.0))
        lw_grad.setColorAt(0.0, QColor("#38bdf8"))
        lw_grad.setColorAt(0.55, QColor("#2dd4bf"))
        lw_grad.setColorAt(1.0, QColor("#a855f7"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(lw_grad))
        p.drawPath(lw)
        p.restore()

        # Right swooping aurora wing (mint -> warm coral-amber -> soft pink-violet)
        p.save()
        p.translate(18.5, 0.0)
        p.rotate(flap)
        rw = QPainterPath()
        rw.moveTo(-2.0, -7.0)
        rw.cubicTo(9.0, -14.0, 15.5, -8.5, 11.0, 0.5)
        rw.cubicTo(13.5, 7.0, 7.0, 12.5, -2.0, 6.5)
        rw.closeSubpath()
        rw_grad = QLinearGradient(QPointF(-2.0, -10.0), QPointF(13.0, 10.0))
        rw_grad.setColorAt(0.0, QColor("#2dd4bf"))
        rw_grad.setColorAt(0.5, QColor("#fb923c"))
        rw_grad.setColorAt(1.0, QColor("#ec4899"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(rw_grad))
        p.drawPath(rw)
        p.restore()

        # Aurora-rimmed glossy dark glass orb core
        rim_grad = QLinearGradient(QPointF(-19.0, -19.0), QPointF(19.0, 19.0))
        rim_grad.setColorAt(0.0, QColor("#38bdf8"))
        rim_grad.setColorAt(0.38, QColor("#2dd4bf"))
        rim_grad.setColorAt(0.72, QColor("#fb923c"))
        rim_grad.setColorAt(1.0, QColor("#c084fc"))

        body_grad = QRadialGradient(QPointF(-6.0, -8.0), 25.0)
        body_grad.setColorAt(0.0, QColor("#1e2942"))
        body_grad.setColorAt(0.68, QColor("#0f172a"))
        body_grad.setColorAt(1.0, QColor("#070c17"))
        p.setBrush(QBrush(body_grad))
        p.setPen(QPen(QBrush(rim_grad), 2.2))
        p.drawEllipse(QPointF(0.0, 0.0), 19.8, 19.8)

        # Subtle glass sheen
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 26))
        p.drawEllipse(QPointF(-6.5, -10.0), 6.0, 2.8)

        # Rosy cheeks
        blush_alpha = 0
        if self._dragging or now < self._happy_until or (is_speaking and self._listening):
            blush_alpha = 140
        elif self._hover_near > 0.25 and not self._sleeping:
            blush_alpha = int(110 * self._hover_near)
        if blush_alpha > 0:
            p.setBrush(QColor(251, 146, 160, blush_alpha))
            p.drawEllipse(QPointF(-10.0, 4.2), 3.0, 1.8)
            p.drawEllipse(QPointF(10.0, 4.2), 3.0, 1.8)

        # Clean luminous eyes (matching the aurora icon warmth)
        eye_color = (
            QColor("#fb7185") if self._error_flash > 0.15
            else (QColor("#e0f2fe") if self._active
            else (QColor("#5eead4") if self._listening else QColor("#f0f9ff")))
        )
        gx = 0.0 if (self._sleeping or self._dragging) else self._gaze_x
        gy = 0.0 if (self._sleeping or self._dragging) else self._gaze_y
        eye_y = -1.2 + gy - (1.2 * self._level if self._listening else 0.0)

        if self._dragging:
            pen = QPen(eye_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path_l = QPainterPath()
            path_l.moveTo(-9.0, eye_y - 2.6)
            path_l.lineTo(-4.8, eye_y)
            path_l.lineTo(-9.0, eye_y + 2.6)
            p.drawPath(path_l)
            path_r = QPainterPath()
            path_r.moveTo(9.0, eye_y - 2.6)
            path_r.lineTo(4.8, eye_y)
            path_r.lineTo(9.0, eye_y + 2.6)
            p.drawPath(path_r)
            p.drawEllipse(QPointF(0.0, 4.6), 1.8, 2.0)
        elif now < self._happy_until:
            pen = QPen(eye_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(-9.8, eye_y - 2.4, 6.2, 5.2), 15 * 16, 150 * 16)
            p.drawArc(QRectF(3.6, eye_y - 2.4, 6.2, 5.2), 15 * 16, 150 * 16)
            p.drawArc(QRectF(-3.8, 1.8, 7.6, 4.8), 200 * 16, 140 * 16)
        elif self._sleeping:
            pen = QPen(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), 175), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(-9.2, eye_y + 0.8), QPointF(-4.0, eye_y + 0.8))
            p.drawLine(QPointF(4.0, eye_y + 0.8), QPointF(9.2, eye_y + 0.8))
            p.drawArc(QRectF(-2.4, 3.4, 4.8, 2.6), 205 * 16, 130 * 16)
        elif self._blinking:
            pen = QPen(eye_color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(-9.2 + gx * 0.4, eye_y), QPointF(-4.0 + gx * 0.4, eye_y))
            p.drawLine(QPointF(4.0 + gx * 0.4, eye_y), QPointF(9.2 + gx * 0.4, eye_y))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(eye_color)
            er_x = 3.1 + (0.4 if is_speaking else 0.0)
            er_y = 3.9 + (0.5 if is_speaking else 0.0)
            p.drawEllipse(QPointF(-6.8 + gx, eye_y), er_x, er_y)
            p.drawEllipse(QPointF(6.8 + gx, eye_y), er_x, er_y)
            # Tiny warm aurora catchlight
            p.setBrush(QColor("#38bdf8"))
            p.drawEllipse(QPointF(-5.8 + gx * 1.15, eye_y - 1.3), 1.1, 1.1)
            p.setBrush(QColor("#fb923c"))
            p.drawEllipse(QPointF(7.8 + gx * 1.15, eye_y - 1.3), 1.1, 1.1)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), 195), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if is_speaking and self._listening:
                open_h = 2.0 + abs(math.sin(self._phase * 2.5)) * 2.2
                p.drawEllipse(QPointF(0.0 + gx * 0.3, 4.4 + gy * 0.2), 2.3, open_h * 0.65)
            else:
                p.drawArc(QRectF(-3.4 + gx * 0.4, 2.4 + gy * 0.25, 6.8, 4.0), 200 * 16, 140 * 16)

        p.restore()

        # Floating musical notes (♪ ♫) in aurora colors when listening & hearing voice
        if self._listening and (is_speaking or self._level > 0.06):
            n1 = (self._phase * 0.45) % 1.0
            a1 = int(240 * math.sin(n1 * math.pi))
            p.setFont(QFont("Segoe UI Symbol", 10, QFont.Weight.Bold))
            p.setPen(QColor(45, 212, 191, max(0, a1)))
            p.drawText(QPointF(54.0 + math.sin(n1 * 5.0) * 3.0, 22.0 - n1 * 13.0), "♪")

            n2 = (n1 + 0.5) % 1.0
            a2 = int(225 * math.sin(n2 * math.pi))
            p.setPen(QColor(251, 146, 60, max(0, a2)))
            p.drawText(QPointF(8.0 - math.sin(n2 * 5.0) * 3.0, 20.0 - n2 * 12.0), "♫")

        # Floating "z Z" bubbles when napping
        if self._sleeping:
            z_phase = (self._phase * 0.55) % 1.0
            alpha = int(220 * math.sin(z_phase * math.pi))
            p.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
            p.setPen(QColor(125, 211, 252, max(0, alpha)))
            p.drawText(QPointF(52.0 + z_phase * 5.0, 20.0 - z_phase * 10.0), "z")
            z2_phase = (z_phase + 0.5) % 1.0
            alpha2 = int(190 * math.sin(z2_phase * math.pi))
            p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
            p.setPen(QColor(251, 146, 60, max(0, alpha2)))
            p.drawText(QPointF(58.0 + z2_phase * 4.0, 14.0 - z2_phase * 9.0), "Z")


class FloatingControlBar(QWidget):
    """Lively AI mascot orb with auto-retracting mini toolbar & comic speech bubble."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()
    quick_command_submitted = pyqtSignal(str)
    style_toggled = pyqtSignal(str)
    orb_long_hovered = pyqtSignal()
    orb_poked = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(None)
        self._drag_offset: QPoint | None = None
        self._press_global: QPoint | None = None
        self._last_drag_pos: QPoint | None = None
        self._dragged = False
        self._classic_mode = False
        self._step_history: list[str] = []
        self._last_hover_voice_ts: float = 0.0
        self._last_poke_voice_ts: float = 0.0
        self._hover_lines: list[str] = [
            "哈基米~ 有事直接说哦！",
            "曼波！发呆不如让我干活~",
            "鼠标停在我头上有点痒啦！",
            "盯着我看这么久，想夸我吗？",
        ]

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Timer 1: auto-hide speech bubble when finished
        self._bubble_hide_timer = QTimer(self)
        self._bubble_hide_timer.setSingleShot(True)
        self._bubble_hide_timer.timeout.connect(self.collapse_task_panel)

        # Timer 2: auto-retract control toolbar back into mascot when untouched
        self._toolbar_retract_timer = QTimer(self)
        self._toolbar_retract_timer.setSingleShot(True)
        self._toolbar_retract_timer.timeout.connect(self._retract_toolbar_if_idle)

        # Timer 3: playful voice & bubble when user hovers cursor on mascot for 2.2s
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._on_long_hover)

        root_row = QHBoxLayout(self)
        root_row.setContentsMargins(0, 0, 0, 0)
        root_row.setSpacing(6)
        root_row.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        # 1) Always-visible lively cartoon mascot orb
        self.orb = _MascotOrbWidget(self)
        self.orb.setToolTip("左键呼出快捷按钮；右键切换「动态光环 / 卡通助手」；按住可拖动")
        root_row.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignTop)

        # Right side container: holds EITHER the sleek speech bubble OR the auto-retracting toolbar
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 6, 0, 0)
        right_col.setSpacing(5)

        # 2) Compact auto-retracting toolbar (only visible when user clicks the mascot)
        self.drawer = QFrame(self)
        self.drawer.setObjectName("miniToolbar")
        self.drawer.setStyleSheet(
            """
            QFrame#miniToolbar {
                background-color: rgba(13, 18, 30, 238);
                border: 1px solid rgba(125, 211, 252, 58);
                border-radius: 16px;
            }
            QLabel#statusDot {
                background-color: #38bdf8;
                border-radius: 4px;
                min-width: 8px;
                max-width: 8px;
                min-height: 8px;
                max-height: 8px;
            }
            QLabel#statusPill {
                color: #e2e8f0;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }
            QLineEdit#quickInput {
                background-color: rgba(30, 41, 59, 225);
                color: #f8fafc;
                border: 1px solid rgba(148, 163, 184, 58);
                border-radius: 10px;
                padding: 5px 10px;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
            }
            QLineEdit#quickInput:focus {
                border-color: rgba(56, 189, 248, 210);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 16);
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 24);
                border-radius: 14px;
                min-width: 28px;
                max-width: 28px;
                min-height: 28px;
                max-height: 28px;
                padding: 0px;
                font-family: "Segoe UI Symbol", "Microsoft YaHei UI";
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: rgba(56, 189, 248, 65);
                border-color: rgba(56, 189, 248, 180);
            }
            QPushButton#micBtn:checked {
                background-color: #10b981;
                border: none;
                color: #052e16;
            }
            QPushButton#stopBtn {
                background-color: #ef4444;
                border: none;
                color: #ffffff;
            }
            QPushButton#stopBtn:hover {
                background-color: #f87171;
            }
            """
        )

        self._drawer_opacity = QGraphicsOpacityEffect(self.drawer)
        self._drawer_opacity.setOpacity(1.0)
        self.drawer.setGraphicsEffect(self._drawer_opacity)
        self._drawer_fade = QPropertyAnimation(self._drawer_opacity, b"opacity", self)
        self._drawer_fade.setDuration(150)
        self._drawer_fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        drawer_vbox = QVBoxLayout(self.drawer)
        drawer_vbox.setContentsMargins(10, 7, 10, 7)
        drawer_vbox.setSpacing(6)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)

        self._status_dot = QLabel("")
        self._status_dot.setObjectName("statusDot")
        btn_row.addWidget(self._status_dot)

        self.status_label = QLabel("待机")
        self.status_label.setObjectName("statusPill")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status_label.setMinimumWidth(52)
        btn_row.addWidget(self.status_label, 1)

        self.mic_btn = QPushButton("🎙")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("开麦/闭麦（点完自动收起工具条）")
        self.mic_btn.toggled.connect(self._on_mic)
        btn_row.addWidget(self.mic_btn)

        self.input_toggle_btn = QPushButton("⌨")
        self.input_toggle_btn.setCheckable(True)
        self.input_toggle_btn.setToolTip("快捷打字发命令")
        self.input_toggle_btn.toggled.connect(self._on_quick_input_toggled)
        btn_row.addWidget(self.input_toggle_btn)

        self.stop_btn = QPushButton("■")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("立即急停（也可喊“停止”或双击 Esc）")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        btn_row.addWidget(self.stop_btn)

        self.console_btn = QPushButton("⚙")
        self.console_btn.setToolTip("打开或隐藏主控台设置")
        self.console_btn.clicked.connect(self._on_console_clicked)
        btn_row.addWidget(self.console_btn)
        drawer_vbox.addLayout(btn_row)

        self.quick_input = QLineEdit(self.drawer)
        self.quick_input.setObjectName("quickInput")
        self.quick_input.setPlaceholderText("输入命令回车执行...")
        self.quick_input.returnPressed.connect(self._submit_quick_command)
        self.quick_input.hide()
        drawer_vbox.addWidget(self.quick_input)

        self.drawer.setFixedWidth(256)
        self.drawer.hide()
        right_col.addWidget(self.drawer, 0, Qt.AlignmentFlag.AlignLeft)

        # 3) Lightweight comic speech bubble next to mascot (for live captions & action narration)
        self.task_panel = QFrame(self)
        self.task_panel.setObjectName("speechBubble")
        self.task_panel.setStyleSheet(
            """
            QFrame#speechBubble {
                background-color: rgba(15, 23, 42, 232);
                border: 1px solid rgba(125, 211, 252, 80);
                border-top-left-radius: 4px;
                border-top-right-radius: 14px;
                border-bottom-left-radius: 14px;
                border-bottom-right-radius: 14px;
            }
            QLabel#bubbleTag {
                color: #7dd3fc;
                font-family: "Microsoft YaHei UI";
                font-size: 10px;
                font-weight: 700;
            }
            QLabel#bubbleText {
                color: #f8fafc;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 500;
            }
            """
        )
        self._bubble_opacity = QGraphicsOpacityEffect(self.task_panel)
        self._bubble_opacity.setOpacity(1.0)
        self.task_panel.setGraphicsEffect(self._bubble_opacity)
        self._bubble_fade = QPropertyAnimation(self._bubble_opacity, b"opacity", self)
        self._bubble_fade.setDuration(150)
        self._bubble_fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        tp_vbox = QVBoxLayout(self.task_panel)
        tp_vbox.setContentsMargins(11, 7, 12, 8)
        tp_vbox.setSpacing(2)

        self.task_title_label = QLabel("")
        self.task_title_label.setObjectName("bubbleTag")
        self.task_title_label.setWordWrap(True)
        tp_vbox.addWidget(self.task_title_label)

        self.current_step_label = QLabel("")
        self.current_step_label.setObjectName("bubbleText")
        self.current_step_label.setWordWrap(True)
        tp_vbox.addWidget(self.current_step_label)

        self.task_panel.setMaximumWidth(248)
        self.task_panel.hide()
        right_col.addWidget(self.task_panel, 0, Qt.AlignmentFlag.AlignLeft)

        root_row.addLayout(right_col)

        self.setMaximumWidth(350)
        self._fit_size()

    def set_mascot_style(self, style: str) -> None:
        if style == "classic_bar":
            self._classic_mode = True
            self._toolbar_retract_timer.stop()
            self.orb.hide()
            self.drawer.show()
            self._drawer_opacity.setOpacity(1.0)
            self._fit_size()
            return
        self._classic_mode = False
        self.orb.show()
        self.orb.set_style(style)
        self._hide_drawer()
        self._fit_size()

    def _fit_size(self) -> None:
        self.drawer.adjustSize()
        self.task_panel.adjustSize()
        self.adjustSize()

    def _show_drawer_smooth(self, auto_retract_ms: int = 3800) -> None:
        was_hidden = not self.drawer.isVisible()
        self.drawer.show()
        self._fit_size()
        if was_hidden:
            self._drawer_fade.stop()
            self._drawer_opacity.setOpacity(0.0)
            self._drawer_fade.setStartValue(0.0)
            self._drawer_fade.setEndValue(1.0)
            self._drawer_fade.start()
        if auto_retract_ms > 0:
            self._toolbar_retract_timer.start(auto_retract_ms)

    def _hide_drawer(self) -> None:
        if self._classic_mode:
            # In classic bar mode, the compact bar stays visible on top of screen
            self.quick_input.hide()
            self.input_toggle_btn.blockSignals(True)
            self.input_toggle_btn.setChecked(False)
            self.input_toggle_btn.blockSignals(False)
            self._fit_size()
            return
        self._toolbar_retract_timer.stop()
        self.quick_input.hide()
        self.input_toggle_btn.blockSignals(True)
        self.input_toggle_btn.setChecked(False)
        self.input_toggle_btn.blockSignals(False)
        self.drawer.hide()
        self._fit_size()

    def _retract_toolbar_if_idle(self) -> None:
        if self._classic_mode:
            return
        # Keep open only while user is actively typing or hovering over buttons
        if self.quick_input.isVisible() and self.quick_input.hasFocus():
            self._toolbar_retract_timer.start(2500)
            return
        if self.drawer.isVisible() and self.drawer.underMouse():
            self._toolbar_retract_timer.start(2200)
            return
        self._hide_drawer()

    def _show_speech_bubble(self, tag: str, text: str, *, auto_hide_ms: int = 0) -> None:
        self._bubble_hide_timer.stop()
        was_hidden = not self.task_panel.isVisible()
        self.task_title_label.setText(tag)
        self.task_title_label.setVisible(bool(tag))
        self.current_step_label.setText(text)
        self.task_panel.show()
        self._fit_size()
        if was_hidden:
            self._bubble_fade.stop()
            self._bubble_opacity.setOpacity(0.0)
            self._bubble_fade.setStartValue(0.0)
            self._bubble_fade.setEndValue(1.0)
            self._bubble_fade.start()
        if auto_hide_ms > 0:
            self._bubble_hide_timer.start(auto_hide_ms)

    def _set_dot_color(self, hex_color: str) -> None:
        self._status_dot.setStyleSheet(
            f"background-color: {hex_color}; border-radius: 4px; "
            "min-width: 8px; max-width: 8px; min-height: 8px; max-height: 8px;"
        )

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
        except Exception:
            pass

    def _toggle_drawer(self) -> None:
        self.orb.trigger_click_bounce()
        if self.drawer.isVisible():
            self._hide_drawer()
        else:
            self._show_drawer_smooth(auto_retract_ms=4000)

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.orb.set_state(active=False, listening=checked)
        self._set_dot_color("#10b981" if checked else "#38bdf8")
        self.status_label.setText("聆听中" if checked else "待机")
        self.mic_toggled.emit(checked)
        # Retract toolbar promptly after toggling mic so mascot stays clean & minimal
        if checked:
            self.orb.trigger_speaking_pulse(1.0)
            self._toolbar_retract_timer.start(750)
        else:
            self._toolbar_retract_timer.start(1500)

    def _on_stop_clicked(self) -> None:
        self.stop_clicked.emit()
        self._toolbar_retract_timer.start(1200)

    def _on_console_clicked(self) -> None:
        self.toggle_console_clicked.emit()
        self._hide_drawer()

    def _on_quick_input_toggled(self, checked: bool) -> None:
        self.orb.wake_up()
        self.quick_input.setVisible(checked)
        if checked:
            self._toolbar_retract_timer.stop()
            self._show_drawer_smooth(auto_retract_ms=0)
            self.quick_input.setFocus()
        else:
            self._fit_size()
            self._toolbar_retract_timer.start(2500)

    def _submit_quick_command(self) -> None:
        text = self.quick_input.text().strip()
        if not text:
            return
        self.quick_input.clear()
        self._hide_drawer()
        self.quick_command_submitted.emit(text)

    def set_audio_level(self, level: float) -> None:
        self.orb.set_state(active=False, listening=True, level=level)

    def show_recognizing_text(self, text: str) -> None:
        # Express speaking on mascot with notes + lightweight speech bubble (no heavy toolbar!)
        self.orb.trigger_speaking_pulse(1.5)
        self._set_dot_color("#10b981")
        self.status_label.setText("聆听中")
        clean = (text or "").strip()
        # Only pop the speech bubble when actual words appear (skip generic placeholder spam)
        if clean and "请说完命令" not in clean:
            self._show_speech_bubble("", f"♪ {clean}", auto_hide_ms=5000)

    def start_task_board(self, instruction: str) -> None:
        self._hide_drawer()
        self._step_history.clear()
        self._set_dot_color("#818cf8")
        self.status_label.setText("执行中")
        short_cmd = instruction if len(instruction) <= 24 else instruction[:24] + "…"
        self._show_speech_bubble(f"收到：{short_cmd}", "我看一下屏幕…")

    def update_task_step(self, step_text: str, step_num: int = 0) -> None:
        self._set_dot_color("#818cf8")
        self.status_label.setText(f"第 {step_num} 步" if step_num > 0 else "执行中")
        tag = self.task_title_label.text() or "正在操作"
        self._show_speech_bubble(tag, step_text)

    def finish_task_board(self, status: str, message: str) -> None:
        is_ok = status == "done"
        icon = "✓" if is_ok else "■"
        self._set_dot_color("#10b981" if is_ok else "#f87171")
        self.orb.set_state(active=False, listening=self.mic_btn.isChecked(), error=(not is_ok))
        self.status_label.setText("已完成" if is_ok else "已停止")
        self._show_speech_bubble("", f"{icon} {message}", auto_hide_ms=2600)

    def collapse_task_panel(self) -> None:
        self.task_panel.hide()
        self._set_dot_color("#10b981" if self.mic_btn.isChecked() else "#38bdf8")
        self.status_label.setText("聆听中" if self.mic_btn.isChecked() else "待机")
        self._fit_size()

    def set_running_state(self, running: bool, text: str = "") -> None:
        self.orb.set_state(active=running, listening=self.mic_btn.isChecked())
        self._set_dot_color("#818cf8" if running else ("#10b981" if self.mic_btn.isChecked() else "#38bdf8"))
        short = text or ("执行中" if running else ("聆听中" if self.mic_btn.isChecked() else "待机"))
        if len(short) > 6:
            short = short[:5] + "…"
        self.status_label.setText(short)
        self.status_label.setToolTip(text or short)

    def set_mic_state(self, enabled: bool, checked: bool = False) -> None:
        self.mic_btn.setEnabled(enabled)
        self.mic_btn.blockSignals(True)
        self.mic_btn.setChecked(checked)
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_btn.blockSignals(False)
        self._set_dot_color("#10b981" if checked else "#38bdf8")
        self.status_label.setText("聆听中" if checked else "待机")
        self.orb.set_state(active=False, listening=checked)

    def enterEvent(self, event) -> None:  # noqa: N802
        if not self._dragged and not self._classic_mode:
            self._hover_timer.start(2200)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_timer.stop()
        super().leaveEvent(event)

    def _on_long_hover(self) -> None:
        if self._dragged or self._classic_mode or self.orb._active:
            return
        if not self.orb.underMouse():
            return
        now = time.monotonic()
        if now - self._last_hover_voice_ts < 12.0:
            return
        self._last_hover_voice_ts = now
        self.orb.wake_up()
        self._show_speech_bubble("", random.choice(self._hover_lines), auto_hide_ms=2800)
        self.orb_long_hovered.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._hover_timer.stop()
        if event.button() == Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            self._press_global = gp
            self._last_drag_pos = gp
            self._drag_offset = gp - self.frameGeometry().topLeft()
            self._dragged = False
            self.orb.wake_up()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            if self._press_global is not None and (gp - self._press_global).manhattanLength() > 6:
                self._dragged = True
            if self._dragged:
                dx = float(gp.x() - self._last_drag_pos.x()) if self._last_drag_pos is not None else 0.0
                dy = float(gp.y() - self._last_drag_pos.y()) if self._last_drag_pos is not None else 0.0
                self._last_drag_pos = gp
                self.orb.set_drag_motion(True, dx, dy)
                self.move(gp - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            if self.orb.geometry().contains(event.position().toPoint()):
                new_style = "winged_pet" if self.orb._style == "aurora_core" else "aurora_core"
                self.orb.set_style(new_style)
                self.style_toggled.emit(new_style)
                label = "已切换：卡通助手" if new_style == "winged_pet" else "已切换：动态光环"
                self._show_speech_bubble("", label, auto_hide_ms=1800)
        elif event.button() == Qt.MouseButton.LeftButton:
            if self._dragged:
                self.orb.set_drag_motion(False)
            elif self.orb.geometry().contains(event.position().toPoint()):
                self._toggle_drawer()
                now = time.monotonic()
                if not self.orb._active and (now - self._last_poke_voice_ts) >= 8.0:
                    self._last_poke_voice_ts = now
                    self.orb_poked.emit()
        self._drag_offset = None
        self._press_global = None
        self._last_drag_pos = None
        self._dragged = False
        super().mouseReleaseEvent(event)
