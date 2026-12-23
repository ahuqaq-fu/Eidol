"""Windows PAL #3: Optional UI Automation accessibility tree adapter."""

from __future__ import annotations

from skydive.core.coords import NormBox, VirtualBounds, pixel_to_norm
from skydive.pal.interfaces import AccessibilityTree, UIElement


class WinAccessibilityTree(AccessibilityTree):
    """Optional Windows UIA backend; degrades cleanly if uiautomation is not installed."""

    def __init__(self, get_bounds) -> None:
        self._get_bounds = get_bounds
        try:
            import uiautomation as auto  # type: ignore[import-not-found]
        except ImportError:
            self._auto = None
        else:
            self._auto = auto

    def is_available(self) -> bool:
        return self._auto is not None

    def query_visible(self, max_items: int = 80) -> list[UIElement]:
        if self._auto is None:
            return []
        bounds: VirtualBounds = self._get_bounds()
        fg = self._auto.GetForegroundControl()
        if fg is None:
            return []

        results: list[UIElement] = []
        queue = [fg]
        while queue and len(results) < max_items:
            ctrl = queue.pop(0)
            try:
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 0 and rect.height() > 0:
                    name = (ctrl.Name or "").strip()
                    ctype = (ctrl.ControlTypeName or "").strip()
                    if name:
                        x1, y1 = pixel_to_norm(rect.left, rect.top, bounds)
                        x2, y2 = pixel_to_norm(rect.right, rect.bottom, bounds)
                        results.append(
                            UIElement(
                                name=name,
                                control_type=ctype,
                                box=NormBox(x1, y1, x2, y2).normalized(),
                                automation_id=(ctrl.AutomationId or "").strip(),
                            )
                        )
                children = ctrl.GetChildren()
                if children:
                    queue.extend(children[:32])
            except Exception:
                continue
        return results
