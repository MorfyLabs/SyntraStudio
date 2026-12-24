"""Componentes visuais do Syntra Studio ("mesa de luz")."""

from __future__ import annotations

import re

import math
from functools import lru_cache
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QBoxLayout, 
    QAbstractButton, QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..color import RGB
from ..devices.base import Zone
from . import art, glass
from . import aorus_art
from .smooth_buttons import SoftButton
from .theme import SYNTRA, Palette

# ===================================================================== ícones
_ICONS: dict[str, Callable[[QPainterPath], None]] = {}


def _icon(name):
    def deco(fn):
        _ICONS[name] = fn
        return fn
    return deco


# --- interface
@_icon("all")
def _(p):
    for x in (6, 12, 18):
        for y in (6, 12, 18):
            p.addEllipse(QPointF(x, y), 1.6, 1.6)


@_icon("home")
def _(p):
    p.moveTo(3.5, 11); p.lineTo(12, 4); p.lineTo(20.5, 11)
    p.moveTo(6, 9.5); p.lineTo(6, 20); p.lineTo(18, 20); p.lineTo(18, 9.5)
    p.moveTo(10, 20); p.lineTo(10, 14.5); p.lineTo(14, 14.5); p.lineTo(14, 20)


@_icon("profiles")
def _(p):
    p.moveTo(12, 3); p.lineTo(21, 8); p.lineTo(12, 13); p.lineTo(3, 8); p.closeSubpath()
    p.moveTo(3, 12); p.lineTo(12, 17); p.lineTo(21, 12)
    p.moveTo(3, 16); p.lineTo(12, 21); p.lineTo(21, 16)


@_icon("settings")
def _(p):
    for y, x in ((6, 8), (12, 16), (18, 9)):
        p.moveTo(4, y); p.lineTo(x - 2, y); p.moveTo(x + 2, y); p.lineTo(20, y)
        p.addEllipse(QPointF(x, y), 2, 2)


@_icon("sun")
def _(p):
    p.addEllipse(QPointF(12, 12), 4, 4)
    for a in range(0, 360, 45):
        r = math.radians(a)
        p.moveTo(12 + 7 * math.cos(r), 12 + 7 * math.sin(r)); p.lineTo(12 + 9.5 * math.cos(r), 12 + 9.5 * math.sin(r))


@_icon("moon")
def _(p):
    p.moveTo(20, 14)
    p.cubicTo(18.8, 18.5, 14, 21.5, 9, 19.6); p.cubicTo(3.6, 17.5, 1.8, 10.8, 5.3, 6.4)
    p.cubicTo(6.6, 4.8, 8.3, 3.9, 10, 4); p.cubicTo(7.8, 9.5, 12.5, 16, 20, 14)


@_icon("bell")
def _(p):
    p.moveTo(6, 16); p.lineTo(6, 11); p.cubicTo(6, 7, 8.5, 4.5, 12, 4.5); p.cubicTo(15.5, 4.5, 18, 7, 18, 11)
    p.lineTo(18, 16); p.lineTo(19.5, 17.5); p.lineTo(4.5, 17.5); p.closeSubpath()
    p.moveTo(10, 20); p.cubicTo(10.5, 21.3, 13.5, 21.3, 14, 20)


@_icon("refresh")
def _(p):
    p.moveTo(20, 10); p.cubicTo(18.5, 5, 12, 2.5, 7, 5.5); p.lineTo(3, 8)
    p.moveTo(3, 3); p.lineTo(3, 8); p.lineTo(8, 8)
    p.moveTo(4, 14); p.cubicTo(5.5, 19, 12, 21.5, 17, 18.5); p.lineTo(21, 16)
    p.moveTo(21, 21); p.lineTo(21, 16); p.lineTo(16, 16)


@_icon("power")
def _(p):
    p.moveTo(12, 3); p.lineTo(12, 12)
    p.arcMoveTo(QRectF(4, 5, 16, 16), 60); p.arcTo(QRectF(4, 5, 16, 16), 60, -300)  # abertura em cima


@_icon("plus")
def _(p):
    p.moveTo(12, 5); p.lineTo(12, 19); p.moveTo(5, 12); p.lineTo(19, 12)


@_icon("more")
def _(p):
    for x in (6, 12, 18):
        p.addEllipse(QPointF(x, 12), 1.3, 1.3)


@_icon("check")
def _(p):
    p.moveTo(5, 12); p.lineTo(9.5, 16.5); p.lineTo(19, 7)


@_icon("min")
def _(p):
    p.moveTo(7, 12); p.lineTo(17, 12)


@_icon("max")
def _(p):
    p.addRect(QRectF(7, 7, 10, 10))


@_icon("restore")
def _(p):
    p.addRect(QRectF(7, 9, 8, 8)); p.moveTo(9, 7); p.lineTo(17, 7); p.lineTo(17, 15)


@_icon("close")
def _(p):
    p.moveTo(7, 7); p.lineTo(17, 17); p.moveTo(17, 7); p.lineTo(7, 17)


@_icon("edit")
def _(p):
    p.moveTo(4, 20); p.lineTo(4, 16); p.lineTo(15, 5); p.lineTo(19, 9); p.lineTo(8, 20); p.closeSubpath()


@_icon("up")
def _(p):
    p.moveTo(6, 15); p.lineTo(12, 9); p.lineTo(18, 15)


@_icon("down")
def _(p):
    p.moveTo(6, 9); p.lineTo(12, 15); p.lineTo(18, 9)


@_icon("trash")
def _(p):
    p.moveTo(4.5, 7); p.lineTo(19.5, 7)
    p.moveTo(9, 7); p.lineTo(9, 4.5); p.lineTo(15, 4.5); p.lineTo(15, 7)
    p.moveTo(6.5, 7); p.lineTo(7.5, 19.5); p.lineTo(16.5, 19.5); p.lineTo(17.5, 7)
    p.moveTo(10.2, 10.5); p.lineTo(10.2, 16); p.moveTo(13.8, 10.5); p.lineTo(13.8, 16)


# --- dispositivos e saídas
@_icon("keyboard")
def _(p):
    p.addRoundedRect(QRectF(2, 6, 20, 12), 2, 2)
    for x in (5.5, 9, 12.5, 16, 19):
        p.moveTo(x - 0.5, 9.5); p.lineTo(x, 9.5)
        p.moveTo(x - 0.5, 12); p.lineTo(x, 12)
    p.moveTo(8, 15); p.lineTo(16, 15)


@_icon("mouse")
def _(p):
    p.addRoundedRect(QRectF(7, 3, 10, 18), 5, 5); p.moveTo(12, 3.5); p.lineTo(12, 8.5)


@_icon("game")
def _(p):
    p.addRoundedRect(QRectF(2.5, 7, 19, 11), 5.5, 5.5)
    p.moveTo(7, 10); p.lineTo(7, 15); p.moveTo(4.5, 12.5); p.lineTo(9.5, 12.5)
    p.addEllipse(QRectF(15, 10, 2, 2)); p.addEllipse(QRectF(17, 13, 2, 2))


@_icon("motherboard")
def _(p):
    p.addRoundedRect(QRectF(4, 3, 16, 18), 1.5, 1.5)
    p.addRect(QRectF(7, 6, 6, 6))            # soquete do processador
    p.moveTo(16, 6); p.lineTo(16, 13)         # slots de memória
    p.moveTo(18, 6); p.lineTo(18, 13)
    p.moveTo(7, 16); p.lineTo(17, 16)         # slot PCIe
    p.moveTo(7, 18.5); p.lineTo(12, 18.5)


@_icon("gpu")
def _(p):
    p.moveTo(2, 5); p.lineTo(2, 20)           # suporte
    p.addRoundedRect(QRectF(4, 7, 18, 10), 2, 2)
    p.addEllipse(QPointF(10, 12), 3, 3); p.addEllipse(QPointF(17, 12), 3, 3)
    p.moveTo(6, 17); p.lineTo(6, 19.5); p.lineTo(14, 19.5); p.lineTo(14, 17)


@_icon("ram")
def _(p):
    p.addRoundedRect(QRectF(2, 8, 20, 8), 1, 1)
    for x in (5, 9, 13, 17):
        p.addRect(QRectF(x, 10, 2.5, 3))
    p.moveTo(2, 18.5); p.lineTo(11, 18.5); p.moveTo(13, 18.5); p.lineTo(22, 18.5)


@_icon("controller")
def _(p):
    p.addRoundedRect(QRectF(5, 4, 14, 11), 2, 2)
    p.addEllipse(QPointF(12, 9.5), 2, 2)
    for x in (7, 10, 13, 16):
        p.moveTo(x + 0.5, 15); p.lineTo(x + 0.5, 20)


@_icon("fan")
def _(p):
    p.addEllipse(QPointF(12, 12), 9, 9)
    p.addEllipse(QPointF(12, 12), 1.8, 1.8)
    for a in (0, 120, 240):
        r = math.radians(a)
        cx, cy = 12 + 2 * math.cos(r), 12 + 2 * math.sin(r)
        r2 = math.radians(a + 50)
        p.moveTo(cx, cy)
        p.quadTo(12 + 7.5 * math.cos(r), 12 + 7.5 * math.sin(r), 12 + 6.5 * math.cos(r2), 12 + 6.5 * math.sin(r2))


@_icon("pump")
def _(p):
    p.addEllipse(QRectF(6, 4, 12, 4))
    p.moveTo(6, 6); p.lineTo(6, 17); p.moveTo(18, 6); p.lineTo(18, 17)
    p.arcMoveTo(QRectF(6, 15, 12, 4), 180); p.arcTo(QRectF(6, 15, 12, 4), 180, 180)
    p.moveTo(18, 9); p.lineTo(21.5, 9); p.lineTo(21.5, 4)
    p.moveTo(6, 9); p.lineTo(2.5, 9); p.lineTo(2.5, 4)


@_icon("strip")
def _(p):
    p.addRoundedRect(QRectF(2, 9, 20, 6), 3, 3)
    for x in (6, 10, 14, 18):
        p.addEllipse(QPointF(x, 12), 0.9, 0.9)


@_icon("cooler")
def _(p):
    p.addRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
    for x in (7, 10, 13, 16):
        p.moveTo(x + 0.5, 7); p.lineTo(x + 0.5, 17)


@_icon("headset")
def _(p):
    p.moveTo(4, 15); p.lineTo(4, 12); p.cubicTo(4, 7, 7.5, 4, 12, 4); p.cubicTo(16.5, 4, 20, 7, 20, 12); p.lineTo(20, 15)
    p.addRoundedRect(QRectF(3, 13, 4, 7), 1.5, 1.5); p.addRoundedRect(QRectF(17, 13, 4, 7), 1.5, 1.5)


