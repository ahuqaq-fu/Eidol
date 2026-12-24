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
        return f"{mark} {self.title} [{self.badge}]"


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
                    f"走本机 {plan_desc} 额度，0 API 费；已打通同任务多轮连续记忆。"
                    if logged_in
                    else "已装 Codex CLI 但未登录，请在终端运行 codex login 绑定你的 ChatGPT Plus/Pro 账号。"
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
                    f"走本机 {plan_desc} 额度，0 API 费；已打通同任务多轮连续记忆。"
                    if logged_in
                    else "已装 Gemini CLI 但未登录，请在终端运行 gemini 登录你的 Google Pro / Ultra 账号。"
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
                    f"走本机 {plan_desc} 额度，0 API 费；已打通同任务多轮连续记忆。"
                    if logged_in
                    else "已装 Claude CLI 但未登录，请在终端运行 claude 登录你的 Claude Pro / Max 账号。"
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
                quota_note="走本机 Antigravity 客户端登录的 Google / AI Ultra / Pro 订阅额度，0 API 费。",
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
                "走 Google AI Studio API Key（免费层有日限额，超额自动降级 Flash-Lite；1~2.5秒/步，已打通多轮记忆）。"
                if has_gemini_key
                else "未配置 GEMINI_API_KEY：点右上角“密钥保险箱”填入 Google AI Studio 免费 Key 即可 1~2 秒极速响应。"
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
                "走 Google AI Studio API Key，1 秒级极速响应、免费额度更宽松，已打通多轮记忆。"
                if has_gemini_key
                else "未配置 GEMINI_API_KEY：在“密钥保险箱”填入免费 Key 即可使用。"
            ),
            detected_model="gemini-3.1-flash-lite-preview",
        )
    )

    # 6) Mainstream cloud API providers (Qwen / Doubao / DeepSeek / Zhipu GLM / Kimi / OpenAI / OpenRouter / Custom)
    cloud_specs = [
        ("qwen_dashscope", "通义千问 (阿里云百炼)", "DASHSCOPE_API_KEY", "qwen-vl-max", "走阿里云百炼 API 余额（推荐 qwen-vl-max 视觉模型，已打通多轮记忆）。"),
        ("doubao_ark", "豆包 (火山方舟)", "ARK_API_KEY", "doubao-1-5-vision-pro-32k-250115", "走火山方舟 API 余额（可填视觉模型名或推理接入点 ep-xxx，已打通多轮记忆）。"),
        ("deepseek", "DeepSeek", "DEEPSEEK_API_KEY", "deepseek-chat", "走 DeepSeek API 余额（纯文本端点自动结合 UIA + Windows 原生 OCR 坐标精准操控）。"),
        ("zhipu_glm", "智谱 GLM", "ZHIPU_API_KEY", "glm-4v-plus", "走智谱开放平台 API 余额（推荐 glm-4v-plus 视觉模型，已打通多轮记忆）。"),
        ("kimi_moonshot", "Kimi (月之暗面)", "MOONSHOT_API_KEY", "moonshot-v1-8k-vision-preview", "走月之暗面 API 余额（支持视觉看屏与多轮记忆）。"),
        ("openai_api", "OpenAI GPT (官方 API)", "OPENAI_API_KEY", "gpt-4.1", "走 OpenAI 官方 API 按量计费（推荐 gpt-4.1 / gpt-4o，已打通多轮记忆）。"),
        ("openrouter", "OpenRouter / 硅基流动等中转", "OPENROUTER_API_KEY", "openai/gpt-4o", "走 OpenRouter 或第三方聚合 API，可自定义 Base URL 与任意视觉模型。"),
        ("openai_compat", "自定义 OpenAI 兼容接口", "OPENAI_COMPAT_API_KEY", "qwen-vl-max", "自定义任意兼容 OpenAI 协议的接口地址与模型名。"),
    ]
    for pkey, title, secret_name, default_model, note_ready in cloud_specs:
        has_key = bool(get_secret(secret_name))
        pcfg = cfg.providers.get(pkey)
        results.append(
            ProviderStatus(
                key=pkey,
                title=title,
                available=has_key,
                badge="API · 已配置" if has_key else "未填 Key",
                quota_note=(
                    note_ready
                    if has_key
                    else f"点右上角“密钥”填入 {title} 的 API Key 即可使用（官方地址已预设，无需手动查文档）。"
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
                quota_note=f"检测到本机 Ollama 在线（推荐模型：{best_ol}），100% 本地显卡运行，完全免费且隐私不出机，已打通多轮记忆。",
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
