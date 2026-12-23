"""Windows PAL #5: Global emergency stop hook (double-Esc + physical mouse button/wheel).

Uses Win32 WH_KEYBOARD_LL and WH_MOUSE_LL on a dedicated message-loop thread.
Inspects LLMHF_INJECTED / LLKHF_INJECTED so AI's own SendInput actions never
trigger a false emergency stop, while any physical human mouse click/wheel or
double-Esc triggers immediately. Pure mouse movement does NOT trigger stop.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from skydive.pal.interfaces import EmergencyStopCallback, EmergencyStopHook

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_QUIT = 0x0012

WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E

VK_ESCAPE = 0x1B

LLKHF_INJECTED = 0x00000010
LLMHF_INJECTED = 0x00000001

_HUMAN_MOUSE_TRIGGER_MSGS = {
    WM_LBUTTONDOWN,
    WM_RBUTTONDOWN,
    WM_MBUTTONDOWN,
    WM_MOUSEWHEEL,
    WM_MOUSEHWHEEL,
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
LRESULT = ctypes.c_int64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

_user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
_user32.SetWindowsHookExW.restype = wintypes.HHOOK
_user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
_user32.UnhookWindowsHookEx.restype = wintypes.BOOL
_user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_user32.CallNextHookEx.restype = LRESULT
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostThreadMessageW.restype = wintypes.BOOL


def is_injected_mouse_event(flags: int) -> bool:
    return bool(flags & LLMHF_INJECTED)


def is_injected_key_event(flags: int) -> bool:
    return bool(flags & LLKHF_INJECTED)


class WinEmergencyStopHook(EmergencyStopHook):
    """Listens globally for double-Esc and physical human mouse button/wheel."""

    def __init__(
        self,
        *,
        double_esc_window_ms: int = 500,
        stop_on_human_mouse_button_or_wheel: bool = True,
    ) -> None:
        self.double_esc_window_sec = max(0.1, double_esc_window_ms / 1000.0)
        self.stop_on_human_mouse_button_or_wheel = stop_on_human_mouse_button_or_wheel

        self._callback: EmergencyStopCallback | None = None
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._start_error: Exception | None = None
        self._last_esc_ts: float = 0.0
        self._started_at: float = 0.0
        self._running = False

    def start(self, on_stop: EmergencyStopCallback) -> None:
        if self._running:
            return
        self._callback = on_stop
        self._ready.clear()
        self._start_error = None
        self._last_esc_ts = 0.0
        self._started_at = time.monotonic()
        self._running = True
        self._thread = threading.Thread(
            target=self._run_loop,
            name="SkydiveWinEmergencyStop",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)
        if self._start_error is not None:
            self._running = False
            raise self._start_error

    def _emit_stop(self, reason: str) -> None:
        cb = self._callback
        if cb is not None:
            # Dispatch callback off the low-level hook thread to avoid Windows hook timeout.
            threading.Thread(target=cb, args=(reason,), daemon=True).start()

    def _handle_key_event(self, wparam: int, vk_code: int, flags: int) -> None:
        if wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
            return
        if is_injected_key_event(flags):
            return
        if vk_code == VK_ESCAPE:
            now = time.monotonic()
            if self._last_esc_ts and (now - self._last_esc_ts) <= self.double_esc_window_sec:
                self._last_esc_ts = 0.0
                self._emit_stop("double_esc")
            else:
                self._last_esc_ts = now

    def _handle_mouse_event(self, wparam: int, flags: int) -> None:
        if not self.stop_on_human_mouse_button_or_wheel:
            return
        if self._started_at and (time.monotonic() - self._started_at) < 0.5:
            return
        if wparam not in _HUMAN_MOUSE_TRIGGER_MSGS:
            return
        if is_injected_mouse_event(flags):
            return
        self._emit_stop("human_mouse_input")

    def _run_loop(self) -> None:
        self._thread_id = int(_kernel32.GetCurrentThreadId())
        kb_hook = None
        mouse_hook = None

        @HOOKPROC
        def kb_proc(n_code: int, wparam: int, lparam: int) -> int:
            if n_code >= 0 and lparam:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                self._handle_key_event(wparam, int(info.vkCode), int(info.flags))
            return _user32.CallNextHookEx(kb_hook, n_code, wparam, lparam)

        @HOOKPROC
        def mouse_proc(n_code: int, wparam: int, lparam: int) -> int:
            if n_code >= 0 and lparam:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                self._handle_mouse_event(wparam, int(info.flags))
            return _user32.CallNextHookEx(mouse_hook, n_code, wparam, lparam)

        try:
            kb_hook = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, None, 0)
            if not kb_hook:
                raise OSError(f"SetWindowsHookExW(WH_KEYBOARD_LL) failed: {ctypes.GetLastError()}")
            mouse_hook = _user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_proc, None, 0)
            if not mouse_hook:
                raise OSError(f"SetWindowsHookExW(WH_MOUSE_LL) failed: {ctypes.GetLastError()}")
        except Exception as exc:
            self._start_error = exc
            if kb_hook:
                _user32.UnhookWindowsHookEx(kb_hook)
            if mouse_hook:
                _user32.UnhookWindowsHookEx(mouse_hook)
            self._ready.set()
            return

        self._ready.set()
        msg = wintypes.MSG()
        try:
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if kb_hook:
                _user32.UnhookWindowsHookEx(kb_hook)
            if mouse_hook:
                _user32.UnhookWindowsHookEx(mouse_hook)
            self._running = False

    def stop(self) -> None:
        if self._thread_id:
            _user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = 0
        self._running = False