@_icon("case")
def _(p):
    p.addRoundedRect(QRectF(6, 2, 12, 20), 2, 2)
    p.addEllipse(QPointF(12, 9), 3, 3); p.addEllipse(QPointF(12, 16), 2, 2)


@_icon("light")
def _(p):
    p.moveTo(9, 18); p.lineTo(15, 18); p.moveTo(10, 21); p.lineTo(14, 21)
    p.moveTo(9, 15.5); p.cubicTo(6, 13.5, 5, 10.5, 6.5, 7.5); p.cubicTo(8.5, 3.5, 15.5, 3.5, 17.5, 7.5)
    p.cubicTo(19, 10.5, 18, 13.5, 15, 15.5)


@_icon("speaker")
def _(p):
    p.addRoundedRect(QRectF(6, 2, 12, 20), 2, 2)
    p.addEllipse(QPointF(12, 14), 3.5, 3.5); p.addEllipse(QPointF(12, 6.5), 1.2, 1.2)


@_icon("generic")
def _(p):
    p.addRoundedRect(QRectF(4, 4, 16, 16), 4, 4); p.addEllipse(QPointF(12, 12), 2.5, 2.5)


DEVICE_ICONS = [("keyboard", "Teclado"), ("mouse", "Mouse"), ("motherboard", "Placa-mãe"), ("gpu", "Placa de vídeo"),
                ("ram", "Memória"), ("controller", "Controladora ARGB"), ("fan", "Fan"), ("pump", "Bomba / water cooler"),
                ("cooler", "Radiador / cooler"), ("strip", "Fita de LED"), ("case", "Gabinete"), ("headset", "Headset"),
                ("speaker", "Caixa de som"), ("light", "Luminária"), ("generic", "Outro")]
ZONE_KINDS = [("strip", "Fita de LED"), ("fan", "Fan"), ("pump", "Bomba do water cooler"), ("cooler", "Radiador / cooler"),
              ("case", "Gabinete"), ("light", "Luminária"),
              ("aorus", "Letreiro AORUS"), ("eagle", "Águia AORUS"), ("ramslot", "Slots de memória"),
              ("pcie", "Slot PCI Express"), ("generic", "Outro")]
ICON_NAMES = dict(DEVICE_ICONS)


def _draw_icons() -> None:
    """Ícones do visual novo (traço, caixa 24x24)."""

    def add(name, fn):
        _ICONS[name] = fn

    def lines(*paths):
        def fn(p):
            for pts in paths:
                p.moveTo(*pts[0])
                for q in pts[1:]:
                    p.lineTo(*q)
        return fn

    add("aorus", lambda p: p.addPath(aorus_art.name(QRectF(1, 7, 22, 10))))
    add("eagle", lambda p: p.addPath(aorus_art.eagle(QRectF(2, 2, 20, 20))))
    add("ramslot", lines([(5, 4), (5, 20)], [(10, 4), (10, 20)], [(14, 4), (14, 20)], [(19, 4), (19, 20)]))
    add("pcie", lines([(3, 9), (18, 9), (18, 15), (3, 15), (3, 9)], [(7, 12), (15, 12)], [(20, 7), (20, 17)]))

    def user(p):
        p.addEllipse(QPointF(12, 8), 4, 4)
        p.moveTo(4.5, 20); p.cubicTo(5, 13.5, 19, 13.5, 19.5, 20)

    def gear(p):
        p.addEllipse(QPointF(12, 12), 3.2, 3.2)
        for i in range(48):
            a = i / 48 * math.tau
            r = 9.4 if (i % 6) in (0, 1, 2) else 7.4
            pt = QPointF(12 + r * math.cos(a), 12 + r * math.sin(a))
            p.moveTo(pt) if i == 0 else p.lineTo(pt)
        p.closeSubpath()

    def star(p):
        for i in range(10):
            a = -math.pi / 2 + i * math.pi / 5
            r = 9 if i % 2 == 0 else 3.9
            pt = QPointF(12 + r * math.cos(a), 12.5 + r * math.sin(a))
            p.moveTo(pt) if i == 0 else p.lineTo(pt)
        p.closeSubpath()

    def grid(p):
        for x in (4.5, 13.5):
            for y in (4.5, 13.5):
                p.addRoundedRect(QRectF(x, y, 6, 6), 1.2, 1.2)

    def search(p):
        p.addEllipse(QPointF(10.5, 10.5), 6, 6); p.moveTo(15, 15); p.lineTo(20, 20)

    def heart(p):
        p.moveTo(12, 20); p.cubicTo(2, 13.5, 2.5, 5, 8, 5); p.cubicTo(10.5, 5, 12, 7, 12, 8.5)
        p.cubicTo(12, 7, 13.5, 5, 16, 5); p.cubicTo(21.5, 5, 22, 13.5, 12, 20)

    def alert(p):
        p.addEllipse(QPointF(12, 12), 9, 9); p.moveTo(12, 7.5); p.lineTo(12, 13); p.moveTo(12, 16.2); p.lineTo(12, 16.5)

    def info(p):
        p.addEllipse(QPointF(12, 12), 9, 9); p.moveTo(12, 11); p.lineTo(12, 16.5); p.moveTo(12, 7.6); p.lineTo(12, 7.9)

    def monitor(p):
        p.addRoundedRect(QRectF(3, 4, 18, 12.5), 2, 2); p.moveTo(8.5, 20); p.lineTo(15.5, 20)
        p.moveTo(12, 16.5); p.lineTo(12, 20)

    def thermo(p):
        p.moveTo(10, 14); p.lineTo(10, 5.5); p.cubicTo(10, 3, 14, 3, 14, 5.5); p.lineTo(14, 14)
        p.cubicTo(18.5, 17, 16, 21.5, 12, 21.5); p.cubicTo(8, 21.5, 5.5, 17, 10, 14)
        p.moveTo(12, 9); p.lineTo(12, 17)

    def ring(p):
        p.addEllipse(QPointF(12, 12), 8, 8)

    def gradient_(p):
        p.addEllipse(QPointF(12, 12), 8.5, 8.5)
        for d in (-5, -1.5, 2, 5.5):
            p.moveTo(6 + d / 2, 17 - d / 2 - 1); p.lineTo(17 + d / 2 - 1, 6 - d / 2)

    def wave(p):
        p.moveTo(3, 14); p.cubicTo(7, 4, 9, 6, 12, 12); p.cubicTo(15, 18, 17, 20, 21, 10)

    def rainbow(p):
        for r in (9.5, 6.5, 3.5):
            box = QRectF(12 - r, 17 - r, 2 * r, 2 * r)
            p.arcMoveTo(box, 0); p.arcTo(box, 0, 180)

    def cycle(p):
        box = QRectF(4, 4, 16, 16)
        p.arcMoveTo(box, 20); p.arcTo(box, 20, 140); p.arcMoveTo(box, 200); p.arcTo(box, 200, 140)
        p.moveTo(4.3, 5.5); p.lineTo(4.8, 10.2); p.lineTo(9.4, 9.4)
        p.moveTo(19.7, 18.5); p.lineTo(19.2, 13.8); p.lineTo(14.6, 14.6)

    def sparkles(p):
        for cx, cy, r in ((9, 13, 6.5), (17, 7, 3.5)):
            p.moveTo(cx, cy - r); p.quadTo(cx, cy, cx + r, cy); p.quadTo(cx, cy, cx, cy + r)
            p.quadTo(cx, cy, cx - r, cy); p.quadTo(cx, cy, cx, cy - r)

    def rain(p):
        for x, y in ((8, 4), (16, 7), (9.5, 13)):
            p.moveTo(x, y); p.cubicTo(x - 4.5, y + 6, x - 1.5, y + 8, x, y + 8)
            p.cubicTo(x + 1.5, y + 8, x + 4.5, y + 6, x, y)

    def flame(p):
        p.moveTo(12, 3); p.cubicTo(13, 8, 19, 9.5, 18.5, 15); p.cubicTo(18, 23, 6, 23, 5.5, 15)
        p.cubicTo(5.5, 11, 8, 10, 8.5, 8); p.cubicTo(10, 9, 10.5, 10.5, 10.5, 11.5); p.cubicTo(13, 10, 12.5, 6, 12, 3)

    def snow(p):
        for i in range(6):
            a = i * math.pi / 3
            c, s_ = math.cos(a), math.sin(a)
            p.moveTo(12, 12); p.lineTo(12 + 9 * c, 12 + 9 * s_)
            for side in (-1, 1):
                b = a + side * .75
                p.moveTo(12 + 5.5 * c, 12 + 5.5 * s_)
                p.lineTo(12 + 5.5 * c + 3 * math.cos(b), 12 + 5.5 * s_ + 3 * math.sin(b))

    def matrix(p):
        for x in (5, 10, 15, 20):
            for y in (5, 10, 15, 20):
                p.addEllipse(QPointF(x - .5, y - .5), .8, .8)

    def meteor(p):
        p.addEllipse(QPointF(8, 16), 3.2, 3.2)
        p.moveTo(10, 13.5); p.lineTo(20, 4); p.moveTo(11, 17.5); p.lineTo(19, 10); p.moveTo(6.5, 12.5); p.lineTo(13, 5)

    def image(p):
        p.addRoundedRect(QRectF(3, 4.5, 18, 15), 2.5, 2.5); p.addEllipse(QPointF(8.5, 9.5), 1.6, 1.6)
        p.moveTo(4, 18); p.lineTo(10, 12.5); p.lineTo(13.5, 15.5); p.lineTo(16.5, 13); p.lineTo(20.5, 16.5)

    def brush(p):
        p.moveTo(20, 4); p.lineTo(10.5, 13.5); p.moveTo(10, 13); p.cubicTo(6, 13, 7, 18, 3.5, 20)
        p.cubicTo(8, 21.5, 13, 19, 11.5, 14.5)

    def palette(p):
        p.addEllipse(QPointF(12, 12), 9, 9)
        for x, y in ((8, 9), (12, 7.5), (16, 9), (8, 14)):
            p.addEllipse(QPointF(x, y), 1.1, 1.1)

    def drop(p):
        p.addEllipse(QPointF(12, 8.5), 5, 5); p.addEllipse(QPointF(8.5, 15), 5, 5); p.addEllipse(QPointF(15.5, 15), 5, 5)

    def link(p):
        p.moveTo(10, 14); p.lineTo(14, 10)
        p.moveTo(11, 7.5); p.lineTo(13.5, 5); p.cubicTo(17, 1.5, 22.5, 7, 19, 10.5); p.lineTo(16.5, 13)
        p.moveTo(13, 16.5); p.lineTo(10.5, 19); p.cubicTo(7, 22.5, 1.5, 17, 5, 13.5); p.lineTo(7.5, 11)

    def puzzle(p):
        p.moveTo(4, 8); p.lineTo(9, 8); p.cubicTo(7, 3.5, 14, 3.5, 12, 8); p.lineTo(17, 8); p.lineTo(17, 12.5)
        p.cubicTo(21.5, 10.5, 21.5, 17.5, 17, 15.5); p.lineTo(17, 20); p.lineTo(4, 20); p.closeSubpath()

    def doc(p):
        p.moveTo(6, 3); p.lineTo(14, 3); p.lineTo(19, 8); p.lineTo(19, 21); p.lineTo(6, 21); p.closeSubpath()
        p.moveTo(14, 3); p.lineTo(14, 8); p.lineTo(19, 8); p.moveTo(9, 12.5); p.lineTo(16, 12.5)
        p.moveTo(9, 16.5); p.lineTo(16, 16.5)

    def gauge(p):
        box = QRectF(3, 4, 18, 18)
        p.arcMoveTo(box, -20); p.arcTo(box, -20, 220); p.moveTo(12, 13); p.lineTo(16, 9)

    def syntra(p):  # o hexágono com o S da marca: o tema Syntra
        p.moveTo(12, 2.2); p.lineTo(20.5, 7.1); p.lineTo(20.5, 16.9); p.lineTo(12, 21.8); p.lineTo(3.5, 16.9)
        p.lineTo(3.5, 7.1); p.closeSubpath()
        p.moveTo(15.2, 9.3); p.cubicTo(13.8, 7.3, 8.8, 7.5, 9, 10.1); p.cubicTo(9.2, 12.4, 15, 11.6, 15, 14.1)
        p.cubicTo(15, 16.7, 10.2, 16.7, 8.8, 14.7)

    def bolt(p):
        p.moveTo(13.5, 2.5); p.lineTo(5, 13.5); p.lineTo(11, 13.5); p.lineTo(10, 21.5); p.lineTo(19, 10)
        p.lineTo(13, 10); p.closeSubpath()

    def power_off(p):
        p.addEllipse(QPointF(12, 12), 8.5, 8.5); p.moveTo(6, 6); p.lineTo(18, 18)

    def undo(p):
        box = QRectF(4.5, 4.5, 15, 15)
        p.arcMoveTo(box, 150); p.arcTo(box, 150, -300)
        p.moveTo(3.8, 5.8); p.lineTo(5.5, 8.4); p.lineTo(8.5, 7.4)

    def pad(p):
        p.moveTo(7, 7); p.lineTo(17, 7); p.cubicTo(22, 7, 23.5, 18, 19.5, 18.5); p.cubicTo(17, 18.5, 16, 15, 14, 15)
        p.lineTo(10, 15); p.cubicTo(8, 15, 7, 18.5, 4.5, 18.5); p.cubicTo(.5, 18, 2, 7, 7, 7)
        p.moveTo(7.5, 9.5); p.lineTo(7.5, 12.5); p.moveTo(6, 11); p.lineTo(9, 11)
        p.addEllipse(QPointF(15.5, 10), .7, .7); p.addEllipse(QPointF(17.5, 12), .7, .7)

    for name, fn in (("user", user), ("gear", gear), ("star", star), ("grid", grid), ("search", search),
                     ("heart", heart), ("alert", alert), ("info", info), ("monitor", monitor), ("thermo", thermo),
                     ("ring", ring), ("gradient", gradient_), ("wave", wave), ("rainbow", rainbow), ("cycle", cycle),
                     ("sparkles", sparkles), ("rain", rain), ("flame", flame), ("snow", snow), ("matrix", matrix),
                     ("meteor", meteor), ("image", image), ("brush", brush), ("palette", palette), ("drop", drop),
                     ("link", link), ("puzzle", puzzle), ("doc", doc), ("gauge", gauge), ("bolt", bolt),
                     ("power_off", power_off), ("undo", undo), ("pad", pad), ("syntra", syntra)):
        add(name, fn)
    add("down", lines(((7, 10), (12, 15), (17, 10))))
    add("right", lines(((10, 6.5), (15.5, 12), (10, 17.5))))
    add("left_arrow", lines(((19, 12), (5, 12)), ((11, 6), (5, 12), (11, 18))))
    add("right_arrow", lines(((5, 12), (19, 12)), ((13, 6), (19, 12), (13, 18))))
    add("play", lines(((8, 5), (19, 12), (8, 19), (8, 5))))
    add("pulse", lines(((2.5, 12), (7, 12), (9.5, 5), (14, 19), (16.5, 12), (21.5, 12))))
    add("swords", lines(((4, 4), (15, 15)), ((4, 4), (4, 7.5)), ((4, 4), (7.5, 4)), ((20, 4), (9, 15)),
                        ((20, 4), (20, 7.5)), ((20, 4), (16.5, 4)), ((12.5, 17.5), (17.5, 12.5)),
                        ((6.5, 12.5), (11.5, 17.5)), ((15.5, 15.5), (20, 20)), ((8.5, 15.5), (4, 20))))


