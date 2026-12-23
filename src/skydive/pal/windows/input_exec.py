"""Windows PAL #2: Win32 SendInput mouse/keyboard injection and clipboard CJK paste."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from skydive.core.coords import VirtualBounds, norm_to_pixel, pixel_to_win32_abs
from skydive.pal.interfaces import InputExecutor
from skydive.pal.windows.capture import ensure_dpi_aware

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

# Win32 SendInput constants
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [("type", wintypes.DWORD), ("_u", _INPUT_UNION)]


_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = wintypes.LPVOID
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT


VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "meta": 0x5B,
    "apps": 0x5D,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "`": 0xC0,
}

_EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
}


def resolve_vk(key: str) -> int:
    """Resolve a human-readable key name into a Win32 virtual-key code."""
    k = key.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        ch = k.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
        vk = _user32.VkKeyScanW(ord(key[0]))
        if vk != -1:
            return vk & 0xFF
    raise ValueError(f"Unsupported key name: {key!r}")


def set_clipboard_text(text: str, retries: int = 8) -> None:
    """Directly overwrite Windows clipboard with UTF-16LE text."""
    encoded = (text + "\x00").encode("utf-16-le")
    for _ in range(retries):
        if _user32.OpenClipboard(None):
            try:
                _user32.EmptyClipboard()
                hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
                if not hmem:
                    raise OSError("GlobalAlloc failed for clipboard text")
                ptr = _kernel32.GlobalLock(hmem)
                if not ptr:
                    _kernel32.GlobalFree(hmem)
                    raise OSError("GlobalLock failed for clipboard text")
                try:
                    ctypes.memmove(ptr, encoded, len(encoded))
                finally:
                    _kernel32.GlobalUnlock(hmem)
                if not _user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    _kernel32.GlobalFree(hmem)
                    raise OSError("SetClipboardData failed")
                return
            finally:
                _user32.CloseClipboard()
        time.sleep(0.02)
    raise OSError("Unable to open Windows clipboard after retries")


def get_clipboard_text(retries: int = 5) -> str:
    """Read UTF-16LE text from Windows clipboard (used in local verification)."""
    for _ in range(retries):
        if _user32.OpenClipboard(None):
            try:
                handle = _user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = _kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    _kernel32.GlobalUnlock(handle)
            finally:
                _user32.CloseClipboard()
        time.sleep(0.02)
    return ""


class WinInputExecutor(InputExecutor):
    """Injects mouse/keyboard events via Win32 SendInput across the virtual desktop."""

    # Tag injected events with a recognizable signature in dwExtraInfo.
    INJECT_SIGNATURE = 0x534B5944  # 'SKYD'

    def __init__(self) -> None:
        ensure_dpi_aware()

    def _get_virtual_bounds(self) -> VirtualBounds:
        left = int(_user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(_user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = int(_user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = int(_user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        return VirtualBounds(left=left, top=top, width=width, height=height)

    def _send_inputs(self, items: list[INPUT]) -> None:
        if not items:
            return
        arr = (INPUT * len(items))(*items)
        sent = _user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
        if sent != len(items):
            raise OSError(f"SendInput sent {sent}/{len(items)} events")

    def _mouse_input(self, dx: int, dy: int, flags: int, mouse_data: int = 0) -> INPUT:
        return INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=dx,
                dy=dy,
                mouseData=mouse_data & 0xFFFFFFFF,
                dwFlags=flags,
                time=0,
                dwExtraInfo=self.INJECT_SIGNATURE,
            ),
        )

    def _key_input(self, vk: int, key_up: bool = False) -> INPUT:
        flags = KEYEVENTF_KEYUP if key_up else 0
        if vk in _EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        return INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(
                wVk=vk,
                wScan=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=self.INJECT_SIGNATURE,
            ),
        )

    def _norm_to_abs(self, nx: float, ny: float) -> tuple[int, int]:
        bounds = self._get_virtual_bounds()
        px, py = norm_to_pixel(nx, ny, bounds)
        return pixel_to_win32_abs(px, py, bounds)

    def move_to(self, nx: float, ny: float) -> None:
        ax, ay = self._norm_to_abs(nx, ny)
        self._send_inputs(
            [self._mouse_input(ax, ay, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)]
        )

    def click(
        self,
        nx: float,
        ny: float,
        *,
        button: str = "left",
        clicks: int = 1,
    ) -> None:
        btn = button.lower()
        if btn == "left":
            down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        elif btn == "right":
            down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        elif btn == "middle":
            down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        else:
            raise ValueError(f"Unsupported mouse button: {button!r}")

        ax, ay = self._norm_to_abs(nx, ny)
        move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._send_inputs([self._mouse_input(ax, ay, move_flags)])
        time.sleep(0.015)

        for idx in range(max(1, clicks)):
            self._send_inputs(
                [
                    self._mouse_input(ax, ay, down_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
                    self._mouse_input(ax, ay, up_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
                ]
            )
            if idx + 1 < clicks:
                time.sleep(0.05)

    def drag(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        *,
        duration_ms: int = 250,
    ) -> None:
        sx, sy = self._norm_to_abs(start_x, start_y)
        ex, ey = self._norm_to_abs(end_x, end_y)
        move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

        self._send_inputs([self._mouse_input(sx, sy, move_flags)])
        time.sleep(0.02)
        self._send_inputs([self._mouse_input(sx, sy, MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])

        steps = max(4, duration_ms // 20)
        sleep_step = max(0.005, (duration_ms / 1000.0) / steps)
        for i in range(1, steps + 1):
            t = i / steps
            cx = round(sx + (ex - sx) * t)
            cy = round(sy + (ey - sy) * t)
            self._send_inputs([self._mouse_input(cx, cy, move_flags)])
            time.sleep(sleep_step)

        self._send_inputs([self._mouse_input(ex, ey, MOUSEEVENTF_LEFTUP | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])

    def scroll(self, nx: float, ny: float, delta: int) -> None:
        ax, ay = self._norm_to_abs(nx, ny)
        move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._send_inputs([self._mouse_input(ax, ay, move_flags)])
        time.sleep(0.015)
        wheel_amount = int(delta) * 120
        self._send_inputs([self._mouse_input(0, 0, MOUSEEVENTF_WHEEL, mouse_data=wheel_amount)])

    def type_text(self, text: str) -> None:
        if not text:
            return
        # Confirmed policy: directly overwrite clipboard and paste via Ctrl+V.
        set_clipboard_text(text)
        time.sleep(0.02)
        self.hotkey(["ctrl", "v"])

    def hotkey(self, keys: list[str]) -> None:
        if not keys:
            return
        vks = [resolve_vk(k) for k in keys]
        downs = [self._key_input(vk, key_up=False) for vk in vks]
        ups = [self._key_input(vk, key_up=True) for vk in reversed(vks)]
        self._send_inputs(downs)
        time.sleep(0.02)
        self._send_inputs(ups)
