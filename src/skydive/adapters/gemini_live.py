"""Gemini 4 Live real-time audio/video streaming with dual-brain grounding & direct tools."""

from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from skydive.adapters.vision_grounder import VisionGrounder
from skydive.core.audio import AudioStreamManager
from skydive.core.config import AppConfig, get_secret
from skydive.core.coords import NormBox
from skydive.core.protocol import Action, ActionType, RunMode, classify_action_risk
from skydive.core.safety import ActionLogger, BudgetSnapshot, TaskBudgetTracker
from skydive.pal.interfaces import (
    EmergencyStopHook,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
)

LIVE_SYSTEM_PROMPT = """你是一个像 Skydive 一样的桌面实时操控语音助手，可以实时看到用户整个桌面并直接操控电脑。
你必须严格遵守以下执行规则：

【必须调用工具 · 禁止光说不做】
1. 只要用户要求打开网站、打开软件、点击按钮/图标、输入文字、滚动或按快捷键，你必须**立刻调用对应工具**执行，绝不能只口头答应而不调用工具！
2. 工具选择优先级（从高到低）：
   - 打开网站（如哔哩哔哩/B站、百度、淘宝、知乎、YouTube、GitHub 等）：**优先直接调用 `open_url`**（如 `https://www.bilibili.com`），秒开最稳！
   - 打开常见系统/本地软件（记事本、计算器、浏览器、微信、终端、资源管理器等）：**优先调用 `open_app`**。
   - 点击屏幕上的图标、按钮、标签页、输入框、视频封面等：**优先调用 `click_element`**，用清晰的中文描述目标外观和位置，系统会用高精度视觉模型精准点击！
   - 输入文字、按快捷键、滚动页面、拖拽：调用 `desktop_action`。

【核心铁律 · 任务锁定保护】
1. 一旦开始执行用户的明确命令，必须保护并专注完成该任务直到彻底完成。
2. 严禁因用户随口插话、语气词或背景人声而中途跑偏去干别的。
3. 只有当用户确切说出“停止/取消/别做了/换任务”或手动触发急停时，才中止当前任务。

【安全规则】
涉及删除文件、关闭程序、运行系统危险命令或支付确认时，必须将 high_risk 设为 true。回答简洁自然，边做边简短汇报进展。"""

_APP_SHORTCUTS: dict[str, list[str]] = {
    "记事本": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "计算器": ["calc.exe"],
    "calc": ["calc.exe"],
    "画图": ["mspaint.exe"],
    "资源管理器": ["explorer.exe"],
    "文件管理器": ["explorer.exe"],
    "终端": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "edge": ["msedge.exe"],
    "chrome": ["chrome.exe"],
}


def build_desktop_tool_declarations() -> list[types.Tool]:
    """Build NON_BLOCKING tool declarations for Gemini 4 Live."""
    open_url_decl = types.FunctionDeclaration(
        name="open_url",
        description="Open a website URL directly in the user's default browser (e.g. https://www.bilibili.com).",
        behavior="NON_BLOCKING",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "url": types.Schema(type=types.Type.STRING, description="Full URL starting with https://"),
                "reason": types.Schema(type=types.Type.STRING, description="Short explanation"),
            },
            required=["url"],
        ),
    )

    open_app_decl = types.FunctionDeclaration(
        name="open_app",
        description="Launch a common local application by name (e.g. 记事本, 计算器, chrome, edge, explorer).",
        behavior="NON_BLOCKING",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "app_name": types.Schema(type=types.Type.STRING, description="Application name or executable"),
                "reason": types.Schema(type=types.Type.STRING, description="Short explanation"),
            },
            required=["app_name"],
        ),
    )

    click_element_decl = types.FunctionDeclaration(
        name="click_element",
        description="Precisely locate and click a visible UI element on screen using high-precision vision grounding.",
        behavior="NON_BLOCKING",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "target_description": types.Schema(
                    type=types.Type.STRING,
                    description="Clear description of the icon/button/link to click (appearance and approximate area)",
                ),
                "click_type": types.Schema(
                    type=types.Type.STRING,
                    description="click | double_click | right_click (default: click)",
                ),
                "high_risk": types.Schema(type=types.Type.BOOLEAN, description="True if destructive/payment"),
            },
            required=["target_description"],
        ),
    )

    desktop_action_decl = types.FunctionDeclaration(
        name="desktop_action",
        description="Execute keyboard typing, hotkeys, scrolling, dragging, or direct 0~1000 coordinate clicks.",
        behavior="NON_BLOCKING",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "type": types.Schema(
                    type=types.Type.STRING,
                    description="click|double_click|right_click|move|drag|scroll|type_text|hotkey|highlight",
                ),
                "x": types.Schema(type=types.Type.NUMBER, description="Normalized X in [0, 1000]"),
                "y": types.Schema(type=types.Type.NUMBER, description="Normalized Y in [0, 1000]"),
                "end_x": types.Schema(type=types.Type.NUMBER, description="Drag end X in [0, 1000]"),
                "end_y": types.Schema(type=types.Type.NUMBER, description="Drag end Y in [0, 1000]"),
                "box": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.NUMBER),
                    description="Optional [x1, y1, x2, y2] in [0, 1000]",
                ),
                "text": types.Schema(type=types.Type.STRING, description="Text to paste or label"),
                "keys": types.Schema(
                    type=types.Type.ARRAY,
                    items=types.Schema(type=types.Type.STRING),
                    description="Hotkey sequence, e.g. ['ctrl', 'c']",
                ),
                "scroll_delta": types.Schema(type=types.Type.INTEGER, description="Vertical scroll ticks"),
                "reason": types.Schema(type=types.Type.STRING, description="Short explanation"),
                "high_risk": types.Schema(type=types.Type.BOOLEAN, description="True if destructive/risky"),
            },
            required=["type"],
        ),
    )
    return [
        types.Tool(
            function_declarations=[
                open_url_decl,
                open_app_decl,
                click_element_decl,
                desktop_action_decl,
            ]
        )
    ]


