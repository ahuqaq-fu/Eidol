"""Minimal 5-interface Platform Abstraction Layer (PAL).

Only these 5 contracts are implemented per OS:
1. ScreenCapturer      - Virtual desktop capture & frame metadata
2. InputExecutor       - Mouse/keyboard injection & clipboard paste
3. AccessibilityTree   - Optional UI element discovery
4. TransparentOverlay  - Fullscreen click-through hint canvas (guide mode)
5. EmergencyStopHook   - Global double-Esc & human mouse button/wheel stop
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from skydive.core.coords import NormBox, VirtualBounds

EmergencyStopCallback = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class FrameData:
    """Captured screenshot frame covering the full virtual desktop."""

    jpeg_bytes: bytes
    width: int
    height: int
    bounds: VirtualBounds
    timestamp: float
    diff_ratio: float = 1.0


@dataclass(frozen=True, slots=True)
class UIElement:
    """Lightweight representation of an accessible UI control."""

    name: str
    control_type: str
    box: NormBox
    automation_id: str = ""


class ScreenCapturer(ABC):
    """PAL #1: Capture the full virtual desktop and active window metadata."""

    @abstractmethod
    def get_virtual_bounds(self) -> VirtualBounds:
        """Return bounding box of the concatenated virtual desktop."""

    @abstractmethod
    def capture(self) -> FrameData:
        """Capture the current virtual desktop frame."""

    @abstractmethod
    def get_foreground_app_name(self) -> str:
        """Return process/window identifier for privacy blacklist checks."""


class InputExecutor(ABC):
    """PAL #2: Inject normalized mouse/keyboard actions and paste text."""

    @abstractmethod
    def move_to(self, nx: float, ny: float) -> None:
        """Move cursor to normalized (0~1000) coordinates."""

    @abstractmethod
    def click(
        self,
        nx: float,
        ny: float,
        *,
        button: str = "left",
        clicks: int = 1,
    ) -> None:
        """Click at normalized (0~1000) coordinates."""

    @abstractmethod
    def drag(
        self,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        *,
        duration_ms: int = 250,
    ) -> None:
        """Drag from start to end in normalized (0~1000) coordinates."""

    @abstractmethod
    def scroll(self, nx: float, ny: float, delta: int) -> None:
        """Scroll vertically at normalized (0~1000) coordinates."""

    @abstractmethod
    def type_text(self, text: str) -> None:
        """Paste text via clipboard overwrite (fast, supports CJK)."""

    @abstractmethod
    def hotkey(self, keys: list[str]) -> None:
        """Press and release a key combination (e.g. ['ctrl', 'c'])."""


class AccessibilityTree(ABC):
    """PAL #3: Optional OS accessibility tree for precise control grounding."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the platform UI tree backend is ready."""

    @abstractmethod
    def query_visible(self, max_items: int = 80) -> list[UIElement]:
        """Return visible interactive elements in normalized coordinates."""


class TransparentOverlay(ABC):
    """PAL #4: Fullscreen click-through transparent drawing overlay (guide mode)."""

    @abstractmethod
    def show_hint(
        self,
        box: NormBox,
        label: str = "",
        *,
        duration_ms: int = 1500,
    ) -> None:
        """Draw a non-blocking highlight box and optional label."""

    @abstractmethod
    def clear(self) -> None:
        """Clear all active overlay drawings."""

    @abstractmethod
    def close(self) -> None:
        """Release overlay resources."""


class EmergencyStopHook(ABC):
    """PAL #5: Global emergency stop (double Esc / human mouse button or wheel)."""

    @abstractmethod
    def start(self, on_stop: EmergencyStopCallback) -> None:
        """Begin listening for stop triggers and invoke on_stop(reason)."""

    @abstractmethod
    def stop(self) -> None:
        """Stop listening and release global hooks."""
