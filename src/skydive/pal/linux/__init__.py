"""Linux PAL driver implementations (X11 / Wayland fallback via mss, xdotool/ydotool, pynput, PyQt6)."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import time

import mss
import numpy as np
from PIL import Image

from skydive.core.coords import NormBox, VirtualBounds, norm_to_pixel
from skydive.pal.interfaces import (
    AccessibilityTree,
    EmergencyStopCallback,
    EmergencyStopHook,
    FrameData,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
    UIElement,
)


class LinuxScreenCapturer(ScreenCapturer):
    """Virtual desktop capture on Linux via mss + active window query (xdotool/xprop)."""

    def __init__(
        self,
        *,
        jpeg_quality: int = 75,
        max_long_edge: int = 1600,
        frame_diff_threshold: float = 0.015,
    ) -> None:
        self.jpeg_quality = max(10, min(95, int(jpeg_quality)))
        self.max_long_edge = max(320, int(max_long_edge))
        self.frame_diff_threshold = max(0.0, float(frame_diff_threshold))
        self._last_thumb: np.ndarray | None = None

    def get_virtual_bounds(self) -> VirtualBounds:
        with mss.MSS() as sct:
            mon = sct.monitors[0]
            return VirtualBounds(
                left=int(mon["left"]),
                top=int(mon["top"]),
                width=int(mon["width"]),
                height=int(mon["height"]),
            )

    def _compute_diff_ratio(self, img: Image.Image) -> float:
        thumb = np.asarray(img.convert("L").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.int16)
        if self._last_thumb is None or self._last_thumb.shape != thumb.shape:
            self._last_thumb = thumb
            return 1.0
        changed = float(np.mean(np.abs(thumb - self._last_thumb) > 12))
        self._last_thumb = thumb
        return changed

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
        if max(w, h) > self.max_long_edge:
            scale = self.max_long_edge / float(max(w, h))
            img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)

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

    def get_foreground_app_name(self) -> str:
        if shutil.which("xdotool"):
            try:
                out = subprocess.check_output(
                    ["xdotool", "getactivewindow", "getwindowname"],
                    stderr=subprocess.DEVNULL,
                    timeout=1.0,
                )
                return out.decode("utf-8", errors="ignore").strip().lower()
            except Exception:
                return ""
        return ""


class LinuxInputExecutor(InputExecutor):
    """Linux input injection preferring xdotool (X11) or ydotool (Wayland)."""

    def __init__(self, get_bounds) -> None:
        self._get_bounds = get_bounds
        self._is_wayland = bool(os.environ.get("WAYLAND_DISPLAY"))
        self._tool = "ydotool" if (self._is_wayland and shutil.which("ydotool")) else "xdotool"

    def _run(self, cmd: list[str]) -> None:
        if not shutil.which(cmd[0]):
            raise RuntimeError(f"Linux 输入注入需要安装 {cmd[0]}")
        subprocess.run(cmd, check=True, timeout=5.0)

    def _to_px(self, nx: float, ny: float) -> tuple[int, int]:
        return norm_to_pixel(nx, ny, self._get_bounds())

    def move_to(self, nx: float, ny: float) -> None:
        px, py = self._to_px(nx, ny)
        if self._tool == "ydotool":
            self._run(["ydotool", "mousemove", "--absolute", "-x", str(px), "-y", str(py)])
        else:
            self._run(["xdotool", "mousemove", str(px), str(py)])

    def click(self, nx: float, ny: float, *, button: str = "left", clicks: int = 1) -> None:
        self.move_to(nx, ny)
        btn_map = {"left": "1", "middle": "2", "right": "3"}
        b = btn_map.get(button.lower(), "1")
        if self._tool == "ydotool":
            code = {"1": "0xC0", "3": "0xC1", "2": "0xC2"}[b]
            for _ in range(max(1, clicks)):
                self._run(["ydotool", "click", code])
        else:
            self._run(["xdotool", "click", "--repeat", str(max(1, clicks)), b])

    def drag(self, start_x: float, start_y: float, end_x: float, end_y: float, *, duration_ms: int = 250) -> None:
        self.move_to(start_x, start_y)
        ex, ey = self._to_px(end_x, end_y)
        if self._tool == "xdotool":
            self._run(["xdotool", "mousedown", "1", "mousemove", str(ex), str(ey), "mouseup", "1"])
        else:
            self._run(["ydotool", "click", "0x40"])
            self.move_to(end_x, end_y)
            self._run(["ydotool", "click", "0x80"])

    def scroll(self, nx: float, ny: float, delta: int) -> None:
        self.move_to(nx, ny)
        btn = "4" if delta > 0 else "5"
        if self._tool == "xdotool":
            self._run(["xdotool", "click", "--repeat", str(max(1, abs(delta))), btn])

    def type_text(self, text: str) -> None:
        if not text:
            return
        if shutil.which("wl-copy") and self._is_wayland:
            subprocess.run(["wl-copy"], input=text.encode("utf-8"), check=True, timeout=2.0)
            self.hotkey(["ctrl", "v"])
        elif shutil.which("xclip"):
            subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode("utf-8"), check=True, timeout=2.0)
            self.hotkey(["ctrl", "v"])
        elif shutil.which("xdotool"):
            self._run(["xdotool", "type", "--clearmodifiers", text])

    def hotkey(self, keys: list[str]) -> None:
        if not keys:
            return
        if self._tool == "xdotool":
            combo = "+".join(keys)
            self._run(["xdotool", "key", "--clearmodifiers", combo])


class LinuxAccessibilityTree(AccessibilityTree):
    """Optional AT-SPI2 accessibility tree placeholder (degrades cleanly when unavailable)."""

    def is_available(self) -> bool:
        return False

    def query_visible(self, max_items: int = 80) -> list[UIElement]:
        return []


class LinuxEmergencyStopHook(EmergencyStopHook):
    """Cross-platform pynput emergency stop hook (double-Esc + mouse button/wheel)."""

    def __init__(self, *, double_esc_window_ms: int = 500, stop_on_human_mouse_button_or_wheel: bool = True) -> None:
        self.double_esc_window_sec = max(0.1, double_esc_window_ms / 1000.0)
        self.stop_on_mouse = stop_on_human_mouse_button_or_wheel
        self._kb = None
        self._mouse = None
        self._last_esc = 0.0

    def start(self, on_stop: EmergencyStopCallback) -> None:
        from pynput import keyboard, mouse

        def on_key_press(key) -> None:
            if key == keyboard.Key.esc:
                now = time.monotonic()
                if self._last_esc and (now - self._last_esc) <= self.double_esc_window_sec:
                    self._last_esc = 0.0
                    on_stop("double_esc")
                else:
                    self._last_esc = now

        def on_click(x, y, button, pressed) -> None:  # noqa: ARG001
            if self.stop_on_mouse and pressed:
                on_stop("human_mouse_input")

        def on_scroll(x, y, dx, dy) -> None:  # noqa: ARG001
            if self.stop_on_mouse:
                on_stop("human_mouse_input")

        self._kb = keyboard.Listener(on_press=on_key_press)
        self._kb.start()
        if self.stop_on_mouse:
            self._mouse = mouse.Listener(on_click=on_click, on_scroll=on_scroll)
            self._mouse.start()

    def stop(self) -> None:
        if self._kb is not None:
            self._kb.stop()
            self._kb = None
        if self._mouse is not None:
            self._mouse.stop()
            self._mouse = None


class LinuxTransparentOverlay(TransparentOverlay):
    """Minimal Qt click-through overlay for Linux (no-op fallback if headless)."""

    def show_hint(self, box: NormBox, label: str = "", *, duration_ms: int = 1500) -> None:
        pass

    def clear(self) -> None:
        pass

    def close(self) -> None:
        pass
