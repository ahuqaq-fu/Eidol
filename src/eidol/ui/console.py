"""Eidol desktop console with dark theme, floating control bar, and system tray."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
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

from eidol.adapters.live_transcribe import StreamingTranscriber, is_stop_command
from eidol.adapters.local_asr import LocalOfflineTranscriber
from eidol.adapters.router import create_step_adapter
from eidol.core.audio import VoiceCommandListener
from eidol.core.config import (
    AppConfig,
    DEFAULT_CONFIG_PATH,
    get_secret,
    load_config,
    save_config,
    set_secret,
)
from eidol.core.engine import RunResult, SteppedEngine
from eidol.core.env_detect import ProviderStatus, detect_available_providers
from eidol.core.protocol import Action
from eidol.core.safety import BudgetSnapshot
from eidol.core.tts import LocalVoiceSpeaker
from eidol.pal.factory import create_emergency_stop_hook, create_platform_drivers
from eidol.ui.floating_bar import FloatingControlBar
from eidol.ui.icons import (
    icon_key,
    icon_mic,
    icon_orb,
    icon_play,
    icon_refresh,
    icon_stop,
    icon_volume,
)

_DARK_QSS = """
QMainWindow, QDialog {
    background-color: #080b12;
    color: #e6eef8;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}
QWidget#centralRoot {
    background: transparent;
}
QFrame#card {
    background-color: rgba(15, 21, 35, 192);
    border: 1px solid rgba(255, 255, 255, 22);
    border-radius: 14px;
}
QFrame#statusBarCard {
    background-color: rgba(13, 18, 30, 195);
    border: 1px solid rgba(56, 189, 248, 42);
    border-radius: 10px;
}
QLabel {
    color: #cbd5e1;
    background: transparent;
}
QLabel#sectionTitle {
    color: #e2e8f0;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.3px;
}
QLabel#usageText {
    color: #e2e8f0;
    font-size: 12px;
    font-weight: 600;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: rgba(10, 14, 24, 195);
    color: #f1f5f9;
    border: 1px solid rgba(255, 255, 255, 26);
    border-radius: 9px;
    padding: 6px 10px;
    min-height: 20px;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    border-color: rgba(56, 189, 248, 95);
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #2dd4bf;
    background-color: rgba(14, 20, 34, 225);
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
}
QComboBox::down-arrow {
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid #94a3b8;
    margin-right: 6px;
}
QComboBox QAbstractItemView {
    background-color: #101626;
    color: #f1f5f9;
    border: 1px solid rgba(56, 189, 248, 80);
    border-radius: 8px;
    selection-background-color: rgba(56, 189, 248, 70);
    padding: 4px;
    outline: 0;
}
QLineEdit#instructionInput {
    background-color: rgba(10, 15, 26, 215);
    border: 1px solid rgba(56, 189, 248, 78);
    border-radius: 11px;
    padding: 8px 14px;
    font-size: 13px;
    min-height: 22px;
}
QLineEdit#instructionInput:focus {
    border-color: #2dd4bf;
}
QPlainTextEdit {
    background-color: rgba(9, 13, 22, 195);
    color: #dbeafe;
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 12px;
    padding: 10px 12px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 12px;
}
QProgressBar {
    background-color: rgba(10, 14, 24, 200);
    border: 1px solid rgba(255, 255, 255, 22);
    border-radius: 6px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:0.35 #2dd4bf, stop:0.72 #fb923c, stop:1 #c084fc);
    border-radius: 5px;
}
QPushButton {
    background-color: rgba(255, 255, 255, 14);
    color: #e2e8f0;
    border: 1px solid rgba(255, 255, 255, 24);
    border-radius: 9px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: rgba(255, 255, 255, 24);
    border-color: rgba(56, 189, 248, 125);
}
QPushButton#primaryBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0ea5e9, stop:0.55 #14b8a6, stop:1 #38bdf8);
    color: #04131c;
    border: none;
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: 700;
}
QPushButton#primaryBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:0.55 #2dd4bf, stop:1 #7dd3fc);
}
QPushButton#micToggleBtn {
    background-color: rgba(20, 184, 166, 26);
    border: 1px solid rgba(45, 212, 191, 95);
    color: #5eead4;
    border-radius: 10px;
    padding: 8px 14px;
}
QPushButton#micToggleBtn:hover {
    background-color: rgba(20, 184, 166, 46);
}
QPushButton#micToggleBtn:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #2dd4bf);
    border: none;
    color: #042019;
}
QPushButton#stopBtn {
    background-color: rgba(239, 68, 68, 225);
    color: #ffffff;
    border: none;
    border-radius: 10px;
    padding: 8px 14px;
}
QPushButton#stopBtn:hover {
    background-color: #f87171;
}
QPushButton:disabled {
    background-color: rgba(255, 255, 255, 8);
    color: #475569;
    border-color: rgba(255, 255, 255, 12);
}
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(148, 163, 184, 65);
    border-radius: 3px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def _load_ui_backdrop() -> QPixmap:
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "ui_bg.jpg")
    candidates.append(Path(__file__).resolve().parents[3] / "assets" / "ui_bg.jpg")
    for p in candidates:
        if p.exists():
            pix = QPixmap(str(p))
            if not pix.isNull():
                return pix
    return QPixmap()


