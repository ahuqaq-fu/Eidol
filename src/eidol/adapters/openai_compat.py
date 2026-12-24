"""OpenAI-compatible & local Ollama stepped vision adapter."""

from __future__ import annotations

import base64

from openai import AsyncOpenAI

from eidol.adapters.base import SYSTEM_PROMPT, StepModelAdapter
from eidol.core.protocol import ActionPlan, parse_action_payload
from eidol.core.safety import estimate_cost_usd
from eidol.pal.interfaces import FrameData, UIElement


class OpenAICompatAdapter(StepModelAdapter):
    """Supports DashScope/Doubao/proxies and local Ollama (/v1) endpoints."""

    def __init__(
        self,
        *,
        provider_name: str,
        model: str,
        base_url: str,
        api_key: str = "",
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model
        if not model:
            raise ValueError(f"提供方 {provider_name} 未配置模型名称。")
        if provider_name != "ollama" and not api_key:
            raise ValueError(f"提供方 {provider_name} 未配置 API Key，请先在“密钥设置”中加密保存。")
        self._client = AsyncOpenAI(
            api_key=api_key or "ollama",
            base_url=base_url or None,
            timeout=25.0,
        )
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
        audio_wav: bytes | None = None,  # noqa: ARG002
    ) -> ActionPlan:
        b64_img = base64.b64encode(frame.jpeg_bytes).decode("ascii")
        context_lines = [
            f"用户指令: {instruction}",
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
        messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for prev_user, prev_assistant in self._turns[-4:]:
            messages.append({"role": "user", "content": prev_user})
            messages.append({"role": "assistant", "content": prev_assistant})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"},
                    },
                ],
            }
        )
        try:
            resp = await self._client.chat.completions.create(
                model=self.model_name,
                temperature=0.1,
                max_tokens=512,
                response_format={"type": "json_object"},
                messages=messages,
            )
        except Exception as first_exc:
            try:
                resp = await self._client.chat.completions.create(
                    model=self.model_name,
                    temperature=0.1,
                    max_tokens=512,
                    messages=messages,
                )
            except Exception as second_exc:
                # Graceful fallback for text-only endpoints (e.g. DeepSeek text chat):
                # drive desktop purely via UIA + Windows native OCR element coordinates.
                err_low = f"{first_exc} {second_exc}".lower()
                if any(k in err_low for k in ("image", "vision", "multimodal", "400", "content")):
                    text_messages = list(messages[:-1]) + [
                        {
                            "role": "user",
                            "content": user_prompt + "\n\n（当前模型为纯文本端点，请直接依据上方 UIA 控件与 OCR 文字坐标精准操作）",
                        }
                    ]
                    resp = await self._client.chat.completions.create(
                        model=self.model_name,
                        temperature=0.1,
                        max_tokens=512,
                        messages=text_messages,
                    )
                else:
                    raise

        content = resp.choices[0].message.content or ""
        plan = parse_action_payload(content)
        self._turns.append((user_prompt[:500], content[:600]))

        usage = getattr(resp, "usage", None)
        if usage is not None:
            plan.input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
            plan.output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            plan.estimated_cost_usd = estimate_cost_usd(
                self.provider_name,
                self.model_name,
                plan.input_tokens,
                plan.output_tokens,
            )
        return plan
