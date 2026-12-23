"""High-precision visual grounder: locates a target description on a fresh full-res screenshot."""

from __future__ import annotations

import json
import re

from google import genai
from google.genai import types

from skydive.core.coords import NormBox, clamp_norm
from skydive.pal.interfaces import FrameData

_GROUNDING_PROMPT = """你是高精度桌面视觉定位器。给定一张完整桌面截图和一个目标描述，找出该目标的精确中心点坐标和边界框。
坐标系为 0~1000 归一化坐标（左上角 (0,0)，右下角 (1000,1000)）。
严格只返回 JSON：
{"found": true, "x": 500, "y": 400, "box": [480, 380, 520, 420], "label": "目标名称"}
如果画面里确实找不到目标，返回：
{"found": false, "reason": "未找到原因"}"""

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def parse_grounding_json(raw: str) -> dict:
    m = _FENCE_RE.search(raw or "")
    cleaned = m.group(1).strip() if m else (raw or "").strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        return {"found": False, "reason": "invalid json"}
    if not data.get("found"):
        return {"found": False, "reason": str(data.get("reason", "未找到目标"))}
    x = clamp_norm(float(data["x"]))
    y = clamp_norm(float(data["y"]))
    raw_box = data.get("box")
    box = None
    if isinstance(raw_box, list) and len(raw_box) == 4:
        box = NormBox(
            float(raw_box[0]),
            float(raw_box[1]),
            float(raw_box[2]),
            float(raw_box[3]),
        ).normalized()
    else:
        box = NormBox(x - 18, y - 18, x + 18, y + 18).normalized()
    return {
        "found": True,
        "x": x,
        "y": y,
        "box": box,
        "label": str(data.get("label", "")),
    }


class VisionGrounder:
    """Uses Gemini Flash/Pro on a fresh crisp screenshot to pinpoint exact click coordinates."""

    def __init__(self, *, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self._client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        self.model = model or "gemini-2.5-flash"

    def locate(self, frame: FrameData, target_description: str) -> dict:
        resp = self._client.models.generate_content(
            model=self.model,
            contents=[
                types.Part.from_bytes(data=frame.jpeg_bytes, mime_type="image/jpeg"),
                f"请定位画面中的目标：{target_description}",
            ],
            config=types.GenerateContentConfig(
                system_instruction=_GROUNDING_PROMPT,
                response_mime_type="application/json",
                temperature=0.0,
            ),
        )
        return parse_grounding_json(resp.text or "")
