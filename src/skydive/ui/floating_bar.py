"""Skydive-style dynamic voice capsule with an expandable live execution status panel."""

from __future__ import annotations

import ctypes
import math

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class _VoiceWaveWidget(QWidget):
    """5-bar animated voice activity waveform indicator."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(36, 22)
        self._active = False
        self._level = 0.0
        self._phase = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(55)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, active: bool, level: float | None = None) -> None:
        self._active = active
        if level is not None:
            self._level = max(0.0, min(1.0, float(level)))

    def _tick(self) -> None:
        self._phase += 0.28 if self._active else 0.08
        if not self._active:
            self._level *= 0.85
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)

        bar_count = 5
        bar_w = 4
        gap = 3
        total_w = bar_count * bar_w + (bar_count - 1) * gap
        start_x = (self.width() - total_w) // 2
        cy = self.height() / 2.0

        color = QColor("#00e5ff") if self._active else QColor("#38d39f")
        painter.setBrush(color)

        for i in range(bar_count):
            wave = 0.5 + 0.5 * math.sin(self._phase + i * 0.9)
            if self._active:
                amp = 4.0 + (12.0 * max(0.22, self._level)) * (0.45 + 0.55 * wave)
            else:
                amp = 4.0 + 3.0 * wave
            h = max(4.0, min(float(self.height() - 2), amp))
            x = start_x + i * (bar_w + gap)
            y = cy - h / 2.0
            painter.drawRoundedRect(int(x), int(y), bar_w, int(h), 2, 2)


class FloatingControlBar(QWidget):
    """Skydive-style top-most voice capsule that expands a prominent task board while acting."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()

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
        outer.setSpacing(6)

        # 1) Top compact voice capsule
        capsule = QFrame(self)
        capsule.setObjectName("skydivePill")
        capsule.setStyleSheet(
            """
            QFrame#skydivePill {
                background-color: rgba(12, 16, 26, 240);
                border: 1.5px solid rgba(0, 229, 255, 165);
                border-radius: 22px;
            }
            QLabel {
                color: #eaf6ff;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 18);
                color: #eaf6ff;
                border: 1px solid rgba(255, 255, 255, 32);
                border-radius: 14px;
                min-width: 28px;
                min-height: 28px;
                max-height: 28px;
                padding: 0 8px;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(0, 229, 255, 65);
                border-color: rgba(0, 229, 255, 200);
            }
            QPushButton#micBtn:checked {
                background-color: rgba(0, 196, 140, 225);
                border: none;
                color: #08121a;
            }
            QPushButton#stopBtn {
                background-color: rgba(230, 57, 70, 225);
                border: none;
                color: #ffffff;
            }
            QPushButton#stopBtn:hover {
                background-color: rgba(248, 72, 85, 245);
            }
            """
        )

        row = QHBoxLayout(capsule)
        row.setContentsMargins(14, 7, 10, 7)
        row.setSpacing(8)

        self.wave = _VoiceWaveWidget(capsule)
        self.wave.setToolTip("实时语音波形指示器")
        row.addWidget(self.wave)

        self.status_label = QLabel("待机 · 点麦说话")
        self.status_label.setFixedWidth(136)
        self.status_label.setToolTip("当前状态（按住胶囊可拖动位置）")
        row.addWidget(self.status_label)

        self.mic_btn = QPushButton("🎙")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦")
        self.mic_btn.toggled.connect(self._on_mic)
        row.addWidget(self.mic_btn)

        self.stop_btn = QPushButton("■")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("立即急停当前任务（也可喊“停止”或双击 Esc）")
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        row.addWidget(self.stop_btn)

        self.console_btn = QPushButton("⚙")
        self.console_btn.setToolTip("显示或隐藏主控台设置面板")
        self.console_btn.clicked.connect(self.toggle_console_clicked.emit)
        row.addWidget(self.console_btn)

        capsule.setFixedHeight(44)
        outer.addWidget(capsule)

        # 2) Expandable prominent live task progress card (auto-shows during task execution)
        self.task_panel = QFrame(self)
        self.task_panel.setObjectName("taskBoard")
        self.task_panel.setStyleSheet(
            """
            QFrame#taskBoard {
                background-color: rgba(11, 17, 29, 236);
                border: 1.5px solid rgba(0, 212, 255, 145);
                border-radius: 14px;
            }
            QLabel#taskTitle {
                color: #7ee8ff;
                font-family: "Microsoft YaHei UI";
                font-size: 12px;
                font-weight: 700;
            }
            QLabel#currentStep {
                color: #ffffff;
                font-family: "Microsoft YaHei UI";
                font-size: 13px;
                font-weight: 700;
            }
            QLabel#historySteps {
                color: #9cb3ce;
                font-family: "Microsoft YaHei UI";
                font-size: 11px;
            }
            """
        )
        board_layout = QVBoxLayout(self.task_panel)
        board_layout.setContentsMargins(14, 10, 14, 10)
        board_layout.setSpacing(5)

        self.task_title_label = QLabel("指令：等待任务")
        self.task_title_label.setObjectName("taskTitle")
        self.task_title_label.setWordWrap(True)
        board_layout.addWidget(self.task_title_label)

        self.current_step_label = QLabel("● 准备就绪")
        self.current_step_label.setObjectName("currentStep")
        self.current_step_label.setWordWrap(True)
        board_layout.addWidget(self.current_step_label)

        self.history_label = QLabel("")
        self.history_label.setObjectName("historySteps")
        self.history_label.setWordWrap(True)
        board_layout.addWidget(self.history_label)

        self.task_panel.hide()
        outer.addWidget(self.task_panel)

        self.setFixedWidth(360)
        self.adjustSize()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Hide the floating bar from screen captures (WDA_EXCLUDEFROMCAPTURE = 0x11)
        # so the AI never mistakes the red stop button for an app's close button.
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
        except Exception:
            pass

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_toggled.emit(checked)

    def set_audio_level(self, level: float) -> None:
        self.wave.set_state(True, level)

    def show_recognizing_text(self, text: str) -> None:
        """Immediately show live speech-to-text recognition feedback with 8s auto-collapse guard."""
        self._auto_collapse_timer.stop()
        self.task_title_label.setText("正在识别文字")
        self.current_step_label.setText(f"● {text}")
        self.history_label.hide()
        self.task_panel.show()
        self.adjustSize()
        self._auto_collapse_timer.start(8000)

    def start_task_board(self, instruction: str) -> None:
        """Expand the prominent live progress panel for the active command."""
        self._auto_collapse_timer.stop()
        self._step_history.clear()
        short_cmd = instruction if len(instruction) <= 44 else instruction[:44] + "…"
        self.task_title_label.setText(f"正在执行：{short_cmd}")
        self.current_step_label.setText("● 正在看屏分析并规划第一步...")
        self.history_label.setText("")
        self.history_label.hide()
        self.task_panel.show()
        self.adjustSize()

    def update_task_step(self, step_text: str, step_num: int = 0) -> None:
        """Update the live prominent step indicator and recent completed steps."""
        self._auto_collapse_timer.stop()
        if not self.task_panel.isVisible():
            self.task_panel.show()
        prefix = f"第 {step_num} 步 · " if step_num > 0 else ""
        display = f"● {prefix}{step_text}"
        self.current_step_label.setText(display)
        if step_text and (not self._step_history or self._step_history[-1] != step_text):
            self._step_history.append(step_text)
        if len(self._step_history) > 1:
            recent = self._step_history[-4:-1]
            self.history_label.setText("\n".join(f"✓ {item}" for item in recent))
            self.history_label.show()
        self.adjustSize()

    def finish_task_board(self, status: str, message: str) -> None:
        """Show completion summary briefly, then auto-collapse back to the compact pill."""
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
        full = text or ("实时聆听中" if running else "待机 · 点麦说话")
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
