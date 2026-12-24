"""Windows PAL driver implementations."""

from eidol.pal.windows.accessibility import WinAccessibilityTree
from eidol.pal.windows.capture import WinScreenCapturer, ensure_dpi_aware
from eidol.pal.windows.emergency_stop import WinEmergencyStopHook
from eidol.pal.windows.input_exec import WinInputExecutor
from eidol.pal.windows.overlay import WinTransparentOverlay

__all__ = [
    "WinAccessibilityTree",
    "WinEmergencyStopHook",
    "WinInputExecutor",
    "WinScreenCapturer",
    "WinTransparentOverlay",
    "ensure_dpi_aware",
]
