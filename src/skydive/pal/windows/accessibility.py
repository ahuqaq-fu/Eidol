"""Windows PAL #3: Fast, bounded UI Automation tree for interactive controls."""

from __future__ import annotations

import time

from skydive.core.coords import NormBox, VirtualBounds, pixel_to_norm
from skydive.pal.interfaces import AccessibilityTree, UIElement

_INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "ListItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "TreeItemControl",
}


class WinAccessibilityTree(AccessibilityTree):
    """Fast Windows UIA backend focusing on clickable controls within a strict time budget."""

    def __init__(self, get_bounds, *, time_budget_sec: float = 0.35) -> None:
        self._get_bounds = get_bounds
        self._time_budget_sec = time_budget_sec
        try:
            import uiautomation as auto  # type: ignore[import-not-found]
        except ImportError:
            self._auto = None
        else:
            self._auto = auto

    def is_available(self) -> bool:
        return self._auto is not None

    def query_visible(self, max_items: int = 35) -> list[UIElement]:
        if self._auto is None:
            return []
        deadline = time.monotonic() + self._time_budget_sec
        bounds: VirtualBounds = self._get_bounds()
        try:
            with self._auto.UIAutomationInitializerInThread():
                fg = self._auto.GetForegroundControl()
                if fg is None:
                    return []
                results: list[UIElement] = []
                queue = [fg]
                visited = 0
                while queue and len(results) < max_items and visited < 160 and time.monotonic() < deadline:
                    ctrl = queue.pop(0)
                    visited += 1
                    try:
                        ctype = (ctrl.ControlTypeName or "").strip()
                        name = (ctrl.Name or "").strip()
                        if ctype in _INTERACTIVE_TYPES and name:
                            rect = ctrl.BoundingRectangle
                            if rect and rect.width() > 2 and rect.height() > 2:
                                x1, y1 = pixel_to_norm(rect.left, rect.top, bounds)
                                x2, y2 = pixel_to_norm(rect.right, rect.bottom, bounds)
                                results.append(
                                    UIElement(
                                        name=name[:40],
                                        control_type=ctype.replace("Control", ""),
                                        box=NormBox(x1, y1, x2, y2).normalized(),
                                        automation_id=(ctrl.AutomationId or "").strip()[:32],
                                    )
                                )
                        children = ctrl.GetChildren()
                        if children:
                            queue.extend(children[:24])
                    except Exception:
                        continue
                return results
        except Exception:
            return []
