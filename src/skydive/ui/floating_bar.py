"""Compact 54x54 cartoon AI mascot floating orb with auto-collapsing mini HUD drawer.

- Idle footprint: only a cute 54x54 animated cartoon robot-orb (blinks naturally,
  glows when listening/acting, draggable anywhere on screen).
- Click the mascot to toggle compact controls (mic, quick text input, stop, settings).
- Automatically pops out a sleek minimal caption bubble while recognizing speech or
  executing steps, then collapses cleanly back to the 54x54 orb when done.
- Excluded from screen capture (WDA_EXCLUDEFROMCAPTURE) so AI never clicks it.
"""

from __future__ import annotations

import ctypes
import math

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class _MascotOrbWidget(QWidget):
    """Cute 54x54 vector-drawn AI mascot orb with natural blinking & audio glow."""

    clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(54, 54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._active = False
        self._listening = False
        self._level = 0.0
        self._phase = 0.0
        self._blink_counter = 0
        self._blinking = False

        self._timer = QTimer(self)
        self._timer.setInterval(65)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, *, active: bool, listening: bool | None = None, level: float | None = None) -> None:
        self._active = active
        if listening is not None:
            self._listening = listening
        if level is not None:
            self._level = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        self._phase += 0.22 if self._active else 0.07
        if not self._active:
            self._level *= 0.85
        self._blink_counter += 1
        # Natural blink every ~3.6 seconds
        cycle = self._blink_counter % 56
        self._blinking = cycle in (53, 54)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = 27.0, 27.0

        # 1) Soft outer aura ring (reacts gently to voice level)
        aura_color = QColor("#38bdf8") if self._active else (QColor("#10b981") if self._listening else QColor("#64748b"))
        pulse = 0.5 + 0.5 * math.sin(self._phase)
        ring_r = 23.0 + (2.4 * max(self._level, pulse * 0.5) if (self._active or self._listening) else 0.6 * pulse)
        aura_pen = QPen(QColor(aura_color.red(), aura_color.green(), aura_color.blue(), 195), 2.2)
        p.setPen(aura_pen)
        p.setBrush(QColor(aura_color.red(), aura_color.green(), aura_color.blue(), 26))
        p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        # 2) Little side headset earcups
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(aura_color)
        p.drawRoundedRect(QRectF(3.5, 20.5, 5.5, 13.0), 2.5, 2.5)
        p.drawRoundedRect(QRectF(45.0, 20.5, 5.5, 13.0), 2.5, 2.5)

        # 3) Main glossy dark-navy spherical body
        grad = QRadialGradient(QPointF(21.0, 19.0), 24.0)
        grad.setColorAt(0.0, QColor("#25324a"))
        grad.setColorAt(0.65, QColor("#111827"))
        grad.setColorAt(1.0, QColor("#090d16"))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 255, 255, 38), 1.0))
        p.drawEllipse(QPointF(cx, cy), 20.0, 20.0)

        # 4) Cute inner face visor
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0a101d"))
        p.drawRoundedRect(QRectF(12.5, 16.5, 29.0, 18.0), 8.5, 8.5)

        # 5) Expressive glowing eyes (blink naturally; bounce slightly when talking)
        eye_color = QColor("#38bdf8") if self._active else QColor("#34d399")
        p.setBrush(eye_color)
        eye_y = 24.5 - (1.2 * self._level if self._active else 0.0)
        if self._blinking:
            p.setPen(QPen(eye_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(17.5, eye_y), QPointF(22.5, eye_y))
            p.drawLine(QPointF(31.5, eye_y), QPointF(36.5, eye_y))
        else:
            p.drawEllipse(QPointF(20.0, eye_y), 3.1, 3.6)
            p.drawEllipse(QPointF(34.0, eye_y), 3.1, 3.6)
            # Tiny specular sparkle in eyes
            p.setBrush(QColor(255, 255, 255, 215))
            p.drawEllipse(QPointF(21.0, eye_y - 1.2), 1.0, 1.0)
            p.drawEllipse(QPointF(35.0, eye_y - 1.2), 1.0, 1.0)

        # 6) Subtle cute smile
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), 190), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(23.2, 26.5, 7.6, 4.5), 200 * 16, 140 * 16)


