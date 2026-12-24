"""Model router factory for all high-intelligence brains (Gemini 3/4, GPT/OpenAI, Local CLI, Ollama)."""

from __future__ import annotations

from skydive.adapters.base import StepModelAdapter
from skydive.adapters.cli_adapter import LocalCLIAdapter
from skydive.adapters.gemini_flash import GeminiFlashAdapter
from skydive.adapters.openai_compat import OpenAICompatAdapter
from skydive.core.config import AppConfig, get_secret


_OPENAI_COMPAT_PROVIDERS = {
    "openai_compat",
    "openai_api",
    "qwen_dashscope",
    "doubao_ark",
    "deepseek",
    "zhipu_glm",
    "kimi_moonshot",
    "openrouter",
    "ollama",
}


def create_step_adapter(cfg: AppConfig, provider_name: str | None = None) -> StepModelAdapter:
    """Instantiate the selected brain adapter using encrypted secrets or local CLI."""
    name = provider_name or cfg.active_provider
    pcfg = cfg.providers.get(name)
    if pcfg is None:
        raise ValueError(f"未知模型提供方: {name}")

    secret = get_secret(pcfg.secret_name) if pcfg.secret_name else ""

    if name in ("gemini_flash", "gemini_lite"):
        return GeminiFlashAdapter(
            api_key=secret or "",
            model=pcfg.model,
            api_version=pcfg.api_version or "v1beta",
            provider_name=name,
        )
    if name in _OPENAI_COMPAT_PROVIDERS:
        return OpenAICompatAdapter(
            provider_name=name,
            model=pcfg.model,
            base_url=pcfg.base_url,
            api_key=secret or "",
        )
    if name == "cli_agy":
        return LocalCLIAdapter(cli_tool="agy", model=pcfg.model)
    if name == "cli_gemini":
        return LocalCLIAdapter(cli_tool="gemini", model=pcfg.model)
    if name == "cli_codex":
        return LocalCLIAdapter(cli_tool="codex", model=pcfg.model)
    if name == "cli_claude":
        return LocalCLIAdapter(cli_tool="claude", model=pcfg.model)
    raise ValueError(f"不支持的模型提供方: {name}")