def build_app_icon() -> QIcon:
    """Load the high-DPI cartoon mascot .ico if bundled, with crisp vector fallback."""
    import sys

    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "eidol.ico")
    candidates.append(Path(__file__).resolve().parents[3] / "assets" / "eidol.ico")
    for ico in candidates:
        if ico.exists():
            icon = QIcon(str(ico))
            if not icon.isNull():
                return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#0f172a"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#38bdf8"))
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


_SECRET_FIELDS: list[tuple[str, str, str]] = [
    ("GEMINI_API_KEY", "Google Gemini", "Google AI Studio API Key"),
    ("DASHSCOPE_API_KEY", "通义千问", "阿里云百炼 API Key"),
    ("ARK_API_KEY", "豆包", "火山方舟 API Key"),
    ("DEEPSEEK_API_KEY", "DeepSeek", "DeepSeek API Key"),
    ("ZHIPU_API_KEY", "智谱 GLM", "智谱开放平台 API Key"),
    ("MOONSHOT_API_KEY", "Kimi", "月之暗面 API Key"),
    ("OPENAI_API_KEY", "OpenAI GPT", "OpenAI API Key"),
    ("OPENROUTER_API_KEY", "OpenRouter", "OpenRouter 或中转 API Key"),
    ("OPENAI_COMPAT_API_KEY", "自定义兼容接口", "OpenAI 兼容 API Key"),
]