_draw_icons()


def default_icon(type_name: str) -> str:
    t = type_name.lower()
    for key, icon in (("controle de jogo", "game"), ("teclado", "keyboard"), ("keypad", "keyboard"), ("mousepad", "generic"), ("mouse", "mouse"),
                      ("placa-mãe", "motherboard"), ("placa de vídeo", "gpu"), ("memória", "ram"), ("cooler", "cooler"),
                      ("fita", "controller"), ("headset", "headset"), ("gabinete", "case"), ("caixa de som", "speaker"),
                      ("luz", "light")):
        if key in t:
            return icon
    return "generic"


def make_icon(name: str, color: str, size: int = 20, width: float = 1.6) -> QIcon:
    return QIcon(icon_pixmap(name, color, size, width))


def icon_pixmap(name: str, color, size: int = 20, width: float = 1.6) -> QPixmap:
    # QColor não serve de chave de cache: normaliza para texto (com a transparência)
    return _icon_pixmap(name, QColor(color).name(QColor.HexArgb), int(size), float(width))


@lru_cache(maxsize=512)  # os cards pedem o mesmo ícone a cada quadro (quem recebe só desenha, não altera)
def _icon_pixmap(name: str, color: str, size: int, width: float) -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    g = QPainter(pm)
    g.setRenderHint(QPainter.Antialiasing)
    g.scale(size / 24, size / 24)
    path = QPainterPath()
    _ICONS.get(name, _ICONS["generic"])(path)
    g.setPen(QPen(QColor(color), width * 24 / size, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    g.drawPath(path)
    g.end()
    return pm


# ================================================================ utilidades
def label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    if role:
        lbl.setObjectName(role)
    lbl.setWordWrap(wrap)
    if wrap:
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return lbl


def button(text: str = "", role: str | None = None, tip: str | None = None, icon: QIcon | None = None,
           size: int = 32) -> QPushButton:
    b = SoftButton(text)
    if role:
        b.setObjectName(role)
    if not text and role in (None, "icon"):
        b.setObjectName("icon")
        b.setFixedSize(size, size)
    if icon is not None:
        b.setIcon(icon)
        b.setIconSize(QSize(18, 18))
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.TabFocus)  # contorno de foco só para quem navega pelo teclado
    if tip:
        b.setToolTip(tip)
    b.setAccessibleName(text or tip or "")
    return b


def hline() -> QFrame:
    f = QFrame()
    f.setObjectName("line")
    return f


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def clear_layout(lay: QLayout) -> None:
    while lay.count():
        it = lay.takeAt(0)
        if it.widget():
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout():
            clear_layout(it.layout())


class ThemedWidget:
    """Mixin: recebe a paleta atual (para o que é desenhado com QPainter)."""

    palette_: Palette = SYNTRA

    def set_theme(self, p: Palette) -> None:
        self.palette_ = p
        self.update()  # type: ignore[attr-defined]


class ElidedLabel(QLabel):
    """Uma linha que encurta com "…" em vez de alargar o layout."""

    def __init__(self, text: str = "", role: str | None = None) -> None:
        super().__init__()
        if role:
            self.setObjectName(role)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._elide()

    def text_full(self) -> str:
        return self._full

    def _elide(self) -> None:
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(10, self.width())))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._elide()

    def minimumSizeHint(self) -> QSize:
        return QSize(10, super().minimumSizeHint().height())


class FlowLayout(QLayout):
    """Layout que quebra linha quando falta espaço (para as fichas de efeito)."""

    def __init__(self, spacing: int = 6) -> None:
        super().__init__()
        self._items: list = []
        self._spacing = spacing

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x = rect.x()
                y += line + self._spacing
                line = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line = max(line, hint.height())
        return y + line - rect.y()


# =========================================================== contador de LEDs
class AdaptiveRow(QWidget):
    """Blocos lado a lado; quando não cabem na largura, um embaixo do outro."""

    def __init__(self, spacing: int = 18) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.box = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(spacing)

    def add(self, w: QWidget, stretch: int = 0) -> None:
        self.box.addWidget(w, stretch)

    def _widths(self) -> list[int]:
        items = [self.box.itemAt(i).widget() for i in range(self.box.count())]
        return [max(w.minimumWidth(), w.minimumSizeHint().width()) for w in items if w and not w.isHidden()]

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - a largura mínima é a do bloco mais largo, não a soma
        return QSize(max(self._widths(), default=0), self.box.minimumSize().height())

    def _adapt(self) -> None:
        widths = self._widths()
        need = sum(widths) + self.box.spacing() * max(0, len(widths) - 1)
        way = QBoxLayout.LeftToRight if self.width() >= need else QBoxLayout.TopToBottom
        if way != self.box.direction():
            self.box.setDirection(way)
            self.updateGeometry()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._adapt()


