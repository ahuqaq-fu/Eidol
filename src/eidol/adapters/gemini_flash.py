"""Gemini 3 / 3.1 multimodal stepped adapter (supports screenshot + native voice WAV)."""

from __future__ import annotations

from google import genai
from google.genai import types

from eidol.adapters.base import SYSTEM_PROMPT, StepModelAdapter
from eidol.core.protocol import ActionPlan, parse_action_payload
from eidol.core.safety import estimate_cost_usd
from eidol.pal.interfaces import FrameData, UIElement


_QUOTA_EXHAUSTED_MODELS: set[str] = set()


class GeminiFlashAdapter(StepModelAdapter):
    """High-speed multimodal adapter supporting Gemini 3 Flash / 3.1 Flash Lite / Gemini 4."""

    provider_name = "gemini_flash"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3-flash-preview",
        api_version: str = "v1beta",
        provider_name: str = "gemini_flash",
    ) -> None:
        if not api_key:
            raise ValueError("未配置 GEMINI_API_KEY，请先在控制台“密钥设置”中加密保存。")
        self.provider_name = provider_name
        self.model_name = model or "gemini-3-flash-preview"
        http_opts = types.HttpOptions(api_version=api_version) if api_version else None
        self._client = genai.Client(api_key=api_key, http_options=http_opts)
        self._turns: list[tuple[str, str]] = []

    def reset_session(self) -> None:
        self._turns.clear()

    async def next_plan(
        self,
        *,
        instruction: str,
        frame: FrameData,
        mode: str,
        history: list[str],
        ui_elements: list[UIElement] | None = None,
        audio_wav: bytes | None = None,
    ) -> ActionPlan:
        context_lines = [
            f"用户指令: {instruction or '(请直接听取附带的用户语音指令并执行)'}",
            f"运行模式: {'教学指引(画框为主)' if mode == 'guide' else '自动操控(直接执行)'}",
        ]
        if history:
            context_lines.append("已执行历史:\n" + "\n".join(history[-8:]))
        if ui_elements:
            hints = [
                f"[{idx}] {el.control_type}:{el.name} center=({(el.box.x1 + el.box.x2) / 2:.0f},{(el.box.y1 + el.box.y2) / 2:.0f}) box=[{el.box.x1:.0f},{el.box.y1:.0f},{el.box.x2:.0f},{el.box.y2:.0f}]"
                for idx, el in enumerate(ui_elements[:40], start=1)
            ]
            context_lines.append("可见控件参考(优先用target_id编号，或用center坐标):\n" + "\n".join(hints))

        user_prompt = "\n\n".join(context_lines)
        contents: list = []
        # Include recent task turns for true multi-turn continuity (text-only for past turns to stay fast)
        for prev_user, prev_model in self._turns[-4:]:
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=prev_user)]))
            contents.append(types.Content(role="model", parts=[types.Part.from_text(text=prev_model)]))

        curr_parts: list = [types.Part.from_bytes(data=frame.jpeg_bytes, mime_type="image/jpeg")]
        if audio_wav:
            curr_parts.append(types.Part.from_bytes(data=audio_wav, mime_type="audio/wav"))
        curr_parts.append(types.Part.from_text(text=user_prompt))
        contents.append(types.Content(role="user", parts=curr_parts))

        def _make_cfg(*, with_thinking: bool) -> types.GenerateContentConfig:
            kwargs: dict = {
                "system_instruction": SYSTEM_PROMPT,
                "response_mime_type": "application/json",
                "temperature": 0.1,
                "max_output_tokens": 512,
            }
            if with_thinking:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")
            return types.GenerateContentConfig(**kwargs)

        active_model = self.model_name
        if active_model in _QUOTA_EXHAUSTED_MODELS and active_model != "gemini-3.1-flash-lite-preview":
            active_model = "gemini-3.1-flash-lite-preview"
        gen_cfg = _make_cfg(with_thinking=True)
        try:
            response = await self._client.aio.models.generate_content(
                model=active_model,
                contents=contents,
                config=gen_cfg,
            )
        except Exception as exc:
            err_str = str(exc)
            # Fallback if an older/custom model rejects thinking_level.
            if "thinking" in err_str.lower() or "400" in err_str:
                response = await self._client.aio.models.generate_content(
                    model=active_model,
                    contents=contents,
                    config=_make_cfg(with_thinking=False),
                )
            # Auto-fallback to fast lite model when daily free-tier Flash quota hits 429.
            elif "429" in err_str and active_model != "gemini-3.1-flash-lite-preview":
                _QUOTA_EXHAUSTED_MODELS.add(active_model)
                active_model = "gemini-3.1-flash-lite-preview"
                response = await self._client.aio.models.generate_content(
                    model=active_model,
                    contents=contents,
                    config=_make_cfg(with_thinking=True),
                )
            else:
                raise

        raw_text = response.text or ""
        plan = parse_action_payload(raw_text)
        self._turns.append((user_prompt[:500], raw_text[:600]))

        usage = getattr(response, "usage_metadata", None)
        if usage is not None:
            plan.input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
            plan.output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
            plan.estimated_cost_usd = estimate_cost_usd(
                self.provider_name,
                self.model_name,
                plan.input_tokens,
                plan.output_tokens,
            )
        return plan
