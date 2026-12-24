"""Unified action JSON protocol and rule-based high-risk classification."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from eidol.core.coords import NormBox, clamp_norm


class RunMode(str, Enum):
    """Execution mode controlling overlay hints vs direct control."""

    AUTO = "auto"    # 自动操控模式：不画框，直接执行
    GUIDE = "guide"  # 教学/指引模式：透明画框提示


class ActionType(str, Enum):
    """Standardized cross-platform action types."""

    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    MOVE = "move"
    DRAG = "drag"
    SCROLL = "scroll"
    TYPE_TEXT = "type_text"
    HOTKEY = "hotkey"
    WAIT = "wait"
    HIGHLIGHT = "highlight"
    OPEN_URL = "open_url"
    OPEN_APP = "open_app"
    CREATE_FILE = "create_file"
    DONE = "done"
    ASK_USER = "ask_user"


@dataclass(slots=True)
class Action:
    """A single normalized desktop action emitted by any model adapter."""

    type: ActionType
    target_id: int | None = None
    x: float | None = None
    y: float | None = None
    end_x: float | None = None
    end_y: float | None = None
    box: NormBox | None = None
    text: str = ""
    url: str = ""
    app_name: str = ""
    file_path: str = ""
    keys: list[str] = field(default_factory=list)
    scroll_delta: int = 0
    duration_ms: int = 0
    reason: str = ""
    high_risk: bool = False
    risk_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type.value,
            "reason": self.reason,
            "high_risk": self.high_risk,
        }
        if self.target_id is not None:
            payload["target_id"] = self.target_id
        if self.x is not None:
            payload["x"] = self.x
        if self.y is not None:
            payload["y"] = self.y
        if self.end_x is not None:
            payload["end_x"] = self.end_x
        if self.end_y is not None:
            payload["end_y"] = self.end_y
        if self.box is not None:
            payload["box"] = [self.box.x1, self.box.y1, self.box.x2, self.box.y2]
        if self.text:
            payload["text"] = self.text
        if self.url:
            payload["url"] = self.url
        if self.app_name:
            payload["app_name"] = self.app_name
        if self.file_path:
            payload["path"] = self.file_path
        if self.keys:
            payload["keys"] = list(self.keys)
        if self.scroll_delta:
            payload["scroll_delta"] = self.scroll_delta
        if self.duration_ms:
            payload["duration_ms"] = self.duration_ms
        if self.risk_reasons:
            payload["risk_reasons"] = list(self.risk_reasons)
        return payload


@dataclass(slots=True)
class ActionPlan:
    """Normalized response envelope from any model adapter."""

    thought: str
    actions: list[Action]
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0


class ProtocolError(ValueError):
    """Raised when model output cannot be parsed into a valid ActionPlan."""


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_json_fences(raw: str) -> str:
    cleaned = _ANSI_RE.sub("", raw or "").strip()
    match = _FENCE_RE.search(cleaned)
    if match:
        return match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1].strip()
    return cleaned


def _opt_norm(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError(f"Field '{name}' must be a number, got {type(value).__name__}")
    return clamp_norm(float(value))


def _parse_box(value: Any) -> NormBox | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 4:
        raise ProtocolError("Field 'box' must be a list of 4 numbers [x1, y1, x2, y2]")
    vals = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ProtocolError("Field 'box' entries must be numbers")
        vals.append(float(item))
    return NormBox(vals[0], vals[1], vals[2], vals[3]).normalized()


def _parse_action(item: Any) -> Action:
    if not isinstance(item, dict):
        raise ProtocolError("Each action must be a JSON object")
    raw_type = item.get("type")
    try:
        action_type = ActionType(str(raw_type).lower())
    except ValueError as exc:
        raise ProtocolError(f"Unsupported action type: {raw_type!r}") from exc

    keys_raw = item.get("keys") or []
    if not isinstance(keys_raw, list) or not all(isinstance(k, str) for k in keys_raw):
        raise ProtocolError("Field 'keys' must be a list of strings")

    raw_tid = item.get("target_id")
    target_id: int | None = None
    if raw_tid is not None and not isinstance(raw_tid, bool):
        try:
            tid_val = int(raw_tid)
            if tid_val >= 1:
                target_id = tid_val
        except (TypeError, ValueError):
            pass

    return Action(
        type=action_type,
        target_id=target_id,
        x=_opt_norm(item.get("x"), "x"),
        y=_opt_norm(item.get("y"), "y"),
        end_x=_opt_norm(item.get("end_x"), "end_x"),
        end_y=_opt_norm(item.get("end_y"), "end_y"),
        box=_parse_box(item.get("box")),
        text=str(item.get("text", "")),
        url=str(item.get("url", "")),
        app_name=str(item.get("app_name", "")),
        file_path=str(item.get("path", "") or item.get("file_path", "")),
        keys=[k.strip().lower() for k in keys_raw if k.strip()],
        scroll_delta=int(item.get("scroll_delta", 0) or 0),
        duration_ms=int(item.get("duration_ms", 0) or 0),
        reason=str(item.get("reason", "")),
        high_risk=bool(item.get("high_risk", False)),
    )


def parse_action_payload(raw_text: str) -> ActionPlan:
    """Parse raw model JSON text into a validated ActionPlan."""
    cleaned = _strip_json_fences(raw_text)
    try:
        data = json.loads(cleaned, strict=False)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"Invalid JSON payload: {exc}") from exc

    if not isinstance(data, dict):
        raise ProtocolError("Top-level action payload must be a JSON object")

    raw_actions = data.get("actions")
    if raw_actions is None and "type" in data:
        raw_actions = [data]
    if not isinstance(raw_actions, list) or not raw_actions:
        raise ProtocolError("Payload must contain a non-empty 'actions' list")

    actions = [_parse_action(a) for a in raw_actions]
    return ActionPlan(
        thought=str(data.get("thought", "")),
        actions=actions,
    )


def _normalize_combo(keys: list[str]) -> str:
    return "+".join(sorted(k.strip().lower() for k in keys if k.strip()))


def classify_action_risk(
    action: Action,
    high_risk_hotkeys: list[str],
    high_risk_command_keywords: list[str],
    *,
    target_label: str = "",
    high_risk_click_keywords: list[str] | None = None,
) -> list[str]:
    """Return human-readable risk reasons if an action requires confirmation."""
    reasons: list[str] = []

    if action.type == ActionType.HOTKEY and action.keys:
        actual = _normalize_combo(action.keys)
        blocked = {_normalize_combo(hk.split("+")): hk for hk in high_risk_hotkeys}
        if actual in blocked:
            reasons.append(f"命中高危快捷键黑名单: {blocked[actual]}")

    if action.type == ActionType.TYPE_TEXT and action.text:
        lowered = action.text.lower()
        for kw in high_risk_command_keywords:
            if kw.lower() in lowered:
                reasons.append(f"命中高危命令关键词: {kw.strip()}")
                break

    if (
        action.type in (ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.RIGHT_CLICK)
        and target_label
        and high_risk_click_keywords
    ):
        lowered_label = target_label.lower()
        for kw in high_risk_click_keywords:
            kw_s = kw.strip()
            if kw_s and kw_s.lower() in lowered_label:
                reasons.append(f"命中高危语义按钮: {kw_s} ({target_label[:24]})")
                break

    action.risk_reasons = reasons
    if reasons:
        action.high_risk = True
    return reasons
