"""Lively 68x68 animated cartoon AI mascot orb with zero-overlap glass HUD drawer.

Features:
- Eye tracking toward global mouse cursor with smooth easing.
- Directional drag physics (tilt + squash/stretch + surprised expression + spring rebound).
- Click jelly bounce + happy squint smile.
- Idle nap mode (>22s untouched): gentle breathing, closed sleepy eyes, floating 'z Z'.
- Zero-overlap layered glass drawer with smooth fade-in animation.
- Excluded from screen capture (WDA_EXCLUDEFROMCAPTURE) so AI never clicks it.
"""

from __future__ import annotations

import ctypes
import math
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
    """Expressive 68x68 vector AI mascot with cursor tracking, drag physics & nap mode."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(68, 68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

        self._active = False
        self._listening = False
        self._error_flash = 0.0
        self._level = 0.0
        self._phase = 0.0
        self._spin_angle = 0.0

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
        self._timer.setInterval(33)  # ~30fps smooth physics
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def wake_up(self) -> None:
        self._last_interact_ts = time.monotonic()
        self._sleeping = False

    def trigger_click_bounce(self) -> None:
        self.wake_up()
        self._bounce_vel = 0.24
        self._squash_x = 1.14
        self._squash_y = 0.88
        self._happy_until = time.monotonic() + 0.65

    def set_drag_motion(self, dragging: bool, dx: float = 0.0, dy: float = 0.0) -> None:
        self._dragging = dragging
        self.wake_up()
        if dragging:
            # Lean opposite to horizontal drag direction & stretch along motion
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
            self._level = max(0.0, min(1.0, float(level)))
        if error:
            self._error_flash = 1.0
            self.wake_up()

    def _tick(self) -> None:
        now = time.monotonic()
        self._phase += 0.16 if (self._active or self._listening) else 0.055
        if self._active:
            self._spin_angle = (self._spin_angle + 6.5) % 360.0
        if not self._active and not self._listening:
            self._level *= 0.86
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
        if dist < 90.0:
            self._hover_near += (1.0 - self._hover_near) * 0.2
            if self._sleeping and dist < 68.0:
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
            # Tilt spring back to 0
            self._tilt_vel += (-self._tilt) * 0.24
            self._tilt_vel *= 0.72
            self._tilt += self._tilt_vel

            # Squash/stretch spring back to (1.0, 1.0)
            self._bounce_vel += (1.0 - self._squash_y) * 0.28
            self._bounce_vel *= 0.70
            self._squash_y += self._bounce_vel
            self._squash_x = 1.0 + (1.0 - self._squash_y) * 0.85

        # Idle nap mode after 22s of calm inactivity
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
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()
        cx, cy = 34.0, 35.0

        # Theme accent by state
        if self._error_flash > 0.15:
            accent = QColor("#f87171")
        elif self._active:
            accent = QColor("#818cf8")
        elif self._listening:
            accent = QColor("#10b981")
        else:
            accent = QColor("#38bdf8")

        # Gentle floating bobbing offset
        bob_y = math.sin(self._phase) * (1.8 if self._sleeping else 1.2)
        if self._error_flash > 0.15:
            bob_x = math.sin(now * 45.0) * 2.5 * self._error_flash
        else:
            bob_x = 0.0

        # Outer aura glow & spinning arc when busy
        pulse = 0.5 + 0.5 * math.sin(self._phase * 1.4)
        base_r = 25.0 + (2.5 * max(self._level, pulse * 0.5) if (self._active or self._listening) else 0.7 * pulse)
        if self._listening and self._level > 0.08:
            # Expanding ripple ring for voice reactivity
            ripple_r = 25.0 + 6.5 * self._level
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), int(120 * (1.0 - self._level * 0.5))), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx + bob_x, cy + bob_y), ripple_r, ripple_r)

        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 175 if (self._active or self._listening or self._hover_near > 0.2) else 95), 2.0))
        p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 22))
        p.drawEllipse(QPointF(cx + bob_x, cy + bob_y), base_r, base_r)

        if self._active:
            # Spinning bright arc while executing
            arc_pen = QPen(QColor("#38bdf8"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            arc_rect = QRectF(cx + bob_x - base_r, cy + bob_y - base_r, base_r * 2, base_r * 2)
            p.drawArc(arc_rect, int(-self._spin_angle * 16), 95 * 16)

        # Apply physics transform (translation + tilt + squash/stretch)
        p.save()
        p.translate(cx + bob_x, cy + bob_y)
        p.rotate(self._tilt)
        p.scale(self._squash_x, self._squash_y)

        # Cute mini antenna on top
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 210), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(0.0, -21.0), QPointF(0.0, -25.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(QPointF(0.0, -26.5), 2.5, 2.5)

        # Headset earcups
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(-24.5, -6.5, 5.5, 13.0), 2.6, 2.6)
        p.drawRoundedRect(QRectF(19.0, -6.5, 5.5, 13.0), 2.6, 2.6)

        # Glossy spherical body
        body_grad = QRadialGradient(QPointF(-6.0, -8.0), 26.0)
        body_grad.setColorAt(0.0, QColor("#2c3e5e"))
        body_grad.setColorAt(0.62, QColor("#121a2b"))
        body_grad.setColorAt(1.0, QColor("#080d17"))
        p.setBrush(QBrush(body_grad))
        p.setPen(QPen(QColor(255, 255, 255, 48), 1.0))
        p.drawEllipse(QPointF(0.0, 0.0), 21.0, 21.0)

        # Specular glass highlight on upper-left shell
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 28))
        p.drawEllipse(QPointF(-7.5, -10.5), 6.5, 3.2)

        # Dark glossy face visor
        p.setBrush(QColor("#070c17"))
        p.drawRoundedRect(QRectF(-15.0, -9.5, 30.0, 19.0), 9.0, 9.0)

        # Rosy cheeks when hovered, happy, or dragged
        blush_alpha = 0
        if self._dragging or now < self._happy_until:
            blush_alpha = 140
        elif self._hover_near > 0.25 and not self._sleeping:
            blush_alpha = int(105 * self._hover_near)
        if blush_alpha > 0:
            p.setBrush(QColor(251, 113, 133, blush_alpha))
            p.drawEllipse(QPointF(-10.5, 3.2), 3.0, 1.8)
            p.drawEllipse(QPointF(10.5, 3.2), 3.0, 1.8)

        # Expressive eyes
        eye_color = QColor("#fb7185") if self._error_flash > 0.15 else (QColor("#a5b4fc") if self._active else (QColor("#34d399") if self._listening else QColor("#38bdf8")))
        gx = 0.0 if (self._sleeping or self._dragging) else self._gaze_x
        gy = 0.0 if (self._sleeping or self._dragging) else self._gaze_y
        eye_y = -1.5 + gy - (1.2 * self._level if self._listening else 0.0)

        if self._dragging:
            # Cute "> <" surprised dragged expression
            pen = QPen(eye_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path_l = QPainterPath()
            path_l.moveTo(-9.5, eye_y - 2.6)
            path_l.lineTo(-5.2, eye_y)
            path_l.lineTo(-9.5, eye_y + 2.6)
            p.drawPath(path_l)
            path_r = QPainterPath()
            path_r.moveTo(9.5, eye_y - 2.6)
            path_r.lineTo(5.2, eye_y)
            path_r.lineTo(9.5, eye_y + 2.6)
            p.drawPath(path_r)
            # Little 'o' mouth
            p.drawEllipse(QPointF(0.0, 4.4), 1.8, 2.0)
        elif now < self._happy_until:
            # Happy "^ ^" squint smile on click
            pen = QPen(eye_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(-10.2, eye_y - 2.5, 6.4, 5.5), 15 * 16, 150 * 16)
            p.drawArc(QRectF(3.8, eye_y - 2.5, 6.4, 5.5), 15 * 16, 150 * 16)
            p.drawArc(QRectF(-4.2, 1.5, 8.4, 5.2), 200 * 16, 140 * 16)
        elif self._sleeping:
            # Gentle closed sleeping eyes "— —"
            pen = QPen(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), 170), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(-9.8, eye_y + 0.8), QPointF(-4.2, eye_y + 0.8))
            p.drawLine(QPointF(4.2, eye_y + 0.8), QPointF(9.8, eye_y + 0.8))
            p.drawArc(QRectF(-2.6, 3.2, 5.2, 2.8), 205 * 16, 130 * 16)
        elif self._blinking:
            pen = QPen(eye_color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(-9.8 + gx * 0.4, eye_y), QPointF(-4.4 + gx * 0.4, eye_y))
            p.drawLine(QPointF(4.4 + gx * 0.4, eye_y), QPointF(9.8 + gx * 0.4, eye_y))
        else:
            # Glossy lively eyes tracking the cursor
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(eye_color)
            er_x = 3.2 + (0.4 if self._listening else 0.0)
            er_y = 3.8 + (0.5 if self._listening else 0.0)
            p.drawEllipse(QPointF(-7.2 + gx, eye_y), er_x, er_y)
            p.drawEllipse(QPointF(7.2 + gx, eye_y), er_x, er_y)
            # Specular sparkle highlights
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawEllipse(QPointF(-6.1 + gx * 1.15, eye_y - 1.3), 1.15, 1.15)
            p.drawEllipse(QPointF(8.3 + gx * 1.15, eye_y - 1.3), 1.15, 1.15)
            # Cute smile
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), 195), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(QRectF(-3.8 + gx * 0.4, 2.2 + gy * 0.25, 7.6, 4.4), 200 * 16, 140 * 16)

        p.restore()

        # Floating "z Z" bubbles when napping
        if self._sleeping:
            z_phase = (self._phase * 0.55) % 1.0
            alpha = int(220 * math.sin(z_phase * math.pi))
            f = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(QColor(125, 211, 252, max(0, alpha)))
            p.drawText(QPointF(47.0 + z_phase * 5.0, 20.0 - z_phase * 10.0), "z")
            z2_phase = (z_phase + 0.5) % 1.0
            alpha2 = int(190 * math.sin(z2_phase * math.pi))
            f2 = QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold)
            p.setFont(f2)
            p.setPen(QColor(165, 180, 252, max(0, alpha2)))
            p.drawText(QPointF(53.0 + z2_phase * 4.0, 15.0 - z2_phase * 9.0), "Z")


class FloatingControlBar(QWidget):
    """Lively cartoon AI mascot orb with a zero-overlap glassmorphic HUD drawer."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()
    quick_command_submitted = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self._drag_offset: QPoint | None = None
        self._press_global: QPoint | None = None
        self._last_drag_pos: QPoint | None = None
        self._dragged = False
        self._pinned_open = False
        self._step_history: list[str] = []

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._auto_collapse_timer = QTimer(self)
        self._auto_collapse_timer.setSingleShot(True)
        self._auto_collapse_timer.timeout.connect(self.collapse_task_panel)

        root_row = QHBoxLayout(self)
        root_row.setContentsMargins(0, 0, 0, 0)
        root_row.setSpacing(6)
        root_row.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        # 1) Always-visible lively 68x68 mascot orb
        self.orb = _MascotOrbWidget(self)
        self.orb.setToolTip("点一下展开/收起工具条；按住可朝任意方向拖动")
        root_row.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignTop)

        # 2) Sleek glassmorphic drawer (zero overlap, smooth fade-in)
        self.drawer = QFrame(self)
        self.drawer.setObjectName("miniDrawer")
        self.drawer.setStyleSheet(
            """
            QFrame#miniDrawer {
                background-color: rgba(13, 18, 30, 242);
                border: 1px solid rgba(125, 211, 252, 62);
                border-radius: 16px;
            }
            QFrame#divider {
                background-color: rgba(148, 163, 184, 34);
                max-height: 1px;
                min-height: 1px;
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
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#taskTitle {
                color: #7dd3fc;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }
            QLabel#currentStep {
                color: #f8fafc;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 500;
            }
            QLineEdit#quickInput {
                background-color: rgba(30, 41, 59, 220);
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

        # Opacity fade-in animation for drawer
        self._drawer_opacity = QGraphicsOpacityEffect(self.drawer)
        self._drawer_opacity.setOpacity(1.0)
        self.drawer.setGraphicsEffect(self._drawer_opacity)
        self._fade_anim = QPropertyAnimation(self._drawer_opacity, b"opacity", self)
        self._fade_anim.setDuration(170)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        drawer_vbox = QVBoxLayout(self.drawer)
        drawer_vbox.setContentsMargins(12, 9, 12, 9)
        drawer_vbox.setSpacing(7)

        # Top toolbar row: dot + flexible elided status label + 4 fixed 28x28 circular buttons
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)

        self._status_dot = QLabel("")
        self._status_dot.setObjectName("statusDot")
        btn_row.addWidget(self._status_dot)

        self.status_label = QLabel("待机")
        self.status_label.setObjectName("statusPill")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status_label.setMinimumWidth(68)
        btn_row.addWidget(self.status_label, 1)

        self.mic_btn = QPushButton("🎙")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦")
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
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        btn_row.addWidget(self.stop_btn)

        self.console_btn = QPushButton("⚙")
        self.console_btn.setToolTip("打开或隐藏主控台设置")
        self.console_btn.clicked.connect(self.toggle_console_clicked.emit)
        btn_row.addWidget(self.console_btn)

        drawer_vbox.addLayout(btn_row)

        # Cleanly separated live caption / task board area
        self.task_panel = QWidget(self.drawer)
        tp_vbox = QVBoxLayout(self.task_panel)
        tp_vbox.setContentsMargins(0, 0, 0, 0)
        tp_vbox.setSpacing(4)

        divider = QFrame(self.task_panel)
        divider.setObjectName("divider")
        tp_vbox.addWidget(divider)

        self.task_title_label = QLabel("")
        self.task_title_label.setObjectName("taskTitle")
        self.task_title_label.setWordWrap(True)
        tp_vbox.addWidget(self.task_title_label)

        self.current_step_label = QLabel("")
        self.current_step_label.setObjectName("currentStep")
        self.current_step_label.setWordWrap(True)
        tp_vbox.addWidget(self.current_step_label)

        self.task_panel.hide()
        drawer_vbox.addWidget(self.task_panel)

        # Quick text command input
        self.quick_input = QLineEdit(self.drawer)
        self.quick_input.setObjectName("quickInput")
        self.quick_input.setPlaceholderText("输入命令回车执行...")
        self.quick_input.returnPressed.connect(self._submit_quick_command)
        self.quick_input.hide()
        drawer_vbox.addWidget(self.quick_input)

        self.drawer.setFixedWidth(280)
        self.drawer.hide()
        root_row.addWidget(self.drawer, 0, Qt.AlignmentFlag.AlignTop)

        self.setMaximumWidth(358)
        self._fit_size()

    def _fit_size(self) -> None:
        self.drawer.adjustSize()
        self.adjustSize()

    def _show_drawer_smooth(self) -> None:
        was_hidden = not self.drawer.isVisible()
        self.drawer.show()
        self._fit_size()
        if was_hidden:
            self._fade_anim.stop()
            self._drawer_opacity.setOpacity(0.0)
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()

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
            self._pinned_open = False
            self.quick_input.hide()
            self.input_toggle_btn.blockSignals(True)
            self.input_toggle_btn.setChecked(False)
            self.input_toggle_btn.blockSignals(False)
            self.drawer.hide()
            self._fit_size()
        else:
            self._pinned_open = True
            self._show_drawer_smooth()

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.orb.set_state(active=False, listening=checked)
        self._set_dot_color("#10b981" if checked else "#38bdf8")
        self.mic_toggled.emit(checked)

    def _on_quick_input_toggled(self, checked: bool) -> None:
        self.orb.wake_up()
        self.quick_input.setVisible(checked)
        if checked:
            self._pinned_open = True
            self._show_drawer_smooth()
            self.quick_input.setFocus()
        else:
            self._fit_size()

    def _submit_quick_command(self) -> None:
        text = self.quick_input.text().strip()
        if not text:
            return
        self.quick_input.clear()
        self.quick_input.hide()
        self.input_toggle_btn.blockSignals(True)
        self.input_toggle_btn.setChecked(False)
        self.input_toggle_btn.blockSignals(False)
        self.quick_command_submitted.emit(text)

    def set_audio_level(self, level: float) -> None:
        self.orb.set_state(active=False, listening=True, level=level)

    def show_recognizing_text(self, text: str) -> None:
        self._auto_collapse_timer.stop()
        self._set_dot_color("#10b981")
        self.status_label.setText("聆听中")
        self.task_title_label.setText("实时语音识别")
        self.current_step_label.setText(text)
        self.task_panel.show()
        self._show_drawer_smooth()
        self._auto_collapse_timer.start(8000)

    def start_task_board(self, instruction: str) -> None:
        self._auto_collapse_timer.stop()
        self._step_history.clear()
        self._set_dot_color("#818cf8")
        self.status_label.setText("执行中")
        short_cmd = instruction if len(instruction) <= 30 else instruction[:30] + "…"
        self.task_title_label.setText(f"指令：{short_cmd}")
        self.current_step_label.setText("正在看屏分析...")
        self.task_panel.show()
        self._show_drawer_smooth()

    def update_task_step(self, step_text: str, step_num: int = 0) -> None:
        self._auto_collapse_timer.stop()
        self._set_dot_color("#818cf8")
        self.status_label.setText(f"第 {step_num} 步" if step_num > 0 else "执行中")
        if not self.task_panel.isVisible():
            self.task_panel.show()
        prefix = f"[{step_num}] " if step_num > 0 else ""
        self.current_step_label.setText(f"{prefix}{step_text}")
        self._show_drawer_smooth()

    def finish_task_board(self, status: str, message: str) -> None:
        is_ok = status == "done"
        icon = "✓" if is_ok else "■"
        self._set_dot_color("#10b981" if is_ok else "#f87171")
        self.orb.set_state(active=False, listening=self.mic_btn.isChecked(), error=(not is_ok))
        self.status_label.setText("已完成" if is_ok else "已停止")
        self.current_step_label.setText(f"{icon} {message}")
        self.task_panel.show()
        self._show_drawer_smooth()
        self._auto_collapse_timer.start(3000)

    def collapse_task_panel(self) -> None:
        self.task_panel.hide()
        self._set_dot_color("#10b981" if self.mic_btn.isChecked() else "#38bdf8")
        self.status_label.setText("聆听中" if self.mic_btn.isChecked() else "待机")
        if not self._pinned_open and not self.quick_input.isVisible():
            self.drawer.hide()
        self._fit_size()

    def set_running_state(self, running: bool, text: str = "") -> None:
        self.orb.set_state(active=running, listening=self.mic_btn.isChecked())
        self._set_dot_color("#818cf8" if running else ("#10b981" if self.mic_btn.isChecked() else "#38bdf8"))
        # Keep top toolbar label concise so it NEVER crowds buttons
        short = text or ("执行中" if running else ("聆听中" if self.mic_btn.isChecked() else "待机"))
        if len(short) > 8:
            short = short[:7] + "…"
        self.status_label.setText(short)
        self.status_label.setToolTip(text or short)

    def set_mic_state(self, enabled: bool, checked: bool = False) -> None:
        self.mic_btn.setEnabled(enabled)
        self.mic_btn.blockSignals(True)
        self.mic_btn.setChecked(checked)
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_btn.blockSignals(False)
        self._set_dot_color("#10b981" if checked else "#38bdf8")
        self.orb.set_state(active=False, listening=checked)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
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
        if event.button() == Qt.MouseButton.LeftButton:
            if self._dragged:
                self.orb.set_drag_motion(False)
            elif self.orb.geometry().contains(event.position().toPoint()):
                self._toggle_drawer()
        self._drag_offset = None
        self._press_global = None
        self._last_drag_pos = None
        self._dragged = False
        super().mouseReleaseEvent(event)