class SecretDialog(QDialog):
    """Stores API keys encrypted in OS keyring (never plaintext in config.json)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("API 密钥配置")
        self.setStyleSheet(_DARK_QSS)
        self.resize(500, 420)
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                val = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
                cap_col = ctypes.c_int(0x00120B08)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
            except Exception:
                pass

        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(18, 16, 18, 16)
        vbox.setSpacing(10)

        tip = QLabel("所有密钥仅加密保存在本机系统凭据库，绝不写入配置文件或上传网络。")
        tip.setStyleSheet("color: #94a3b8; font-size: 11px;")
        vbox.addWidget(tip)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        self._edits: dict[str, QLineEdit] = {}
        for secret_name, label, placeholder in _SECRET_FIELDS:
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText(
                "已配置，留空保持不变" if get_secret(secret_name) else f"输入 {placeholder}"
            )
            self._edits[secret_name] = edit
            form.addRow(label, edit)
        vbox.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        vbox.addLayout(btn_row)

    def _save_and_accept(self) -> None:
        try:
            for secret_name, edit in self._edits.items():
                val = edit.text().strip()
                if val:
                    set_secret(secret_name, val)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", f"写入系统凭据库失败：{exc}")
            return
        self.accept()


class MinimalConsoleWindow(QMainWindow):
    """Eidol desktop console with floating control bar and tray integration."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, enable_tray: bool = True) -> None:
        super().__init__()
        self.config_path = config_path
        self.cfg: AppConfig = load_config(config_path)
        self._engine: SteppedEngine | None = None
        self._voice_listener: VoiceCommandListener | None = None
        self._stream_transcriber: StreamingTranscriber | None = None
        self._speaker = LocalVoiceSpeaker(enabled=True, base_dir=config_path.parent)
        self._provider_statuses: dict[str, ProviderStatus] = {}
        self._worker_thread: threading.Thread | None = None
        self._force_quit = False

        drivers = create_platform_drivers(self.cfg)
        self.capturer = drivers.capturer
        self.executor = drivers.executor
        self.accessibility = drivers.accessibility
        self.overlay = drivers.overlay
        self.floating_bar = FloatingControlBar()
        self.floating_bar.set_mascot_style(self.cfg.mascot_style)
        self.floating_bar.toggle_console_clicked.connect(self._toggle_console_visibility)
        self.floating_bar.mic_toggled.connect(self._on_floating_mic_toggled)
        self.floating_bar.stop_clicked.connect(self._stop_task)
        self.floating_bar.style_toggled.connect(self._on_mascot_style_from_orb)
        self.floating_bar.orb_long_hovered.connect(self._on_orb_long_hovered)
        self.floating_bar.orb_poked.connect(self._on_orb_poked)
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
        self._bg_pixmap = _load_ui_backdrop()
        self.setWindowIcon(self._app_icon)
        self.setWindowTitle("Eidol - 桌面实时操控助手")
        self.setStyleSheet(_DARK_QSS)
        self.resize(860, 630)
        self.setMinimumSize(760, 520)
        self._build_ui()
        self._apply_win11_dark_titlebar()

        self.tray_icon: QSystemTrayIcon | None = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()

    def _apply_win11_dark_titlebar(self) -> None:
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            # DWMWA_USE_IMMERSIVE_DARK_MODE (20 on Win11/Win10 20H1+, fallback 19)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
            # Match caption color to deep obsidian #080b12 (BGR 0x00120b08)
            cap_col = ctypes.c_int(0x00120B08)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
        except Exception:
            pass

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._bg_pixmap.isNull():
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawPixmap(self.rect(), self._bg_pixmap)
            p.end()

    def _setup_tray(self) -> None:
        tray = QSystemTrayIcon(self._app_icon, self)
        tray.setToolTip("Eidol - 桌面实时操控助手")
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
        if self.cfg.mascot_style != "hidden":
            self.floating_bar.set_mascot_style(self.cfg.mascot_style)
            self._position_floating_bar()
            self.floating_bar.show()
        self._sync_floating_menu_checks()

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("centralRoot")
        self.setCentralWidget(root)
        vbox = QVBoxLayout(root)
        vbox.setContentsMargins(16, 14, 16, 14)
        vbox.setSpacing(12)

        # Card 1: Model & Voice settings (clean grid, zero redundant header)
        cfg_card = QFrame()
        cfg_card.setObjectName("card")
        cfg_vbox = QVBoxLayout(cfg_card)
        cfg_vbox.setContentsMargins(14, 12, 14, 12)
        cfg_vbox.setSpacing(10)

        sec_row = QHBoxLayout()
        sec_row.setSpacing(8)
        sec1 = QLabel("大脑与语音配置")
        sec1.setObjectName("sectionTitle")
        sec_row.addWidget(sec1)
        sec_row.addStretch(1)

        refresh_env_btn = QPushButton("检测模型")
        refresh_env_btn.setIcon(icon_refresh("#7dd3fc"))
        refresh_env_btn.setIconSize(QSize(15, 15))
        refresh_env_btn.setToolTip("重新扫描本机已登录的 Codex / Gemini / Claude / Antigravity、API Key 与 Ollama")
        refresh_env_btn.clicked.connect(self._refresh_detected_providers)
        sec_row.addWidget(refresh_env_btn)

        self.secret_btn = QPushButton("密钥")
        self.secret_btn.setIcon(icon_key("#5eead4"))
        self.secret_btn.setIconSize(QSize(15, 15))
        self.secret_btn.setToolTip("在 Windows 系统凭据库加密保存 API Key（绝不明文保存）")
        self.secret_btn.clicked.connect(self._open_secret_dialog)
        sec_row.addWidget(self.secret_btn)

        self.tts_toggle_btn = QPushButton("播报")
        self.tts_toggle_btn.setIcon(icon_volume(False, "#fb923c"))
        self.tts_toggle_btn.setIconSize(QSize(15, 15))
        self.tts_toggle_btn.setCheckable(True)
        self.tts_toggle_btn.setChecked(True)
        self.tts_toggle_btn.setToolTip("开启/静音任务完成后的本地离线中文语音播报")
        self.tts_toggle_btn.toggled.connect(self._on_tts_toggled)
        sec_row.addWidget(self.tts_toggle_btn)

        self.bar_settings_btn = QPushButton("悬浮球设置")
        self.bar_settings_btn.setIcon(icon_orb("#c084fc"))
        self.bar_settings_btn.setIconSize(QSize(15, 15))
        self.bar_settings_btn.setToolTip("切换极光光核、极光飞翼、关闭悬浮球改用经典悬浮条，或隐藏悬浮窗")
        self._bar_menu = QMenu(self)
        self._bar_menu.setStyleSheet(
            "QMenu { background-color: #101626; color: #f1f5f9; border: 1px solid rgba(56,189,248,80); border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 16px; border-radius: 6px; }"
            "QMenu::item:selected { background-color: rgba(56,189,248,65); }"
        )
        self._act_style_core = QAction("动态光环", self, checkable=True)
        self._act_style_wing = QAction("卡通助手", self, checkable=True)
        self._act_style_classic = QAction("简约悬浮条", self, checkable=True)
        self._act_style_hide = QAction("隐藏悬浮窗", self, checkable=True)
        self._act_style_core.triggered.connect(lambda: self._apply_floating_mode("aurora_core"))
        self._act_style_wing.triggered.connect(lambda: self._apply_floating_mode("winged_pet"))
        self._act_style_classic.triggered.connect(lambda: self._apply_floating_mode("classic_bar"))
        self._act_style_hide.triggered.connect(lambda: self._apply_floating_mode("hidden"))
        self._bar_menu.addAction(self._act_style_core)
        self._bar_menu.addAction(self._act_style_wing)
        self._bar_menu.addSeparator()
        self._bar_menu.addAction(self._act_style_classic)
        self._bar_menu.addAction(self._act_style_hide)
        self.bar_settings_btn.setMenu(self._bar_menu)
        self._sync_floating_menu_checks()
        sec_row.addWidget(self.bar_settings_btn)
        cfg_vbox.addLayout(sec_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        grid.addWidget(QLabel("AI 大脑"), 0, 0)
        self.provider_combo = QComboBox()
        self.provider_combo.currentIndexChanged.connect(self._on_provider_index_changed)
        self.provider_combo.setToolTip("✓ 表示当前电脑已就绪可直接使用；○ 表示未安装或未填密钥")
        grid.addWidget(self.provider_combo, 0, 1, 1, 3)

        grid.addWidget(QLabel("执行模式"), 0, 4)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("自动操控", "auto")
        self.mode_combo.addItem("教学指引", "guide")
        idx = self.mode_combo.findData(self.cfg.mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.setToolTip("自动操控：直接动键鼠；教学指引：只画透明框提示位置")
        grid.addWidget(self.mode_combo, 0, 5)

        grid.addWidget(QLabel("收音方式"), 0, 6)
        self.voice_combo = QComboBox()
        self.voice_combo.addItem("点击/按住开麦", "push_or_toggle")
        self.voice_combo.addItem("持续开麦 VAD", "vad")
        vidx = self.voice_combo.findData(self.cfg.voice.trigger_mode)
        if vidx >= 0:
            self.voice_combo.setCurrentIndex(vidx)
        grid.addWidget(self.voice_combo, 0, 7)

        self.quota_note_label = QLabel("")
        self.quota_note_label.setWordWrap(True)
        self.quota_note_label.setStyleSheet(
            "color: #93c5fd; background-color: rgba(30, 58, 138, 45); "
            "border: 1px solid rgba(56, 189, 248, 42); border-radius: 8px; "
            "padding: 5px 9px; font-size: 11px;"
        )
        grid.addWidget(self.quota_note_label, 1, 0, 1, 8)

        grid.addWidget(QLabel("模型名"), 2, 0)
        self.model_name_edit = QLineEdit()
        self.model_name_edit.setPlaceholderText("CLI 订阅留空即用默认旗舰模型")
        grid.addWidget(self.model_name_edit, 2, 1, 1, 2)

        grid.addWidget(QLabel("Base URL"), 2, 3)
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("OpenAI兼容或 Ollama 地址，订阅与 Gemini 留空")
        grid.addWidget(self.base_url_edit, 2, 4, 1, 4)

        grid.addWidget(QLabel("麦增益"), 3, 0)
        self.gain_spin = QDoubleSpinBox()
        self.gain_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.gain_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.gain_spin.setFixedWidth(74)
        self.gain_spin.setRange(0.5, 6.0)
        self.gain_spin.setSingleStep(0.5)
        self.gain_spin.setDecimals(1)
        self.gain_spin.setSuffix("x")
        self.gain_spin.setValue(self.cfg.voice.mic_gain)
        self.gain_spin.valueChanged.connect(self._on_gain_changed)
        grid.addWidget(self.gain_spin, 3, 1)

        grid.addWidget(QLabel("实时音量"), 3, 2)
        self.mic_level_bar = QProgressBar()
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setValue(0)
        self.mic_level_bar.setTextVisible(False)
        self.mic_level_bar.setFixedHeight(12)
        grid.addWidget(self.mic_level_bar, 3, 3, 1, 5)

        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(4, 2)
        grid.setColumnStretch(5, 2)
        grid.setColumnStretch(7, 2)
        cfg_vbox.addLayout(grid)
        self._refresh_detected_providers(initial=True)
        vbox.addWidget(cfg_card)

        # Card 2: Command center & safety limits
        cmd_card = QFrame()
        cmd_card.setObjectName("card")
        cmd_vbox = QVBoxLayout(cmd_card)
        cmd_vbox.setContentsMargins(14, 12, 14, 12)
        cmd_vbox.setSpacing(10)

        row3 = QHBoxLayout()
        row3.setSpacing(8)
        self.instruction_input = QLineEdit()
        self.instruction_input.setObjectName("instructionInput")
        self.instruction_input.setPlaceholderText("输入指令回车即执行，随时喊“停止”或双击 Esc 急停")
        self.instruction_input.returnPressed.connect(self._start_task)
        row3.addWidget(self.instruction_input, 1)

        self.start_btn = QPushButton("开始执行")
        self.start_btn.setIcon(icon_play("#04131c"))
        self.start_btn.setIconSize(QSize(15, 15))
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setToolTip("执行当前输入的指令")
        self.start_btn.clicked.connect(self._start_task)
        row3.addWidget(self.start_btn)

        self.mic_btn = QPushButton("开麦")
        self.mic_btn.setIcon(icon_mic("#5eead4"))
        self.mic_btn.setIconSize(QSize(15, 15))
        self.mic_btn.setObjectName("micToggleBtn")
        self.mic_btn.setCheckable(True)
        self.mic_btn.setEnabled(True)
        self.mic_btn.setToolTip("一键开麦/闭麦，边说边实时出字并驱动桌面")
        self.mic_btn.toggled.connect(self._on_mic_toggled)
        row3.addWidget(self.mic_btn)

        self.stop_btn = QPushButton("急停")
        self.stop_btn.setIcon(icon_stop("#ffffff"))
        self.stop_btn.setIconSize(QSize(14, 14))
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setToolTip("立刻停止当前任务（也可喊“停止”或双击 Esc）")
        self.stop_btn.clicked.connect(self._stop_task)
        row3.addWidget(self.stop_btn)
        cmd_vbox.addLayout(row3)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(QLabel("最大步数"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.steps_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.steps_spin.setFixedWidth(56)
        self.steps_spin.setRange(1, 500)
        self.steps_spin.setValue(self.cfg.limits.max_steps_per_task)
        row2.addWidget(self.steps_spin)

        row2.addWidget(QLabel("费用上限($)"))
        self.cost_spin = QDoubleSpinBox()
        self.cost_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.cost_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cost_spin.setFixedWidth(64)
        self.cost_spin.setRange(0.01, 50.0)
        self.cost_spin.setSingleStep(0.1)
        self.cost_spin.setDecimals(2)
        self.cost_spin.setValue(self.cfg.limits.max_cost_usd_per_task)
        row2.addWidget(self.cost_spin)

        row2.addWidget(QLabel("闲置断连(s)"))
        self.idle_spin = QSpinBox()
        self.idle_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.idle_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.idle_spin.setFixedWidth(56)
        self.idle_spin.setRange(10, 3600)
        self.idle_spin.setValue(self.cfg.limits.idle_disconnect_seconds)
        row2.addWidget(self.idle_spin)

        row2.addStretch(1)
        save_btn = QPushButton("保存配置")
        save_btn.clicked.connect(self._persist_ui_config)
        row2.addWidget(save_btn)
        cmd_vbox.addLayout(row2)
        vbox.addWidget(cmd_card)

        # Card 3: Live telemetry pill + terminal-style log viewer
        status_card = QFrame()
        status_card.setObjectName("statusBarCard")
        sc_hbox = QHBoxLayout(status_card)
        sc_hbox.setContentsMargins(12, 8, 12, 8)
        self.usage_label = QLabel("状态：待机  |  步数：0  |  Token：0 / 0  |  估算费用：$0.0000")
        self.usage_label.setObjectName("usageText")
        self.usage_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.usage_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sc_hbox.addWidget(self.usage_label)
        vbox.addWidget(status_card)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("执行日志与实时识别记录将在这里显示...")
        vbox.addWidget(self.log_view, 1)

    def _refresh_detected_providers(self, initial: bool = False) -> None:
        statuses = detect_available_providers(self.cfg)
        self._provider_statuses = {st.key: st for st in statuses}
        preferred = self.cfg.active_provider if initial else self._current_provider()
        if preferred not in self._provider_statuses or (
            initial and not self._provider_statuses[preferred].available
        ):
            first_ready = next((st.key for st in statuses if st.available), preferred)
            preferred = first_ready

        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for st in statuses:
            self.provider_combo.addItem(st.dropdown_label, st.key)
        pidx = self.provider_combo.findData(preferred)
        if pidx >= 0:
            self.provider_combo.setCurrentIndex(pidx)
        self.provider_combo.blockSignals(False)
        self._on_provider_index_changed(self.provider_combo.currentIndex())
        if not initial:
            ready_cnt = sum(1 for s in statuses if s.available)
            self._append_log(f"[环境检测] 已重新扫描本机环境，共发现 {ready_cnt} 个立即可用的大脑。")

    def _current_provider(self) -> str:
        return str(self.provider_combo.currentData() or "gemini_flash")

    def _on_provider_index_changed(self, _index: int) -> None:
        provider = self._current_provider()
        st = self._provider_statuses.get(provider)
        pcfg = self.cfg.providers.get(provider)
        if pcfg is not None:
            model = pcfg.model
            if not model and st is not None and st.detected_model:
                model = st.detected_model
            elif provider == "openai_compat" and not model:
                model = "qwen-vl-max"
            self.model_name_edit.setText(model)
            self.base_url_edit.setText(pcfg.base_url)
        if st is not None:
            prefix = "✓ 当前可用 · " if st.available else "○ 待配置 · "
            self.quota_note_label.setText(f"{prefix}{st.quota_note}")
            if st.available:
                self.quota_note_label.setStyleSheet(
                    "color: #99f6e4; background-color: rgba(20, 184, 166, 26); "
                    "border: 1px solid rgba(45, 212, 191, 58); border-radius: 9px; "
                    "padding: 6px 10px; font-size: 11px;"
                )
            else:
                self.quota_note_label.setStyleSheet(
                    "color: #fed7aa; background-color: rgba(251, 146, 60, 26); "
                    "border: 1px solid rgba(251, 146, 60, 62); border-radius: 9px; "
                    "padding: 6px 10px; font-size: 11px;"
                )

    def _on_tts_toggled(self, checked: bool) -> None:
        self._speaker.enabled = bool(checked)
        self.tts_toggle_btn.setText("播报" if checked else "静音")
        self.tts_toggle_btn.setIcon(icon_volume(not checked, "#fb923c" if checked else "#64748b"))
        if not checked:
            self._speaker.stop()

    def _sync_floating_menu_checks(self) -> None:
        style = self.cfg.mascot_style
        is_hidden = style == "hidden" or (hasattr(self, "floating_bar") and not self.floating_bar.isVisible() and style == "hidden")
        self._act_style_core.setChecked(style == "aurora_core" and not is_hidden)
        self._act_style_wing.setChecked(style == "winged_pet" and not is_hidden)
        self._act_style_classic.setChecked(style == "classic_bar" and not is_hidden)
        self._act_style_hide.setChecked(is_hidden)

    def _apply_floating_mode(self, mode: str) -> None:
        self.cfg.mascot_style = mode
        if mode == "hidden":
            self.floating_bar.hide()
        else:
            self.floating_bar.set_mascot_style(mode)
            self._position_floating_bar()
            self.floating_bar.show()
        self._sync_floating_menu_checks()
        save_config(self.cfg, self.config_path)

    def _on_mascot_style_from_orb(self, style: str) -> None:
        self.cfg.mascot_style = style
        self._sync_floating_menu_checks()
        save_config(self.cfg, self.config_path)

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
            # Allow natural mid-task voice guidance/refinement (>= 4 chars) without aborting task
            if self._engine is not None and len(text.strip()) >= 4:
                self._engine.inject_guidance(text.strip())
                self._append_log(f"[任务中插话补充] {text.strip()}")
                self.floating_bar.update_task_step(f"收到插话：{text.strip()}")
            return
        self.instruction_input.setPlaceholderText("输入指令，例如：打开记事本并输入测试文本（双击 Esc 急停）")
        self._append_log(f"[实时语音] {text}")
        self._launch_brain_task(instruction=text, audio_wav=None)

    def _on_orb_long_hovered(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._speaker.speak("有事直接开口说就好啦", event_tag="hover")

    def _on_orb_poked(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._speaker.speak("我在呢", event_tag="poke")

    def _on_voice_stop_requested(self, spoken_text: str) -> None:
        """Immediately halt the currently running task while keeping the mic alive for the next command."""
        if self._engine is not None and self._worker_thread and self._worker_thread.is_alive():
            self._engine.request_stop(f"voice_stop:{spoken_text}")
            self._append_log(f"[语音急停] 听到“{spoken_text}”，已立即终止当前任务！")
            self.floating_bar.set_running_state(True, f"已停止 ({spoken_text})")
            self._speaker.speak("已停止", event_tag="stopped")
        else:
            self._append_log(f"[实时语音] 听到“{spoken_text}”（当前无运行中任务）")
            self._speaker.speak("已停止", event_tag="stopped")

    def _on_mic_level(self, level: float) -> None:
        self.mic_level_bar.setValue(max(0, min(100, int(level * 100))))
        self.floating_bar.set_audio_level(level)

    def _append_log(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _open_secret_dialog(self) -> None:
        dlg = SecretDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._append_log("[配置] 已更新加密 API Key（存储于系统凭据库）。")
            self._refresh_detected_providers(initial=False)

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
        self._speaker.speak("这个操作需要你确认一下", event_tag="confirm")
        detail = "\n".join(f"- {r}" for r in reasons)
        box = QMessageBox(None)
        box.setWindowFlags(box.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("高危动作确认")
        box.setText(f"检测到高危动作，是否允许执行？\n\n动作：{action.to_dict()}\n原因：\n{detail}")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        reply = box.exec()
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
            # Prefer real-time streaming transcription (gemini-transcribe-live-1) when Gemini Key exists;
            # otherwise seamlessly fall back to zero-key Windows native offline speech recognition!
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
                self._append_log(f"[实时语音] 已开麦待命（云端流式识别）-> {self._current_provider()}")
                return

            if not gemini_key:
                self._stream_transcriber = LocalOfflineTranscriber(
                    on_level=lambda lv: self._signals.mic_level.emit(lv),
                    on_speech_start=lambda: self._signals.speech_started.emit(),
                    on_speech_end=lambda: self._signals.speech_ended.emit(),
                    on_interim=lambda txt: self._signals.interim_caption.emit(txt),
                    on_final=lambda txt: self._signals.final_transcript.emit(txt),
                    on_stop_command=lambda txt: self._signals.voice_stop_requested.emit(txt),
                    on_error=lambda err: self._signals.status_updated.emit(err, BudgetSnapshot()),
                )
                self._stream_transcriber.start()
                self.floating_bar.set_running_state(True, "待命 · 离线听写")
                self._append_log(
                    f"[离线语音] 未检测到 GEMINI_API_KEY，已自动启用 Windows 本地离线语音识别 -> {self._current_provider()}"
                )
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
        self._speaker.speak("收到啦", event_tag="ack")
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

        self._worker_thread = threading.Thread(target=runner, name="EidolBrainWorker", daemon=True)
        self._worker_thread.start()

    def _stop_task(self) -> None:
        self._speaker.stop()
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
        if result.status == "done":
            spoken = result.message.split("（")[0].strip() or "搞定了"
            self._speaker.speak(spoken, event_tag="done")
        elif result.status == "stopped":
            self._speaker.speak("已停止", event_tag="stopped")
        elif result.status == "error":
            self._speaker.speak("遇到一点问题，已暂停", event_tag="error")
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
