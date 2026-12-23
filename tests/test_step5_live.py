"""Unit tests for Phase 1 Step 5: AudioStreamManager & GeminiLiveSession."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from skydive.adapters.gemini_live import (
    GeminiLiveSession,
    action_from_tool_args,
    build_desktop_tool_declarations,
)
from skydive.adapters.live_transcribe import is_meaningful_command, is_stop_command
from skydive.adapters.vision_grounder import parse_grounding_json
from skydive.core.audio import (
    AudioStreamManager,
    VoiceCommandListener,
    resample_and_gain_pcm16,
)
from skydive.core.config import AppConfig, LimitsConfig, SafetyConfig
from skydive.core.coords import VirtualBounds
from skydive.pal.interfaces import FrameData, InputExecutor, ScreenCapturer, TransparentOverlay


class _DummyCapturer(ScreenCapturer):
    def get_virtual_bounds(self) -> VirtualBounds:
        return VirtualBounds(0, 0, 1920, 1080)

    def capture(self) -> FrameData:
        return FrameData(b"\xff\xd8", 1920, 1080, self.get_virtual_bounds(), 1.0, 1.0)

    def get_foreground_app_name(self) -> str:
        return "explorer.exe"


class _DummyExecutor(InputExecutor):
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
        self.calls.append(("hotkey", keys))


class _DummyOverlay(TransparentOverlay):
    def __init__(self) -> None:
        self.hints = 0

    def show_hint(self, box, label: str = "", *, duration_ms: int = 1500) -> None:
        self.hints += 1

    def clear(self) -> None:
        pass

    def close(self) -> None:
        pass


class TestStep5AudioAndLive(unittest.TestCase):
    def test_audio_push_toggle_vad_and_acting_mute(self) -> None:
        silent = np.zeros(1600, dtype=np.int16).tobytes()
        loud = np.full(1600, 3000, dtype=np.int16).tobytes()

        audio = AudioStreamManager(trigger_mode="push_or_toggle", mute_while_acting=True)
        self.assertFalse(audio.should_transmit_pcm(loud))
        audio.set_mic_active(True)
        self.assertTrue(audio.should_transmit_pcm(loud))

        # Acting mute suppresses mic while executing actions.
        audio.set_acting_mute(True)
        self.assertFalse(audio.should_transmit_pcm(loud))
        audio.set_acting_mute(False)

        # VAD mode streams continuously while mic is enabled so server-side VAD detects end-of-speech.
        audio.set_trigger_mode("vad")
        self.assertTrue(audio.should_transmit_pcm(silent))
        self.assertTrue(audio.should_transmit_pcm(loud))
        ended = []
        audio._on_stream_end = lambda: ended.append(True)
        audio.set_mic_active(False)
        self.assertEqual(ended, [True])
        self.assertFalse(audio.should_transmit_pcm(loud))

        # Playback queue clears on barge-in interruption.
        audio.enqueue_playback(b"\x01\x02" * 100)
        audio.clear_playback()
        self.assertTrue(audio._play_queue.empty())

        # Native 48kHz -> 16kHz resample + 2x gain works accurately on real AC sine audio.
        t = np.linspace(0.0, 0.1, 4800, endpoint=False)
        raw_48k = np.rint(1000.0 * np.sqrt(2.0) * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16).tobytes()
        resampled, rms = resample_and_gain_pcm16(raw_48k, src_rate=48000, dst_rate=16000, gain=2.0)
        self.assertEqual(len(resampled), 1600 * 2)
        self.assertAlmostEqual(rms, 2000.0, delta=60.0)

        # VoiceCommandListener utterance segmentation & task-lock protection
        listener = VoiceCommandListener(trigger_mode="vad", vad_rms_threshold=180.0, silence_commit_sec=0.5, min_speech_sec=0.2)
        self.assertIsNone(listener.feed_pcm(loud, 2000.0, now=1.0))
        self.assertIsNone(listener.feed_pcm(loud, 2000.0, now=1.4))
        wav = listener.feed_pcm(silent, 0.0, now=2.0)
        self.assertIsNotNone(wav)
        self.assertTrue(wav.startswith(b"RIFF"))

        listener.set_busy_locked(True)
        self.assertIsNone(listener.feed_pcm(loud, 2000.0, now=3.0))
        self.assertIsNone(listener.feed_pcm(silent, 0.0, now=4.0))

        # Ambient fillers rejected; any real short/long commands accepted
        self.assertFalse(is_meaningful_command("嗯"))
        self.assertFalse(is_meaningful_command("哈哈。"))
        self.assertFalse(is_meaningful_command("..."))
        self.assertTrue(is_meaningful_command("关闭"))
        self.assertTrue(is_meaningful_command("点它"))
        self.assertTrue(is_meaningful_command("微信"))
        self.assertTrue(is_meaningful_command("打开记事本"))

        # Voice stop keywords during active task
        self.assertTrue(is_stop_command("停止"))
        self.assertTrue(is_stop_command("赶紧停止运行！"))
        self.assertTrue(is_stop_command("先别动了"))
        self.assertFalse(is_stop_command("打开记事本"))

    def test_live_tool_declaration_and_execution_with_risk_gate(self) -> None:
        tools = build_desktop_tool_declarations()
        self.assertEqual(len(tools), 1)
        names = {d.name for d in tools[0].function_declarations}
        self.assertEqual(names, {"open_url", "open_app", "click_element", "desktop_action"})

        parsed = parse_grounding_json('{"found": true, "x": 320, "y": 180, "label": "哔哩哔哩"}')
        self.assertTrue(parsed["found"])
        self.assertEqual(parsed["x"], 320.0)

        act = action_from_tool_args({"type": "click", "x": 400, "y": 500, "reason": "open"})
        self.assertEqual(act.x, 400.0)

        with tempfile.TemporaryDirectory() as tmp:
            exe = _DummyExecutor()
            ov = _DummyOverlay()
            cfg = AppConfig(
                mode="auto",
                limits=LimitsConfig(max_steps_per_task=5),
                safety=SafetyConfig(high_risk_hotkeys=["win+r"]),
            )
            session = GeminiLiveSession(
                cfg=cfg,
                capturer=_DummyCapturer(),
                executor=exe,
                overlay=ov,
                stop_hook=None,
                confirm_high_risk=lambda a, r: False,
                base_dir=Path(tmp),
            )
            res_ok = session.execute_tool_call({"type": "click", "x": 500, "y": 500})
            self.assertTrue(res_ok["ok"])
            self.assertIn("task_lock", res_ok)
            self.assertEqual(len(exe.calls), 1)
            self.assertEqual(ov.hints, 0)

            res_blocked = session.execute_tool_call({"type": "hotkey", "keys": ["win", "r"]})
            self.assertFalse(res_blocked["ok"])
            self.assertTrue(res_blocked.get("blocked"))

    def test_live_idle_watchdog_triggers_disconnect(self) -> None:
        cfg = AppConfig(limits=LimitsConfig(idle_disconnect_seconds=10))
        session = GeminiLiveSession(
            cfg=cfg,
            capturer=_DummyCapturer(),
            executor=_DummyExecutor(),
            overlay=None,
            stop_hook=None,
        )
        # Simulate already-idle state beyond threshold.
        session._last_activity -= 20.0
        asyncio.run(session._idle_watchdog())
        self.assertTrue(session._stop_event.is_set())
        self.assertIn("idle_timeout", session._stop_reason or "")

    def test_live_ignores_human_mouse_click_but_stops_on_double_esc(self) -> None:
        session = GeminiLiveSession(
            cfg=AppConfig(),
            capturer=_DummyCapturer(),
            executor=_DummyExecutor(),
            overlay=None,
            stop_hook=None,
        )
        session._on_emergency_hook("human_mouse_input")
        self.assertFalse(session._stop_event.is_set())
        session._on_emergency_hook("double_esc")
        self.assertTrue(session._stop_event.is_set())
        self.assertEqual(session._stop_reason, "double_esc")


if __name__ == "__main__":
    unittest.main()
