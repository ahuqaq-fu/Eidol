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

from eidol.adapters.cli_adapter import _build_cli_command, _extract_codex_thread_id
from eidol.core.config import load_config
from eidol.core.coords import VirtualBounds
from eidol.core.env_detect import detect_available_providers
from eidol.core.vision_aid import annotate_frame_for_model
from eidol.pal.interfaces import FrameData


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
        from eidol.mcp_server import EidolMCPServer

        srv = EidolMCPServer()
        init_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "eidol-mcp")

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

    def test_set_of_mark_target_id_and_semantic_click_guard(self) -> None:
        from eidol.core.coords import NormBox
        from eidol.core.engine import SteppedEngine
        from eidol.core.protocol import Action, ActionType, classify_action_risk, parse_action_payload
        from eidol.core.vision_aid import annotate_frame_for_model
        from eidol.pal.interfaces import UIElement

        elements = [
            UIElement(name="搜索框", control_type="Edit", box=NormBox(100, 100, 300, 140)),
            UIElement(name="立即付款", control_type="Button", box=NormBox(400, 500, 520, 560)),
        ]
        # 1) Set-of-Mark annotation draws badges without crashing
        from PIL import Image
        import io
        from eidol.core.coords import VirtualBounds
        from eidol.pal.interfaces import FrameData

        buf = io.BytesIO()
        Image.new("RGB", (320, 200), (20, 30, 40)).save(buf, format="JPEG")
        dummy_frame = FrameData(
            jpeg_bytes=buf.getvalue(),
            width=320,
            height=200,
            bounds=VirtualBounds(0, 0, 1920, 1080),
            timestamp=0.0,
            diff_ratio=1.0,
        )
        out = annotate_frame_for_model(dummy_frame, ui_elements=elements)
        self.assertGreater(len(out.jpeg_bytes), 100)

        # 2) target_id parses and resolves to exact center coordinates
        plan = parse_action_payload('{"thought":"点搜索框","actions":[{"type":"click","target_id":1}]}')
        act = plan.actions[0]
        self.assertEqual(act.target_id, 1)
        label = SteppedEngine._resolve_target_and_label(act, elements)
        self.assertEqual(label, "搜索框")
        self.assertEqual(act.x, 200.0)
        self.assertEqual(act.y, 120.0)
        self.assertEqual(
            classify_action_risk(act, [], [], target_label=label, high_risk_click_keywords=["立即付款", "永久删除"]),
            [],
        )

        # 3) Semantic high-risk click guard blocks dangerous button labels
        pay_act = Action(type=ActionType.CLICK, target_id=2)
        pay_label = SteppedEngine._resolve_target_and_label(pay_act, elements)
        reasons = classify_action_risk(
            pay_act,
            [],
            [],
            target_label=pay_label,
            high_risk_click_keywords=["立即付款", "永久删除"],
        )
        self.assertTrue(reasons)
        self.assertTrue(pay_act.high_risk)

    def test_cli_dynamic_flag_probe_skips_unsupported_flags(self) -> None:
        from eidol.adapters.cli_adapter import _append_if_supported

        cmd = ["codex", "exec"]
        fake_help = "--skip-git-repo-check  --json  --effort"
        _append_if_supported(cmd, fake_help, "--skip-git-repo-check")
        _append_if_supported(cmd, fake_help, "--removed-upstream-flag")
        _append_if_supported(cmd, fake_help, "--effort", "low")
        self.assertIn("--skip-git-repo-check", cmd)
        self.assertIn("--effort", cmd)
        self.assertIn("low", cmd)
        self.assertNotIn("--removed-upstream-flag", cmd)

    def test_docgen_multi_format_native_files(self) -> None:
        import tempfile
        import zipfile
        from pathlib import Path
        from eidol.core.docgen import create_native_file

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            docx = create_native_file(str(base / "demo.docx"), "# 标题\n正文段落一\n正文段落二")
            xlsx = create_native_file(str(base / "table.xlsx"), "| 姓名 | 分数 |\n| --- | --- |\n| 小明 | 98 |")
            pptx = create_native_file(str(base / "deck.pptx"), "# 封面\n副标题\n---\n# 第二页\n- 要点一\n- 要点二")
            csvf = create_native_file(str(base / "data.csv"), "姓名,分数\n小明,98\n")
            htmlf = create_native_file(str(base / "page.html"), "<h1>你好</h1>")
            jsonf = create_native_file(str(base / "cfg.json"), '{"name":"Eidol","ok":true}')

            with zipfile.ZipFile(docx) as zf:
                self.assertIn("word/document.xml", zf.namelist())
                self.assertIn("正文段落一", zf.read("word/document.xml").decode("utf-8"))
            with zipfile.ZipFile(xlsx) as zf:
                self.assertIn("xl/worksheets/sheet1.xml", zf.namelist())
                self.assertIn("小明", zf.read("xl/worksheets/sheet1.xml").decode("utf-8"))
            with zipfile.ZipFile(pptx) as zf:
                names = set(zf.namelist())
                self.assertIn("ppt/slides/slide1.xml", names)
                self.assertIn("ppt/slides/slide2.xml", names)
                self.assertIn("ppt/slideMasters/slideMaster1.xml", names)
                self.assertIn("ppt/slideLayouts/slideLayout1.xml", names)
                self.assertIn("ppt/slides/_rels/slide1.xml.rels", names)
            self.assertTrue(csvf.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertIn('charset="utf-8"', htmlf.read_text(encoding="utf-8"))
            self.assertIn('"name": "Eidol"', jsonf.read_text(encoding="utf-8"))

        # Regression checks for _app_search_tokens & multiline JSON control chars
        from eidol.core.engine import _app_search_tokens
        from eidol.core.protocol import parse_action_payload

        self.assertIn("powerpoint", _app_search_tokens("powerpnt"))
        raw_multiline = '{"thought":"换行\n测试","actions":[{"type":"done","text":"第一行\n第二行"}]}'
        plan = parse_action_payload(raw_multiline)
        self.assertIn("第二行", plan.actions[0].text)


if __name__ == "__main__":
    unittest.main()