class Stepper(QWidget):
    """Número com botões − e + (o QSpinBox do Qt desenha mal as setas com estilo próprio)."""

    valueChanged = Signal(int)

    def __init__(self, lo: int, hi: int, value: int, suffix: str = "", name: str = "") -> None:
        super().__init__()
        self.setObjectName("clear")
        self.lo, self.hi = lo, hi
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.minus = button("−", "quiet", tip="Menos")
        self.plus = button("+", "quiet", tip="Mais")
        for b in (self.minus, self.plus):
            b.setFixedSize(28, 30)
            b.setAutoRepeat(True)
            b.setStyleSheet("padding: 0; font-size: 16px;")
        self.edit = QLineEdit()
        self.edit.setFixedWidth(48)
        self.edit.setAlignment(Qt.AlignCenter)
        self.edit.setAccessibleName(name)
        from PySide6.QtGui import QIntValidator
        self.edit.setValidator(QIntValidator(lo, hi, self.edit))
        lay.addWidget(self.minus)
        lay.addWidget(self.edit)
        lay.addWidget(self.plus)
        if suffix:
            lay.addWidget(label(suffix, "value"))
        self.minus.clicked.connect(lambda: self.setValue(self.value() - 1))
        self.plus.clicked.connect(lambda: self.setValue(self.value() + 1))
        self.edit.editingFinished.connect(lambda: self.setValue(self.value()))
        self._v = None
        self.setValue(value)

    def value(self) -> int:
        t = self.edit.text()
        return int(t) if t.isdigit() else (self._v or 0)

    def setValue(self, v: int) -> None:  # noqa: N802
        v = max(self.lo, min(self.hi, int(v)))
        self.edit.setText(str(v))
        self.minus.setEnabled(v > self.lo)
        self.plus.setEnabled(v < self.hi)
        if v != self._v:
            first = self._v is None
            self._v = v
            if not first:
                self.valueChanged.emit(v)


# ============================================================== faixa de luz
class LightBar(QWidget, ThemedWidget):
    """A luz real que sai do dispositivo/saída, como o medidor de um mixer.

    Mostra as cores na ordem dos LEDs (não a posição física). Apagado vira
    uma linha neutra."""

    def __init__(self, height: int = 6) -> None:
        super().__init__()
        self.colors: list[RGB] = []
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_colors(self, colors: list[RGB]) -> None:
        self.colors = colors
        self.update()

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        full = QRectF(self.rect())
        pad = full.height() * .3 if full.height() >= 12 else 0.0  # folga para o halo
        inner = full.adjusted(1, pad, -1, -pad)
        paint_light(g, inner, self.colors, self.palette_)
        g.end()


class IconBadge(QWidget, ThemedWidget):
    """Ícone do dispositivo num quadrado suave, com a cor da luz atual numa borda inferior."""

    def __init__(self, icon: str, size: int = 36) -> None:
        super().__init__()
        self.icon = icon
        self.glow: QColor | None = None
        self.setFixedSize(size, size)

    def set_icon(self, icon: str) -> None:
        self.icon = icon
        self.update()

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g.setPen(QPen(QColor(p.line), 1))
        g.setBrush(QColor(p.raised))
        g.drawRoundedRect(r, 9, 9)
        s = int(self.width() * 0.56)
        g.drawPixmap(int((self.width() - s) / 2), int((self.height() - s) / 2), icon_pixmap(self.icon, p.text, s))
        g.end()


# ================================================================ controles
class ToggleSwitch(QAbstractButton, ThemedWidget):
    """Interruptor 44×24 com rótulo opcional à esquerda."""

    def __init__(self, text: str = "", checked: bool = False) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Expanding if text else QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        return QSize(50 + (fm.horizontalAdvance(self.text()) + 18 if self.text() else 0), 30)

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        track = QRectF(self.width() - 47, (self.height() - 24) / 2, 44, 24)
        if not self.isEnabled():
            g.setOpacity(0.45)
        if self.text():
            g.setPen(QColor(p.text))
            g.drawText(QRectF(0, 0, track.left() - 10, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        paint_switch(g, track, on, p)
        if self.hasFocus():
            g.setPen(QPen(QColor(p.accent), 2))
            g.setBrush(Qt.NoBrush)
            g.drawRoundedRect(track.adjusted(-2, -2, 2, 2), 14, 14)
        g.end()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)


def paint_switch(g: QPainter, track: QRectF, on: bool, p: Palette) -> None:
    """O desenho do interruptor (usado também dentro dos cards de jogo)."""
    radius = track.height() / 2
    if p.flat:
        g.setPen(Qt.NoPen)
        if on:
            grad = QLinearGradient(track.topLeft(), track.topRight())
            grad.setColorAt(0, QColor(p.fill))
            grad.setColorAt(1, QColor(p.fill2))
            g.setBrush(grad)
        else:
            g.setBrush(QColor(p.faint))
    elif on:
        grad = QLinearGradient(track.topLeft(), track.topRight())
        grad.setColorAt(0, QColor("#5B4BFF"))
        grad.setColorAt(1, QColor("#A63BFF"))
        g.setPen(QPen(QColor(190, 150, 255, 150), 1))
        g.setBrush(grad)
    else:
        g.setPen(QPen(QColor(120, 128, 190, 110), 1))
        g.setBrush(QColor(60, 64, 120, 160) if p.dark else QColor(190, 194, 214))
    g.drawRoundedRect(track, radius, radius)
    knob = track.height() - 6
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#FFFFFF") if on or not p.dark else QColor("#C4C8E4"))
    g.drawEllipse(QRectF(track.right() - knob - 3 if on else track.left() + 3, track.top() + 3, knob, knob))


class ChipGroup(QWidget):
    """Escolha única em fichas que quebram linha."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], value: str | None = None) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.flow = FlowLayout(6)
        self.setLayout(self.flow)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.buttons: dict[str, QPushButton] = {}
        for key, text in options:
            b = button(text, "chip")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            self.flow.addWidget(b)
            self.buttons[key] = b
        self.set_value(value)

    def _pick(self, key: str) -> None:
        self.set_value(key)
        self.changed.emit(key)

    def set_value(self, value: str | None) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == value)

    def value(self) -> str | None:
        return next((k for k, b in self.buttons.items() if b.isChecked()), None)


class HeaderIcon(QWidget, ThemedWidget):
    """Ícone grande ao lado do título de uma tela ou de um painel, com um halo da própria cor."""

    def __init__(self, icon: str, size: int = 46, tone: str = "amber") -> None:
        super().__init__()
        self.icon_name = icon
        self.size_ = size
        self.tone = tone
        self.setFixedSize(size + 10, size + 10)

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        color = QColor(getattr(p, self.tone))
        if p.flat:
            color = QColor(p.accent)
        elif self.tone == "amber":
            color = QColor("#A978FF")
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.drawPixmap(QPointF(5, 5), icon_pixmap(self.icon_name, color.name(), self.size_, 1.7))
        g.end()


class _Segment(QAbstractButton, ThemedWidget):
    def __init__(self, text: str, icon: str, height: int) -> None:
        super().__init__()
        self.setText(text)
        self.icon_name = icon
        self.show_icon = True
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(text)
        self.setFixedHeight(height)

    def natural_width(self, icon: bool) -> int:
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        return QFontMetrics(f).horizontalAdvance(self.text()) + (28 + 34 if icon and self.icon_name else 28)

    def sizeHint(self) -> QSize:
        return QSize(self.natural_width(True), self.height())

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 5, -1, -5)
        on = self.isChecked()
        radius = 10  # concêntrico com a barra (raio 14, folga de 4)
        if on:
            g.setBrush(glass.violet_fill(r))
            g.setPen(QPen(QColor(p.accent if p.flat else "#B672FF"), 1.4))
            g.drawRoundedRect(r, radius, radius)
        elif self.underMouse() or self.hasFocus():
            g.setPen(QPen(glass.alpha(p.accent, .6), 1) if self.hasFocus() else Qt.NoPen)
            g.setBrush(glass.alpha("#7A5CFF", .18))
            g.drawRoundedRect(r, radius, radius)
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        g.setFont(f)
        color = "#FFFFFF" if on else p.text
        text_w = g.fontMetrics().horizontalAdvance(self.text())
        icon = self.icon_name if self.show_icon else ""
        total = text_w + (28 if icon else 0)
        x = r.center().x() - total / 2
        if icon:
            g.drawPixmap(QPointF(x, r.center().y() - 9), icon_pixmap(self.icon_name, color, 18))
            x += 28
        g.setPen(QColor(color))
        g.drawText(QRectF(x, r.top(), text_w + 8, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        g.end()


class SegmentedTabs(QWidget, ThemedWidget):
    """As abas do app: segmentos numa barra; o escolhido fica preenchido. Um estilo só, em todas as telas.

    Quando falta largura, primeiro somem os ícones; se ainda não couber, as abas descem para outra linha.
    """

    changed = Signal(str)
    EDGE = 4

    def __init__(self, options: list[tuple[str, str, str]], value: str, height: int = 46) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.row_height = height
        self.group = QButtonGroup(self)
        self.buttons: dict[str, _Segment] = {}
        for key, text, icon in options:
            b = _Segment(text, icon, height)
            b.setParent(self)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            self.group.addButton(b)
            self.buttons[key] = b
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._used = 0
        self.value = ""
        self.set_value(value)

    def _pick(self, key: str) -> None:
        self.value = key
        self.changed.emit(key)

    def set_value(self, value: str) -> None:
        self.value = value
        if value in self.buttons:
            self.buttons[value].setChecked(True)

    def _row(self, icons: bool) -> int:
        return sum(b.natural_width(icons) for b in self.buttons.values()) + 2 * self.EDGE

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._row(True), self.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        widest = max((b.natural_width(False) for b in self.buttons.values()), default=0)
        return QSize(widest + 2 * self.EDGE, self.row_height)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        icons = self._row(True) <= self.width()
        x, row, step = self.EDGE, 0, self.row_height - 2 * self.EDGE
        for b in self.buttons.values():
            w = b.natural_width(icons)
            if x > self.EDGE and x + w > self.width() - self.EDGE:
                x, row = self.EDGE, row + 1
            b.show_icon = icons
            b.setGeometry(x, row * step, w, self.row_height)
            x += w
        self._used = self.width() if row else x + self.EDGE
        self.setFixedHeight(row * step + self.row_height)

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, min(self.width(), self._used), self.height()).adjusted(1, 1, -1, -1)
        glass.panel(g, r, self.palette_, 14, strength=.75)
        g.end()


def _breakable(text: str, size: int = 22) -> str:
    """Caminhos e outros textos sem espaço ganham pontos de quebra invisíveis (o QLabel não quebra palavra)."""
    def split(m) -> str:
        parts = re.split(r"(?<=[\\/_.\-])", m.group(0))
        return "\u200b".join("\u200b".join(p[i:i + size] for i in range(0, len(p), size)) for p in parts)
    return re.sub(r"\S{%d,}" % (size + 1), split, text)


class Toast(QLabel):
    """Mensagem curta no rodapé (sucesso, falha parcial, erro)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toast")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName("Notificação")
        self.hide()
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(lambda: self._anim.endValue() == 0.0 and self.hide())
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._fade_out)
        self.animate = True

    def show_message(self, text: str, kind: str = "info", ms: int = 3000) -> None:
        self.setProperty("kind", kind)
        repolish(self)
        text = _breakable(text)
        self.setText(text)
        limit = min(420, self.parentWidget().width() - 48)
        longest = max(self.fontMetrics().horizontalAdvance(line) for line in text.split("\n"))
        self.setFixedWidth(max(140, min(limit, longest + 70)))  # uma linha, se couber
        self.adjustSize()
        self.place()
        self.raise_()
        self.show()
        self._anim.stop()
        if self.animate:
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._fx.setOpacity(1)
        self._timer.start(ms if kind != "error" else max(ms, 6000))

    def place(self) -> None:
        pw = self.parentWidget()
        self.move(pw.width() - self.width() - 24, pw.height() - self.height() - 24)

    def paintEvent(self, ev) -> None:  # noqa: N802
        super().paintEvent(ev)
        p, kind = glass.current, self.property("kind")
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        mid = self.height() / 2
        if kind in ("error", "ok"):
            color = p.error if kind == "error" else p.ok
            g.drawPixmap(QPointF(15, mid - 9), icon_pixmap("alert" if kind == "error" else "check", color, 18))
        else:
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(p.accent))
            g.drawEllipse(QPointF(24, mid), 4.5, 4.5)
        g.end()

    def _fade_out(self) -> None:
        if not self.animate:
            self.hide()
            return
        self._anim.stop()
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()


