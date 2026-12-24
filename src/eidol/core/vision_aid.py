"""Lightweight visual grounding aids overlaid on model-bound screenshot copies.

Adds:
1. Subtle 0~1000 normalized coordinate ruler grid (every 100 units) so multimodal models
   can read exact coordinates off the image instead of guessing in Electron/custom UIs.
2. Visual Error Feedback marker: when the previous click produced no screen change,
   draws a bright red crosshair ring at the missed (x, y) so the model self-corrects.
"""

from __future__ import annotations

import io
from dataclasses import replace

from PIL import Image, ImageDraw

from eidol.pal.interfaces import FrameData, UIElement

SOM_MAX_ELEMENTS = 40


def annotate_frame_for_model(
    frame: FrameData,
    *,
    last_click: tuple[float, float] | None = None,
    stagnant: bool = False,
    ui_elements: list[UIElement] | None = None,
) -> FrameData:
    """Return a copy of frame with 0~1000 ruler grid, Set-of-Mark IDs, and optional missed-click ring."""
    if not frame.jpeg_bytes or len(frame.jpeg_bytes) < 64:
        return frame
    try:
        base = Image.open(io.BytesIO(frame.jpeg_bytes)).convert("RGBA")
    except Exception:
        return frame

    w, h = base.size
    if w < 120 or h < 80:
        return frame

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # 1) Subtle 0~1000 ruler grid every 100 normalized units
    line_col = (56, 189, 248, 52)
    tag_bg = (10, 16, 28, 175)
    tag_fg = (125, 211, 252, 235)

    for step in range(100, 1000, 100):
        px = int(round(w * step / 1000.0))
        py = int(round(h * step / 1000.0))
        draw.line([(px, 0), (px, h)], fill=line_col, width=1)
        draw.line([(0, py), (w, py)], fill=line_col, width=1)

        label = str(step)
        # Top edge X ruler label
        draw.rectangle([(px - 13, 2), (px + 13, 15)], fill=tag_bg)
        draw.text((px - 10, 3), label, fill=tag_fg)
        # Left edge Y ruler label
        draw.rectangle([(2, py - 7), (28, py + 6)], fill=tag_bg)
        draw.text((4, py - 6), label, fill=tag_fg)

    # 1.5) Lightweight Set-of-Mark badges for top interactive UIA/OCR elements (capped to avoid clutter)
    if ui_elements:
        som_outline = (52, 211, 153, 145)
        som_bg = (6, 78, 59, 205)
        som_fg = (236, 253, 245, 250)
        for idx, el in enumerate(ui_elements[:SOM_MAX_ELEMENTS], start=1):
            x1 = int(round(w * max(0.0, min(1000.0, el.box.x1)) / 1000.0))
            y1 = int(round(h * max(0.0, min(1000.0, el.box.y1)) / 1000.0))
            x2 = int(round(w * max(0.0, min(1000.0, el.box.x2)) / 1000.0))
            y2 = int(round(h * max(0.0, min(1000.0, el.box.y2)) / 1000.0))
            if x2 - x1 < 4 or y2 - y1 < 4:
                continue
            draw.rectangle([(x1, y1), (x2, y2)], outline=som_outline, width=1)
            tag = str(idx)
            tw = 8 + len(tag) * 6
            bx = max(2, min(x1, w - tw - 2))
            by = max(2, y1 - 13) if y1 >= 15 else min(h - 14, y1)
            draw.rectangle([(bx, by), (bx + tw, by + 12)], fill=som_bg)
            draw.text((bx + 3, by + 1), tag, fill=som_fg)

    # 2) Visual error feedback when previous click had no visible screen change
    if stagnant and last_click is not None:
        cx = int(round(w * max(0.0, min(1000.0, last_click[0])) / 1000.0))
        cy = int(round(h * max(0.0, min(1000.0, last_click[1])) / 1000.0))
        r = max(14, min(w, h) // 48)
        red = (248, 113, 113, 235)
        draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=red, width=3)
        draw.line([(cx - r - 6, cy), (cx + r + 6, cy)], fill=red, width=2)
        draw.line([(cx, cy - r - 6), (cx, cy + r + 6)], fill=red, width=2)
        miss_tag = f"MISS({last_click[0]:.0f},{last_click[1]:.0f})"
        tx = min(max(4, cx + r + 4), max(4, w - 110))
        ty = min(max(4, cy - 10), max(4, h - 20))
        draw.rectangle([(tx - 2, ty - 1), (tx + 96, ty + 14)], fill=(127, 29, 29, 215))
        draw.text((tx + 2, ty + 1), miss_tag, fill=(255, 255, 255, 245))

    merged = Image.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    merged.save(buf, format="JPEG", quality=76)
    return replace(frame, jpeg_bytes=buf.getvalue())
