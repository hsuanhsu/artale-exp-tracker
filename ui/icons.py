"""White line-style button icons, drawn with QPainter (no emoji, no image files)."""

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

_SIZE = 16      # logical size in points
_SCALE = 3      # drawn at 3x so it stays crisp on Retina screens
_COLOR = QColor(245, 245, 245)


def _canvas():
    pix = QPixmap(_SIZE * _SCALE, _SIZE * _SCALE)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(_SCALE, _SCALE)
    pen = QPen(_COLOR, 1.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    return pix, p


def _finish(pix, p) -> QIcon:
    p.end()
    pix.setDevicePixelRatio(_SCALE)
    return QIcon(pix)


def records() -> QIcon:
    """A sheet with lines."""
    pix, p = _canvas()
    p.drawRoundedRect(QRectF(3, 1.8, 10, 12.4), 1.6, 1.6)
    for y in (5.3, 8, 10.7):
        p.drawLine(QPointF(5.6, y), QPointF(10.4, y))
    return _finish(pix, p)


def settings() -> QIcon:
    """A gear: ring plus eight teeth."""
    pix, p = _canvas()
    c = QPointF(8, 8)
    p.drawEllipse(c, 2.3, 2.3)
    p.drawEllipse(c, 4.6, 4.6)
    for k in range(8):
        a = math.radians(k * 45)
        p.drawLine(QPointF(8 + math.cos(a) * 4.6, 8 + math.sin(a) * 4.6),
                   QPointF(8 + math.cos(a) * 6.6, 8 + math.sin(a) * 6.6))
    return _finish(pix, p)


def play() -> QIcon:
    pix, p = _canvas()
    path = QPainterPath(QPointF(4.5, 2.5))
    path.lineTo(13, 8)
    path.lineTo(4.5, 13.5)
    path.closeSubpath()
    p.drawPath(path)
    return _finish(pix, p)


def pause() -> QIcon:
    pix, p = _canvas()
    p.drawRoundedRect(QRectF(3.8, 2.5, 2.8, 11), 0.8, 0.8)
    p.drawRoundedRect(QRectF(9.4, 2.5, 2.8, 11), 0.8, 0.8)
    return _finish(pix, p)


def reset() -> QIcon:
    """Circular arrow like ↺: open at the top-right, arrowhead at the top pointing right."""
    pix, p = _canvas()
    c, r = QPointF(8, 8.4), 5.4
    # Qt angles run counter-clockwise from 3 o'clock. The arc goes from the top (90°)
    # round the left and bottom to 30°, leaving the gap at the top-right.
    p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 90 * 16, 300 * 16)
    # Arrowhead on the top end, pointing right
    a = math.radians(90)
    tip = QPointF(c.x() + math.cos(a) * r, c.y() - math.sin(a) * r)
    # Travel direction at the top while going clockwise on screen: to the right
    d = QPointF(math.sin(a), math.cos(a))
    n = QPointF(-d.y(), d.x())
    p.drawLine(tip, tip - d * 3.0 + n * 2.2)
    p.drawLine(tip, tip - d * 3.0 - n * 2.2)
    return _finish(pix, p)


def stop() -> QIcon:
    pix, p = _canvas()
    p.drawRoundedRect(QRectF(3, 3, 10, 10), 1.6, 1.6)
    return _finish(pix, p)


def save() -> QIcon:
    """A pen, writing diagonally down-left."""
    pix, p = _canvas()
    # pen body: a slanted strip from the top-right to the tip at the bottom-left
    body = QPainterPath(QPointF(10.6, 2.2))
    body.lineTo(13.8, 5.4)
    body.lineTo(5.6, 13.6)
    body.lineTo(2.2, 13.8)
    body.lineTo(2.4, 10.4)
    body.closeSubpath()
    p.drawPath(body)
    p.drawLine(QPointF(9.2, 3.6), QPointF(12.4, 6.8))   # cap line
    p.drawLine(QPointF(2.4, 10.4), QPointF(5.6, 13.6))  # nib line
    return _finish(pix, p)


def camera() -> QIcon:
    """Camera body with a lens and a top bump."""
    pix, p = _canvas()
    path = QPainterPath()
    path.addRoundedRect(QRectF(1.8, 4.6, 12.4, 8.8), 1.8, 1.8)
    p.drawPath(path)
    bump = QPainterPath(QPointF(5.2, 4.6))
    bump.lineTo(6.2, 2.8)
    bump.lineTo(9.8, 2.8)
    bump.lineTo(10.8, 4.6)
    p.drawPath(bump)
    p.drawEllipse(QPointF(8, 9), 2.4, 2.4)
    return _finish(pix, p)
