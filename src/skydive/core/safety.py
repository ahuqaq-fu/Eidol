"""Budget/fuse tracker, cost estimation, and text-only action logger."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from skydive.core.config import LimitsConfig, LoggingConfig

# Approximate USD per 1M tokens (input, output) for local cost guarding.
_MODEL_RATES_PER_M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-4-live": (0.50, 2.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "qwen-vl-max": (0.40, 1.20),
    "qwen-vl-plus": (0.20, 0.60),
}


def estimate_cost_usd(
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Estimate USD cost for a model call; local Ollama is always $0."""
    if provider == "ollama":
        return 0.0
    m = model.lower()
    in_rate, out_rate = (0.30, 1.20)
    for key, rates in _MODEL_RATES_PER_M.items():
        if key in m:
            in_rate, out_rate = rates
            break
    return (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0


@dataclass(slots=True)
class BudgetSnapshot:
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class TaskBudgetTracker:
    """Enforces customizable step count and USD cost circuit breakers."""

    def __init__(self, limits: LimitsConfig) -> None:
        self.limits = limits
        self.snapshot = BudgetSnapshot()

    def record_usage(
        self,
        *,
        step_inc: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        self.snapshot.steps += max(0, step_inc)
        self.snapshot.input_tokens += max(0, input_tokens)
        self.snapshot.output_tokens += max(0, output_tokens)
        self.snapshot.cost_usd += max(0.0, cost_usd)

    def check_fused(self) -> str | None:
        """Return fuse reason if any limit is exceeded, else None."""
        if (
            self.limits.max_steps_per_task > 0
            and self.snapshot.steps >= self.limits.max_steps_per_task
        ):
            return f"已达到单次步数上限 ({self.snapshot.steps}/{self.limits.max_steps_per_task})"
        if (
            self.limits.max_cost_usd_per_task > 0
            and self.snapshot.cost_usd >= self.limits.max_cost_usd_per_task
        ):
            return (
                f"已达到单次费用上限 "
                f"(${self.snapshot.cost_usd:.4f}/${self.limits.max_cost_usd_per_task:.2f})"
            )
        return None


class ActionLogger:
    """Writes text-only operational logs; saves screenshots ONLY in debug mode."""

    def __init__(self, cfg: LoggingConfig, base_dir: Path) -> None:
        self.cfg = cfg
        self.base_dir = base_dir
        self._log_dir = base_dir / cfg.log_dir
        self._debug_dir = base_dir / cfg.debug_screenshot_dir

    def log_event(self, event: str, **fields: Any) -> None:
        if not self.cfg.save_text_log:
            return
        self._log_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now().strftime("%Y%m%d")
        log_file = self._log_dir / f"skydive_{day}.log"
        entry = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            **fields,
        }
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def maybe_save_debug_screenshot(self, jpeg_bytes: bytes, tag: str) -> Path | None:
        if not self.cfg.debug_save_screenshots:
            return None
        self._debug_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{int(time.time() * 1000)}_{tag}.jpg"
        out = self._debug_dir / fname
        out.write_bytes(jpeg_bytes)
        return out
