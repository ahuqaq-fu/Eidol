"""Cross-platform async stepped execution engine.

Orchestrates:
  instruction -> privacy check -> capture (with frame diff) -> model route
  -> up to max_retries recovery -> high-risk confirmation -> mode-separated execution
  (guide: overlay box only; auto: direct input injection without overlay)
  -> budget/step fuse + emergency stop + text-only operational logging.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from eidol.adapters.base import StepModelAdapter
from eidol.core.config import AppConfig
from eidol.core.coords import NormBox
from eidol.core.memory import ExperienceStore
from eidol.core.vision_aid import annotate_frame_for_model
from eidol.pal.windows.ocr import get_windows_ocr
from eidol.core.protocol import Action, ActionType, ProtocolError, RunMode, classify_action_risk
from eidol.core.safety import ActionLogger, BudgetSnapshot, TaskBudgetTracker
from eidol.pal.interfaces import (
    AccessibilityTree,
    EmergencyStopHook,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
)

HighRiskConfirmFn = Callable[[Action, list[str]], bool]
StatusCallback = Callable[[str, BudgetSnapshot], None]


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


_APP_ALIASES: dict[str, list[str]] = {
    "b站": ["哔哩哔哩", "bilibili"],
    "bilibili": ["哔哩哔哩", "bilibili"],
    "哔哩哔哩": ["哔哩哔哩", "bilibili"],
    "微信": ["微信", "wechat"],
    "wechat": ["微信", "wechat"],
    "qq": ["qq", "腾讯qq"],
    "抖音": ["抖音", "douyin"],
    "网易云": ["网易云音乐", "cloudmusic"],
    "浏览器": ["edge", "chrome", "microsoft edge", "google chrome"],
}


def find_windows_app_shortcut(app_name: str) -> Path | None:
    """Discover an installed Windows app shortcut (.lnk) matching app_name (excluding uninstallers)."""
    if sys.platform != "win32":
        return None
    cleaned = app_name.strip().lower()
    for suffix in ("客户端", "软件", "应用", "程序", "app"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    if not cleaned:
        return None

    keywords = [cleaned]
    for alias, targets in _APP_ALIASES.items():
        if alias in cleaned or cleaned in alias:
            for t in targets:
                if t not in keywords:
                    keywords.append(t)

    search_dirs = [
        Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("USERPROFILE", "")) / "Desktop",
        Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
    ]
    exact_match: Path | None = None
    partial_match: Path | None = None

    for root in search_dirs:
        if not root.exists():
            continue
        for lnk in root.rglob("*.lnk"):
            stem = lnk.stem.lower()
            if any(bad in stem for bad in ("卸载", "uninstall", "remove", "修复", "repair")):
                continue
            for kw in keywords:
                if stem == kw:
                    return lnk
                if kw in stem and partial_match is None:
                    partial_match = lnk
    return exact_match or partial_match


_PING_PHRASES = (
    "能听到", "听得到", "听得见", "在吗", "你在吗", "你好", "哈喽", "喂喂",
)
_SIMPLE_OPEN_RE = re.compile(
    r"^(?:请|帮我|给我|麻烦|快|直接)?打开(?:一下|我的)?(.+?)$"
)
_MULTI_STEP_HINTS = ("并", "然后", "再", "搜索", "搜", "发", "点", "看", "输", "写", "找", "查", "关")
_QUICK_SITES: dict[str, str] = {
    "哔哩哔哩": "https://www.bilibili.com",
    "b站": "https://www.bilibili.com",
    "百度": "https://www.baidu.com",
    "淘宝": "https://www.taobao.com",
    "知乎": "https://www.zhihu.com",
    "抖音": "https://www.douyin.com",
    "github": "https://github.com",
    "youtube": "https://www.youtube.com",
}


def try_local_fast_path(instruction: str) -> tuple[str, str] | None:
    """Handle trivial ping / single-app open commands in <50ms without calling any LLM.

    Returns (action_kind, payload_or_reply) or None to fall through to the AI model.
    """
    raw = (instruction or "").strip()
    cleaned = re.sub(r"[，。！？、,.!?\s]+", "", raw).lower()
    if not cleaned:
        return None

    # 1) Conversational mic check / greeting -> instant reply
    if len(cleaned) <= 12 and any(p in cleaned for p in _PING_PHRASES):
        return ("reply", "听到了！请直接说你要我做什么。")

    # 2) Simple single-step "打开XX" (no follow-up actions)
    if not any(h in cleaned for h in _MULTI_STEP_HINTS):
        m = _SIMPLE_OPEN_RE.match(cleaned)
        if m:
            target = m.group(1).strip()
            if not target:
                return None
            # Explicit website
            if target.endswith(("网站", "网页", "官网")):
                site_key = re.sub(r"(?:网站|网页|官网)$", "", target).strip()
                if site_key in _QUICK_SITES:
                    return ("open_url", _QUICK_SITES[site_key])
                return None
            # Local installed app / system shortcut
            app_key = re.sub(r"(?:客户端|软件|应用|程序)$", "", target).strip()
            if app_key in _APP_SHORTCUTS:
                return ("open_app", app_key)
            if find_windows_app_shortcut(target) is not None:
                return ("open_app", target)
    return None


def _write_minimal_docx(path: Path, text: str) -> None:
    """Create a valid standard OpenXML .docx document using only Python stdlib."""
    import zipfile
    from xml.sax.saxutils import escape

    paragraphs = [line for line in (text or "").replace("\r\n", "\n").split("\n")]
    if not paragraphs:
        paragraphs = [""]
    body_xml = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>'
        for p in paragraphs
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)


def _resolve_user_file_path(raw_path: str) -> Path:
    s = (raw_path or "").strip().strip('"').strip("'")
    if not s:
        s = "桌面/新建文档.docx"
    norm = s.replace("\\", "/")
    lower = norm.lower()
    desktop = Path.home() / "Desktop"
    for prefix in ("桌面/", "desktop/", "~/desktop/"):
        if lower.startswith(prefix):
            return desktop / norm[len(prefix) :]
    p = Path(s).expanduser()
    if not p.is_absolute():
        return desktop / p
    return p


@dataclass(slots=True)
class RunResult:
    status: str  # "done" | "stopped" | "fused" | "privacy_blocked" | "ask_user" | "error"
    message: str
    budget: BudgetSnapshot


def focus_windows_app_window(app_name: str) -> bool:
    """Bring an already-running top-level window matching app_name to the foreground (Windows)."""
    if sys.platform != "win32":
        return False
    tokens = _app_search_tokens(app_name)
    if not tokens:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        matched_hwnds: list[int] = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if any(tok in title for tok in tokens) and "eidol" not in title:
                matched_hwnds.append(hwnd)
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        if matched_hwnds:
            hwnd = matched_hwnds[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        return False
    return False


class SteppedEngine:
    """Platform-independent stepped control loop backed by PAL drivers."""

    def __init__(
        self,
        *,
        cfg: AppConfig,
        capturer: ScreenCapturer,
        executor: InputExecutor,
        overlay: TransparentOverlay | None,
        stop_hook: EmergencyStopHook | None,
        adapter: StepModelAdapter,
        accessibility: AccessibilityTree | None = None,
        confirm_high_risk: HighRiskConfirmFn | None = None,
        on_status: StatusCallback | None = None,
        base_dir: Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.capturer = capturer
        self.executor = executor
        self.overlay = overlay
        self.stop_hook = stop_hook
        self.adapter = adapter
        self.accessibility = accessibility
        self.confirm_high_risk = confirm_high_risk
        self.on_status = on_status
        root_dir = base_dir or Path.cwd()
        self.logger = ActionLogger(cfg.logging, root_dir)
        self.memory = ExperienceStore(root_dir)

        self._stop_reason: str | None = None
        self._stop_event = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending_guidance: list[str] = []

    def inject_guidance(self, text: str) -> None:
        """Inject a mid-task user voice correction/refinement for the next reasoning step."""
        clean = (text or "").strip()
        if clean:
            self._pending_guidance.append(clean)

    def request_stop(self, reason: str = "manual_stop") -> None:
        if not self._stop_reason:
            self._stop_reason = reason
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._stop_event.set)
        else:
            self._stop_event.set()

    def _emit_status(self, text: str, tracker: TaskBudgetTracker) -> None:
        if self.on_status is not None:
            self.on_status(text, tracker.snapshot)

    def _check_privacy(self) -> tuple[bool, str]:
        blacklist = self.cfg.safety.privacy_app_blacklist
        if not blacklist:
            return False, ""
        fg = self.capturer.get_foreground_app_name().lower()
        if not fg:
            return False, ""
        for item in blacklist:
            token = item.strip().lower()
            if token and token in fg:
                return True, fg
        return False, fg

    def _execute_single_action(self, action: Action, mode: RunMode) -> str:
        # Guide mode shows hint without clicking; auto mode executes cleanly without any virtual cursor/box.
        if mode == RunMode.GUIDE:
            if self.overlay is not None:
                box = action.box
                if box is None and action.x is not None and action.y is not None:
                    box = NormBox(action.x - 20, action.y - 20, action.x + 20, action.y + 20).normalized()
                if box is not None:
                    label = action.reason or action.text or action.type.value
                    self.overlay.show_hint(box, label, duration_ms=max(2000, action.duration_ms))
            return f"[指引] {action.reason or action.text or action.type.value}"

        t = action.type
        if t == ActionType.CLICK and action.x is not None and action.y is not None:
            self.executor.click(action.x, action.y, button="left", clicks=1)
            return f"[执行] click({action.x:.0f},{action.y:.0f}): {action.reason or action.text}"
        elif t == ActionType.DOUBLE_CLICK and action.x is not None and action.y is not None:
            self.executor.click(action.x, action.y, button="left", clicks=2)
            return f"[执行] double_click({action.x:.0f},{action.y:.0f}): {action.reason or action.text}"
        elif t == ActionType.RIGHT_CLICK and action.x is not None and action.y is not None:
            self.executor.click(action.x, action.y, button="right", clicks=1)
            return f"[执行] right_click({action.x:.0f},{action.y:.0f}): {action.reason or action.text}"
        elif t == ActionType.MOVE and action.x is not None and action.y is not None:
            self.executor.move_to(action.x, action.y)
        elif (
            t == ActionType.DRAG
            and action.x is not None
            and action.y is not None
            and action.end_x is not None
            and action.end_y is not None
        ):
            self.executor.drag(
                action.x,
                action.y,
                action.end_x,
                action.end_y,
                duration_ms=action.duration_ms or 250,
            )
        elif t == ActionType.SCROLL and action.x is not None and action.y is not None:
            self.executor.scroll(action.x, action.y, action.scroll_delta or -3)
        elif t == ActionType.TYPE_TEXT:
            self.executor.type_text(action.text)
        elif t == ActionType.HOTKEY:
            self.executor.hotkey(action.keys)
        elif t == ActionType.WAIT:
            time.sleep(max(0.05, (action.duration_ms or 500) / 1000.0))
        elif t == ActionType.HIGHLIGHT:
            if self.overlay is not None and action.box is not None:
                self.overlay.show_hint(action.box, action.reason or action.text, duration_ms=1500)
        elif t == ActionType.OPEN_URL:
            url = (action.url or action.text).strip()
            if not url:
                raise ValueError("open_url 缺少 url")
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            webbrowser.open(url)
            time.sleep(0.8)
            return f"[直达网页] {url}"
        elif t == ActionType.OPEN_APP:
            raw = (action.app_name or action.text).strip()
            if not raw:
                raise ValueError("open_app 缺少 app_name")
            cleaned_key = raw.lower()
            for suffix in ("客户端", "软件", "应用", "程序"):
                if cleaned_key.endswith(suffix) and len(cleaned_key) > len(suffix):
                    cleaned_key = cleaned_key[: -len(suffix)].strip()
            if focus_windows_app_window(raw):
                time.sleep(0.35)
                return f"[前置切换窗口] {raw}"
            cmd = _APP_SHORTCUTS.get(cleaned_key)
            if cmd:
                subprocess.Popen(cmd)
            else:
                shortcut = find_windows_app_shortcut(raw)
                if shortcut is not None:
                    os.startfile(str(shortcut))  # type: ignore[attr-defined]
                    time.sleep(1.0)
                    return f"[启动本机软件] {shortcut.stem}"
                if sys.platform == "win32":
                    os.startfile(raw)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen([raw])
            time.sleep(0.8)
            return f"[启动软件] {raw}"
        elif t == ActionType.CREATE_FILE:
            dest = _resolve_user_file_path(action.file_path or action.app_name)
            content = action.text or ""
            if dest.suffix.lower() == ".docx":
                _write_minimal_docx(dest, content)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
            if sys.platform == "win32":
                with contextlib.suppress(Exception):
                    os.startfile(str(dest))  # type: ignore[attr-defined]
            time.sleep(0.5)
            return f"[新建并打开文件] {dest.name}"
        else:
            raise ValueError(f"动作参数不完整或不支持执行: {action.to_dict()}")
        return f"[执行] {action.type.value}: {action.reason or action.text or action.keys}"

    @staticmethod
    def _get_cursor_pos() -> tuple[int, int] | None:
        """Read current physical cursor coordinates on Windows."""
        if sys.platform != "win32":
            return None
        try:
            import ctypes

            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = _POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
        return None

    @staticmethod
    def _resolve_target_and_label(
        action: Action,
        ui_elements: list[UIElement],
    ) -> str:
        """Resolve Set-of-Mark target_id to exact center coords and return nearby element label."""
        if not ui_elements:
            return ""
        if action.target_id is not None and 1 <= action.target_id <= len(ui_elements):
            el = ui_elements[action.target_id - 1]
            if action.x is None or action.y is None:
                action.x = round((el.box.x1 + el.box.x2) / 2.0, 1)
                action.y = round((el.box.y1 + el.box.y2) / 2.0, 1)
            if action.box is None:
                action.box = el.box
            return el.name.strip()

        if action.x is not None and action.y is not None:
            ax, ay = float(action.x), float(action.y)
            best_name = ""
            best_dist = 35.0
            for el in ui_elements:
                if el.box.x1 <= ax <= el.box.x2 and el.box.y1 <= ay <= el.box.y2:
                    return el.name.strip()
                cx = (el.box.x1 + el.box.x2) / 2.0
                cy = (el.box.y1 + el.box.y2) / 2.0
                dist = ((ax - cx) ** 2 + (ay - cy) ** 2) ** 0.5
                if dist < best_dist:
                    best_dist = dist
                    best_name = el.name.strip()
            return best_name
        return ""

    async def run(self, instruction: str, *, audio_wav: bytes | None = None) -> RunResult:
        self._stop_reason = None
        self._stop_event.clear()
        tracker = TaskBudgetTracker(self.cfg.limits)
        mode = RunMode(self.cfg.mode) if self.cfg.mode in ("auto", "guide") else RunMode.AUTO
        history: list[str] = []
        executed_steps: list[str] = []
        opened_targets: set[str] = set()
        consecutive_errors = 0
        stagnant_steps = 0
        last_click: tuple[float, float] | None = None
        last_ai_cursor_pos: tuple[int, int] | None = None

        if instruction and mode == RunMode.AUTO:
            past_hints = self.memory.format_prompt_hints(instruction, top_k=2)
            if past_hints:
                history.extend(past_hints)
                self.logger.log_event("memory_hit", instruction=instruction, count=len(past_hints))

        loop = asyncio.get_running_loop()
        self._loop = loop
        if self.stop_hook is not None:
            self.stop_hook.start(self.request_stop)

        self.logger.log_event("task_start", instruction=instruction, mode=mode.value, provider=self.adapter.provider_name)

        # Ultra-fast local path (<50ms) for mic checks and single-step app/site opens.
        if instruction and mode == RunMode.AUTO:
            fast = try_local_fast_path(instruction)
            if fast is not None:
                kind, payload = fast
                if kind == "reply":
                    self.logger.log_event("fast_reply", message=payload)
                    self._emit_status(payload, tracker)
                    return RunResult("done", payload, tracker.snapshot)
                if kind == "open_url":
                    self._emit_status(f"秒开网页：{payload}", tracker)
                    webbrowser.open(payload)
                    self.logger.log_event("fast_open_url", url=payload)
                    return RunResult("done", f"已打开网页：{payload}", tracker.snapshot)
                if kind == "open_app":
                    self._emit_status(f"秒开软件：{payload}", tracker)
                    summary = self._execute_single_action(Action(type=ActionType.OPEN_APP, app_name=payload), mode)
                    self.logger.log_event("fast_open_app", app=payload, summary=summary)
                    return RunResult("done", summary, tracker.snapshot)

        self._emit_status("正在看屏分析...", tracker)

        try:
            while True:
                if self._stop_event.is_set():
                    msg = f"已急停 ({self._stop_reason})"
                    self.logger.log_event("task_stopped", reason=self._stop_reason)
                    self._emit_status(msg, tracker)
                    return RunResult("stopped", msg, tracker.snapshot)

                fused = tracker.check_fused()
                if fused:
                    self.logger.log_event("task_fused", reason=fused)
                    self._emit_status(fused, tracker)
                    return RunResult("fused", fused, tracker.snapshot)

                blocked, fg_app = self._check_privacy()
                if blocked:
                    msg = f"隐私保护已暂停上传截图：检测到黑名单窗口 ({fg_app})"
                    self.logger.log_event("privacy_blocked", foreground=fg_app)
                    self._emit_status(msg, tracker)
                    return RunResult("privacy_blocked", msg, tracker.snapshot)

                step_t0 = time.perf_counter()
                self._emit_status(f"第 {tracker.snapshot.steps + 1} 步：正在看屏...", tracker)
                frame = await asyncio.to_thread(self.capturer.capture)
                self.logger.maybe_save_debug_screenshot(frame.jpeg_bytes, f"step{tracker.snapshot.steps + 1}")

                if tracker.snapshot.steps > 0 and frame.diff_ratio < 0.005:
                    stagnant_steps += 1
                    if stagnant_steps >= 2:
                        history.append("[画面无变化警告] 上一步操作后屏幕几乎没有任何变化，说明刚才坐标点偏或焦点未激活，请更换坐标或改用其他操作，严禁重复相同步骤！")
                    if stagnant_steps >= 4:
                        msg = "连续 4 步画面无变化，已自动停止避免原地打转。"
                        self.logger.log_event("task_stagnant_stop", steps=tracker.snapshot.steps)
                        self._emit_status(msg, tracker)
                        return RunResult("error", msg, tracker.snapshot)
                else:
                    stagnant_steps = 0

                ui_elements: list[UIElement] = []
                if self.accessibility is not None and self.accessibility.is_available():
                    try:
                        uia_res = await asyncio.wait_for(
                            asyncio.to_thread(self.accessibility.query_visible, 30),
                            timeout=0.8,
                        )
                        if uia_res:
                            ui_elements.extend(uia_res)
                    except (asyncio.TimeoutError, Exception):
                        pass

                # Supplement with fast Windows native WinRT OCR (~0.3s) for Electron/custom UIs
                if sys.platform == "win32" and len(ui_elements) < 18:
                    try:
                        ocr_res = await asyncio.wait_for(
                            asyncio.to_thread(get_windows_ocr().recognize_frame, frame, 30),
                            timeout=1.1,
                        )
                        if ocr_res:
                            existing_names = {el.name.strip().lower() for el in ui_elements}
                            for oel in ocr_res:
                                if oel.name.strip().lower() not in existing_names:
                                    ui_elements.append(oel)
                                    existing_names.add(oel.name.strip().lower())
                    except (asyncio.TimeoutError, Exception):
                        pass

                if self._pending_guidance:
                    while self._pending_guidance:
                        g = self._pending_guidance.pop(0)
                        history.append(f"[用户实时插话新指示] {g}（请立刻按此新指示调整操作）")
                        self._emit_status(f"收到插话：{g}", tracker)

                model_frame = annotate_frame_for_model(
                    frame,
                    last_click=last_click,
                    stagnant=(stagnant_steps >= 1),
                    ui_elements=ui_elements,
                )

                self._emit_status(f"第 {tracker.snapshot.steps + 1} 步：大脑思考中...", tracker)

                try:
                    plan_task = asyncio.create_task(
                        self.adapter.next_plan(
                            instruction=instruction,
                            frame=model_frame,
                            mode=mode.value,
                            history=history,
                            ui_elements=ui_elements,
                            audio_wav=audio_wav if tracker.snapshot.steps == 0 else None,
                        )
                    )
                    stop_task = asyncio.create_task(self._stop_event.wait())
                    done, pending = await asyncio.wait(
                        {plan_task, stop_task},
                        timeout=25.0,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p in pending:
                        p.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await p
                    if not done:
                        raise TimeoutError("模型响应超时 (25s)")
                    if stop_task in done and self._stop_event.is_set():
                        msg = f"已急停 ({self._stop_reason})"
                        self.logger.log_event("task_stopped", reason=self._stop_reason)
                        self._emit_status(msg, tracker)
                        return RunResult("stopped", msg, tracker.snapshot)
                    plan = plan_task.result()
                    consecutive_errors = 0
                except (ProtocolError, Exception) as exc:
                    err_str = str(exc)
                    consecutive_errors += 1
                    self.logger.log_event("step_error", attempt=consecutive_errors, error=err_str)
                    if consecutive_errors > self.cfg.limits.max_retries:
                        msg = f"连续异常超过最大重试次数 ({self.cfg.limits.max_retries})：{err_str}"
                        self._emit_status(msg, tracker)
                        return RunResult("error", msg, tracker.snapshot)
                    if "429" in err_str and "minute" in err_str.lower():
                        self._emit_status("触发每分钟限流，冷却 10 秒后自动继续...", tracker)
                        with contextlib.suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
                    else:
                        self._emit_status(f"模型返回异常，重试 {consecutive_errors}/{self.cfg.limits.max_retries}", tracker)
                        await asyncio.sleep(0.3)
                    continue

                tracker.record_usage(
                    step_inc=1,
                    input_tokens=plan.input_tokens,
                    output_tokens=plan.output_tokens,
                    cost_usd=plan.estimated_cost_usd,
                )

                for action in plan.actions:
                    if self._stop_event.is_set():
                        msg = f"已急停 ({self._stop_reason})"
                        self.logger.log_event("task_stopped", reason=self._stop_reason)
                        return RunResult("stopped", msg, tracker.snapshot)

                    if action.type == ActionType.DONE:
                        msg = action.text or plan.thought or "任务已完成"
                        learned = False
                        if mode == RunMode.AUTO and executed_steps and not self._stop_event.is_set():
                            learned = self.memory.record_success(
                                instruction=instruction,
                                executed_steps=executed_steps,
                                completed_cleanly=True,
                            )
                            if learned:
                                self.logger.log_event("memory_learned", instruction=instruction, step_count=len(executed_steps))
                        self.logger.log_event("task_done", message=msg, steps=tracker.snapshot.steps, cost_usd=tracker.snapshot.cost_usd, learned=learned)
                        suffix = "（已记住本次操作经验）" if learned else ""
                        self._emit_status(f"完成：{msg}{suffix}", tracker)
                        return RunResult("done", f"{msg}{suffix}", tracker.snapshot)

                    if action.type == ActionType.ASK_USER:
                        msg = action.text or action.reason or "需要人工协助"
                        self.logger.log_event("ask_user", message=msg)
                        self._emit_status(f"待人工确认：{msg}", tracker)
                        return RunResult("ask_user", msg, tracker.snapshot)

                    target_label = self._resolve_target_and_label(action, ui_elements)

                    risk_reasons = classify_action_risk(
                        action,
                        self.cfg.safety.high_risk_hotkeys,
                        self.cfg.safety.high_risk_command_keywords,
                        target_label=target_label if self.cfg.safety.enable_semantic_click_guard else "",
                        high_risk_click_keywords=(
                            self.cfg.safety.high_risk_click_keywords
                            if self.cfg.safety.enable_semantic_click_guard
                            else None
                        ),
                    )
                    if risk_reasons and mode == RunMode.AUTO:
                        allowed = False
                        if self.confirm_high_risk is not None:
                            allowed = bool(self.confirm_high_risk(action, risk_reasons))
                        self.logger.log_event(
                            "high_risk_check",
                            action=action.to_dict(),
                            reasons=risk_reasons,
                            allowed=allowed,
                        )
                        if not allowed:
                            history.append(f"[已拦截高危动作] {action.type.value} ({'; '.join(risk_reasons)})")
                            self._emit_status("已跳过高危动作", tracker)
                            continue

                    if action.type in (ActionType.OPEN_URL, ActionType.OPEN_APP):
                        target_key = f"{action.type.value}:{(action.url or action.app_name or action.text).strip().lower()}"
                        if target_key in opened_targets:
                            history.append(f"[已跳过重复打开] {target_key}")
                            continue
                        opened_targets.add(target_key)

                    # Mouse yield guard: if human moved cursor significantly (>threshold), pause briefly
                    is_pointer_action = action.type in (
                        ActionType.CLICK,
                        ActionType.DOUBLE_CLICK,
                        ActionType.RIGHT_CLICK,
                        ActionType.MOVE,
                        ActionType.DRAG,
                        ActionType.SCROLL,
                    )
                    if mode == RunMode.AUTO and is_pointer_action and last_ai_cursor_pos is not None:
                        cur_pos = self._get_cursor_pos()
                        thr = max(15, int(getattr(self.cfg.safety, "mouse_yield_threshold_px", 40)))
                        if cur_pos is not None:
                            dist_px = ((cur_pos[0] - last_ai_cursor_pos[0]) ** 2 + (cur_pos[1] - last_ai_cursor_pos[1]) ** 2) ** 0.5
                            if dist_px >= thr:
                                self._emit_status("检测到你正在移动鼠标，礼让暂停 1.2 秒...", tracker)
                                self.logger.log_event("mouse_yield", dist_px=round(dist_px, 1))
                                with contextlib.suppress(asyncio.TimeoutError):
                                    await asyncio.wait_for(self._stop_event.wait(), timeout=1.2)
                                if self._stop_event.is_set():
                                    msg = f"已急停 ({self._stop_reason})"
                                    return RunResult("stopped", msg, tracker.snapshot)

                    try:
                        summary = self._execute_single_action(action, mode)
                    except Exception as exc:
                        consecutive_errors += 1
                        self.logger.log_event("exec_error", action=action.to_dict(), error=str(exc))
                        if consecutive_errors > self.cfg.limits.max_retries:
                            msg = f"动作执行连续失败超过上限 ({self.cfg.limits.max_retries})：{exc}"
                            self._emit_status(msg, tracker)
                            return RunResult("error", msg, tracker.snapshot)
                        continue

                    if mode == RunMode.AUTO and is_pointer_action:
                        last_ai_cursor_pos = self._get_cursor_pos()

                    if action.type in (ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.RIGHT_CLICK) and action.x is not None and action.y is not None:
                        last_click = (float(action.x), float(action.y))
                    else:
                        last_click = None

                    elapsed_ms = round((time.perf_counter() - step_t0) * 1000, 1)
                    if history and history[-1] == summary:
                        history.append(f"[防原地打转提醒] 刚才已重复执行过「{summary}」，若界面未变化请换坐标或换操作方式！")
                    else:
                        history.append(summary)
                    if mode == RunMode.AUTO and action.type != ActionType.WAIT:
                        executed_steps.append(summary)
                    self.logger.log_event(
                        "action_executed",
                        mode=mode.value,
                        action=action.to_dict(),
                        elapsed_ms=elapsed_ms,
                        steps=tracker.snapshot.steps,
                        cost_usd=round(tracker.snapshot.cost_usd, 6),
                    )
                    self._emit_status(summary, tracker)

                    # Realistic pacing between chained actions so UI focus & page loads catch up.
                    if mode == RunMode.AUTO:
                        pace = 0.0
                        if action.type in (ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.RIGHT_CLICK):
                            pace = 0.28
                        elif action.type == ActionType.TYPE_TEXT:
                            pace = 0.16
                        elif action.type == ActionType.HOTKEY:
                            pace = 0.55 if any(k in ("enter", "return") for k in action.keys) else 0.2
                        if pace > 0:
                            with contextlib.suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(self._stop_event.wait(), timeout=pace)

                if mode == RunMode.GUIDE:
                    # Guide mode shows hint once per turn and waits for next user instruction.
                    return RunResult("done", "已在屏幕上标注指引区域", tracker.snapshot)

                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stop_event.wait(), timeout=0.25)
        finally:
            self._loop = None
            with contextlib.suppress(Exception):
                self.adapter.reset_session()
            if self.stop_hook is not None:
                self.stop_hook.stop()
            if self.overlay is not None and mode == RunMode.AUTO:
                self.overlay.clear()
