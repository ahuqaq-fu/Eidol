"""Tests for Skydive-parity functional upgrades:
1. 0~1000 visual ruler grid & missed-click visual error feedback.
2. Codex CLI multi-turn session thread_id extraction & resume command building.
3. Mid-task voice guidance injection into SteppedEngine.
"""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.adapters.cli_adapter import _build_cli_command, _extract_codex_thread_id
from skydive.core.config import load_config
from skydive.core.coords import VirtualBounds
from skydive.core.env_detect import detect_available_providers
from skydive.core.vision_aid import annotate_frame_for_model
from skydive.pal.interfaces import FrameData


class TestSkydiveParityUpgrades(unittest.TestCase):
    def test_env_detect_returns_sorted_providers_with_quota_notes(self) -> None:
        cfg = load_config(ROOT / "config.example.json")
        statuses = detect_available_providers(cfg)
        keys = [s.key for s in statuses]
        for expected in ("cli_codex", "cli_gemini", "cli_claude", "cli_agy", "gemini_flash", "ollama"):
            self.assertIn(expected, keys)
        # Available providers must be sorted before unavailable ones
        seen_unavailable = False
        for st in statuses:
            self.assertTrue(st.quota_note)
            if not st.available:
                seen_unavailable = True
            else:
                self.assertFalse(seen_unavailable)
    def test_vision_aid_overlays_ruler_and_miss_ring(self) -> None:
        buf = io.BytesIO()
        Image.new("RGB", (640, 360), (20, 30, 45)).save(buf, format="JPEG")
        raw_bytes = buf.getvalue()
        frame = FrameData(
            jpeg_bytes=raw_bytes,
            width=640,
            height=360,
            bounds=VirtualBounds(0, 0, 640, 360),
            timestamp=1.0,
        )
        gridded = annotate_frame_for_model(frame)
        self.assertNotEqual(gridded.jpeg_bytes, raw_bytes)

        missed = annotate_frame_for_model(frame, last_click=(500, 300), stagnant=True)
        self.assertNotEqual(missed.jpeg_bytes, gridded.jpeg_bytes)

    def test_codex_thread_id_extraction_and_resume_cmd(self) -> None:
        sample = '{"type":"thread.started","thread_id":"01a2a4d3-97eb-7a22-9553-c2d1527ebb62"}\n'
        tid = _extract_codex_thread_id(sample)
        self.assertEqual(tid, "01a2a4d3-97eb-7a22-9553-c2d1527ebb62")

        cmd, stdin_data = _build_cli_command(
            "codex",
            "",
            "next step",
            shot_path=Path("screen.jpg"),
            output_file=Path("out.txt"),
            session_id=tid,
        )
        self.assertIn("resume", cmd)
        self.assertIn(tid, cmd)
        self.assertIn("-i", cmd)
        self.assertNotIn("--no-read-memories", cmd)
        self.assertEqual(stdin_data, "next step")

    def test_mcp_server_initialize_and_tools_list(self) -> None:
        from skydive.mcp_server import SkydiveMCPServer

        srv = SkydiveMCPServer()
        init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "skydive-local-mcp")

        tools_resp = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        self.assertTrue(
            {"desktop_capture", "desktop_ocr_elements", "desktop_click", "desktop_open_app"}.issubset(tool_names)
        )

        # High-risk hotkey must be blocked by built-in safety guard
        block_resp = srv.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "desktop_hotkey", "arguments": {"keys": ["win", "r"]}},
            }
        )
        self.assertTrue(block_resp["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