# ============================================================ seletor de cor
PRESETS = ["#ffffff", "#ff2d2d", "#ff8a1f", "#ffd21f", "#2bd66b", "#1fd2c8", "#2f6bff", "#8b5cff", "#ff3fae"]


class _SV(QWidget, ThemedWidget):
    moved = Signal()
    released = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.h, self.s, self.v = 0.7, 0.6, 1.0
        self.setFixedSize(232, 150)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Saturação e brilho (setas ajustam)")

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        g.setClipPath(path)
        g.fillRect(r, QColor.fromHsvF(self.h, 1, 1))
        w = QLinearGradient(r.topLeft(), r.topRight())
        w.setColorAt(0, QColor(255, 255, 255))
        w.setColorAt(1, QColor(255, 255, 255, 0))
        g.fillRect(r, w)
        b = QLinearGradient(r.topLeft(), r.bottomLeft())
        b.setColorAt(0, QColor(0, 0, 0, 0))
        b.setColorAt(1, QColor(0, 0, 0))
        g.fillRect(r, b)
        g.setClipping(False)
        inner = r.adjusted(6, 6, -6, -6)
        pt = QPointF(inner.left() + self.s * inner.width(), inner.top() + (1 - self.v) * inner.height())
        g.setPen(QPen(QColor(0, 0, 0, 120), 3))
        g.setBrush(Qt.NoBrush)
        g.drawEllipse(pt, 6, 6)
        g.setPen(QPen(QColor("#ffffff"), 2))
        g.drawEllipse(pt, 6, 6)
        if self.hasFocus():
            g.setPen(QPen(QColor(self.palette_.accent), 2))
            g.drawPath(path)
        g.end()

    def _at(self, pos) -> None:
        r = QRectF(self.rect()).adjusted(7, 7, -7, -7)
        self.s = min(1.0, max(0.0, (pos.x() - r.left()) / r.width()))
        self.v = min(1.0, max(0.0, 1 - (pos.y() - r.top()) / r.height()))
        self.update()
        self.moved.emit()

    def mousePressEvent(self, ev) -> None:
        self._at(ev.position())

    def mouseMoveEvent(self, ev) -> None:
        if ev.buttons() & Qt.LeftButton:
            self._at(ev.position())

    def mouseReleaseEvent(self, _ev) -> None:
        self.released.emit()

    def keyPressEvent(self, ev) -> None:
        d = {Qt.Key_Left: (-.03, 0), Qt.Key_Right: (.03, 0), Qt.Key_Up: (0, .03), Qt.Key_Down: (0, -.03)}.get(ev.key())
        if d is None:
            return super().keyPressEvent(ev)
        self.s = min(1.0, max(0.0, self.s + d[0]))
        self.v = min(1.0, max(0.0, self.v + d[1]))
        self.update()
        self.moved.emit()

    def keyReleaseEvent(self, ev) -> None:
        if not ev.isAutoRepeat() and ev.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            self.released.emit()


class _Hue(QWidget, ThemedWidget):
    moved = Signal()
    released = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.h = 0.7
        self.setFixedSize(232, 16)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Matiz (setas ajustam)")

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 3, -1, -3)
        grad = QLinearGradient(r.topLeft(), r.topRight())
        for i in range(7):
            grad.setColorAt(i / 6, QColor.fromHsvF((i / 6) % 1.0, 1, 1))
        g.setPen(Qt.NoPen)
        g.setBrush(grad)
        g.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        x = r.left() + 6 + self.h * (r.width() - 12)
        g.setPen(QPen(QColor("#ffffff"), 2))
        g.setBrush(QColor.fromHsvF(self.h, 1, 1))
        g.drawEllipse(QPointF(x, self.height() / 2), 6.5, 6.5)
        if self.hasFocus():
            g.setPen(QPen(QColor(self.palette_.accent), 2))
            g.setBrush(Qt.NoBrush)
            g.drawEllipse(QPointF(x, self.height() / 2), 9, 9)
        g.end()

    def _at(self, pos) -> None:
        self.h = min(0.999, max(0.0, (pos.x() - 7) / (self.width() - 14)))
        self.update()
        self.moved.emit()

    def mousePressEvent(self, ev) -> None:
        self._at(ev.position())

    def mouseMoveEvent(self, ev) -> None:
        if ev.buttons() & Qt.LeftButton:
            self._at(ev.position())

    def mouseReleaseEvent(self, _ev) -> None:
        self.released.emit()

    def keyPressEvent(self, ev) -> None:
        step = {Qt.Key_Left: -0.01, Qt.Key_Right: 0.01}.get(ev.key())
        if step is None:
            return super().keyPressEvent(ev)
        self.h = (self.h + step) % 1.0
        self.update()
        self.moved.emit()

    def keyReleaseEvent(self, ev) -> None:
        if not ev.isAutoRepeat() and ev.key() in (Qt.Key_Left, Qt.Key_Right):
            self.released.emit()


class _Swatch(QPushButton):
    def __init__(self, color: str, size: int = 22) -> None:
        super().__init__()
        self.color = color
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(color.upper())
        self.setAccessibleName(f"Cor {color.upper()}")
        r = size // 2
        self.setStyleSheet(f"QPushButton {{ background: {color}; border: 1px solid rgba(128,128,128,90); border-radius: {r}px; padding: 0; }}"
                           f"QPushButton:focus {{ border: 2px solid palette(highlight); }}")


class ColorPopup(QFrame, ThemedWidget):
    """Janelinha de cor: quadro, matiz, HEX, predefinidas e recentes."""

    changing = Signal(str)
    committed = Signal(str)

    def __init__(self, parent: QWidget, color: str, recent: list[str], palette: Palette) -> None:
        super().__init__(parent, Qt.Popup)
        self.setObjectName("popup")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.palette_ = palette
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        self.sv = _SV()
        self.hue = _Hue()
        for w in (self.sv, self.hue):
            w.set_theme(palette)
        lay.addWidget(self.sv)
        lay.addWidget(self.hue)
        row = QHBoxLayout()
        self.chip = QLabel()
        self.chip.setFixedSize(30, 30)
        self.hex = QLineEdit()
        self.hex.setMaxLength(7)
        self.hex.setAccessibleName("Cor em hexadecimal")
        self.hex.setToolTip("Seis dígitos, ex.: #A98BFF; Enter aplica")
        self.hex.returnPressed.connect(self._hex)
        row.addWidget(self.chip)
        row.addWidget(self.hex, 1)
        lay.addLayout(row)
        for title, colors in (("Predefinidas", PRESETS), ("Recentes", recent[:9])):
            if not colors:
                continue
            lay.addWidget(label(title, "small"))
            r = QHBoxLayout()
            r.setSpacing(4)
            for c in colors:
                s = _Swatch(c)
                s.clicked.connect(lambda _=False, c=c: self._set(c, commit=True))
                r.addWidget(s)
            r.addStretch()
            lay.addLayout(r)
        self.sv.moved.connect(self._moved)
        self.hue.moved.connect(self._hue_moved)
        self.sv.released.connect(lambda: self.committed.emit(self.color))
        self.hue.released.connect(lambda: self.committed.emit(self.color))
        self.color = ""
        self._set(color)

    def _set(self, color: str, commit: bool = False) -> None:
        q = QColor(color)
        if not q.isValid():
            return
        self.color = q.name()
        h, s, v, _ = q.getHsvF()
        if h >= 0:
            self.sv.h = self.hue.h = h
        self.sv.s, self.sv.v = s, v
        self.sv.update()
        self.hue.update()
        self._fields()
        if commit:
            self.committed.emit(self.color)

    def _fields(self) -> None:
        if not self.hex.hasFocus():
            self.hex.setText(self.color.upper())
        self.chip.setStyleSheet(f"background: {self.color}; border: 1px solid {self.palette_.line}; border-radius: 8px;")

    def _moved(self) -> None:
        self.color = QColor.fromHsvF(self.hue.h, self.sv.s, self.sv.v).name()
        self._fields()
        self.changing.emit(self.color)

    def _hue_moved(self) -> None:
        self.sv.h = self.hue.h
        self.sv.update()
        self._moved()

    def _hex(self) -> None:
        t = self.hex.text().strip()
        t = t if t.startswith("#") else "#" + t
        if len(t) == 7 and QColor(t).isValid():
            self.hex.setStyleSheet("")
            self.hex.clearFocus()
            self._set(t, commit=True)
        else:
            self.hex.setStyleSheet(f"border: 2px solid {self.palette_.error};")
            self.hex.setToolTip("Use seis dígitos hexadecimais, por exemplo #A98BFF")