def action_from_tool_args(args: dict[str, Any]) -> Action:
    """Convert desktop_action tool_call args dict into a validated core Action."""
    raw_type = str(args.get("type", "")).strip().lower()
    action_type = ActionType(raw_type)
    raw_box = args.get("box")
    box = None
    if isinstance(raw_box, list) and len(raw_box) == 4:
        box = NormBox(
            float(raw_box[0]),
            float(raw_box[1]),
            float(raw_box[2]),
            float(raw_box[3]),
        ).normalized()
    keys_raw = args.get("keys") or []
    return Action(
        type=action_type,
        x=float(args["x"]) if args.get("x") is not None else None,
        y=float(args["y"]) if args.get("y") is not None else None,
        end_x=float(args["end_x"]) if args.get("end_x") is not None else None,
        end_y=float(args["end_y"]) if args.get("end_y") is not None else None,
        box=box,
        text=str(args.get("text", "")),
        keys=[str(k).strip().lower() for k in keys_raw if str(k).strip()],
        scroll_delta=int(args.get("scroll_delta", 0) or 0),
        reason=str(args.get("reason", "")),
        high_risk=bool(args.get("high_risk", False)),
    )


class GeminiLiveSession:
    """Manages a bidirectional Gemini 4 Live session with background reasoning & dual-brain tools."""

    def __init__(
        self,
        *,
        cfg: AppConfig,
        capturer: ScreenCapturer,
        executor: InputExecutor,
        overlay: TransparentOverlay | None,
        stop_hook: EmergencyStopHook | None,
        audio: AudioStreamManager | None = None,
        confirm_high_risk: Callable[[Action, list[str]], bool] | None = None,
        on_status: Callable[[str, BudgetSnapshot], None] | None = None,
        base_dir: Path | None = None,
        grounder: VisionGrounder | None = None,
    ) -> None:
        self.cfg = cfg
        self.capturer = capturer
        self.executor = executor
        self.overlay = overlay
        self.stop_hook = stop_hook
        self.audio = audio
        self.confirm_high_risk = confirm_high_risk
        self.on_status = on_status
        self.logger = ActionLogger(cfg.logging, base_dir or Path.cwd())
        self._grounder = grounder

        self._stop_event = asyncio.Event()
        self._stop_reason: str | None = None
        self._text_queue: asyncio.Queue[str] = asyncio.Queue()
        self._audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=100)
        self._last_activity = time.monotonic()
        self._tracker = TaskBudgetTracker(cfg.limits)

    def request_stop(self, reason: str = "manual_stop") -> None:
        if not self._stop_reason:
            self._stop_reason = reason
        self._stop_event.set()

    def enqueue_text(self, text: str) -> None:
        if text.strip():
            self._last_activity = time.monotonic()
            self._text_queue.put_nowait(text.strip())

    def enqueue_mic_chunk(self, pcm16: bytes) -> None:
        try:
            self._audio_queue.put_nowait(pcm16)
        except asyncio.QueueFull:
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.put_nowait(pcm16)
            except Exception:
                pass

    def enqueue_audio_stream_end(self) -> None:
        self._last_activity = time.monotonic()
        try:
            self._audio_queue.put_nowait(None)
        except asyncio.QueueFull:
            pass

    def _emit_status(self, text: str) -> None:
        if self.on_status is not None:
            self.on_status(text, self._tracker.snapshot)

    def _is_privacy_blocked(self) -> tuple[bool, str]:
        blacklist = self.cfg.safety.privacy_app_blacklist
        if not blacklist:
            return False, ""
        fg = self.capturer.get_foreground_app_name().lower()
        for item in blacklist:
            token = item.strip().lower()
            if token and token in fg:
                return True, fg
        return False, fg

    def _execute_open_url(self, args: dict[str, Any]) -> dict[str, Any]:
        url = str(args.get("url", "")).strip()
        if not url:
            return {"ok": False, "error": "url is empty"}
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        self._tracker.record_usage(step_inc=1)
        self.logger.log_event("live_open_url", url=url, steps=self._tracker.snapshot.steps)
        self._emit_status(f"[直达网页] {url}")
        return {"ok": True, "opened_url": url, "task_lock": "继续专注完成当前任务。"}

    def _execute_open_app(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = str(args.get("app_name", "")).strip()
        if not raw:
            return {"ok": False, "error": "app_name is empty"}
        cmd = _APP_SHORTCUTS.get(raw.lower())
        try:
            if cmd:
                subprocess.Popen(cmd)
            elif sys.platform == "win32":
                os.startfile(raw)  # type: ignore[attr-defined]
            else:
                subprocess.Popen([raw])
        except Exception as exc:
            return {"ok": False, "error": f"启动 {raw} 失败: {exc}，可改用 click_element 或 Win 菜单搜索。"}
        self._tracker.record_usage(step_inc=1)
        self.logger.log_event("live_open_app", app=raw, steps=self._tracker.snapshot.steps)
        self._emit_status(f"[启动软件] {raw}")
        return {"ok": True, "opened_app": raw, "task_lock": "继续专注完成当前任务。"}

    def _execute_click_element(self, args: dict[str, Any]) -> dict[str, Any]:
        desc = str(args.get("target_description", "")).strip()
        click_type = str(args.get("click_type", "click")).strip().lower()
        if not desc:
            return {"ok": False, "error": "target_description is required"}
        if self._grounder is None:
            return {"ok": False, "error": "视觉定位器未初始化"}

        self._emit_status(f"[精准定位] 寻找：{desc}")
        frame = self.capturer.capture()
        located = self._grounder.locate(frame, desc)
        if not located.get("found"):
            reason = located.get("reason", "画面中未找到该目标")
            self._emit_status(f"[定位失败] {reason}")
            return {"ok": False, "error": reason}

        act_type = {
            "double_click": "double_click",
            "right_click": "right_click",
        }.get(click_type, "click")
        box: NormBox = located["box"]
        return self.execute_tool_call(
            {
                "type": act_type,
                "x": located["x"],
                "y": located["y"],
                "box": [box.x1, box.y1, box.x2, box.y2],
                "reason": located.get("label") or desc,
                "high_risk": bool(args.get("high_risk", False)),
            }
        )

    def dispatch_tool_call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Route any Live tool call by name with budget guard."""
        self._last_activity = time.monotonic()
        fused = self._tracker.check_fused()
        if fused:
            self.request_stop("budget_fused")
            return {"ok": False, "error": fused}

        if name == "open_url":
            return self._execute_open_url(args)
        if name == "open_app":
            return self._execute_open_app(args)
        if name == "click_element":
            return self._execute_click_element(args)
        return self.execute_tool_call(args)

    def execute_tool_call(self, args: dict[str, Any]) -> dict[str, Any]:
        """Validate, risk-check, and execute a single desktop_action tool call."""
        self._last_activity = time.monotonic()
        fused = self._tracker.check_fused()
        if fused:
            self.request_stop("budget_fused")
            return {"ok": False, "error": fused}

        action = action_from_tool_args(args)
        mode = RunMode(self.cfg.mode) if self.cfg.mode in ("auto", "guide") else RunMode.AUTO
        risk_reasons = classify_action_risk(
            action,
            self.cfg.safety.high_risk_hotkeys,
            self.cfg.safety.high_risk_command_keywords,
        )
        if risk_reasons and mode == RunMode.AUTO:
            allowed = False
            if self.confirm_high_risk is not None:
                allowed = bool(self.confirm_high_risk(action, risk_reasons))
            self.logger.log_event("live_high_risk", action=action.to_dict(), reasons=risk_reasons, allowed=allowed)
            if not allowed:
                self._emit_status("已拦截高危动作")
                return {"ok": False, "blocked": True, "reasons": risk_reasons}

        if self.audio is not None:
            self.audio.set_acting_mute(True)
        try:
            if mode == RunMode.GUIDE:
                if self.overlay is not None:
                    box = action.box
                    if box is None and action.x is not None and action.y is not None:
                        box = NormBox(action.x - 20, action.y - 20, action.x + 20, action.y + 20).normalized()
                    if box is not None:
                        self.overlay.show_hint(box, action.reason or action.text or action.type.value, duration_ms=1800)
                self._tracker.record_usage(step_inc=1)
                self._emit_status(f"[Live指引] {action.reason or action.type.value}")
                return {"ok": True, "mode": "guide"}

            t = action.type
            if t == ActionType.CLICK and action.x is not None and action.y is not None:
                self.executor.click(action.x, action.y, button="left", clicks=1)
            elif t == ActionType.DOUBLE_CLICK and action.x is not None and action.y is not None:
                self.executor.click(action.x, action.y, button="left", clicks=2)
            elif t == ActionType.RIGHT_CLICK and action.x is not None and action.y is not None:
                self.executor.click(action.x, action.y, button="right", clicks=1)
            elif t == ActionType.MOVE and action.x is not None and action.y is not None:
                self.executor.move_to(action.x, action.y)
            elif (
                t == ActionType.DRAG
                and action.x is not None
                and action.y is not None
                and action.end_x is not None
                and action.end_y is not None
            ):
                self.executor.drag(action.x, action.y, action.end_x, action.end_y)
            elif t == ActionType.SCROLL and action.x is not None and action.y is not None:
                self.executor.scroll(action.x, action.y, action.scroll_delta or -3)
            elif t == ActionType.TYPE_TEXT:
                self.executor.type_text(action.text)
            elif t == ActionType.HOTKEY:
                self.executor.hotkey(action.keys)
            elif t == ActionType.HIGHLIGHT and self.overlay is not None and action.box is not None:
                self.overlay.show_hint(action.box, action.reason or action.text, duration_ms=1500)
            else:
                return {"ok": False, "error": f"incomplete action params: {action.to_dict()}"}

            self._tracker.record_usage(step_inc=1)
            self.logger.log_event("live_action", action=action.to_dict(), steps=self._tracker.snapshot.steps)
            self._emit_status(f"[Live执行] {action.type.value} {action.reason or ''}".strip())
            return {
                "ok": True,
                "mode": "auto",
                "task_lock": "继续专注完成当前任务，除非用户明确指示停止或取消，不要切换其他任务。",
            }
        finally:
            if self.audio is not None:
                self.audio.set_acting_mute(False)

    def build_live_config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            system_instruction=types.Content(parts=[types.Part(text=LIVE_SYSTEM_PROMPT)]),
            tools=build_desktop_tool_declarations(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

    def _on_emergency_hook(self, reason: str) -> None:
        if reason == "human_mouse_input":
            return
        self.request_stop(reason)

    async def run(self, initial_instruction: str = "") -> str:
        """Connect to gemini-4-live (v1beta) and stream until stopped or idle timeout."""
        pcfg = self.cfg.providers.get("gemini_live")
        if pcfg is None:
            raise ValueError("缺少 gemini_live 配置")
        api_key = get_secret(pcfg.secret_name) if pcfg.secret_name else None
        if not api_key:
            raise ValueError("未配置 GEMINI_API_KEY，请先在“密钥设置”中加密保存。")

        if self._grounder is None:
            flash_cfg = self.cfg.providers.get("gemini_flash")
            ground_model = flash_cfg.model if flash_cfg and flash_cfg.model else "gemini-2.5-flash"
            self._grounder = VisionGrounder(api_key=api_key, model=ground_model)

        self._stop_event.clear()
        self._stop_reason = None
        self._last_activity = time.monotonic()

        loop = asyncio.get_running_loop()
        if self.stop_hook is not None:
            self.stop_hook.start(lambda reason: loop.call_soon_threadsafe(self._on_emergency_hook, reason))

        if self.audio is not None:
            try:
                self.audio.start(
                    on_audio_chunk=lambda pcm: loop.call_soon_threadsafe(self.enqueue_mic_chunk, pcm),
                    on_stream_end=lambda: loop.call_soon_threadsafe(self.enqueue_audio_stream_end),
                )
                self._emit_status(f"麦克风已就绪：{self.audio.device_name} ({self.audio._capture_rate}Hz -> 16kHz)")
            except Exception as exc:
                self._emit_status(f"音频设备启动失败（仅文字/看屏模式）：{exc}")

        client = genai.Client(
            api_key=api_key,
            http_options={"api_version": pcfg.api_version or "v1beta"},
        )
        config = self.build_live_config()
        model_name = pcfg.model or "gemini-4-live"
        self._emit_status(f"正在连接 {model_name} (双大脑模式)...")

        try:
            async with client.aio.live.connect(model=model_name, config=config) as session:
                self._emit_status(f"已连接 {model_name}，可以直接说话下命令")
                if initial_instruction.strip():
                    await session.send_realtime_input(text=initial_instruction.strip())
                    self._last_activity = time.monotonic()

                tasks = [
                    asyncio.create_task(self._video_loop(session), name="live_video"),
                    asyncio.create_task(self._audio_text_loop(session), name="live_audio_text"),
                    asyncio.create_task(self._receive_loop(session), name="live_receive"),
                    asyncio.create_task(self._idle_watchdog(), name="live_idle"),
                ]
                await self._stop_event.wait()
                for t in tasks:
                    t.cancel()
                for t in tasks:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await t
        finally:
            if self.audio is not None:
                self.audio.stop()
            if self.stop_hook is not None:
                self.stop_hook.stop()
            if self.overlay is not None:
                self.overlay.clear()

        reason = self._stop_reason or "closed"
        self._emit_status(f"实时流已断开 ({reason})")
        return reason

    async def _video_loop(self, session) -> None:
        while not self._stop_event.is_set():
            blocked, fg = await asyncio.to_thread(self._is_privacy_blocked)
            if blocked:
                self._emit_status(f"隐私黑名单生效，暂停上传画面 ({fg})")
                await asyncio.sleep(1.5)
                continue
            frame = await asyncio.to_thread(self.capturer.capture)
            if frame.diff_ratio >= self.cfg.capture.frame_diff_threshold:
                await session.send_realtime_input(
                    video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                )
            await asyncio.sleep(1.0)

    async def _audio_text_loop(self, session) -> None:
        while not self._stop_event.is_set():
            sent = False
            while not self._text_queue.empty():
                text = self._text_queue.get_nowait()
                await session.send_realtime_input(text=text)
                sent = True
            while not self._audio_queue.empty():
                chunk = self._audio_queue.get_nowait()
                if chunk is None:
                    await session.send_realtime_input(audio_stream_end=True)
                else:
                    await session.send_realtime_input(
                        audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={self.cfg.voice.sample_rate}")
                    )
                sent = True
            if not sent:
                await asyncio.sleep(0.02)

    async def _receive_loop(self, session) -> None:
        while not self._stop_event.is_set():
            async for msg in session.receive():
                if self._stop_event.is_set():
                    return
                if getattr(msg, "go_away", None):
                    self.request_stop("server_go_away")
                    return

                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    if getattr(sc, "interrupted", False) and self.audio is not None:
                        self.audio.clear_playback()
                    if getattr(sc, "input_transcription", None) and sc.input_transcription.text:
                        self._last_activity = time.monotonic()
                        self._emit_status(f"你：{sc.input_transcription.text}")
                    if getattr(sc, "output_transcription", None) and sc.output_transcription.text:
                        self._last_activity = time.monotonic()
                        self._emit_status(f"助手：{sc.output_transcription.text}")
                    if getattr(sc, "model_turn", None) and sc.model_turn.parts:
                        for part in sc.model_turn.parts:
                            inline = getattr(part, "inline_data", None)
                            if inline and inline.data and self.audio is not None:
                                self.audio.enqueue_playback(inline.data)

                tc = getattr(msg, "tool_call", None)
                if tc is not None and getattr(tc, "function_calls", None):
                    responses: list[types.FunctionResponse] = []
                    for call in tc.function_calls:
                        result = await asyncio.to_thread(
                            self.dispatch_tool_call, call.name, dict(call.args or {})
                        )
                        responses.append(
                            types.FunctionResponse(
                                id=call.id,
                                name=call.name,
                                response=result,
                            )
                        )
                    await session.send_tool_response(function_responses=responses)

    async def _idle_watchdog(self) -> None:
        limit = max(10, min(115, int(self.cfg.limits.idle_disconnect_seconds)))
        while not self._stop_event.is_set():
            if (time.monotonic() - self._last_activity) >= limit:
                self.request_stop(f"idle_timeout_{limit}s")
                return
            await asyncio.sleep(1.0)
