"""Phase 1 Step 6: Windows stability & end-to-end acceptance tests."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PyQt6.QtWidgets import QApplication

from skydive.core.config import delete_secret, get_secret, load_config, set_secret
from skydive.core.safety import BudgetSnapshot
from skydive.pal.windows.capture import WinScreenCapturer
from skydive.pal.windows.input_exec import WinInputExecutor
from skydive.ui.console import MinimalConsoleWindow


@unittest.skipUnless(sys.platform == "win32", "Windows-only stability acceptance")
class TestStep6StabilityAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_dpi_virtual_bounds_match_between_capture_and_input(self) -> None:
        cap = WinScreenCapturer()
        exe = WinInputExecutor()
        cap_bounds = cap.get_virtual_bounds()
        win_bounds = exe._get_virtual_bounds()
        self.assertEqual(cap_bounds, win_bounds)

    def test_encrypted_keyring_round_trip(self) -> None:
        test_key = "__SKYDIVE_LOCAL_SELFTEST_KEY__"
        test_val = "sk-test-encrypted-2026"
        try:
            set_secret(test_key, test_val)
            self.assertEqual(get_secret(test_key), test_val)
        finally:
            try:
                delete_secret(test_key)
            except Exception:
                pass
        self.assertIsNone(get_secret(test_key))

    def test_console_window_lifecycle_and_config_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_copy = Path(tmp) / "config.json"
            cfg_copy.write_text((ROOT / "config.json").read_text(encoding="utf-8"), encoding="utf-8")

            win = MinimalConsoleWindow(config_path=cfg_copy, enable_tray=False)
            try:
                win.steps_spin.setValue(42)
                win.cost_spin.setValue(1.25)
                win.idle_spin.setValue(90)
                win._persist_ui_config()

                # Very long status text must NOT stretch console or floating bar width.
                orig_w = win.width()
                win._on_status_updated("超长报错信息" * 60, BudgetSnapshot(steps=1))
                self.app.processEvents()
                self.assertEqual(win.width(), orig_w)
                self.assertLessEqual(win.floating_bar.width(), 360)

                reloaded = load_config(cfg_copy)
                self.assertEqual(reloaded.limits.max_steps_per_task, 42)
                self.assertAlmostEqual(reloaded.limits.max_cost_usd_per_task, 1.25, places=2)
                self.assertEqual(reloaded.limits.idle_disconnect_seconds, 90)
            finally:
                win.close()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