def open_color_popup(anchor: QWidget, color: str, recent: list[str], palette: Palette,
                     at: QPoint | None = None) -> ColorPopup:
    """Abre a janelinha de cor logo abaixo de ``anchor`` (ou em ``at``, na tela), sem sair do monitor."""
    pop = ColorPopup(anchor.window(), color, recent, palette)
    pop.setAttribute(Qt.WA_DeleteOnClose, True)
    pop.adjustSize()
    pos = at or anchor.mapToGlobal(QPoint(0, anchor.height() + 6))
    screen = anchor.screen().availableGeometry()
    if pos.y() + pop.height() > screen.bottom():
        pos = QPoint(pos.x(), pos.y() - pop.height() - 6) if at else anchor.mapToGlobal(QPoint(0, -pop.height() - 6))
    pos.setX(max(screen.left() + 8, min(pos.x(), screen.right() - pop.width() - 8)))
    pos.setY(max(screen.top() + 8, pos.y()))
    pop.move(pos)
    pop.show()
    pop.sv.setFocus()
    return pop


def pick_color(win, anchor: QWidget, color: str, picked: Callable[[str], None], at: QPoint | None = None) -> ColorPopup:
    """Escolha de cor com o seletor do app: ``picked`` recebe cada cor confirmada (soltar o mouse, predefinida, HEX)."""
    pop = open_color_popup(anchor, color, win.prefs.recent_colors, win.palette, at)
    pop.committed.connect(lambda c: (win.remember_color(c), picked(c)))
    return pop


class ColorButton(SoftButton):
    """Amostra de cor; abre a janelinha de cor ao clicar."""

    changing = Signal(str)
    committed = Signal(str)

    def __init__(self, color: str, name: str, recent_provider: Callable[[], list[str]], palette_provider,
                 keep_color_when_disabled: bool = False) -> None:
        super().__init__()
        self.name = name
        self.recent = recent_provider
        self.pal = palette_provider
        # leitura (ex.: paleta gravada no teclado): com o editor travado a amostra continua colorida, não cinza
        self._keep_color = keep_color_when_disabled
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(34)
        self.clicked.connect(self._open)
        self.set_color(color)

    def set_color(self, color: str, mixed: bool = False) -> None:
        self.color = QColor(color).name()
        p = self.pal()
        text = "Várias" if mixed else self.color.upper()
        self.setText(f"   {text}")
        self.setAccessibleName(f"{self.name}: {text}")
        pm = QPixmap(36, 36)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        g = QPainter(pm)
        g.setRenderHint(QPainter.Antialiasing)
        g.setPen(QPen(QColor(p.line), 1))
        g.setBrush(QColor(self.color) if not mixed else QColor(p.faint))
        g.drawRoundedRect(QRectF(0.5, 0.5, 17, 17), 5, 5)
        g.end()
        icon = QIcon(pm)
        if self._keep_color:
            icon.addPixmap(pm, QIcon.Disabled)  # sem isto o Qt desenha o ícone desativado em cinza
        self.setIcon(icon)
        self.setIconSize(QSize(18, 18))

    def _open(self) -> None:
        pop = open_color_popup(self, self.color, self.recent(), self.pal())
        pop.changing.connect(lambda c: (self.set_color(c), self.changing.emit(c)))
        pop.committed.connect(lambda c: (self.set_color(c), self.committed.emit(c)))


# ============================================================ teclas (pintar)
def readable_on(c: QColor) -> QColor:
    return QColor("#111118") if 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() > 150 else QColor("#f5f4fb")


class KeyMap(QWidget, ThemedWidget):
    """Teclas na grade que o OpenRGB informa, sempre quadradas; no modo Personalizado dá para pintar."""

    painted = Signal(int)
    MAX_CELL = 40.0
    MIN_CELL = 14.0

    def __init__(self, zone: Zone) -> None:
        super().__init__()
        self.zone = zone
        self.colors: list[RGB | None] = []
        self.paint_enabled = False
        self.drag_paint = True  # arrastar pinta várias teclas (o seletor de teclas desliga isso)
        self._hover = -1
        self.setMouseTracking(True)
        sp = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def _dims(self) -> tuple[int, int]:
        return self.zone.matrix if self.zone.matrix else (1, max(1, self.zone.led_count))

    def _cell(self, w: float | None = None) -> float:
        _rows, cols = self._dims()
        w = self.width() if w is None else w
        return max(self.MIN_CELL, min(self.MAX_CELL, (w - 2) / cols))

    # -- desenho físico (teclas com largura real: Enter alto, Espaço largo...) --------------------
    def _units(self) -> tuple[float, float] | None:
        g = [x for x in (self.zone.geometry or []) if x]
        return (max(x + w for x, _y, w, _h in g), max(y + h for _x, y, _w, h in g)) if g else None

    def _unit(self, w: float | None = None) -> float:
        uw, _uh = self._units()
        w = self.width() if w is None else w
        return max(12.0, min(48.0, (w - 4) / uw))

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        if self._units():
            return int(self._units()[1] * self._unit(w)) + 4
        rows, _cols = self._dims()
        return int(rows * self._cell(w)) + 4

    def sizeHint(self) -> QSize:  # noqa: N802
        if self._units():
            uw, uh = self._units()
            return QSize(int(uw * 48) + 4, int(uh * 48) + 4)
        rows, cols = self._dims()
        return QSize(int(cols * self.MAX_CELL) + 2, int(rows * self.MAX_CELL) + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        rows, cols = self._dims()
        return QSize(int(cols * self.MIN_CELL) + 2, int(rows * self.MIN_CELL) + 4)

    def _cells(self):
        if self._units():
            uw, _uh = self._units()
            u = self._unit()
            x0 = (self.width() - uw * u) / 2
            for i, g in enumerate(self.zone.geometry):
                if g:
                    x, y, w, h = g
                    yield i, QRectF(x0 + x * u + 2, 2 + y * u + 2, w * u - 4, h * u - 4)
            return
        rows, cols = self._dims()
        s = self._cell()
        x0 = (self.width() - cols * s) / 2  # centralizado: o teclado não estica
        for i in range(self.zone.led_count):
            r, c = divmod(i, cols)
            yield i, QRectF(x0 + c * s + 2, 2 + r * s + 2, s - 4, s - 4)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        labels = self.zone.labels
        s = self._unit() if self._units() else self._cell()
        f = QFont(self.font())
        f.setPixelSize(max(7, int(s * 0.25)))
        g.setFont(f)
        radius = max(3.0, s * 0.16)
        for i, rect in self._cells():
            if self._empty(i):
                continue
            c = self.colors[i] if i < len(self.colors) else None
            lit = c is not None and c.r + c.g + c.b > 12
            base = QColor(c.r, c.g, c.b) if lit else QColor(p.raised)
            if lit:  # halo suave em volta da tecla acesa
                halo = QColor(base)
                halo.setAlpha(70)
                g.setPen(Qt.NoPen)
                g.setBrush(halo)
                g.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), radius + 2, radius + 2)
            grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            grad.setColorAt(0, base.lighter(118))
            grad.setColorAt(1, base.darker(106))
            edge = QColor(p.accent) if i == self._hover and self.paint_enabled else (
                base.lighter(135) if lit else QColor(p.line))
            if not lit and i != self._hover:
                edge.setAlphaF(0.6)
            g.setPen(QPen(edge, 1))
            g.setBrush(grad)
            g.drawRoundedRect(rect, radius, radius)
            if labels and i < len(labels) and rect.width() > 16:
                g.setPen(readable_on(base) if lit else QColor(p.muted))
                g.drawText(rect, Qt.AlignCenter, labels[i])
        if self._units():  # peças sem LED do desenho (ex.: o knob do Ucal Pro)
            uw, _uh = self._units()
            u = self._unit()
            x0 = (self.width() - uw * u) / 2
            for x, y, w, h in getattr(self.zone, "knobs", []):
                r = QRectF(x0 + x * u + 2 + w * u * 0.08, 4 + y * u + h * u * 0.04, w * u * 0.84 - 4, h * u * 0.84 - 4)
                g.setPen(QPen(QColor(p.line), 1))
                g.setBrush(QColor(p.raised).darker(130))
                g.drawEllipse(r)
                g.setPen(QPen(QColor(p.muted), 2))
                c = r.center()
                g.drawLine(c, QPointF(c.x(), r.top() + r.height() * 0.22))
        g.end()

    def _empty(self, i: int) -> bool:
        """Célula sem tecla. Com desenho físico vale o nome (a barra de espaço não tem legenda)."""
        if self.zone.geometry:
            return i >= len(self.zone.geometry) or self.zone.geometry[i] is None
        labels = self.zone.labels
        return bool(labels) and i < len(labels) and not labels[i]

    def _hit(self, pos) -> int | None:
        return next((i for i, r in self._cells() if r.contains(pos) and not self._empty(i)), None)

    def _tip(self, i: int | None) -> None:
        keys = self.zone.keys
        self.setToolTip(keys[i] if i is not None and i < len(keys) and keys[i] else "")

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._paint(ev.position())

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        i = self._hit(ev.position())
        if i != self._hover:
            self._hover = -1 if i is None else i
            self._tip(i)
            self.update()
        if ev.buttons() & Qt.LeftButton and self.drag_paint:
            self._paint(ev.position())

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(ev)

    def _paint(self, pos) -> None:
        if self.paint_enabled:
            i = self._hit(pos)
            if i is not None:
                self.painted.emit(i)


# ============================================================ barra de título
class BrandMark(QWidget):
    def __init__(self, size: int = 18) -> None:
        super().__init__()
        self.setFixedSize(size, int(size * 1.12))

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        poly = QPolygonF([QPointF(x * w, y * h) for x, y in ((0.5, 0.05), (1, 0.5), (0.5, 0.95), (0, 0.5))])
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0, QColor("#5fe1ff"))
        grad.setColorAt(1, QColor("#2b7fff"))
        g.setPen(Qt.NoPen)
        g.setBrush(grad)
        g.drawPolygon(poly)
        g.end()


