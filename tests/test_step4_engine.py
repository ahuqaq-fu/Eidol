"""Unit & integration tests for Phase 1 Step 4: stepped engine, risk, privacy, fuse, retries."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.adapters.base import StepModelAdapter
from skydive.core.config import AppConfig, LimitsConfig, LoggingConfig, SafetyConfig
from skydive.core.coords import NormBox, VirtualBounds
from skydive.core.engine import SteppedEngine
from skydive.core.protocol import Action, ActionPlan, ActionType, ProtocolError
from skydive.pal.interfaces import FrameData, InputExecutor, ScreenCapturer, TransparentOverlay


class _FakeCapturer(ScreenCapturer):
    def __init__(self, fg_name: str = "notepad.exe | untitled") -> None:
        self.fg_name = fg_name
        self.captures = 0

    def get_virtual_bounds(self) -> VirtualBounds:
        return VirtualBounds(0, 0, 1920, 1080)

    def capture(self) -> FrameData:
        self.captures += 1
        return FrameData(
            jpeg_bytes=b"\xff\xd8fake",
            width=1920,
            height=1080,
            bounds=self.get_virtual_bounds(),
            timestamp=1.0,
            diff_ratio=1.0,
        )

    def get_foreground_app_name(self) -> str:
        return self.fg_name


class _FakeExecutor(InputExecutor):
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def move_to(self, nx: float, ny: float) -> None:
        self.calls.append(("move", nx, ny))

    def click(self, nx: float, ny: float, *, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", nx, ny, button, clicks))

    def drag(self, start_x: float, start_y: float, end_x: float, end_y: float, *, duration_ms: int = 250) -> None:
        self.calls.append(("drag", start_x, start_y, end_x, end_y))

    def scroll(self, nx: float, ny: float, delta: int) -> None:
        self.calls.append(("scroll", nx, ny, delta))

    def type_text(self, text: str) -> None:
        self.calls.append(("type_text", text))

    def hotkey(self, keys: list[str]) -> None:
        self.calls.append(("hotkey", list(keys)))


class _FakeOverlay(TransparentOverlay):
    def __init__(self) -> None:
        self.hints: list[tuple[NormBox, str]] = []
        self.cleared = 0

    def show_hint(self, box: NormBox, label: str = "", *, duration_ms: int = 1500) -> None:
        self.hints.append((box, label))

    def clear(self) -> None:
        self.cleared += 1

    def close(self) -> None:
        pass


class _ScriptedAdapter(StepModelAdapter):
    provider_name = "mock"
    model_name = "mock-1"

    def __init__(self, responses: list[ActionPlan | Exception]) -> None:
        self._responses = list(responses)

    async def next_plan(self, **kwargs) -> ActionPlan:
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class TestStep4Engine(unittest.TestCase):
    def _base_cfg(self, mode: str = "auto") -> AppConfig:
        return AppConfig(
            mode=mode,
            limits=LimitsConfig(max_steps_per_task=10, max_cost_usd_per_task=0.5, max_retries=2),
            safety=SafetyConfig(privacy_app_blacklist=["keepass"]),
            logging=LoggingConfig(save_text_log=True, debug_save_screenshots=False),
        )

    def test_auto_mode_no_overlay_and_completes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cap = _FakeCapturer()
            exe = _FakeExecutor()
            ov = _FakeOverlay()
            adapter = _ScriptedAdapter(
                [
                    ActionPlan(
                        thought="click target",
                        actions=[Action(type=ActionType.CLICK, x=500, y=300, box=NormBox(480, 280, 520, 320))],
                        input_tokens=100,
                        output_tokens=20,
                        estimated_cost_usd=0.001,
                    ),
                    ActionPlan(thought="all done", actions=[Action(type=ActionType.DONE, text="完成")]),
                ]
            )
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=cap,
                executor=exe,
                overlay=ov,
                stop_hook=None,
                adapter=adapter,
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("测试点击"))
            self.assertEqual(res.status, "done")
            self.assertEqual(len(exe.calls), 1)
            self.assertEqual(ov.hints, [])  # auto mode must NOT draw overlay hints
            self.assertFalse((Path(tmp) / "debug_shots").exists())

    def test_guide_mode_draws_overlay_without_executing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cap = _FakeCapturer()
            exe = _FakeExecutor()
            ov = _FakeOverlay()
            adapter = _ScriptedAdapter(
                [
                    ActionPlan(
                        thought="show button",
                        actions=[
                            Action(
                                type=ActionType.CLICK,
                                x=200,
                                y=200,
                                box=NormBox(180, 180, 220, 220),
                                reason="点这里",
                            )
                        ],
                    )
                ]
            )
            engine = SteppedEngine(
                cfg=self._base_cfg("guide"),
                capturer=cap,
                executor=exe,
                overlay=ov,
                stop_hook=None,
                adapter=adapter,
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("教我点哪里"))
            self.assertEqual(res.status, "done")
            self.assertEqual(exe.calls, [])  # guide mode must NOT click
            self.assertEqual(len(ov.hints), 1)

    def test_high_risk_blocked_when_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = _FakeExecutor()
            adapter = _ScriptedAdapter(
                [
                    ActionPlan(thought="open run", actions=[Action(type=ActionType.HOTKEY, keys=["win", "r"])]),
                    ActionPlan(thought="done", actions=[Action(type=ActionType.DONE, text="done")]),
                ]
            )
            asked: list[list[str]] = []
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=_FakeCapturer(),
                executor=exe,
                overlay=None,
                stop_hook=None,
                adapter=adapter,
                confirm_high_risk=lambda action, reasons: (asked.append(reasons) or False),
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("运行命令"))
            self.assertEqual(res.status, "done")
            self.assertEqual(len(asked), 1)
            self.assertEqual(exe.calls, [])

    def test_privacy_blacklist_pauses_capture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cap = _FakeCapturer(fg_name="keepass.exe | vault")
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=cap,
                executor=_FakeExecutor(),
                overlay=None,
                stop_hook=None,
                adapter=_ScriptedAdapter([]),
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("查看密码"))
            self.assertEqual(res.status, "privacy_blocked")
            self.assertEqual(cap.captures, 0)

    def test_retry_cap_and_cost_fuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Exceed max_retries=2 (3 consecutive errors)
            adapter = _ScriptedAdapter(
                [ProtocolError("bad1"), ProtocolError("bad2"), ProtocolError("bad3")]
            )
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=_FakeCapturer(),
                executor=_FakeExecutor(),
                overlay=None,
                stop_hook=None,
                adapter=adapter,
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("测试重试"))
            self.assertEqual(res.status, "error")

            # Cost fuse
            cfg = self._base_cfg("auto")
            cfg.limits.max_cost_usd_per_task = 0.01
            adapter2 = _ScriptedAdapter(
                [
                    ActionPlan(
                        thought="expensive",
                        actions=[Action(type=ActionType.WAIT, duration_ms=10)],
                        estimated_cost_usd=0.02,
                    ),
                    ActionPlan(thought="never reached", actions=[Action(type=ActionType.DONE)]),
                ]
            )
            engine2 = SteppedEngine(
                cfg=cfg,
                capturer=_FakeCapturer(),
                executor=_FakeExecutor(),
                overlay=None,
                stop_hook=None,
                adapter=adapter2,
                base_dir=Path(tmp),
            )
            res2 = asyncio.run(engine2.run("测试费用熔断"))
            self.assertEqual(res2.status, "fused")

    def test_instant_cancel_during_slow_model_call(self) -> None:
        import threading
        import time

        class _SlowAdapter(StepModelAdapter):
            provider_name = "slow"
            model_name = "slow-1"

            async def next_plan(self, **kwargs) -> ActionPlan:
                await asyncio.sleep(10.0)
                return ActionPlan(thought="too late", actions=[Action(type=ActionType.DONE)])

        with tempfile.TemporaryDirectory() as tmp:
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=_FakeCapturer(),
                executor=_FakeExecutor(),
                overlay=None,
                stop_hook=None,
                adapter=_SlowAdapter(),
                base_dir=Path(tmp),
            )

            def trigger_from_other_thread() -> None:
                time.sleep(0.08)
                engine.request_stop("voice_stop:停止运行")

            t0 = time.perf_counter()
            threading.Thread(target=trigger_from_other_thread, daemon=True).start()
            res = asyncio.run(engine.run("慢任务"))
            elapsed = time.perf_counter() - t0
            self.assertEqual(res.status, "stopped")
            self.assertLess(elapsed, 1.0)

    def test_fast_path_ping_replies_instantly_without_calling_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = SteppedEngine(
                cfg=self._base_cfg("auto"),
                capturer=_FakeCapturer(),
                executor=_FakeExecutor(),
                overlay=None,
                stop_hook=None,
                adapter=_ScriptedAdapter([]),  # Would crash if called!
                base_dir=Path(tmp),
            )
            res = asyncio.run(engine.run("能听到说话吗？"))
            self.assertEqual(res.status, "done")
            self.assertIn("听到了", res.message)


if __name__ == "__main__":
    unittest.main()
