"""Unit tests for Phase 1 Step 1: skeleton, coords, protocol, config, and PAL."""

from __future__ import annotations

import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.core.config import load_config
from skydive.core.coords import (
    NormBox,
    VirtualBounds,
    norm_box_to_pixel_rect,
    norm_to_pixel,
    pixel_to_norm,
    pixel_to_win32_abs,
)
from skydive.core.protocol import (
    Action,
    ActionType,
    ProtocolError,
    classify_action_risk,
    parse_action_payload,
)
from skydive.pal import (
    AccessibilityTree,
    EmergencyStopHook,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
)


class TestVirtualCoords(unittest.TestCase):
    def test_negative_origin_round_trip(self) -> None:
        # Secondary 1920x1080 monitor placed left of primary 2560x1440 monitor.
        bounds = VirtualBounds(left=-1920, top=0, width=4480, height=1440)
        self.assertEqual(norm_to_pixel(0, 0, bounds), (-1920, 0))
        self.assertEqual(norm_to_pixel(1000, 1000, bounds), (2559, 1439))

        px, py = norm_to_pixel(500, 250, bounds)
        nx, ny = pixel_to_norm(px, py, bounds)
        self.assertAlmostEqual(nx, 500.0, delta=0.5)
        self.assertAlmostEqual(ny, 250.0, delta=1.0)

    def test_norm_box_and_clamp(self) -> None:
        bounds = VirtualBounds(left=0, top=0, width=1001, height=1001)
        rect = norm_box_to_pixel_rect(NormBox(1200, -10, 500, 200), bounds)
        self.assertEqual(rect, (500, 0, 500, 200))

    def test_win32_abs_mapping(self) -> None:
        bounds = VirtualBounds(left=-1000, top=-200, width=3001, height=1201)
        self.assertEqual(pixel_to_win32_abs(-1000, -200, bounds), (0, 0))
        self.assertEqual(pixel_to_win32_abs(2000, 1000, bounds), (65535, 65535))


class TestProtocolAndRisk(unittest.TestCase):
    def test_parse_fenced_json(self) -> None:
        raw = """```json
        {
          "thought": "click submit",
          "actions": [
            {"type": "click", "x": 500, "y": 400, "box": [480, 380, 520, 420], "reason": "submit"}
          ]
        }
        ```"""
        plan = parse_action_payload(raw)
        self.assertEqual(plan.thought, "click submit")
        self.assertEqual(len(plan.actions), 1)
        self.assertEqual(plan.actions[0].type, ActionType.CLICK)
        self.assertEqual(plan.actions[0].x, 500.0)
        self.assertIsNotNone(plan.actions[0].box)

        # CLI prose + ANSI prefix/suffix around JSON must still parse cleanly.
        noisy = '\x1b[32m好的，正在为你打开：\x1b[0m {"thought":"open","actions":[{"type":"open_url","url":"https://www.bilibili.com"}]} 完成！'
        plan2 = parse_action_payload(noisy)
        self.assertEqual(plan2.actions[0].type, ActionType.OPEN_URL)
        self.assertEqual(plan2.actions[0].url, "https://www.bilibili.com")

    def test_reject_invalid_action(self) -> None:
        with self.assertRaises(ProtocolError):
            parse_action_payload('{"actions": [{"type": "teleport"}]}')

    def test_risk_classification(self) -> None:
        hotkey_action = Action(type=ActionType.HOTKEY, keys=["R", "Win"])
        reasons = classify_action_risk(hotkey_action, ["win+r"], ["rm -rf"])
        self.assertTrue(hotkey_action.high_risk)
        self.assertTrue(any("win+r" in r.lower() for r in reasons))

        cmd_action = Action(type=ActionType.TYPE_TEXT, text="rm -rf /tmp/demo")
        reasons_cmd = classify_action_risk(cmd_action, ["win+r"], ["rm -rf"])
        self.assertTrue(cmd_action.high_risk)
        self.assertTrue(reasons_cmd)

        safe_action = Action(type=ActionType.CLICK, x=100, y=100)
        self.assertEqual(classify_action_risk(safe_action, ["win+r"], ["rm -rf"]), [])


class TestConfigAndPAL(unittest.TestCase):
    def test_load_default_config(self) -> None:
        cfg = load_config(ROOT / "config.json")
        self.assertEqual(cfg.capture.coordinate_scope, "virtual_desktop")
        self.assertEqual(cfg.limits.max_steps_per_task, 30)
        self.assertEqual(cfg.limits.max_retries, 2)
        self.assertEqual(cfg.voice.trigger_mode, "vad")
        self.assertFalse(cfg.logging.debug_save_screenshots)

    def test_load_config_with_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bom_file = Path(tmp) / "config.json"
            bom_file.write_bytes(b"\xef\xbb\xbf" + (ROOT / "config.json").read_bytes())
            cfg = load_config(bom_file)
            self.assertEqual(cfg.active_provider, "gemini_flash")

    def test_reject_plaintext_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "config.json"
            bad.write_text(
                json.dumps({"providers": {"gemini_flash": {"api_key": "secret"}}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_config(bad)

    def test_pal_interfaces_are_abstract(self) -> None:
        for cls in (
            ScreenCapturer,
            InputExecutor,
            AccessibilityTree,
            TransparentOverlay,
            EmergencyStopHook,
        ):
            self.assertTrue(inspect.isabstract(cls), f"{cls.__name__} must be abstract")


if __name__ == "__main__":
    unittest.main()