class BellButton(QPushButton, ThemedWidget):
    """Sino das notificações; ganha um ponto quando há atualização."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("titleBtn")
        self.setFixedSize(48, 48)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.has_news = False
        self.setAccessibleName("Notificações")

    def set_news(self, on: bool) -> None:
        self.has_news = on
        self.setToolTip("Atualização disponível" if on else "Notificações")
        self.setAccessibleName("Notificações: atualização disponível" if on else "Notificações")
        self.update()

    def paintEvent(self, ev) -> None:
        super().paintEvent(ev)
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        s = 22
        x, y = (self.width() - s) // 2, (self.height() - s) // 2
        g.drawPixmap(x, y, icon_pixmap("bell", p.text, s))
        if self.has_news:
            g.setPen(QPen(QColor(p.bg), 2))
            g.setBrush(QColor(p.amber))
            g.drawEllipse(QPointF(x + s - 3, y + 4), 4.5, 4.5)
        g.end()


class Brand(QWidget, ThemedWidget):
    """Emblema + "SYNTRA STUDIO", com as cores do tema (a barra de título é transparente)."""

    def __init__(self) -> None:
        super().__init__()
        path = Path(__file__).resolve().parent.parent / "assets" / "emblem.png"
        self.emblem = QPixmap(str(path))
        self.setAccessibleName("Syntra Studio")
        self.setFixedSize(262, 48)

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.emblem.isNull():
            g.drawPixmap(QRectF(0, 2, 44, 44), self.emblem, QRectF(self.emblem.rect()))
        f = QFont(self.font())
        f.setPixelSize(22)
        f.setWeight(QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, .4)
        g.setFont(f)
        g.setPen(QColor(p.text))
        g.drawText(QRectF(56, 0, 200, 48), Qt.AlignVCenter | Qt.AlignLeft, "SYNTRA")
        x = 56 + g.fontMetrics().horizontalAdvance("SYNTRA ")
        grad = QLinearGradient(x, 0, x + 100, 0)
        grad.setColorAt(0, QColor(p.accent if p.flat else "#8E6BFF"))
        grad.setColorAt(1, QColor(p.amber if p.flat else "#C45CFF"))
        g.setPen(QPen(QBrush(grad), 1))
        g.drawText(QRectF(x, 0, 130, 48), Qt.AlignVCenter | Qt.AlignLeft, "STUDIO")
        g.end()


class ProfileButton(QPushButton, ThemedWidget):
    """"Perfil: …" da barra de título, com ícone de pessoa e a seta do menu."""

    def __init__(self) -> None:
        super().__init__("Perfil: nenhum")
        self.setObjectName("profileBtn")
        self.setFixedSize(244, 44)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setToolTip("Aplicar ou salvar um perfil")

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        glass.panel(g, r, p, 12, selected=self.underMouse() or self.hasFocus())
        g.drawPixmap(QPointF(16, r.center().y() - 10), icon_pixmap("user", p.text, 20))
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        g.setFont(f)
        g.setPen(QColor(p.text))
        text = g.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width() - 86)
        g.drawText(QRectF(48, 0, self.width() - 84, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        g.drawPixmap(QPointF(self.width() - 32, r.center().y() - 9), icon_pixmap("down", p.text, 18))
        g.end()


TITLE_H = 76  # altura da barra de título


class TitleBar(QWidget, ThemedWidget):
    """Barra de título própria (transparente): arrastar move a janela, duplo clique maximiza."""

    def __init__(self, window: QWidget) -> None:
        super().__init__()
        self.setObjectName("titleBar")
        self.win = window
        self.setFixedHeight(TITLE_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(28, 0, 8, 0)
        lay.setSpacing(4)
        lay.addWidget(Brand())
        lay.addSpacing(24)
        box = QWidget()  # avisos (Razer Synapse aberto, driver faltando...) ficam aqui no cabeçalho
        box.setObjectName("clear")
        # SEM WA_TransparentForMouseEvents: ele vale também para os filhos e os botões dos avisos (Fechar Synapse...)
        # deixavam de receber o clique. O espaço vazio ainda arrasta a janela: o evento sobe para a barra de título.
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.notices = QHBoxLayout(box)
        self.notices.setContentsMargins(0, 0, 0, 0)
        self.notices.setSpacing(8)
        lay.addWidget(box, 1)
        self.profile_btn = ProfileButton()
        self.theme_btn = QPushButton()
        self.bell = BellButton()
        self.min_btn = QPushButton()
        self.max_btn = QPushButton()
        self.close_btn = QPushButton()
        for b, tip in ((self.theme_btn, "Tema claro ou escuro"), (self.min_btn, "Minimizar"),
                       (self.max_btn, "Maximizar"), (self.close_btn, "Fechar para a bandeja")):
            b.setObjectName("closeBtn" if b is self.close_btn else "titleBtn")
            b.setFixedSize(48, 48)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.TabFocus)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setIconSize(QSize(22, 22) if b is self.theme_btn else QSize(18, 18))
        lay.addWidget(self.profile_btn)
        lay.addSpacing(18)
        lay.addWidget(self.theme_btn)
        lay.addWidget(self.bell)
        lay.addSpacing(8)
        sep = QFrame()
        sep.setFixedSize(1, 28)
        sep.setStyleSheet("background: rgba(130,140,220,90);")
        lay.addWidget(sep)
        lay.addSpacing(8)
        lay.addWidget(self.min_btn)
        lay.addWidget(self.max_btn)
        lay.addWidget(self.close_btn)
        self.min_btn.clicked.connect(window.showMinimized)
        self.max_btn.clicked.connect(self.toggle_max)
        self.close_btn.clicked.connect(window.close)

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)  # a linha que separa o cabeçalho do resto
        p = self.palette_
        line = QColor(p.line) if p.flat else QColor(130, 140, 220, 90)
        g.fillRect(0, self.height() - 1, self.width(), 1, line)

    def set_theme(self, p: Palette) -> None:
        super().set_theme(p)
        icon, theme = {"black": ("moon", "DARK"), "light": ("sun", "LIGHT")}.get(p.name, ("syntra", "SYNTRA"))
        self.theme_btn.setIcon(make_icon(icon, p.accent if icon == "syntra" else p.text, 22))
        self.theme_btn.setToolTip(f"Tema {theme} (clique para trocar)")
        self.min_btn.setIcon(make_icon("min", p.text, 18, 1.4))
        self.close_btn.setIcon(make_icon("close", p.text, 18, 1.4))
        self.update_max()
        self.bell.set_theme(p)

    def update_max(self) -> None:
        p = self.palette_
        maxed = self.win.isMaximized()
        self.max_btn.setIcon(make_icon("restore" if maxed else "max", p.text, 18, 1.4))
        self.max_btn.setToolTip("Restaurar" if maxed else "Maximizar")

    def toggle_max(self) -> None:
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.LeftButton and self.win.windowHandle():
            self.win.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.LeftButton:
            self.toggle_max()


# ================================================== envio com limitação
class Throttle:
    """No máximo uma chamada a cada ``interval_ms`` por chave; o último valor sempre é enviado."""

    def __init__(self, parent, interval_ms: int = 70) -> None:
        self.parent = parent
        self.interval = interval_ms
        self._timers: dict[str, QTimer] = {}
        self._pending: dict[str, Callable[[], None]] = {}

    def call(self, key: str, fn: Callable[[], None]) -> None:
        t = self._timers.get(key)
        if t is None:
            t = QTimer(self.parent, singleShot=True, interval=self.interval)
            t.timeout.connect(lambda k=key: self._fire(k))
            self._timers[key] = t
        if t.isActive():
            self._pending[key] = fn
            return
        fn()
        t.start()

    def flush(self, key: str, fn: Callable[[], None]) -> None:
        self._pending.pop(key, None)
        fn()
        t = self._timers.get(key)
        if t:
            t.start()

    def _fire(self, key: str) -> None:
        fn = self._pending.pop(key, None)
        if fn:
            fn()
            self._timers[key].start()



# =================================================================== FUTURISM
def chamfer_path(r: QRectF, cut: float) -> QPainterPath:
    """Retângulo com dois cantos cortados (superior esquerdo e inferior direito)."""
    p = QPainterPath()
    p.moveTo(r.left() + cut, r.top())
    p.lineTo(r.right(), r.top())
    p.lineTo(r.right(), r.bottom() - cut)
    p.lineTo(r.right() - cut, r.bottom())
    p.lineTo(r.left(), r.bottom())
    p.lineTo(r.left(), r.top() + cut)
    p.closeSubpath()
    return p


class HudBackdrop(QWidget, ThemedWidget):
    """Fundo da janela (``glass.backdrop``), guardado pronto: só é redesenhado quando muda o tamanho ou o tema."""

    _cache: QPixmap | None = None
    _key: tuple | None = None

    def set_theme(self, p: Palette) -> None:
        self._cache = None
        super().set_theme(p)

    def paintEvent(self, _ev) -> None:
        key = (self.width(), self.height(), self.palette_.name, self.devicePixelRatioF())
        if self._cache is None or key != self._key:
            self._key = key
            self._cache = glass.backdrop(self.width(), self.height(), self.palette_, self.devicePixelRatioF())
        g = QPainter(self)
        g.drawPixmap(0, 0, self._cache)
        g.end()


class Section(QFrame, ThemedWidget):
    """Painel de vidro (translúcido, borda em degradê)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("chamfer")
        self.setAttribute(Qt.WA_StyledBackground, False)

    def paintEvent(self, _ev) -> None:
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        glass.panel(g, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.palette_, 18)
        g.end()


