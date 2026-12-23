"""Virtual desktop 0~1000 normalized coordinate engine.

Maps model coordinates in [0, 1000] across the full virtual desktop
(spanning all monitors, including negative left/top offsets when a
secondary monitor sits left of or above the primary display).
"""

from __future__ import annotations

from dataclasses import dataclass

NORM_MIN = 0.0
NORM_MAX = 1000.0


@dataclass(frozen=True, slots=True)
class VirtualBounds:
    """Bounding box of the entire virtual desktop in physical pixels."""

    left: int
    top: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(f"VirtualBounds dimensions must be positive: {self}")

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


@dataclass(frozen=True, slots=True)
class NormBox:
    """Normalized bounding box in [0, 1000] space."""

    x1: float
    y1: float
    x2: float
    y2: float

    def normalized(self) -> "NormBox":
        ax, bx = sorted((clamp_norm(self.x1), clamp_norm(self.x2)))
        ay, by = sorted((clamp_norm(self.y1), clamp_norm(self.y2)))
        return NormBox(ax, ay, bx, by)


def clamp_norm(value: float) -> float:
    """Clamp a normalized coordinate to [0.0, 1000.0]."""
    if value < NORM_MIN:
        return NORM_MIN
    if value > NORM_MAX:
        return NORM_MAX
    return float(value)


def norm_to_pixel(nx: float, ny: float, bounds: VirtualBounds) -> tuple[int, int]:
    """Convert normalized (0~1000) coordinates to physical virtual-desktop pixels."""
    cx = clamp_norm(nx)
    cy = clamp_norm(ny)
    px = bounds.left + round((cx / NORM_MAX) * max(bounds.width - 1, 1))
    py = bounds.top + round((cy / NORM_MAX) * max(bounds.height - 1, 1))
    return px, py


def pixel_to_norm(px: int, py: int, bounds: VirtualBounds) -> tuple[float, float]:
    """Convert physical virtual-desktop pixels to normalized (0~1000) coordinates."""
    nx = ((px - bounds.left) / max(bounds.width - 1, 1)) * NORM_MAX
    ny = ((py - bounds.top) / max(bounds.height - 1, 1)) * NORM_MAX
    return clamp_norm(nx), clamp_norm(ny)


def norm_box_to_pixel_rect(
    box: NormBox, bounds: VirtualBounds
) -> tuple[int, int, int, int]:
    """Convert a normalized box to pixel rectangle (left, top, width, height)."""
    nb = box.normalized()
    x1, y1 = norm_to_pixel(nb.x1, nb.y1, bounds)
    x2, y2 = norm_to_pixel(nb.x2, nb.y2, bounds)
    return x1, y1, max(1, x2 - x1), max(1, y2 - y1)


def pixel_to_win32_abs(px: int, py: int, bounds: VirtualBounds) -> tuple[int, int]:
    """Convert physical pixels to Win32 MOUSEEVENTF_ABSOLUTE|VIRTUALDESK [0..65535]."""
    ax = round(((px - bounds.left) / max(bounds.width - 1, 1)) * 65535)
    ay = round(((py - bounds.top) / max(bounds.height - 1, 1)) * 65535)
    ax = max(0, min(65535, ax))
    ay = max(0, min(65535, ay))
    return ax, ay
