"""Verification test for Phase 1 Step 3: Windows PyQt6 click-through overlay."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PyQt6.QtWidgets import QApplication

from skydive.core.coords import NormBox, VirtualBounds
from skydive.pal.windows.overlay import (
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TRANSPARENT,
    WinTransparentOverlay,
)


@unittest.skipUnless(sys.platform == "win32", "Windows-only overlay verification")
class TestStep3Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_overlay_click_through_styles_and_clear(self) -> None:
        bounds = VirtualBounds(left=0, top=0, width=1920, height=1080)
        overlay = WinTransparentOverlay(lambda: bounds)
        try:
            overlay.show_hint(NormBox(400, 400, 600, 500), "测试指引框", duration_ms=5000)
            self.app.processEvents()

            ex_style = overlay.window.ensure_native_click_through()
            self.assertTrue(ex_style & WS_EX_LAYERED)
            self.assertTrue(ex_style & WS_EX_TRANSPARENT)
            self.assertTrue(ex_style & WS_EX_NOACTIVATE)
            self.assertTrue(overlay.window.isVisible())

            overlay.clear()
            self.app.processEvents()
            self.assertFalse(overlay.window.isVisible())
        finally:
            overlay.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
