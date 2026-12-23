"""Local verification tests for Phase 1 Step 2: Windows PAL base layer."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.pal.windows.capture import WinScreenCapturer
from skydive.pal.windows.emergency_stop import (
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    VK_ESCAPE,
    WM_KEYDOWN,
    WM_LBUTTONDOWN,
    WM_MOUSEWHEEL,
    WinEmergencyStopHook,
)
from skydive.pal.windows.input_exec import (
    get_clipboard_text,
    resolve_vk,
    set_clipboard_text,
)


@unittest.skipUnless(sys.platform == "win32", "Windows-only PAL verification")
class TestStep2WindowsBase(unittest.TestCase):
    def test_virtual_capture_and_frame_diff(self) -> None:
        cap = WinScreenCapturer(jpeg_quality=70, max_long_edge=1280, frame_diff_threshold=0.015)
        bounds = cap.get_virtual_bounds()
        self.assertGreater(bounds.width, 0)
        self.assertGreater(bounds.height, 0)

        frame1 = cap.capture()
        self.assertTrue(frame1.jpeg_bytes.startswith(b"\xff\xd8"))
        self.assertEqual(frame1.diff_ratio, 1.0)
        self.assertTrue(cap.is_frame_changed(frame1))

        # Back-to-back static capture should show very low diff ratio.
        frame2 = cap.capture()
        self.assertLess(frame2.diff_ratio, 0.25)

    def test_foreground_app_and_privacy_blacklist(self) -> None:
        cap = WinScreenCapturer()
        fg = cap.get_foreground_app_name()
        self.assertIsInstance(fg, str)
        blocked, _ = cap.is_privacy_blocked(["__definitely_nonexistent_app_12345__"])
        self.assertFalse(blocked)

    def test_vk_resolution_and_cjk_clipboard(self) -> None:
        self.assertEqual(resolve_vk("ctrl"), 0x11)
        self.assertEqual(resolve_vk("win"), 0x5B)
        self.assertEqual(resolve_vk("v"), ord("V"))

        original = get_clipboard_text()
        sample = "SkydiveLocal 中文剪贴板验证 2026"
        try:
            set_clipboard_text(sample)
            self.assertEqual(get_clipboard_text(), sample)
        finally:
            if original:
                set_clipboard_text(original)

    def test_emergency_stop_logic_and_hook_lifecycle(self) -> None:
        events: list[str] = []
        done = threading.Event()

        def on_stop(reason: str) -> None:
            events.append(reason)
            done.set()

        hook = WinEmergencyStopHook(double_esc_window_ms=500)
        hook.start(on_stop)
        try:
            # 1) AI-injected mouse click must NOT trigger stop.
            hook._handle_mouse_event(WM_LBUTTONDOWN, LLMHF_INJECTED)
            # 2) Pure mouse movement (0x0200) must NOT trigger stop.
            hook._handle_mouse_event(0x0200, 0)
            # 3) AI-injected Esc must NOT trigger stop.
            hook._handle_key_event(WM_KEYDOWN, VK_ESCAPE, LLKHF_INJECTED)
            hook._handle_key_event(WM_KEYDOWN, VK_ESCAPE, LLKHF_INJECTED)
            time.sleep(0.05)
            self.assertEqual(events, [])

            # 4) Physical double-Esc triggers stop.
            hook._handle_key_event(WM_KEYDOWN, VK_ESCAPE, 0)
            hook._handle_key_event(WM_KEYDOWN, VK_ESCAPE, 0)
            self.assertTrue(done.wait(timeout=1.0))
            self.assertIn("double_esc", events)

            # 5) Physical mouse wheel triggers stop (after startup grace period).
            done.clear()
            hook._started_at = 0.0
            hook._handle_mouse_event(WM_MOUSEWHEEL, 0)
            self.assertTrue(done.wait(timeout=1.0))
            self.assertIn("human_mouse_input", events)
        finally:
            hook.stop()


if __name__ == "__main__":
    unittest.main()