class DeviceTile(QAbstractButton, ThemedWidget):
    """Aparelho na faixa de Dispositivos: miniatura e nome, numa linha baixa."""

    HEIGHT = 50
    THUMB = QSize(42, 34)

    def __init__(self, key: str, text: str, icon: str) -> None:
        super().__init__()
        self.key = key
        self.icon_name = icon
        self.photo = None  # função que devolve a foto do aparelho, quando houver
        self.colors: list[RGB] = []
        self.subtitle = ""
        self.battery: tuple[int, bool, bool] | None = None     # ver ``paint_battery``
        self._thumb: tuple[tuple, QPixmap] | None = None
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setText(text)
        self.setAccessibleName(text)
        self.err = QLabel(self)  # guarda o erro do aparelho; na faixa ele vira o ponto vermelho
        self.err.hide()

    def _font(self) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)  # peso fixo: o chip não muda de largura ao ser escolhido
        return f

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self._font())
        extra = fm.horizontalAdvance(self.subtitle) + 10 if self.subtitle else 0
        if self.battery:
            extra += BATTERY_W + 8
        return QSize(self.THUMB.width() + 36 + extra + min(230, fm.horizontalAdvance(self.text()) + 4), self.HEIGHT)

    def set_text(self, text: str) -> None:
        self.setText(text)
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.updateGeometry()
        self.update()

    def set_colors(self, colors: list[RGB]) -> None:
        if colors != self.colors:
            self.colors = colors
            if self.photo is None or self.photo() is None:  # a foto não muda com a luz; o desenho aceso, sim
                self.update(0, 0, self.THUMB.width() + 16, self.height())

    def set_subtitle(self, text: str) -> None:
        if text != self.subtitle:
            self.subtitle = text
            self.updateGeometry()
            self.update()

    def _paint_thumb(self, g: QPainter, area: QRectF) -> None:
        img = self.photo() if self.photo else None
        if img is None:
            if self.icon_name == "all":
                art.draw_ring(g, area, self.colors)
            else:
                art.draw_device(g, area, self.icon_name, self.colors)
            return
        dpr = self.devicePixelRatioF()
        key = (img.cacheKey(), dpr)
        if self._thumb is None or self._thumb[0] != key:
            pm = QPixmap.fromImage(img.scaled(self.THUMB * dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            pm.setDevicePixelRatio(dpr)
            self._thumb = (key, pm)
        pm = self._thumb[1]
        size = pm.deviceIndependentSize()
        g.drawPixmap(QPointF(area.center().x() - size.width() / 2, area.center().y() - size.height() / 2), pm)

    def paintEvent(self, _ev) -> None:
        p, on = self.palette_, self.isChecked()
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g.setPen(QPen(QColor(p.accent if on or self.underMouse() else p.line), 1.4 if on else 1))
        g.setBrush(QColor(p.raised if on else p.surface))
        g.drawRoundedRect(r, 11, 11)
        self._paint_thumb(g, QRectF(QPointF(8, (self.height() - self.THUMB.height()) / 2), QSizeF(self.THUMB)))
        g.setFont(self._font())
        fm = g.fontMetrics()
        x = self.THUMB.width() + 18
        note = fm.horizontalAdvance(self.subtitle) + 10 if self.subtitle else 0
        pile = BATTERY_W + 8 if self.battery else 0
        text = fm.elidedText(self.text(), Qt.ElideRight, int(r.right() - x - 14 - note - pile))
        g.setPen(QColor(p.text))
        g.drawText(QRectF(x, 0, r.right() - x, self.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        if note:
            g.setPen(QColor(p.muted))
            g.drawText(QRectF(r.right() - note - pile - 4, 0, note, self.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       self.subtitle)
        if self.battery:   # na linha baixa da faixa o selo entra ao lado do nome, sem cobrir a miniatura
            paint_battery(g, p, QRectF(r.right() - BATTERY_W - 17, (self.height() - 18) / 2 - 7, BATTERY_W, 18),
                          self.battery)
        if self.err.text():
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(p.error))
            g.drawEllipse(QPointF(r.right() - 9, r.top() + 9), 4, 4)
        if self.hasFocus():
            g.setPen(QPen(QColor(p.accent), 1.5, Qt.DashLine))
            g.setBrush(Qt.NoBrush)
            g.drawRoundedRect(r.adjusted(3, 3, -3, -3), 8, 8)
        g.end()

    def enterEvent(self, ev) -> None:
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:
        self.update()
        super().leaveEvent(ev)


BATTERY_W = 58  # largura do selo de bateria


def paint_battery(g: QPainter, p: Palette, r: QRectF, battery: tuple) -> None:
    """Selo pequeno no canto esquerdo do card: pilha e porcentagem; cinza quando a leitura é velha."""
    level, charging, stale = battery
    g.save()
    x, y = r.left() + 7, r.top() + 7
    g.setPen(Qt.NoPen)
    g.setBrush(QColor(0, 0, 0, 130))                        # legível por cima da foto
    g.drawRoundedRect(QRectF(x, y, 58, 18), 9, 9)
    body = QRectF(x + 7, y + 4.5, 18, 9)
    g.setPen(QPen(QColor("#b9bfd6"), 1.1))
    g.setBrush(Qt.NoBrush)
    g.drawRoundedRect(body, 2.5, 2.5)
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#b9bfd6"))
    g.drawRect(QRectF(body.right() + 1.2, y + 7, 1.8, 4))
    color = "#8b90a8" if stale else p.ok if charging or level > 50 else "#ffb020" if level > 20 else "#ff4d5e"
    g.setBrush(QColor(color))
    g.drawRoundedRect(QRectF(body.left() + 1.8, body.top() + 1.8, max(1.5, 14.4 * level / 100), 5.4), 1, 1)
    font = g.font()
    font.setPixelSize(11)
    font.setBold(True)
    g.setFont(font)
    g.setPen(QColor("#b9bfd6" if stale else "#ffffff"))
    g.drawText(QRectF(x + 30, y, 28, 18), Qt.AlignVCenter | Qt.AlignLeft, f"{level}%")
    g.restore()
class DeviceHead(QWidget):
    """A linha de identificação de um aparelho: nome, estado e as ações à direita."""

    def __init__(self, name: QWidget, pill: QWidget | None = None, actions: list[QWidget] = ()) -> None:
        super().__init__()
        self.setObjectName("clear")
        row = self._row = QBoxLayout(QBoxLayout.LeftToRight, self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        left = QWidget()
        left.setObjectName("clear")
        flow = FlowLayout(10)  # em janela estreita o estado desce para baixo do nome
        left.setLayout(flow)
        flow.addWidget(name)
        if pill is not None:
            holder = QWidget()  # a folga de cima centraliza o estado na altura do nome
            holder.setObjectName("clear")
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 6, 0, 2)
            hl.addWidget(pill)
            flow.addWidget(holder)
        name.setMinimumHeight(34)
        row.addWidget(left, 1)
        self._name, self._actions = name, list(actions)
        buttons = QWidget()
        buttons.setObjectName("clear")
        bl = QHBoxLayout(buttons)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        for w in actions:
            bl.addWidget(w, 0, Qt.AlignTop)
        row.addWidget(buttons, 0, Qt.AlignTop | Qt.AlignRight)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        """Sem largura para o nome e os botões na mesma linha, os botões descem (nada é cortado)."""
        need = self._name.sizeHint().width() + sum(w.sizeHint().width() + 8 for w in self._actions)
        wanted = QBoxLayout.TopToBottom if ev.size().width() < need else QBoxLayout.LeftToRight
        if self._row.direction() != wanted:
            self._row.setDirection(wanted)
        super().resizeEvent(ev)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        widest = max([sum(w.sizeHint().width() + 8 for w in self._actions), 200])
        return QSize(widest, super().minimumSizeHint().height())


def state_pill(text: str, tone: str = "warn") -> QLabel:
    pill = label(text, "syncPill")
    pill.setProperty("tone", tone)
    return pill


def paint_device_card(widget, g: QPainter, r: QRectF, p: Palette, name: str, icon: str, img, colors: list,
                      selected: bool, note: str = "") -> None:
    """O card de um aparelho, usado no Início e em Dispositivos."""
    glass.panel(g, r, p, 14, selected=selected)
    area = QRectF(r.left() + 14, r.top() + 10, r.width() - 28, 94)
    if img is not None:
        art.draw_photo(g, area, img, colors)
    elif icon == "all":
        art.draw_ring(g, area, colors)
    else:
        art.draw_device(g, area, icon, colors)
    if getattr(widget, "battery", None) is not None:
        paint_battery(g, p, r, widget.battery)
    font = QFont(widget.font())
    font.setPixelSize(13)
    font.setWeight(QFont.DemiBold)
    g.setFont(font)
    text = g.fontMetrics().elidedText(name, Qt.ElideRight, int(r.width() - 52))
    width = g.fontMetrics().horizontalAdvance(text) + 26
    x = r.center().x() - width / 2
    g.drawPixmap(QPointF(x, r.top() + 116), icon_pixmap(icon, p.text, 18))
    g.setPen(QColor(p.text))
    g.drawText(QRectF(x + 26, r.top() + 114, width, 22), Qt.AlignVCenter | Qt.AlignLeft, text)
    if note:
        font.setPixelSize(11)
        font.setWeight(QFont.Normal)
        g.setFont(font)
        g.setPen(QColor(p.muted))
        g.drawText(QRectF(r.left(), r.bottom() - 23, r.width(), 18), Qt.AlignCenter, note)
    else:
        paint_light(g, QRectF(r.left() + 22, r.bottom() - 15, r.width() - 44, 4), colors, p)


def update_card_light(card) -> None:
    """Cores novas: com foto só a faixa de luz muda, então redesenha só ela (o desenho aceso muda inteiro)."""
    if card.photo is not None and card.photo() is not None:
        card.update(0, card.height() - 24, card.width(), 18)
    else:
        card.update()


def paint_light(g: QPainter, r: QRectF, colors: list[RGB], p: Palette) -> None:
    """A faixa de luz (cores na ordem dos LEDs): trilho de vidro, halo suave, reflexo e segmentos de LED.

    Apagado vira só o trilho. O halo escapa até ``r.height()`` para cima e para baixo da barra."""
    radius = r.height() / 2
    big = r.height() >= 8
    g.setPen(Qt.NoPen)
    track = QColor(p.line)
    track.setAlpha(150)
    g.setBrush(track)
    g.drawRoundedRect(r, radius, radius)
    if not any(c.r + c.g + c.b > 12 for c in colors):
        return
    sample = colors[::max(1, len(colors) // 48)]

    def ramp(alpha: int | None) -> QLinearGradient:
        gr = QLinearGradient(r.topLeft(), r.topRight())
        for k, c in enumerate(sample):
            lit = c.r + c.g + c.b > 12
            q = QColor(c.r, c.g, c.b) if lit else (QColor(p.line) if alpha is None else QColor(0, 0, 0))
            if alpha is not None:
                q.setAlpha(alpha if lit else 0)
            gr.setColorAt(k / max(1, len(sample) - 1), q)
        if len(sample) == 1:
            gr.setColorAt(1, gr.stops()[0][1])
        return gr

    if big:
        g.setBrush(ramp(30))
        for grow in (r.height() * .75, r.height() * .4):
            g.drawRoundedRect(r.adjusted(-grow * .4, -grow, grow * .4, grow), radius + grow, radius + grow)
    g.setBrush(ramp(None))
    g.drawRoundedRect(r, radius, radius)
    gloss = QLinearGradient(r.topLeft(), r.bottomLeft())
    gloss.setColorAt(0, QColor(255, 255, 255, 95))
    gloss.setColorAt(.5, QColor(255, 255, 255, 10))
    gloss.setColorAt(1, QColor(0, 0, 0, 55))
    g.setBrush(gloss)
    g.drawRoundedRect(r, radius, radius)
    if big:  # divisões finas, como LEDs separados
        g.setPen(QPen(QColor(0, 0, 0, 38), 1))
        step = max(7.0, r.height() * 1.1)
        x = r.left() + step
        while x < r.right() - 2:
            g.drawLine(QPointF(x, r.top() + 1), QPointF(x, r.bottom() - 1))
            x += step
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(QColor(255, 255, 255, 50), 1))
        g.drawRoundedRect(r, radius, radius)
