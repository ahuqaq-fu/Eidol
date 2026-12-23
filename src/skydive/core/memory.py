"""Local task experience learning store.

Only records workflows that finished completely without interruption or errors.
Retrieves similar past successes to accelerate and stabilize repeated tasks
(e.g., PPT editing, music search, multi-step app workflows).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]", re.IGNORECASE)
_STOP_WORDS = {
    "帮", "我", "请", "给", "一", "下", "的", "了", "把", "去", "在", "用", "个", "这", "那", "吗", "呢", "啊",
}


def extract_features(text: str) -> set[str]:
    """Extract lightweight word & Chinese bigram features for fast local similarity matching."""
    raw = (text or "").strip().lower()
    if not raw:
        return set()
    chars = _TOKEN_RE.findall(raw)
    feats: set[str] = set()
    cjk_seq: list[str] = []
    for tok in chars:
        if len(tok) > 1:
            feats.add(tok)
            cjk_seq.clear()
        else:
            if tok not in _STOP_WORDS:
                feats.add(tok)
            cjk_seq.append(tok)
            if len(cjk_seq) >= 2:
                feats.add(cjk_seq[-2] + cjk_seq[-1])
    return feats


@dataclass(slots=True)
class ExperienceItem:
    instruction: str
    steps: list[str] = field(default_factory=list)
    success_count: int = 1
    updated_at: str = ""


class ExperienceStore:
    """Persists and retrieves verified complete task workflows locally."""

    def __init__(self, base_dir: Path, *, max_items: int = 100) -> None:
        self.file_path = base_dir / "memory" / "experiences.json"
        self.max_items = max(10, int(max_items))
        self._items: list[ExperienceItem] = []
        self._load()

    def _load(self) -> None:
        if not self.file_path.exists():
            self._items = []
            return
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, list):
                self._items = [
                    ExperienceItem(
                        instruction=str(x.get("instruction", "")),
                        steps=[str(s) for s in (x.get("steps") or []) if str(s).strip()],
                        success_count=int(x.get("success_count", 1) or 1),
                        updated_at=str(x.get("updated_at", "")),
                    )
                    for x in data
                    if isinstance(x, dict) and x.get("instruction") and x.get("steps")
                ]
        except Exception:
            self._items = []

    def _save(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(item) for item in self._items[: self.max_items]]
        self.file_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def record_success(
        self,
        *,
        instruction: str,
        executed_steps: list[str],
        completed_cleanly: bool,
    ) -> bool:
        """Persist a workflow ONLY if it completed cleanly with real desktop actions."""
        if not completed_cleanly:
            return False
        inst = (instruction or "").strip()
        steps = [s.strip() for s in executed_steps if s and s.strip()]
        if len(inst) < 2 or not steps:
            return False

        now = datetime.now().isoformat(timespec="seconds")
        new_feats = extract_features(inst)

        # Merge if an almost identical instruction already exists; prefer shorter cleaner flows.
        for item in self._items:
            old_feats = extract_features(item.instruction)
            if not old_feats or not new_feats:
                continue
            overlap = len(new_feats & old_feats) / float(len(new_feats | old_feats))
            if item.instruction == inst or overlap >= 0.78:
                item.success_count += 1
                item.updated_at = now
                if len(steps) <= len(item.steps):
                    item.steps = steps[:15]
                self._items.sort(key=lambda x: (x.success_count, x.updated_at), reverse=True)
                self._save()
                return True

        self._items.insert(
            0,
            ExperienceItem(
                instruction=inst,
                steps=steps[:15],
                success_count=1,
                updated_at=now,
            ),
        )
        self._items = self._items[: self.max_items]
        self._save()
        return True

    def retrieve(self, instruction: str, *, top_k: int = 2, min_score: float = 0.25) -> list[ExperienceItem]:
        """Find top-k similar past successful workflows for the given instruction."""
        query_feats = extract_features(instruction)
        if not query_feats or not self._items:
            return []
        scored: list[tuple[float, ExperienceItem]] = []
        for item in self._items:
            item_feats = extract_features(item.instruction)
            if not item_feats:
                continue
            union = len(query_feats | item_feats)
            if union == 0:
                continue
            score = len(query_feats & item_feats) / float(union)
            if score >= min_score:
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1].success_count), reverse=True)
        return [item for _, item in scored[:top_k]]

    def format_prompt_hints(self, instruction: str, *, top_k: int = 2) -> list[str]:
        """Format retrieved past successes as compact history hints for the model."""
        matches = self.retrieve(instruction, top_k=top_k)
        if not matches:
            return []
        lines: list[str] = []
        for idx, item in enumerate(matches, 1):
            flow = " -> ".join(item.steps[:8])
            lines.append(
                f"[过往成功经验#{idx} (成功{item.success_count}次)] 指令「{item.instruction}」有效步骤: {flow}"
            )
        return lines
