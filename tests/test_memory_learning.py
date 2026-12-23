"""Unit & integration tests for the local experience learning system."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.adapters.base import StepModelAdapter
from skydive.core.config import AppConfig, LimitsConfig, LoggingConfig
from skydive.core.coords import VirtualBounds
from skydive.core.engine import SteppedEngine
from skydive.core.memory import ExperienceStore
from skydive.core.protocol import Action, ActionPlan, ActionType
from skydive.pal.interfaces import FrameData, InputExecutor, ScreenCapturer


class _MockCap(ScreenCapturer):
    def get_virtual_bounds(self) -> VirtualBounds:
        return VirtualBounds(0, 0, 1920, 1080)

    def capture(self) -> FrameData:
        return FrameData(b"\xff\xd8", 1920, 1080, self.get_virtual_bounds(), 1.0, 1.0)

    def get_foreground_app_name(self) -> str:
        return "explorer.exe"


class _MockExec(InputExecutor):
    def move_to(self, nx: float, ny: float) -> None:
        pass

    def click(self, nx: float, ny: float, *, button: str = "left", clicks: int = 1) -> None:
        pass

    def drag(self, start_x: float, start_y: float, end_x: float, end_y: float, *, duration_ms: int = 250) -> None:
        pass

    def scroll(self, nx: float, ny: float, delta: int) -> None:
        pass

    def type_text(self, text: str) -> None:
        pass

    def hotkey(self, keys: list[str]) -> None:
        pass


class _CaptureHistoryAdapter(StepModelAdapter):
    provider_name = "mock"
    model_name = "mock-1"

    def __init__(self, plans: list[ActionPlan], delay_sec: float = 0.0) -> None:
        self._plans = list(plans)
        self._delay = delay_sec
        self.seen_histories: list[list[str]] = []

    async def next_plan(self, **kwargs) -> ActionPlan:
        self.seen_histories.append(list(kwargs.get("history") or []))
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        return self._plans.pop(0)


class TestExperienceLearning(unittest.TestCase):
    def _cfg(self) -> AppConfig:
        return AppConfig(
            mode="auto",
            limits=LimitsConfig(max_steps_per_task=10, max_cost_usd_per_task=1.0, max_retries=1),
            logging=LoggingConfig(save_text_log=False, debug_save_screenshots=False),
        )

    def test_clean_completed_task_is_learned_and_reused_next_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ad1 = _CaptureHistoryAdapter(
                [
                    ActionPlan(thought="click search", actions=[Action(type=ActionType.CLICK, x=520, y=82, reason="搜索框")]),
                    ActionPlan(thought="type song", actions=[Action(type=ActionType.TYPE_TEXT, text="周杰伦")]),
                    ActionPlan(thought="done", actions=[Action(type=ActionType.DONE, text="已找到音乐")]),
                ]
            )
            eng1 = SteppedEngine(
                cfg=self._cfg(),
                capturer=_MockCap(),
                executor=_MockExec(),
                overlay=None,
                stop_hook=None,
                adapter=ad1,
                base_dir=base,
            )
            r1 = asyncio.run(eng1.run("打开音乐软件找一首周杰伦的歌"))
            self.assertEqual(r1.status, "done")
            self.assertIn("已记住本次操作经验", r1.message)

            # Verify persisted and retrievable for a similar future task
            store = ExperienceStore(base)
            matches = store.retrieve("帮我打开音乐软件找一首林俊杰的歌")
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].success_count, 1)

            # Next engine run automatically injects past experience into model history
            ad2 = _CaptureHistoryAdapter([ActionPlan(thought="done", actions=[Action(type=ActionType.DONE, text="完成")])])
            eng2 = SteppedEngine(
                cfg=self._cfg(),
                capturer=_MockCap(),
                executor=_MockExec(),
                overlay=None,
                stop_hook=None,
                adapter=ad2,
                base_dir=base,
            )
            asyncio.run(eng2.run("帮我打开音乐软件找一首林俊杰的歌"))
            self.assertTrue(any("过往成功经验" in h for h in ad2.seen_histories[0]))

    def test_stopped_task_is_never_learned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ad = _CaptureHistoryAdapter(
                [
                    ActionPlan(thought="step1", actions=[Action(type=ActionType.CLICK, x=100, y=100, reason="菜单")]),
                    ActionPlan(thought="slow step2", actions=[Action(type=ActionType.DONE, text="完成")]),
                ],
                delay_sec=0.4,
            )
            eng = SteppedEngine(
                cfg=self._cfg(),
                capturer=_MockCap(),
                executor=_MockExec(),
                overlay=None,
                stop_hook=None,
                adapter=ad,
                base_dir=base,
            )

            def stop_midway() -> None:
                time.sleep(0.15)
                eng.request_stop("voice_stop:停止")

            threading.Thread(target=stop_midway, daemon=True).start()
            res = asyncio.run(eng.run("帮我制作一个PPT封面"))
            self.assertEqual(res.status, "stopped")

            store = ExperienceStore(base)
            self.assertEqual(store.retrieve("帮我制作一个PPT封面"), [])

    def test_ping_greeting_is_never_learned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            eng = SteppedEngine(
                cfg=self._cfg(),
                capturer=_MockCap(),
                executor=_MockExec(),
                overlay=None,
                stop_hook=None,
                adapter=_CaptureHistoryAdapter([]),
                base_dir=base,
            )
            res = asyncio.run(eng.run("能听到说话吗？"))
            self.assertEqual(res.status, "done")
            store = ExperienceStore(base)
            self.assertEqual(store.retrieve("能听到说话吗"), [])


if __name__ == "__main__":
    unittest.main()
