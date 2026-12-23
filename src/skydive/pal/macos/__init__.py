"""macOS PAL driver implementations (mss/Quartz, CGEvent/pbcopy, AXUIElement, pynput)."""

from __future__ import annotations

import io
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


class MacScreenCapturer(ScreenCapturer):
    """Virtual desktop capture on macOS via mss + foreground app name via osascript."""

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
        try:
            out = subprocess.check_output(
                [
                    "osascript",
                    "-e",
                    'tell application "System Events" to get name of first application process whose frontmost is true',
                ],
                stderr=subprocess.DEVNULL,
                timeout=1.0,
            )
            return out.decode("utf-8", errors="ignore").strip().lower()
        except Exception:
            return ""


class MacInputExecutor(InputExecutor):
    """macOS input injection via pynput / Quartz CGEvent + pbcopy clipboard paste."""

    def __init__(self, get_bounds) -> None:
        self._get_bounds = get_bounds

    def _to_px(self, nx: float, ny: float) -> tuple[int, int]:
        return norm_to_pixel(nx, ny, self._get_bounds())

    def move_to(self, nx: float, ny: float) -> None:
        from pynput.mouse import Controller

        Controller().position = self._to_px(nx, ny)

    def click(self, nx: float, ny: float, *, button: str = "left", clicks: int = 1) -> None:
        from pynput.mouse import Button, Controller

        ctl = Controller()
        ctl.position = self._to_px(nx, ny)
        btn = {"left": Button.left, "right": Button.right, "middle": Button.middle}.get(
            button.lower(), Button.left
        )
        ctl.click(btn, max(1, clicks))

    def drag(self, start_x: float, start_y: float, end_x: float, end_y: float, *, duration_ms: int = 250) -> None:
        from pynput.mouse import Button, Controller

        ctl = Controller()
        ctl.position = self._to_px(start_x, start_y)
        ctl.press(Button.left)
        time.sleep(max(0.05, duration_ms / 1000.0))
        ctl.position = self._to_px(end_x, end_y)
        ctl.release(Button.left)

    def scroll(self, nx: float, ny: float, delta: int) -> None:
        from pynput.mouse import Controller

        ctl = Controller()
        ctl.position = self._to_px(nx, ny)
        ctl.scroll(0, int(delta))

    def type_text(self, text: str) -> None:
        if not text:
            return
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True, timeout=2.0)
        self.hotkey(["cmd", "v"])

    def hotkey(self, keys: list[str]) -> None:
        from pynput.keyboard import Controller, Key

        ctl = Controller()
        special = {
            "cmd": Key.cmd,
            "win": Key.cmd,
            "meta": Key.cmd,
            "ctrl": Key.ctrl,
            "alt": Key.alt,
            "shift": Key.shift,
            "enter": Key.enter,
            "esc": Key.esc,
            "tab": Key.tab,
            "space": Key.space,
            "delete": Key.delete,
            "backspace": Key.backspace,
        }
        resolved = [special.get(k.lower(), k.lower()) for k in keys]
        for k in resolved:
            ctl.press(k)
        for k in reversed(resolved):
            ctl.release(k)


class MacAccessibilityTree(AccessibilityTree):
    """Optional macOS AXUIElement placeholder (requires Accessibility permission)."""

    def is_available(self) -> bool:
        return False

    def query_visible(self, max_items: int = 80) -> list[UIElement]:
        return []


class MacEmergencyStopHook(EmergencyStopHook):
    """macOS global emergency stop hook via pynput."""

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


class MacTransparentOverlay(TransparentOverlay):
    """Minimal click-through overlay placeholder for macOS."""

    def show_hint(self, box: NormBox, label: str = "", *, duration_ms: int = 1500) -> None:
        pass

    def clear(self) -> None:
        pass

    def close(self) -> None:
        pass
