"""Windows PAL #1: Virtual desktop screen capture, frame-diff dedup, and foreground app detection."""

from __future__ import annotations

import ctypes
import io
import time
from ctypes import wintypes

import mss
import numpy as np
from PIL import Image

from skydive.core.coords import VirtualBounds
from skydive.pal.interfaces import FrameData, ScreenCapturer

_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_dpi_initialized = False


def ensure_dpi_aware() -> None:
    """Enable Per-Monitor V2 DPI awareness once so physical pixels match Win32 APIs."""
    global _dpi_initialized
    if _dpi_initialized:
        return
    try:
        _user32.SetProcessDpiAwarenessContext(_DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                _user32.SetProcessDPIAware()
            except Exception:
                pass
    _dpi_initialized = True


class WinScreenCapturer(ScreenCapturer):
    """Captures the full Windows virtual desktop using mss + Pillow + numpy."""

    def __init__(
        self,
        *,
        jpeg_quality: int = 75,
        max_long_edge: int = 1600,
        frame_diff_threshold: float = 0.015,
    ) -> None:
        ensure_dpi_aware()
        self.jpeg_quality = max(10, min(95, int(jpeg_quality)))
        self.max_long_edge = max(320, int(max_long_edge))
        self.frame_diff_threshold = max(0.0, float(frame_diff_threshold))
        self._last_thumb: np.ndarray | None = None

    def get_virtual_bounds(self) -> VirtualBounds:
        with mss.MSS() as sct:
            mon = sct.monitors[0]  # 0 = concatenated full virtual desktop
            return VirtualBounds(
                left=int(mon["left"]),
                top=int(mon["top"]),
                width=int(mon["width"]),
                height=int(mon["height"]),
            )

    def _compute_diff_ratio(self, img: Image.Image) -> float:
        # Downsample to lightweight grayscale grid for fast, stable frame diffing.
        thumb = np.asarray(img.convert("L").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.int16)
        if self._last_thumb is None or self._last_thumb.shape != thumb.shape:
            self._last_thumb = thumb
            return 1.0
        delta = np.abs(thumb - self._last_thumb)
        # Fraction of pixels whose luminance changed noticeably (> 12 / 255).
        changed = float(np.mean(delta > 12))
        self._last_thumb = thumb
        return changed

    def reset_diff_state(self) -> None:
        """Force the next capture to report diff_ratio = 1.0."""
        self._last_thumb = None

    def capture(self) -> FrameData:
        with mss.MSS() as sct:
            mon = sct.monitors[0]
            bounds = VirtualBounds(
                left=int(mon["left"]),
                top=int(mon["top"]),
                width=int(mon["width"]),
                height=int(mon["height"]),
            )
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        diff_ratio = self._compute_diff_ratio(img)

        w, h = img.size
        long_edge = max(w, h)
        if long_edge > self.max_long_edge:
            scale = self.max_long_edge / float(long_edge)
            img = img.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))),
                Image.Resampling.LANCZOS,
            )

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=True)
        return FrameData(
            jpeg_bytes=buf.getvalue(),
            width=img.width,
            height=img.height,
            bounds=bounds,
            timestamp=time.time(),
            diff_ratio=diff_ratio,
        )

    def is_frame_changed(self, frame: FrameData) -> bool:
        """Return True when frame change exceeds configured diff threshold."""
        return frame.diff_ratio >= self.frame_diff_threshold

    def get_foreground_app_name(self) -> str:
        """Return lowercase 'process.exe | window title' for privacy blacklist matching."""
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return ""

        title_len = _user32.GetWindowTextLengthW(hwnd)
        title = ""
        if title_len > 0:
            buf = ctypes.create_unicode_buffer(title_len + 1)
            _user32.GetWindowTextW(hwnd, buf, title_len + 1)
            title = buf.value.strip()

        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if handle:
                try:
                    size = wintypes.DWORD(1024)
                    path_buf = ctypes.create_unicode_buffer(size.value)
                    if _kernel32.QueryFullProcessImageNameW(handle, 0, path_buf, ctypes.byref(size)):
                        full_path = path_buf.value
                        proc_name = full_path.rsplit("\\", 1)[-1]
                finally:
                    _kernel32.CloseHandle(handle)

        combined = f"{proc_name} | {title}" if proc_name and title else (proc_name or title)
        return combined.lower()

    def is_privacy_blocked(self, blacklist: list[str]) -> tuple[bool, str]:
        """Check whether the foreground app matches any configured privacy blacklist entry."""
        if not blacklist:
            return False, ""
        fg = self.get_foreground_app_name()
        if not fg:
            return False, ""
        for entry in blacklist:
            token = entry.strip().lower()
            if token and token in fg:
                return True, fg
        return False, fg
