"""Cross-platform PAL driver factory (Windows / Linux / macOS)."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from skydive.core.config import AppConfig
from skydive.pal.interfaces import (
    AccessibilityTree,
    EmergencyStopHook,
    InputExecutor,
    ScreenCapturer,
    TransparentOverlay,
)


@dataclass(slots=True)
class PlatformDrivers:
    capturer: ScreenCapturer
    executor: InputExecutor
    accessibility: AccessibilityTree
    overlay: TransparentOverlay


class _NullOverlay(TransparentOverlay):
    def show_hint(self, box, label: str = "", *, duration_ms: int = 1500) -> None:
        return None

    def clear(self) -> None:
        return None

    def close(self) -> None:
        return None


def create_platform_drivers(
    cfg: AppConfig,
    platform: str | None = None,
    *,
    enable_overlay: bool = True,
) -> PlatformDrivers:
    """Instantiate OS-specific PAL drivers while keeping core & UI 100% OS-agnostic."""
    plat = platform or sys.platform

    if plat == "win32":
        from skydive.pal.windows import (
            WinAccessibilityTree,
            WinInputExecutor,
            WinScreenCapturer,
            WinTransparentOverlay,
        )

        cap = WinScreenCapturer(
            jpeg_quality=cfg.capture.jpeg_quality,
            max_long_edge=cfg.capture.max_long_edge,
            frame_diff_threshold=cfg.capture.frame_diff_threshold,
        )
        return PlatformDrivers(
            capturer=cap,
            executor=WinInputExecutor(),
            accessibility=WinAccessibilityTree(cap.get_virtual_bounds),
            overlay=WinTransparentOverlay(cap.get_virtual_bounds) if enable_overlay else _NullOverlay(),
        )

    if plat.startswith("linux"):
        from skydive.pal.linux import (
            LinuxAccessibilityTree,
            LinuxInputExecutor,
            LinuxScreenCapturer,
            LinuxTransparentOverlay,
        )

        cap = LinuxScreenCapturer(
            jpeg_quality=cfg.capture.jpeg_quality,
            max_long_edge=cfg.capture.max_long_edge,
            frame_diff_threshold=cfg.capture.frame_diff_threshold,
        )
        return PlatformDrivers(
            capturer=cap,
            executor=LinuxInputExecutor(cap.get_virtual_bounds),
            accessibility=LinuxAccessibilityTree(),
            overlay=LinuxTransparentOverlay(),
        )

    if plat == "darwin":
        from skydive.pal.macos import (
            MacAccessibilityTree,
            MacInputExecutor,
            MacScreenCapturer,
            MacTransparentOverlay,
        )

        cap = MacScreenCapturer(
            jpeg_quality=cfg.capture.jpeg_quality,
            max_long_edge=cfg.capture.max_long_edge,
            frame_diff_threshold=cfg.capture.frame_diff_threshold,
        )
        return PlatformDrivers(
            capturer=cap,
            executor=MacInputExecutor(cap.get_virtual_bounds),
            accessibility=MacAccessibilityTree(),
            overlay=MacTransparentOverlay(),
        )

    raise RuntimeError(f"Unsupported platform: {plat}")


def create_emergency_stop_hook(cfg: AppConfig, platform: str | None = None) -> EmergencyStopHook:
    plat = platform or sys.platform
    if plat == "win32":
        from skydive.pal.windows import WinEmergencyStopHook

        return WinEmergencyStopHook(
            double_esc_window_ms=cfg.safety.double_esc_window_ms,
            stop_on_human_mouse_button_or_wheel=cfg.safety.stop_on_human_mouse_button_or_wheel,
        )
    if plat.startswith("linux"):
        from skydive.pal.linux import LinuxEmergencyStopHook

        return LinuxEmergencyStopHook(
            double_esc_window_ms=cfg.safety.double_esc_window_ms,
            stop_on_human_mouse_button_or_wheel=cfg.safety.stop_on_human_mouse_button_or_wheel,
        )
    if plat == "darwin":
        from skydive.pal.macos import MacEmergencyStopHook

        return MacEmergencyStopHook(
            double_esc_window_ms=cfg.safety.double_esc_window_ms,
            stop_on_human_mouse_button_or_wheel=cfg.safety.stop_on_human_mouse_button_or_wheel,
        )
    raise RuntimeError(f"Unsupported platform: {plat}")