class FloatingControlBar(QWidget):
    """54x54 cartoon AI mascot orb with a compact expandable HUD drawer."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()
    quick_command_submitted = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self._drag_offset: QPoint | None = None
        self._press_global: QPoint | None = None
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

        # 1) Always-visible 54x54 cartoon mascot orb
        self.orb = _MascotOrbWidget(self)
        self.orb.setToolTip("点一下展开/收起工具条；按住可拖动位置")
        root_row.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignTop)

        # 2) Compact collapsible drawer next to the mascot (hidden when idle!)
        self.drawer = QFrame(self)
        self.drawer.setObjectName("miniDrawer")
        self.drawer.setStyleSheet(
            """
            QFrame#miniDrawer {
                background-color: rgba(15, 19, 28, 238);
                border: 1px solid rgba(148, 163, 184, 72);
                border-radius: 16px;
            }
            QLabel#statusPill {
                color: #f1f5f9;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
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
                font-weight: 600;
            }
            QLineEdit#quickInput {
                background-color: rgba(30, 41, 59, 210);
                color: #f8fafc;
                border: 1px solid rgba(148, 163, 184, 55);
                border-radius: 9px;
                padding: 4px 8px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
            }
            QLineEdit#quickInput:focus {
                border-color: rgba(56, 189, 248, 200);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 14);
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 22);
                border-radius: 12px;
                min-width: 24px;
                min-height: 24px;
                max-height: 24px;
                padding: 0 6px;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(56, 189, 248, 55);
                border-color: rgba(56, 189, 248, 160);
            }
            QPushButton#micBtn:checked {
                background-color: rgba(16, 185, 129, 230);
                border: none;
                color: #06281e;
            }
            QPushButton#stopBtn {
                background-color: rgba(239, 68, 68, 220);
                border: none;
                color: #ffffff;
            }
            QPushButton#stopBtn:hover {
                background-color: rgba(248, 113, 113, 245);
            }
            """
        )
        drawer_vbox = QVBoxLayout(self.drawer)
        drawer_vbox.setContentsMargins(10, 7, 10, 7)
        drawer_vbox.setSpacing(5)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(5)

        self.status_label = QLabel("待机")
        self.status_label.setObjectName("statusPill")
        self.status_label.setFixedWidth(104)
        btn_row.addWidget(self.status_label)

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

        self.task_panel = QWidget(self.drawer)
        tp_vbox = QVBoxLayout(self.task_panel)
        tp_vbox.setContentsMargins(0, 2, 0, 0)
        tp_vbox.setSpacing(2)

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

        self.quick_input = QLineEdit(self.drawer)
        self.quick_input.setObjectName("quickInput")
        self.quick_input.setPlaceholderText("输入命令回车执行...")
        self.quick_input.returnPressed.connect(self._submit_quick_command)
        self.quick_input.hide()
        drawer_vbox.addWidget(self.quick_input)

        self.drawer.setFixedWidth(258)
        self.drawer.hide()
        root_row.addWidget(self.drawer, 0, Qt.AlignmentFlag.AlignTop)

        self.setMaximumWidth(324)
        self._fit_size()

    def _fit_size(self) -> None:
        self.drawer.adjustSize()
        self.adjustSize()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
        except Exception:
            pass

    def _toggle_drawer(self) -> None:
        self._pinned_open = not self.drawer.isVisible()
        self.drawer.setVisible(self._pinned_open)
        self._fit_size()

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.orb.set_state(active=False, listening=checked)
        self.mic_toggled.emit(checked)

    def _on_quick_input_toggled(self, checked: bool) -> None:
        self.quick_input.setVisible(checked)
        if checked:
            self.drawer.show()
            self._pinned_open = True
            self.quick_input.setFocus()
        self._fit_size()

    def _submit_quick_command(self) -> None:
        text = self.quick_input.text().strip()
        if not text:
            return
        self.quick_input.clear()
        self.quick_command_submitted.emit(text)

    def set_audio_level(self, level: float) -> None:
        self.orb.set_state(active=True, listening=True, level=level)

    def show_recognizing_text(self, text: str) -> None:
        self._auto_collapse_timer.stop()
        self.drawer.show()
        self.task_title_label.setText("正在识别文字")
        self.current_step_label.setText(text)
        self.task_panel.show()
        self._fit_size()
        self._auto_collapse_timer.start(8000)

    def start_task_board(self, instruction: str) -> None:
        self._auto_collapse_timer.stop()
        self._step_history.clear()
        self.drawer.show()
        short_cmd = instruction if len(instruction) <= 32 else instruction[:32] + "…"
        self.task_title_label.setText(f"指令：{short_cmd}")
        self.current_step_label.setText("正在看屏分析...")
        self.task_panel.show()
        self._fit_size()

    def update_task_step(self, step_text: str, step_num: int = 0) -> None:
        self._auto_collapse_timer.stop()
        self.drawer.show()
        if not self.task_panel.isVisible():
            self.task_panel.show()
        prefix = f"[{step_num}] " if step_num > 0 else ""
        self.current_step_label.setText(f"{prefix}{step_text}")
        self._fit_size()

    def finish_task_board(self, status: str, message: str) -> None:
        icon = "✓" if status == "done" else "■"
        self.drawer.show()
        self.current_step_label.setText(f"{icon} {message}")
        self.task_panel.show()
        self._fit_size()
        self._auto_collapse_timer.start(3000)

    def collapse_task_panel(self) -> None:
        self.task_panel.hide()
        if not self._pinned_open and not self.quick_input.isVisible():
            self.drawer.hide()
        self._fit_size()

    def set_running_state(self, running: bool, text: str = "") -> None:
        self.orb.set_state(active=running, listening=self.mic_btn.isChecked())
        full = text or ("请说话" if running else "待机")
        elided = self.status_label.fontMetrics().elidedText(
            full, Qt.TextElideMode.ElideRight, self.status_label.width()
        )
        self.status_label.setText(elided)
        self.status_label.setToolTip(full)

    def set_mic_state(self, enabled: bool, checked: bool = False) -> None:
        self.mic_btn.setEnabled(enabled)
        self.mic_btn.blockSignals(True)
        self.mic_btn.setChecked(checked)
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_btn.blockSignals(False)
        self.orb.set_state(active=False, listening=checked)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            self._press_global = gp
            self._drag_offset = gp - self.frameGeometry().topLeft()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            if self._press_global is not None and (gp - self._press_global).manhattanLength() > 6:
                self._dragged = True
            if self._dragged:
                self.move(gp - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and not self._dragged:
            # Clicking on the mascot orb toggles the compact side drawer.
            if self.orb.geometry().contains(event.position().toPoint()):
                self._toggle_drawer()
        self._drag_offset = None
        self._press_global = None
        self._dragged = False
        super().mouseReleaseEvent(event)
