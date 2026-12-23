"""SkydiveLocal desktop console with dark theme, floating control bar, and system tray."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from skydive.adapters.live_transcribe import StreamingTranscriber, is_stop_command
from skydive.adapters.router import create_step_adapter
from skydive.core.audio import VoiceCommandListener
from skydive.core.config import (
    AppConfig,
    DEFAULT_CONFIG_PATH,
    get_secret,
    load_config,
    save_config,
    set_secret,
)
from skydive.core.engine import RunResult, SteppedEngine
from skydive.core.protocol import Action
from skydive.core.safety import BudgetSnapshot
from skydive.pal.factory import create_emergency_stop_hook, create_platform_drivers
from skydive.ui.floating_bar import FloatingControlBar

_DARK_QSS = """
QMainWindow, QDialog {
    background-color: #111622;
    color: #e6eef8;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}
QLabel {
    color: #cfd9e8;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #1a2233;
    color: #f0f6ff;
    border: 1px solid #2b3852;
    border-radius: 6px;
    padding: 5px 8px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #00d2ff;
}
QPushButton {
    background-color: #22304a;
    color: #eef5ff;
    border: 1px solid #35496d;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2c3f61;
    border-color: #00d2ff;
}
QPushButton#primaryBtn {
    background-color: #0088cc;
    border: none;
}
QPushButton#primaryBtn:hover {
    background-color: #00a3e8;
}
QPushButton#stopBtn {
    background-color: #c83349;
    border: none;
}
QPushButton#stopBtn:hover {
    background-color: #e04158;
}
QPushButton:disabled {
    background-color: #1c2333;
    color: #6b768c;
    border-color: #252e42;
}
"""


def build_app_icon() -> QIcon:
    """Create a crisp built-in vector-drawn icon (no external asset files required)."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0f172a"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#00d2ff"))
    p.drawEllipse(16, 16, 32, 32)
    p.setBrush(QColor("#0f172a"))
    p.drawEllipse(24, 24, 16, 16)
    p.end()
    return QIcon(pix)


class _UiSignals(QObject):
    status_updated = pyqtSignal(str, object)
    task_finished = pyqtSignal(object)
    confirm_request = pyqtSignal(object, object, object, object)
    mic_level = pyqtSignal(float)
    utterance_ready = pyqtSignal(bytes)
    speech_started = pyqtSignal()
    speech_ended = pyqtSignal()
    interim_caption = pyqtSignal(str)
    final_transcript = pyqtSignal(str)
    voice_stop_requested = pyqtSignal(str)


