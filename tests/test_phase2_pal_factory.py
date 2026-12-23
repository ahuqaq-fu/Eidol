"""Cross-platform PAL contract tests for Phase 2 (Linux & macOS drivers + factory)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.core.config import AppConfig
from skydive.pal.factory import create_emergency_stop_hook, create_platform_drivers
from skydive.pal.interfaces import (
    AccessibilityTree,
    EmergencyStopHook,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
)


class TestPhase2CrossPlatformPAL(unittest.TestCase):
    def test_linux_drivers_satisfy_pal_contracts(self) -> None:
        cfg = AppConfig()
        drivers = create_platform_drivers(cfg, platform="linux")
        hook = create_emergency_stop_hook(cfg, platform="linux")
        self.assertIsInstance(drivers.capturer, ScreenCapturer)
        self.assertIsInstance(drivers.executor, InputExecutor)
        self.assertIsInstance(drivers.accessibility, AccessibilityTree)
        self.assertIsInstance(drivers.overlay, TransparentOverlay)
        self.assertIsInstance(hook, EmergencyStopHook)

    def test_macos_drivers_satisfy_pal_contracts(self) -> None:
        cfg = AppConfig()
        drivers = create_platform_drivers(cfg, platform="darwin")
        hook = create_emergency_stop_hook(cfg, platform="darwin")
        self.assertIsInstance(drivers.capturer, ScreenCapturer)
        self.assertIsInstance(drivers.executor, InputExecutor)
        self.assertIsInstance(drivers.accessibility, AccessibilityTree)
        self.assertIsInstance(drivers.overlay, TransparentOverlay)
        self.assertIsInstance(hook, EmergencyStopHook)


if __name__ == "__main__":
    unittest.main()
