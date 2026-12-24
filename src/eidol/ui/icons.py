"""Crisp Lucide-style 1.6px monochrome vector icons (replaces clunky OS emojis in UI)."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _make_icon(draw_fn, color: str = "#e2e8f0", size: int = 18) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = size / 24.0
    p.scale(s, s)
    pen = QPen(QColor(color), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    draw_fn(p)
    p.end()
    return QIcon(pix)


def icon_refresh(color: str = "#cbd5e1") -> QIcon:
    def _draw(p: QPainter) -> None:
        p.drawArc(QRectF(4, 4, 16, 16), 35 * 16, 285 * 16)
        p.drawLine(QPointF(19.5, 4.5), QPointF(19.5, 9.5))
        p.drawLine(QPointF(14.5, 9.5), QPointF(19.5, 9.5))

    return _make_icon(_draw, color)


def icon_key(color: str = "#cbd5e1") -> QIcon:
    def _draw(p: QPainter) -> None:
        p.drawEllipse(QPointF(8.0, 15.5), 4.2, 4.2)
        p.drawLine(QPointF(11.2, 12.3), QPointF(19.5, 4.5))
        p.drawLine(QPointF(16.5, 7.5), QPointF(19.2, 10.2))
        p.drawLine(QPointF(19.0, 5.0), QPointF(21.2, 7.2))

    return _make_icon(_draw, color)


def icon_volume(muted: bool = False, color: str = "#cbd5e1") -> QIcon:
    def _draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(4, 9.5)
        path.lineTo(8, 9.5)
        path.lineTo(13, 5.5)
        path.lineTo(13, 18.5)
        path.lineTo(8, 14.5)
        path.lineTo(4, 14.5)
        path.closeSubpath()
        p.drawPath(path)
        if muted:
            p.drawLine(QPointF(16.5, 9.5), QPointF(21.0, 14.5))
            p.drawLine(QPointF(21.0, 9.5), QPointF(16.5, 14.5))
        else:
            p.drawArc(QRectF(12.5, 8.0, 6.0, 8.0), -45 * 16, 90 * 16)
            p.drawArc(QRectF(14.0, 5.5, 8.0, 13.0), -45 * 16, 90 * 16)

    return _make_icon(_draw, color)


def icon_orb(color: str = "#cbd5e1") -> QIcon:
    def _draw(p: QPainter) -> None:
        p.drawEllipse(QPointF(12, 12), 8.2, 8.2)
        p.drawEllipse(QPointF(12, 12), 3.0, 3.0)

    return _make_icon(_draw, color)


def icon_play(color: str = "#ffffff") -> QIcon:
    def _draw(p: QPainter) -> None:
        path = QPainterPath()
        path.moveTo(7.5, 5.5)
        path.lineTo(18.5, 12.0)
        path.lineTo(7.5, 18.5)
        path.closeSubpath()
        p.setBrush(QColor(color))
        p.drawPath(path)

    return _make_icon(_draw, color)


def icon_mic(color: str = "#5eead4") -> QIcon:
    def _draw(p: QPainter) -> None:
        p.drawRoundedRect(QRectF(9, 3.5, 6, 10.5), 3.0, 3.0)
        p.drawArc(QRectF(6, 7.5, 12, 10.0), 180 * 16, 180 * 16)
        p.drawLine(QPointF(12, 17.5), QPointF(12, 21.0))
        p.drawLine(QPointF(8.5, 21.0), QPointF(15.5, 21.0))

    return _make_icon(_draw, color)


def icon_stop(color: str = "#ffffff") -> QIcon:
    def _draw(p: QPainter) -> None:
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2.2, 2.2)

    return _make_icon(_draw, color)
