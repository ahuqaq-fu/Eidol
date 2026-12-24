"""Configuration loading and cross-platform encrypted secret storage.

Non-sensitive preferences live in config.json.
API keys are NEVER written in plaintext to config.json; they are resolved from:
1) Environment variable (override), or
2) OS credential vault via `keyring` (Windows Credential Manager / macOS Keychain / Linux Secret Service).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SERVICE_NAME = "Eidol"
LEGACY_SERVICE_NAME = "SkydiveLocal"


def get_app_base_dir() -> Path:
    """Return executable directory when frozen (PyInstaller), else project root."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


DEFAULT_CONFIG_PATH = get_app_base_dir() / "config.json"


@dataclass(slots=True)
class ProviderConfig:
    model: str = ""
    api_version: str = ""
    secret_name: str = ""
    base_url: str = ""


@dataclass(slots=True)
class LimitsConfig:
    max_steps_per_task: int = 30
    max_cost_usd_per_task: float = 0.5
    idle_disconnect_seconds: int = 60
    max_retries: int = 2


@dataclass(slots=True)
class CaptureConfig:
    coordinate_scope: str = "virtual_desktop"
    frame_diff_threshold: float = 0.015
    jpeg_quality: int = 75
    max_long_edge: int = 1600


@dataclass(slots=True)
class VoiceConfig:
    trigger_mode: str = "vad"  # "push_or_toggle" | "vad"
    sample_rate: int = 16000
    mute_while_acting: bool = True
    mic_gain: float = 2.0
    vad_rms_threshold: float = 190.0


@dataclass(slots=True)
class SafetyConfig:
    high_risk_hotkeys: list[str] = field(
        default_factory=lambda: [
            "win+r",
            "shift+delete",
            "alt+f4",
            "ctrl+alt+delete",
            "ctrl+shift+esc",
        ]
    )
    high_risk_command_keywords: list[str] = field(
        default_factory=lambda: [
            "rm -rf",
            "del /f",
            "rd /s",
            "format ",
            "reg delete",
            "diskpart",
            "shutdown",
            "powershell -enc",
        ]
    )
    privacy_app_blacklist: list[str] = field(
        default_factory=lambda: ["keepass", "1password", "bitwarden", "lastpass"]
    )
    high_risk_click_keywords: list[str] = field(
        default_factory=lambda: [
            "立即付款",
            "确认付款",
            "确认支付",
            "去支付",
            "确认转账",
            "提交订单",
            "永久删除",
            "彻底删除",
            "清空回收站",
            "格式化",
            "卸载",
            "注销账号",
        ]
    )
    enable_semantic_click_guard: bool = True
    mouse_yield_threshold_px: int = 40
    double_esc_window_ms: int = 500
    stop_on_human_mouse_button_or_wheel: bool = False


@dataclass(slots=True)
class LoggingConfig:
    save_text_log: bool = True
    log_dir: str = "logs"
    debug_save_screenshots: bool = False
    debug_screenshot_dir: str = "debug_shots"


@dataclass(slots=True)
class AppConfig:
    mode: str = "auto"  # "auto" | "guide"
    active_provider: str = "gemini_flash"
    mascot_style: str = "aurora_core"  # "aurora_core" | "winged_pet"
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_BUILTIN_PROVIDER_DEFAULTS: dict[str, ProviderConfig] = {
    "gemini_flash": ProviderConfig(
        model="gemini-3-flash-preview",
        api_version="v1beta",
        secret_name="GEMINI_API_KEY",
    ),
    "gemini_lite": ProviderConfig(
        model="gemini-3.1-flash-lite-preview",
        api_version="v1beta",
        secret_name="GEMINI_API_KEY",
    ),
    "cli_codex": ProviderConfig(model=""),
    "cli_gemini": ProviderConfig(model=""),
    "cli_claude": ProviderConfig(model=""),
    "cli_agy": ProviderConfig(model=""),
    "qwen_dashscope": ProviderConfig(
        model="qwen-vl-max",
        secret_name="DASHSCOPE_API_KEY",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    ),
    "doubao_ark": ProviderConfig(
        model="doubao-1-5-vision-pro-32k-250115",
        secret_name="ARK_API_KEY",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
    ),
    "deepseek": ProviderConfig(
        model="deepseek-chat",
        secret_name="DEEPSEEK_API_KEY",
        base_url="https://api.deepseek.com/v1",
    ),
    "zhipu_glm": ProviderConfig(
        model="glm-4v-plus",
        secret_name="ZHIPU_API_KEY",
        base_url="https://open.bigmodel.cn/api/paas/v4",
    ),
    "kimi_moonshot": ProviderConfig(
        model="moonshot-v1-8k-vision-preview",
        secret_name="MOONSHOT_API_KEY",
        base_url="https://api.moonshot.cn/v1",
    ),
    "openai_api": ProviderConfig(
        model="gpt-4.1",
        secret_name="OPENAI_API_KEY",
        base_url="https://api.openai.com/v1",
    ),
    "openrouter": ProviderConfig(
        model="openai/gpt-4o",
        secret_name="OPENROUTER_API_KEY",
        base_url="https://openrouter.ai/api/v1",
    ),
    "openai_compat": ProviderConfig(
        model="qwen-vl-max",
        secret_name="OPENAI_COMPAT_API_KEY",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    ),
    "ollama": ProviderConfig(
        model="qwen2.5vl:7b",
        base_url="http://127.0.0.1:11434/v1",
    ),
}


