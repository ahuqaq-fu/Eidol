"""Skydive-style unified lightweight floating HUD with live caption ticker & quick input.

- Single sleek dark glass card (no split dual boxes), zero heavy animations.
- Excluded from screen captures (WDA_EXCLUDEFROMCAPTURE) so AI never clicks it by mistake.
- Supports quick inline text command input right inside the floating HUD.
"""

from __future__ import annotations

import ctypes
import math

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class _VoiceWaveWidget(QWidget):
    """Lightweight 5-bar voice activity indicator."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 20)
        self._active = False
        self._level = 0.0
        self._phase = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(65)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, active: bool, level: float | None = None) -> None:
        self._active = active
        if level is not None:
            self._level = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        self._phase += 0.26 if self._active else 0.06
        if not self._active:
            self._level *= 0.85
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        bar_count = 5
        bar_w = 3
        gap = 3
        total_w = bar_count * bar_w + (bar_count - 1) * gap
        start_x = (self.width() - total_w) // 2
        cy = self.height() / 2.0

        color = QColor("#38bdf8") if self._active else QColor("#34d399")
        painter.setBrush(color)

        for i in range(bar_count):
            wave = 0.5 + 0.5 * math.sin(self._phase + i * 0.85)
            if self._active:
                amp = 4.0 + (11.0 * max(0.2, self._level)) * (0.45 + 0.55 * wave)
            else:
                amp = 3.5 + 2.5 * wave
            h = max(3.5, min(float(self.height() - 2), amp))
            x = start_x + i * (bar_w + gap)
            y = cy - h / 2.0
            painter.drawRoundedRect(int(x), int(y), bar_w, int(h), 1.5, 1.5)


class FloatingControlBar(QWidget):
    """Unified Skydive-inspired floating HUD (top-center, capture-invisible)."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()
    quick_command_submitted = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__(None)
        self._drag_offset: QPoint | None = None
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

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Single unified sleek glass container
        self.card = QFrame(self)
        self.card.setObjectName("hudCard")
        self.card.setStyleSheet(
            """
            QFrame#hudCard {
                background-color: rgba(15, 19, 28, 240);
                border: 1px solid rgba(148, 163, 184, 75);
                border-radius: 18px;
            }
            QLabel#statusPill {
                color: #f1f5f9;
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
                font-weight: 600;
            }
            QLabel#historySteps {
                color: #94a3b8;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
            }
            QFrame#divider {
                background-color: rgba(148, 163, 184, 42);
                max-height: 1px;
                min-height: 1px;
            }
            QLineEdit#quickInput {
                background-color: rgba(30, 41, 59, 200);
                color: #f8fafc;
                border: 1px solid rgba(148, 163, 184, 55);
                border-radius: 10px;
                padding: 4px 10px;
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
                border-radius: 13px;
                min-width: 26px;
                min-height: 26px;
                max-height: 26px;
                padding: 0 7px;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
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
        outer.addWidget(self.card)

        card_vbox = QVBoxLayout(self.card)
        card_vbox.setContentsMargins(12, 7, 10, 7)
        card_vbox.setSpacing(6)

        # Row 1: Unified top HUD bar
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(7)

        self.wave = _VoiceWaveWidget(self.card)
        self.wave.setToolTip("实时语音波形")
        top_row.addWidget(self.wave)

        self.status_label = QLabel("待机 · 点麦说话")
        self.status_label.setObjectName("statusPill")
        self.status_label.setFixedWidth(158)
        self.status_label.setToolTip("按住浮窗可拖动位置")
        top_row.addWidget(self.status_label)

        self.mic_btn = QPushButton("🎙")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦")
        self.mic_btn.toggled.connect(self._on_mic)
        top_row.addWidget(self.mic_btn)

        self.input_toggle_btn = QPushButton("⌨")
        self.input_toggle_btn.setCheckable(True)
        self.input_toggle_btn.setToolTip("在浮窗内快捷打字发命令")
        self.input_toggle_btn.toggled.connect(self._on_quick_input_toggled)
        top_row.addWidget(self.input_toggle_btn)

        self.stop_btn = QPushButton("■")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("立即急停当前任务（也可喊“停止”或双击 Esc）")
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        top_row.addWidget(self.stop_btn)

        self.console_btn = QPushButton("⚙")
        self.console_btn.setToolTip("打开或隐藏主控台设置")
        self.console_btn.clicked.connect(self.toggle_console_clicked.emit)
        top_row.addWidget(self.console_btn)

        card_vbox.addLayout(top_row)

        # Row 2 (integrated): Live feedback & step drawer inside the same unified card
        self.task_panel = QWidget(self.card)
        drawer_layout = QVBoxLayout(self.task_panel)
        drawer_layout.setContentsMargins(2, 2, 2, 2)
        drawer_layout.setSpacing(4)

        divider = QFrame(self.task_panel)
        divider.setObjectName("divider")
        drawer_layout.addWidget(divider)

        self.task_title_label = QLabel("")
        self.task_title_label.setObjectName("taskTitle")
        self.task_title_label.setWordWrap(True)
        drawer_layout.addWidget(self.task_title_label)

        self.current_step_label = QLabel("")
        self.current_step_label.setObjectName("currentStep")
        self.current_step_label.setWordWrap(True)
        drawer_layout.addWidget(self.current_step_label)

        self.history_label = QLabel("")
        self.history_label.setObjectName("historySteps")
        self.history_label.setWordWrap(True)
        drawer_layout.addWidget(self.history_label)

        self.task_panel.hide()
        card_vbox.addWidget(self.task_panel)

        # Row 3 (optional inline quick text command box)
        self.quick_input = QLineEdit(self.card)
        self.quick_input.setObjectName("quickInput")
        self.quick_input.setPlaceholderText("直接输入命令回车执行...")
        self.quick_input.returnPressed.connect(self._submit_quick_command)
        self.quick_input.hide()
        card_vbox.addWidget(self.quick_input)

        self.setFixedWidth(360)
        self.adjustSize()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Hide the floating HUD from screen captures (WDA_EXCLUDEFROMCAPTURE = 0x11)
        # so the AI never mistakes the stop button for another app's close button.
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
        except Exception:
            pass

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_toggled.emit(checked)

    def _on_quick_input_toggled(self, checked: bool) -> None:
        self.quick_input.setVisible(checked)
        if checked:
            self.quick_input.setFocus()
        self.adjustSize()

    def _submit_quick_command(self) -> None:
        text = self.quick_input.text().strip()
        if not text:
            return
        self.quick_input.clear()
        self.quick_command_submitted.emit(text)

    def set_audio_level(self, level: float) -> None:
        self.wave.set_state(True, level)

    def show_recognizing_text(self, text: str) -> None:
        """Immediately show live speech-to-text recognition feedback with 8s auto-collapse guard."""
        self._auto_collapse_timer.stop()
        self.task_title_label.setText("正在识别文字")
        self.current_step_label.setText(text)
        self.history_label.hide()
        self.task_panel.show()
        self.adjustSize()
        self._auto_collapse_timer.start(8000)

    def start_task_board(self, instruction: str) -> None:
        self._auto_collapse_timer.stop()
        self._step_history.clear()
        short_cmd = instruction if len(instruction) <= 44 else instruction[:44] + "…"
        self.task_title_label.setText(f"指令：{short_cmd}")
        self.current_step_label.setText("正在看屏分析...")
        self.history_label.setText("")
        self.history_label.hide()
        self.task_panel.show()
        self.adjustSize()

    def update_task_step(self, step_text: str, step_num: int = 0) -> None:
        self._auto_collapse_timer.stop()
        if not self.task_panel.isVisible():
            self.task_panel.show()
        prefix = f"[{step_num}] " if step_num > 0 else ""
        self.current_step_label.setText(f"{prefix}{step_text}")
        if step_text and (not self._step_history or self._step_history[-1] != step_text):
            self._step_history.append(step_text)
        if len(self._step_history) > 1:
            recent = self._step_history[-3:-1]
            self.history_label.setText("\n".join(f"✓ {item}" for item in recent))
            self.history_label.show()
        self.adjustSize()

    def finish_task_board(self, status: str, message: str) -> None:
        icon = "✓" if status == "done" else "■"
        self.current_step_label.setText(f"{icon} {message}")
        self.task_panel.show()
        self.adjustSize()
        self._auto_collapse_timer.start(3500)

    def collapse_task_panel(self) -> None:
        self.task_panel.hide()
        self.adjustSize()

    def set_running_state(self, running: bool, text: str = "") -> None:
        self.wave.set_state(running)
        full = text or ("待命 · 请说话" if running else "待机 · 点麦说话")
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

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