class SecretDialog(QDialog):
    """Stores API keys encrypted in OS keyring (never plaintext in config.json)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("加密密钥设置 (系统凭据库)")
        self.setStyleSheet(_DARK_QSS)
        self.resize(440, 180)
        layout = QFormLayout(self)

        self.gemini_edit = QLineEdit()
        self.gemini_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_edit.setPlaceholderText(
            "已配置 (留空保持不变)" if get_secret("GEMINI_API_KEY") else "输入 Gemini API Key"
        )

        self.openai_edit = QLineEdit()
        self.openai_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_edit.setPlaceholderText(
            "已配置 (留空保持不变)" if get_secret("OPENAI_COMPAT_API_KEY") else "输入 OpenAI 兼容 API Key"
        )

        layout.addRow("GEMINI_API_KEY:", self.gemini_edit)
        layout.addRow("OPENAI_COMPAT_API_KEY:", self.openai_edit)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _save_and_accept(self) -> None:
        gkey = self.gemini_edit.text().strip()
        okey = self.openai_edit.text().strip()
        try:
            if gkey:
                set_secret("GEMINI_API_KEY", gkey)
            if okey:
                set_secret("OPENAI_COMPAT_API_KEY", okey)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", f"写入系统凭据库失败：{exc}")
            return
        self.accept()


class MinimalConsoleWindow(QMainWindow):
    """SkydiveLocal desktop console with floating control bar and tray integration."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, enable_tray: bool = True) -> None:
        super().__init__()
        self.config_path = config_path
        self.cfg: AppConfig = load_config(config_path)
        self._engine: SteppedEngine | None = None
        self._voice_listener: VoiceCommandListener | None = None
        self._stream_transcriber: StreamingTranscriber | None = None
        self._worker_thread: threading.Thread | None = None
        self._force_quit = False

        drivers = create_platform_drivers(self.cfg)
        self.capturer = drivers.capturer
        self.executor = drivers.executor
        self.accessibility = drivers.accessibility
        self.overlay = drivers.overlay
        self.floating_bar = FloatingControlBar()
        self.floating_bar.toggle_console_clicked.connect(self._toggle_console_visibility)
        self.floating_bar.mic_toggled.connect(self._on_floating_mic_toggled)
        self.floating_bar.stop_clicked.connect(self._stop_task)
        self.floating_bar.quick_command_submitted.connect(
            lambda cmd: self._launch_brain_task(instruction=cmd, audio_wav=None)
            if not (self._worker_thread and self._worker_thread.is_alive())
            else None
        )

        self._signals = _UiSignals()
        self._signals.status_updated.connect(self._on_status_updated)
        self._signals.task_finished.connect(self._on_task_finished)
        self._signals.confirm_request.connect(self._on_confirm_high_risk)
        self._signals.mic_level.connect(self._on_mic_level)
        self._signals.utterance_ready.connect(self._on_utterance_ready)
        self._signals.speech_started.connect(self._on_speech_started)
        self._signals.speech_ended.connect(self._on_speech_ended)
        self._signals.interim_caption.connect(self._on_interim_caption)
        self._signals.final_transcript.connect(self._on_final_transcript)
        self._signals.voice_stop_requested.connect(self._on_voice_stop_requested)

        self._app_icon = build_app_icon()
        self.setWindowIcon(self._app_icon)
        self.setWindowTitle("SkydiveLocal - 桌面实时操控助手")
        self.setStyleSheet(_DARK_QSS)
        self.resize(720, 500)
        self._build_ui()

        self.tray_icon: QSystemTrayIcon | None = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()

    def _setup_tray(self) -> None:
        tray = QSystemTrayIcon(self._app_icon, self)
        tray.setToolTip("SkydiveLocal - 桌面实时操控助手")
        menu = QMenu()

        act_show = QAction("显示/隐藏主控台", self)
        act_show.triggered.connect(self._toggle_console_visibility)
        menu.addAction(act_show)

        act_bar = QAction("显示/隐藏悬浮条", self)
        act_bar.triggered.connect(self._toggle_floating_bar)
        menu.addAction(act_bar)

        act_stop = QAction("立即急停", self)
        act_stop.triggered.connect(self._stop_task)
        menu.addAction(act_stop)

        menu.addSeparator()
        act_quit = QAction("彻底退出", self)
        act_quit.triggered.connect(self.quit_application)
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._toggle_console_visibility()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        tray.show()
        self.tray_icon = tray

    def _toggle_console_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _toggle_floating_bar(self) -> None:
        if self.floating_bar.isVisible():
            self.floating_bar.hide()
        else:
            self._position_floating_bar()
            self.floating_bar.show()

    def _position_floating_bar(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            # Place top-center so it never covers top-right window close/minimize buttons.
            x = geo.left() + (geo.width() - self.floating_bar.width()) // 2
            y = geo.top() + 12
            self.floating_bar.move(max(geo.left() + 12, x), y)

    def show_with_floating_bar(self) -> None:
        self.show()
        self._position_floating_bar()
        self.floating_bar.show()

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        vbox = QVBoxLayout(root)
        vbox.setContentsMargins(14, 14, 14, 14)
        vbox.setSpacing(10)

        # Row 1: Provider, Mode, Voice trigger, Secret vault & Floating bar toggle
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("模型:"))
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("本机 GPT Plus (Codex CLI 订阅)", "cli_codex")
        self.provider_combo.addItem("本机 Google Pro (Gemini CLI 订阅)", "cli_gemini")
        self.provider_combo.addItem("本机 Antigravity (AGY CLI 订阅)", "cli_agy")
        self.provider_combo.addItem("Gemini 3 Flash (API Key · 推荐)", "gemini_flash")
        self.provider_combo.addItem("Gemini 3.1 Flash Lite (1秒极速)", "gemini_lite")
        self.provider_combo.addItem("GPT/通义千问/豆包 (OpenAI兼容)", "openai_compat")
        self.provider_combo.addItem("本地 Ollama (离线免费)", "ollama")
        pidx = self.provider_combo.findData(self.cfg.active_provider)
        if pidx >= 0:
            self.provider_combo.setCurrentIndex(pidx)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_index_changed)
        self.provider_combo.setToolTip("选择真正的大脑：全部支持语音+看屏直控，不再使用卡顿的 Google Live")
        row1.addWidget(self.provider_combo)

        row1.addWidget(QLabel("模式:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("自动操控 (不画框)", "auto")
        self.mode_combo.addItem("教学指引 (透明画框)", "guide")
        idx = self.mode_combo.findData(self.cfg.mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.setToolTip("自动操控：直接帮你动键鼠；教学指引：只画透明框提示位置不乱点")
        row1.addWidget(self.mode_combo)

        row1.addWidget(QLabel("语音:"))
        self.voice_combo = QComboBox()
        self.voice_combo.addItem("点击/按住开麦", "push_or_toggle")
        self.voice_combo.addItem("持续开麦 VAD", "vad")
        vidx = self.voice_combo.findData(self.cfg.voice.trigger_mode)
        if vidx >= 0:
            self.voice_combo.setCurrentIndex(vidx)
        self.voice_combo.setToolTip("持续开麦 VAD：像打电话一样一直收音；点击开麦：点完再说")
        row1.addWidget(self.voice_combo)

        self.secret_btn = QPushButton("密钥设置")
        self.secret_btn.setToolTip("在 Windows 系统凭据库加密保存 API Key（绝不明文保存）")
        self.secret_btn.clicked.connect(self._open_secret_dialog)
        row1.addWidget(self.secret_btn)

        bar_btn = QPushButton("悬浮条")
        bar_btn.setToolTip("显示或隐藏屏幕顶部的 Skydive 风格动态语音悬浮胶囊")
        bar_btn.clicked.connect(self._toggle_floating_bar)
        row1.addWidget(bar_btn)
        vbox.addLayout(row1)

        # Row 1.5: Provider model & base_url quick edit
        row_provider = QHBoxLayout()
        row_provider.addWidget(QLabel("模型名:"))
        self.model_name_edit = QLineEdit()
        self.model_name_edit.setPlaceholderText("如 gemini-2.5-flash / qwen2.5vl:7b")
        row_provider.addWidget(self.model_name_edit, 1)

        row_provider.addWidget(QLabel("Base URL:"))
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("OpenAI兼容或Ollama地址，Gemini留空")
        row_provider.addWidget(self.base_url_edit, 2)
        vbox.addLayout(row_provider)
        self._on_provider_index_changed(self.provider_combo.currentIndex())

        # Row 1.8: Mic gain & live audio level meter
        row_mic = QHBoxLayout()
        row_mic.addWidget(QLabel("麦增益:"))
        self.gain_spin = QDoubleSpinBox()
        self.gain_spin.setRange(0.5, 6.0)
        self.gain_spin.setSingleStep(0.5)
        self.gain_spin.setDecimals(1)
        self.gain_spin.setSuffix("x")
        self.gain_spin.setValue(self.cfg.voice.mic_gain)
        self.gain_spin.valueChanged.connect(self._on_gain_changed)
        row_mic.addWidget(self.gain_spin)

        row_mic.addWidget(QLabel("实时音量:"))
        self.mic_level_bar = QProgressBar()
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setValue(0)
        self.mic_level_bar.setTextVisible(False)
        self.mic_level_bar.setFixedHeight(14)
        row_mic.addWidget(self.mic_level_bar, 1)
        vbox.addLayout(row_mic)

        # Row 2: Customizable limits
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("最大步数:"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(1, 500)
        self.steps_spin.setValue(self.cfg.limits.max_steps_per_task)
        row2.addWidget(self.steps_spin)

        row2.addWidget(QLabel("费用上限($):"))
        self.cost_spin = QDoubleSpinBox()
        self.cost_spin.setRange(0.01, 50.0)
        self.cost_spin.setSingleStep(0.1)
        self.cost_spin.setDecimals(2)
        self.cost_spin.setValue(self.cfg.limits.max_cost_usd_per_task)
        row2.addWidget(self.cost_spin)

        row2.addWidget(QLabel("闲置断连(s):"))
        self.idle_spin = QSpinBox()
        self.idle_spin.setRange(10, 3600)
        self.idle_spin.setValue(self.cfg.limits.idle_disconnect_seconds)
        row2.addWidget(self.idle_spin)

        save_btn = QPushButton("保存配置")
        save_btn.clicked.connect(self._persist_ui_config)
        row2.addWidget(save_btn)
        vbox.addLayout(row2)

        # Row 3: Instruction input & Start/Mic/Stop
        row3 = QHBoxLayout()
        self.instruction_input = QLineEdit()
        self.instruction_input.setPlaceholderText("输入指令，例如：打开记事本并输入测试文本（双击 Esc 急停）")
        self.instruction_input.returnPressed.connect(self._start_task)
        row3.addWidget(self.instruction_input, 1)

        self.start_btn = QPushButton("开始执行")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setToolTip("启动当前模式（Live 模式下直接接通语音通话，接通后变为发送文字）")
        self.start_btn.clicked.connect(self._start_task)
        row3.addWidget(self.start_btn)

        self.mic_btn = QPushButton("开麦")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦；待机时点击直接接通 Gemini 4 Live 实时语音")
        self.mic_btn.toggled.connect(self._on_mic_toggled)
        row3.addWidget(self.mic_btn)

        self.stop_btn = QPushButton("急停")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setToolTip("立刻停止当前任务并挂断语音通话（也可随时双击 Esc 急停）")
        self.stop_btn.clicked.connect(self._stop_task)
        row3.addWidget(self.stop_btn)
        vbox.addLayout(row3)

        # Row 4: Live usage meter (Ignored horizontal policy prevents long text from stretching window)
        self.usage_label = QLabel("状态：待机 | 步数：0 | Token：0 / 0 | 估算费用：$0.0000")
        self.usage_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.usage_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self.usage_label)

        # Row 5: Log viewer
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        vbox.addWidget(self.log_view, 1)

    def _current_provider(self) -> str:
        return str(self.provider_combo.currentData() or "gemini_flash")

    def _on_provider_index_changed(self, _index: int) -> None:
        provider = self._current_provider()
        pcfg = self.cfg.providers.get(provider)
        if pcfg is not None:
            model = pcfg.model
            if provider == "openai_compat" and not model:
                model = "qwen-vl-max"
            self.model_name_edit.setText(model)
            self.base_url_edit.setText(pcfg.base_url)

    def _on_gain_changed(self, val: float) -> None:
        self.cfg.voice.mic_gain = float(val)
        if self._voice_listener is not None:
            self._voice_listener.set_mic_gain(float(val))
        if self._stream_transcriber is not None:
            self._stream_transcriber.set_mic_gain(float(val))

    def _on_speech_started(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self.floating_bar.set_running_state(True, "正在识别文字...")
        self.floating_bar.show_recognizing_text("正在识别文字，请说完命令...")
        self.instruction_input.setPlaceholderText("正在识别文字...")

    def _on_speech_ended(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self.floating_bar.collapse_task_panel()
        if self._stream_transcriber is not None:
            self.floating_bar.set_running_state(True, "待命 · 请说话")
        self.instruction_input.setPlaceholderText("输入指令，例如：打开记事本并输入测试文本（双击 Esc 急停）")

    def _on_interim_caption(self, text: str) -> None:
        if not text:
            return
        if is_stop_command(text) and self._worker_thread and self._worker_thread.is_alive():
            self._on_voice_stop_requested(text)
            return
        self.floating_bar.set_running_state(True, "正在识别文字...")
        self.floating_bar.show_recognizing_text(f"识别中：{text}")
        self.instruction_input.setPlaceholderText(f"正在识别文字：{text}")

    def _on_final_transcript(self, text: str) -> None:
        if not text:
            return
        if is_stop_command(text):
            self._on_voice_stop_requested(text)
            return
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self.instruction_input.setPlaceholderText("输入指令，例如：打开记事本并输入测试文本（双击 Esc 急停）")
        self._append_log(f"[实时语音] {text}")
        self._launch_brain_task(instruction=text, audio_wav=None)

    def _on_voice_stop_requested(self, spoken_text: str) -> None:
        """Immediately halt the currently running task while keeping the mic alive for the next command."""
        if self._engine is not None and self._worker_thread and self._worker_thread.is_alive():
            self._engine.request_stop(f"voice_stop:{spoken_text}")
            self._append_log(f"[语音急停] 听到“{spoken_text}”，已立即终止当前任务！")
            self.floating_bar.set_running_state(True, f"已停止 ({spoken_text})")
        else:
            self._append_log(f"[实时语音] 听到“{spoken_text}”（当前无运行中任务）")

    def _on_mic_level(self, level: float) -> None:
        self.mic_level_bar.setValue(max(0, min(100, int(level * 100))))
        self.floating_bar.set_audio_level(level)

    def _append_log(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _open_secret_dialog(self) -> None:
        dlg = SecretDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._append_log("[配置] 已更新加密 API Key（存储于系统凭据库）。")

    def _persist_ui_config(self) -> None:
        provider = self._current_provider()
        self.cfg.active_provider = provider
        if provider in self.cfg.providers:
            self.cfg.providers[provider].model = self.model_name_edit.text().strip()
            self.cfg.providers[provider].base_url = self.base_url_edit.text().strip()
        self.cfg.mode = str(self.mode_combo.currentData())
        self.cfg.voice.trigger_mode = str(self.voice_combo.currentData())
        self.cfg.voice.mic_gain = float(self.gain_spin.value())
        self.cfg.limits.max_steps_per_task = int(self.steps_spin.value())
        self.cfg.limits.max_cost_usd_per_task = float(self.cost_spin.value())
        self.cfg.limits.idle_disconnect_seconds = int(self.idle_spin.value())
        save_config(self.cfg, self.config_path)
        self._append_log("[配置] 已保存非敏感参数至 config.json。")

    def _confirm_high_risk_blocking(self, action: Action, reasons: list[str]) -> bool:
        evt = threading.Event()
        holder = [False]
        self._signals.confirm_request.emit(action, reasons, evt, holder)
        evt.wait()
        return holder[0]

    def _on_confirm_high_risk(self, action: Action, reasons: list[str], evt: threading.Event, holder: list[bool]) -> None:
        detail = "\n".join(f"- {r}" for r in reasons)
        reply = QMessageBox.warning(
            self,
            "高危动作确认",
            f"检测到高危动作，是否允许执行？\n\n动作：{action.to_dict()}\n原因：\n{detail}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        holder[0] = reply == QMessageBox.StandardButton.Yes
        evt.set()

    def _transcribe_wav_to_text(self, wav_bytes: bytes) -> str:
        """Fast 1s speech-to-text helper when routing voice commands to CLI/GPT/Ollama brains."""
        key = get_secret("GEMINI_API_KEY")
        if not key:
            raise ValueError("向 CLI/GPT/Ollama 转发语音需要先配置 GEMINI_API_KEY 用于语音转文字，或直接打字输入。")
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        resp = client.models.generate_content(
            model="gemini-3.1-flash-lite-preview",
            contents=[
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "请把这段中文语音精准转写成纯文字指令，不要输出任何额外说明。",
            ],
            config=types.GenerateContentConfig(temperature=0.0),
        )
        return (resp.text or "").strip()

    def _on_mic_toggled(self, checked: bool) -> None:
        self.mic_btn.setText("闭麦" if checked else "开麦")
        self.floating_bar.set_mic_state(True, checked)
        if checked:
            self._persist_ui_config()
            gemini_key = get_secret("GEMINI_API_KEY")
            # Prefer real-time streaming transcription (gemini-transcribe-live-1) in VAD mode when key exists.
            if gemini_key and self.cfg.voice.trigger_mode == "vad":
                self._stream_transcriber = StreamingTranscriber(
                    api_key=gemini_key,
                    sample_rate=self.cfg.voice.sample_rate,
                    mic_gain=self.cfg.voice.mic_gain,
                    vad_rms_threshold=self.cfg.voice.vad_rms_threshold,
                    on_level=lambda lv: self._signals.mic_level.emit(lv),
                    on_speech_start=lambda: self._signals.speech_started.emit(),
                    on_speech_end=lambda: self._signals.speech_ended.emit(),
                    on_interim=lambda txt: self._signals.interim_caption.emit(txt),
                    on_final=lambda txt: self._signals.final_transcript.emit(txt),
                    on_stop_command=lambda txt: self._signals.voice_stop_requested.emit(txt),
                    on_error=lambda err: self._signals.status_updated.emit(f"流式识别提示：{err}", BudgetSnapshot()),
                )
                self._stream_transcriber.start()
                self.floating_bar.set_running_state(True, "待命 · 请说话")
                self._append_log(f"[实时语音] 已开麦待命（说话时显示“正在识别文字”）-> {self._current_provider()}")
                return

            if self._voice_listener is None:
                self._voice_listener = VoiceCommandListener(
                    sample_rate=self.cfg.voice.sample_rate,
                    trigger_mode=self.cfg.voice.trigger_mode,
                    vad_rms_threshold=self.cfg.voice.vad_rms_threshold,
                    mic_gain=self.cfg.voice.mic_gain,
                    on_level=lambda lv: self._signals.mic_level.emit(lv),
                )
            try:
                self._voice_listener.start(lambda wav: self._signals.utterance_ready.emit(wav))
                self.floating_bar.set_running_state(True, "正在听你说话...")
                self._append_log(
                    f"[语音] 已开麦 ({self._voice_listener.device_name})，直接说话即可指挥 {self._current_provider()}"
                )
            except Exception as exc:
                self.mic_btn.blockSignals(True)
                self.mic_btn.setChecked(False)
                self.mic_btn.setText("开麦")
                self.mic_btn.blockSignals(False)
                self.floating_bar.set_mic_state(True, False)
                QMessageBox.warning(self, "麦克风启动失败", str(exc))
        else:
            pending_wav = None
            if self._stream_transcriber is not None:
                self._stream_transcriber.stop()
                self._stream_transcriber = None
            if self._voice_listener is not None:
                if self.cfg.voice.trigger_mode == "push_or_toggle":
                    pending_wav = self._voice_listener.flush_manual_utterance()
                self._voice_listener.stop()
                self._voice_listener = None
            self.mic_level_bar.setValue(0)
            if not (self._worker_thread and self._worker_thread.is_alive()):
                self.floating_bar.set_running_state(False, "待机 · 点麦说话")
            if pending_wav:
                self._on_utterance_ready(pending_wav)

    def _on_floating_mic_toggled(self, checked: bool) -> None:
        self.mic_btn.setChecked(checked)

    def _on_utterance_ready(self, wav_bytes: bytes) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._launch_brain_task(instruction="", audio_wav=wav_bytes)

    def _start_task(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        instruction = self.instruction_input.text().strip()
        if not instruction:
            # Clicking "开始执行" with empty text box directly toggles voice listening on!
            if not self.mic_btn.isChecked():
                self.mic_btn.setChecked(True)
            return
        self.instruction_input.clear()
        self._launch_brain_task(instruction=instruction, audio_wav=None)

    def _launch_brain_task(self, *, instruction: str, audio_wav: bytes | None) -> None:
        self._persist_ui_config()
        try:
            adapter = create_step_adapter(self.cfg)
        except Exception as exc:
            QMessageBox.warning(self, "模型配置错误", str(exc))
            return

        stop_hook = create_emergency_stop_hook(self.cfg)
        self._engine = SteppedEngine(
            cfg=self.cfg,
            capturer=self.capturer,
            executor=self.executor,
            overlay=self.overlay,
            stop_hook=stop_hook,
            adapter=adapter,
            accessibility=self.accessibility,
            confirm_high_risk=self._confirm_high_risk_blocking,
            on_status=lambda text, snap: self._signals.status_updated.emit(text, snap),
            base_dir=self.config_path.parent,
        )

        if self._voice_listener is not None:
            self._voice_listener.set_busy_locked(True)
        if self._stream_transcriber is not None:
            self._stream_transcriber.set_busy_locked(True)

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        label = instruction or "[语音指令]"
        self.floating_bar.set_running_state(True, "执行任务中")
        self.floating_bar.start_task_board(label)
        self._append_log(f">>> 开始执行 ({self.cfg.active_provider} / {self.cfg.mode}): {label}")

        def runner() -> None:
            actual_text = instruction
            actual_wav = audio_wav
            try:
                if actual_wav and self.cfg.active_provider not in ("gemini_flash", "gemini_lite"):
                    self._signals.status_updated.emit("语音转文字中...", BudgetSnapshot())
                    actual_text = self._transcribe_wav_to_text(actual_wav)
                    actual_wav = None
                    if not actual_text:
                        self._signals.task_finished.emit(RunResult("done", "未听清有效指令", BudgetSnapshot()))
                        return
                    self._signals.status_updated.emit(f"听清指令：{actual_text}", BudgetSnapshot())
                result = asyncio.run(self._engine.run(actual_text, audio_wav=actual_wav))
            except Exception as exc:
                result = RunResult("error", str(exc), BudgetSnapshot())
            self._signals.task_finished.emit(result)

        self._worker_thread = threading.Thread(target=runner, name="SkydiveBrainWorker", daemon=True)
        self._worker_thread.start()

    def _stop_task(self) -> None:
        if self._engine is not None:
            self._engine.request_stop("console_button")
        if self.mic_btn.isChecked():
            self.mic_btn.setChecked(False)

    def _on_status_updated(self, text: str, snap: BudgetSnapshot) -> None:
        full_status = (
            f"状态：{text} | 步数：{snap.steps} | "
            f"Token：{snap.input_tokens}/{snap.output_tokens} | 估算费用：${snap.cost_usd:.4f}"
        )
        max_w = max(320, self.usage_label.width() or (self.width() - 32))
        elided = self.usage_label.fontMetrics().elidedText(
            full_status, Qt.TextElideMode.ElideRight, max_w
        )
        self.usage_label.setText(elided)
        self.usage_label.setToolTip(full_status)
        self.floating_bar.set_running_state(True, text)
        self.floating_bar.update_task_step(text, step_num=snap.steps)
        self._append_log(f"  {text}")

    def _on_task_finished(self, result: RunResult) -> None:
        self.start_btn.setText("开始执行")
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.floating_bar.finish_task_board(result.status, result.message)
        if self._voice_listener is not None:
            self._voice_listener.set_busy_locked(False)
            self.floating_bar.set_running_state(True, "继续听你说话...")
        elif self._stream_transcriber is not None:
            self._stream_transcriber.set_busy_locked(False)
            self.floating_bar.set_running_state(True, "待命 · 请说话")
        else:
            self.floating_bar.set_running_state(False, "待机 · 点麦说话")
        self._append_log(f"<<< 结束 [{result.status}]：{result.message}")

    def quit_application(self) -> None:
        self._force_quit = True
        self._stop_task()
        if self._stream_transcriber is not None:
            self._stream_transcriber.stop()
            self._stream_transcriber = None
        if self._voice_listener is not None:
            self._voice_listener.stop()
            self._voice_listener = None
        self.overlay.close()
        self.floating_bar.close()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._force_quit and self.tray_icon is not None and self.tray_icon.isVisible():
            event.ignore()
            self.hide()
            return
        self._stop_task()
        self.overlay.close()
        self.floating_bar.close()
        super().closeEvent(event)