def load_config(path: Path | None = None) -> AppConfig:
    """Load and validate non-sensitive configuration from JSON (auto-creates default if missing)."""
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        default_cfg = AppConfig(
            active_provider="gemini_flash",
            providers={
                k: ProviderConfig(
                    model=v.model,
                    api_version=v.api_version,
                    secret_name=v.secret_name,
                    base_url=v.base_url,
                )
                for k, v in _BUILTIN_PROVIDER_DEFAULTS.items()
            },
        )
        save_config(default_cfg, cfg_path)
        return default_cfg
    with cfg_path.open("r", encoding="utf-8-sig") as fh:
        raw = json.load(fh)

    if not isinstance(raw, dict):
        raise ValueError(f"Config root must be a JSON object: {cfg_path}")

    providers: dict[str, ProviderConfig] = {}
    for name, pdata in (raw.get("providers") or {}).items():
        if isinstance(pdata, dict):
            # Refuse accidental plaintext API keys inside config.json.
            if "api_key" in pdata and pdata["api_key"]:
                raise ValueError(
                    f"Refusing plaintext 'api_key' in config.json for provider '{name}'. "
                    "Use keyring (set_secret) or an environment variable instead."
                )
            providers[name] = ProviderConfig(
                model=str(pdata.get("model", "")),
                api_version=str(pdata.get("api_version", "")),
                secret_name=str(pdata.get("secret_name", "")),
                base_url=str(pdata.get("base_url", "")),
            )
    for key, default_pcfg in _BUILTIN_PROVIDER_DEFAULTS.items():
        providers.setdefault(
            key,
            ProviderConfig(
                model=default_pcfg.model,
                api_version=default_pcfg.api_version,
                secret_name=default_pcfg.secret_name,
                base_url=default_pcfg.base_url,
            ),
        )

    return AppConfig(
        mode=str(raw.get("mode", "auto")),
        active_provider=str(raw.get("active_provider", "gemini_flash")),
        mascot_style=str(raw.get("mascot_style", "aurora_core")),
        providers=providers,
        limits=LimitsConfig(**(raw.get("limits") or {})),
        capture=CaptureConfig(**(raw.get("capture") or {})),
        voice=VoiceConfig(**(raw.get("voice") or {})),
        safety=SafetyConfig(**(raw.get("safety") or {})),
        logging=LoggingConfig(**(raw.get("logging") or {})),
    )


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    """Persist non-sensitive configuration back to JSON."""
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with cfg_path.open("w", encoding="utf-8") as fh:
        json.dump(cfg.to_dict(), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return cfg_path


def get_secret(secret_name: str) -> str | None:
    """Retrieve a secret from env var override first, then OS keyring."""
    if not secret_name:
        return None
    env_val = os.environ.get(secret_name)
    if env_val:
        return env_val
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError:
        return None
    val = keyring.get_password(SERVICE_NAME, secret_name)
    if val:
        return val
    return keyring.get_password(LEGACY_SERVICE_NAME, secret_name)


def set_secret(secret_name: str, value: str) -> None:
    """Store a secret securely in the OS credential vault via keyring."""
    if not secret_name:
        raise ValueError("secret_name must be non-empty")
    if not value:
        raise ValueError("secret value must be non-empty")
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "The 'keyring' package is required for encrypted API key storage."
        ) from exc
    keyring.set_password(SERVICE_NAME, secret_name, value)


def delete_secret(secret_name: str) -> None:
    """Delete a secret from the OS credential vault via keyring."""
    if not secret_name:
        return
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "The 'keyring' package is required to delete stored API keys."
        ) from exc
    keyring.delete_password(SERVICE_NAME, secret_name)
