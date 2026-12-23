"""Skydive-style compact dynamic voice pill bar with live animated audio waveform."""

from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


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
    """Skydive-style sleek top-most floating voice capsule."""

    toggle_console_clicked = pyqtSignal()
    mic_toggled = pyqtSignal(bool)
    stop_clicked = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(None)
        self._drag_offset: QPoint | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        container = QFrame(self)
        container.setObjectName("skydivePill")
        container.setStyleSheet(
            """
            QFrame#skydivePill {
                background-color: rgba(12, 16, 26, 238);
                border: 1.5px solid rgba(0, 229, 255, 160);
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
                background-color: rgba(0, 196, 140, 220);
                border: none;
                color: #08121a;
            }
            QPushButton#stopBtn {
                background-color: rgba(230, 57, 70, 220);
                border: none;
                color: #ffffff;
            }
            QPushButton#stopBtn:hover {
                background-color: rgba(248, 72, 85, 245);
            }
            """
        )

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(container)

        row = QHBoxLayout(container)
        row.setContentsMargins(14, 7, 10, 7)
        row.setSpacing(8)

        self.wave = _VoiceWaveWidget(container)
        self.wave.setToolTip("实时语音波形指示器")
        row.addWidget(self.wave)

        self.status_label = QLabel("待机 · 点麦说话")
        self.status_label.setFixedWidth(112)
        self.status_label.setToolTip("当前状态（按住胶囊可拖动位置）")
        row.addWidget(self.status_label)

        self.mic_btn = QPushButton("🎙")
        self.mic_btn.setObjectName("micBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦：待机时点一下直接接通实时语音通话")
        self.mic_btn.toggled.connect(self._on_mic)
        row.addWidget(self.mic_btn)

        self.stop_btn = QPushButton("■")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setToolTip("立即急停当前任务并挂断语音通话（也可双击 Esc）")
        self.stop_btn.clicked.connect(self.stop_clicked.emit)
        row.addWidget(self.stop_btn)

        self.console_btn = QPushButton("⚙")
        self.console_btn.setToolTip("显示或隐藏主控台设置面板")
        self.console_btn.clicked.connect(self.toggle_console_clicked.emit)
        row.addWidget(self.console_btn)

        self.setFixedHeight(44)
        self.setMaximumWidth(320)
        self.adjustSize()

    def _on_mic(self, checked: bool) -> None:
        self.mic_btn.setText("🔊" if checked else "🎙")
        self.mic_toggled.emit(checked)

    def set_audio_level(self, level: float) -> None:
        self.wave.set_state(True, level)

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
