"""Automatic local environment & subscription/quota detector.

Runs on any user's machine to discover which AI brains are actually installed,
signed in, or configured — and explains clearly which subscription/quota each uses
(ChatGPT Plus/Pro/Team, Google Pro/Ultra, Claude Pro/Max, API Key, or local Ollama).
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from skydive.core.config import AppConfig, get_secret


@dataclass(slots=True)
class ProviderStatus:
    key: str
    title: str
    available: bool
    badge: str
    quota_note: str
    detected_model: str = ""

    @property
    def dropdown_label(self) -> str:
        mark = "✓" if self.available else "○"
        return f"{mark} {self.title} · {self.badge}"


def _which_cli(tool: str) -> str | None:
    if tool == "codex" and sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            native = (
                Path(appdata)
                / "npm"
                / "node_modules"
                / "@openai"
                / "codex"
                / "vendor"
                / "x86_64-pc-windows-msvc"
                / "bin"
                / "codex.exe"
            )
            if native.exists():
                return str(native)
    return (
        shutil.which(tool)
        or shutil.which(f"{tool}.exe")
        or shutil.which(f"{tool}.cmd")
        or shutil.which(f"{tool}.ps1")
    )


def _decode_jwt_payload(token: str) -> dict:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64.encode("ascii"))
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _detect_codex_plan() -> tuple[bool, str]:
    """Read local Codex CLI login state & ChatGPT subscription tier without exposing tokens."""
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    auth_file = codex_home / "auth.json"
    if not auth_file.exists():
        return False, "未登录，终端运行 codex login 即可绑定"
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return True, "ChatGPT 订阅额度"
    if not isinstance(data, dict):
        return False, "未登录"

    # Check OAuth tokens (ChatGPT Plus / Pro / Team / Enterprise / Free)
    tokens = data.get("tokens")
    if isinstance(tokens, dict):
        for tk_key in ("id_token", "access_token"):
            tk = tokens.get(tk_key)
            if isinstance(tk, str) and tk:
                claims = _decode_jwt_payload(tk)
                auth_claim = claims.get("https://api.openai.com/auth")
                if isinstance(auth_claim, dict):
                    plan = str(auth_claim.get("chatgpt_plan_type") or "").strip().lower()
                    plan_map = {
                        "plus": "ChatGPT Plus 订阅",
                        "pro": "ChatGPT Pro 订阅",
                        "team": "ChatGPT Team 订阅",
                        "enterprise": "ChatGPT Enterprise 订阅",
                        "edu": "ChatGPT Edu 订阅",
                        "free": "ChatGPT Free 账号",
                    }
                    if plan in plan_map:
                        return True, plan_map[plan]
                    if plan:
                        return True, f"ChatGPT {plan.capitalize()} 订阅"
        return True, "ChatGPT 账号订阅"

    if data.get("OPENAI_API_KEY"):
        return True, "OpenAI API Key 按量计费"
    return False, "未登录，终端运行 codex login 即可绑定"


def _detect_gemini_cli_login() -> tuple[bool, str]:
    gemini_dir = Path.home() / ".gemini"
    for fname in ("oauth_creds.json", "google_accounts.json", "settings.json"):
        if (gemini_dir / fname).exists():
            return True, "Google 账号订阅 (Pro / Ultra / Code Assist)"
    if os.environ.get("GEMINI_API_KEY"):
        return True, "Gemini API Key"
    return False, "未登录，终端运行 gemini 登录 Google 账号"


def _detect_claude_cli_login() -> tuple[bool, str]:
    claude_dir = Path.home() / ".claude"
    if (claude_dir / ".credentials.json").exists() or (Path.home() / ".claude.json").exists():
        return True, "Claude 订阅 (Pro / Max)"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return True, "Anthropic API Key 按量计费"
    return False, "未登录，终端运行 claude 登录账号"


def _detect_ollama_models(base_url: str) -> list[str]:
    root = (base_url or "http://127.0.0.1:11434/v1").rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    url = f"{root}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=0.45) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        models = [str(m.get("name", "")) for m in payload.get("models", []) if m.get("name")]
        # Prefer vision-capable local models first
        models.sort(key=lambda n: (0 if any(k in n.lower() for k in ("vl", "vision", "llava", "minicpm", "gemma3", "qwen2.5vl")) else 1, n))
        return models
    except Exception:
        return []


def detect_available_providers(cfg: AppConfig) -> list[ProviderStatus]:
    """Scan current PC for installed CLIs, subscriptions, API keys, and local Ollama models."""
    results: list[ProviderStatus] = []

    # 1) OpenAI Codex CLI (ChatGPT Plus / Pro / Team / Enterprise)
    if _which_cli("codex"):
        logged_in, plan_desc = _detect_codex_plan()
        results.append(
            ProviderStatus(
                key="cli_codex",
                title="本机 Codex CLI",
                available=logged_in,
                badge=plan_desc if logged_in else "未登录",
                quota_note=(
                    f"使用本机 {plan_desc} 额度，无额外 API 费用。"
                    if logged_in
                    else "已安装 Codex CLI 但未登录，请在终端运行 codex login 绑定账号。"
                ),
            )
        )
    else:
        results.append(
            ProviderStatus(
                key="cli_codex",
                title="本机 Codex CLI",
                available=False,
                badge="未安装",
                quota_note="未检测到 Codex CLI。有 ChatGPT Plus/Pro 订阅时，终端执行 npm i -g @openai/codex && codex login 即可免费复用套餐。",
            )
        )

    # 2) Google Gemini CLI (Google Pro / Ultra / Code Assist)
    if _which_cli("gemini"):
        logged_in, plan_desc = _detect_gemini_cli_login()
        results.append(
            ProviderStatus(
                key="cli_gemini",
                title="本机 Gemini CLI",
                available=logged_in,
                badge="Google Pro/Ultra 订阅" if logged_in else "未登录",
                quota_note=(
                    f"使用本机 {plan_desc} 额度，无额外 API 费用。"
                    if logged_in
                    else "已安装 Gemini CLI 但未登录，请在终端运行 gemini 登录账号。"
                ),
            )
        )
    else:
        results.append(
            ProviderStatus(
                key="cli_gemini",
                title="本机 Gemini CLI",
                available=False,
                badge="未安装",
                quota_note="未检测到 Gemini CLI。有 Google Pro / Ultra 订阅时，终端执行 npm i -g @google/gemini-cli 登录即可复用套餐。",
            )
        )

    # 3) Anthropic Claude Code CLI (Claude Pro / Max)
    if _which_cli("claude"):
        logged_in, plan_desc = _detect_claude_cli_login()
        results.append(
            ProviderStatus(
                key="cli_claude",
                title="本机 Claude CLI",
                available=logged_in,
                badge=plan_desc if logged_in else "未登录",
                quota_note=(
                    f"使用本机 {plan_desc} 额度，无额外 API 费用。"
                    if logged_in
                    else "已安装 Claude CLI 但未登录，请在终端运行 claude 登录账号。"
                ),
            )
        )
    else:
        results.append(
            ProviderStatus(
                key="cli_claude",
                title="本机 Claude CLI",
                available=False,
                badge="未安装",
                quota_note="未检测到 Claude CLI。有 Claude Pro / Max 订阅时，终端执行 npm i -g @anthropic-ai/claude-code 登录即可复用套餐。",
            )
        )

    # 4) Antigravity CLI
    if _which_cli("agy"):
        results.append(
            ProviderStatus(
                key="cli_agy",
                title="本机 Antigravity CLI",
                available=True,
                badge="Antigravity 订阅",
                quota_note="使用本机 Antigravity 客户端登录的订阅额度，无额外 API 费用。",
            )
        )
    else:
        results.append(
            ProviderStatus(
                key="cli_agy",
                title="本机 Antigravity CLI",
                available=False,
                badge="未安装",
                quota_note="未检测到 agy CLI（安装 Google Antigravity 后自动可用）。",
            )
        )

    # 5) Gemini 3 Flash & 3.1 Flash-Lite (Google AI Studio API Key)
    has_gemini_key = bool(get_secret("GEMINI_API_KEY"))
    results.append(
        ProviderStatus(
            key="gemini_flash",
            title="Gemini 3 Flash",
            available=has_gemini_key,
            badge="API Key 极速 · 已配置" if has_gemini_key else "未填 Key",
            quota_note=(
                "使用 Google AI Studio API Key，免费层有日限额，超额自动切换 Flash-Lite。"
                if has_gemini_key
                else "点击右上角“密钥”填入 Google AI Studio API Key 即可使用。"
            ),
            detected_model="gemini-3-flash-preview",
        )
    )
    results.append(
        ProviderStatus(
            key="gemini_lite",
            title="Gemini 3.1 Flash-Lite",
            available=has_gemini_key,
            badge="API Key 1秒极速 · 已配置" if has_gemini_key else "未填 Key",
            quota_note=(
                "使用 Google AI Studio API Key，低延迟轻量模型。"
                if has_gemini_key
                else "点击右上角“密钥”填入 Google AI Studio API Key 即可使用。"
            ),
            detected_model="gemini-3.1-flash-lite-preview",
        )
    )

    # 6) Mainstream cloud API providers (Qwen / Doubao / DeepSeek / Zhipu GLM / Kimi / OpenAI / OpenRouter / Custom)
    cloud_specs = [
        ("qwen_dashscope", "通义千问", "DASHSCOPE_API_KEY", "qwen-vl-max", "使用阿里云百炼 API 余额计费，默认模型 qwen-vl-max。"),
        ("doubao_ark", "豆包", "ARK_API_KEY", "doubao-1-5-vision-pro-32k-250115", "使用火山方舟 API 余额计费，支持视觉模型名或接入点 ID。"),
        ("deepseek", "DeepSeek", "DEEPSEEK_API_KEY", "deepseek-chat", "使用 DeepSeek API 余额计费，结合系统控件与本地 OCR 定位。"),
        ("zhipu_glm", "智谱 GLM", "ZHIPU_API_KEY", "glm-4v-plus", "使用智谱开放平台 API 余额计费，默认模型 glm-4v-plus。"),
        ("kimi_moonshot", "Kimi", "MOONSHOT_API_KEY", "moonshot-v1-8k-vision-preview", "使用月之暗面 API 余额计费。"),
        ("openai_api", "OpenAI GPT", "OPENAI_API_KEY", "gpt-4.1", "使用 OpenAI 官方 API 余额计费，默认模型 gpt-4.1。"),
        ("openrouter", "OpenRouter", "OPENROUTER_API_KEY", "openai/gpt-4o", "使用 OpenRouter 或聚合中转 API 余额计费，可自定义地址与模型。"),
        ("openai_compat", "自定义兼容接口", "OPENAI_COMPAT_API_KEY", "qwen-vl-max", "使用自定义 OpenAI 兼容协议接口地址与模型。"),
    ]
    for pkey, title, secret_name, default_model, note_ready in cloud_specs:
        has_key = bool(get_secret(secret_name))
        pcfg = cfg.providers.get(pkey)
        results.append(
            ProviderStatus(
                key=pkey,
                title=title,
                available=has_key,
                badge="已配置" if has_key else "未填 Key",
                quota_note=(
                    note_ready
                    if has_key
                    else f"点击右上角“密钥”填入 {title} 的 API Key 即可使用，官方地址已预设。"
                ),
                detected_model=pcfg.model if (pcfg and pcfg.model) else default_model,
            )
        )

    # 7) Local Ollama (Offline Free)
    ol_cfg = cfg.providers.get("ollama")
    ol_models = _detect_ollama_models(ol_cfg.base_url if ol_cfg else "http://127.0.0.1:11434/v1")
    if ol_models:
        best_ol = ol_models[0]
        results.append(
            ProviderStatus(
                key="ollama",
                title="本地 Ollama",
                available=True,
                badge=f"离线免费 · {len(ol_models)}个模型",
                quota_note=f"本机 Ollama 在线，推荐模型 {best_ol}，本地显卡离线免费运行。",
                detected_model=best_ol,
            )
        )
    else:
        results.append(
            ProviderStatus(
                key="ollama",
                title="本地 Ollama",
                available=False,
                badge="未启动",
                quota_note="未检测到本地 Ollama (127.0.0.1:11434)。安装 Ollama 并拉取视觉模型（如 ollama run qwen2.5vl:7b）即可离线免费用。",
                detected_model=ol_cfg.model if ol_cfg else "qwen2.5vl:7b",
            )
        )

    # Put ready-to-use providers at the top while preserving priority order
    results.sort(key=lambda item: (0 if item.available else 1))
    return results
