"""Desenhos dos aparelhos (QPainter), acesos com as cores que cada um está mostrando agora.

São ilustrações genéricas por tipo, usadas quando o aparelho não tem foto (``device_photos.py``).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from ..color import RGB

UNLIT = QColor(104, 112, 160)


def screen_color(r: int, g: int, b: int) -> QColor:
    """A cor como aparece nos desenhos. O LED a 20% brilha bem na sala; o mesmo valor na tela some no fundo, então o
    desenho clareia sem mudar o tom. Só a tela: o que vai para o aparelho não passa por aqui."""
    top = max(r, g, b)
    if not top:
        return QColor(0, 0, 0)
    k = (.55 * 255 + .45 * top) / top
    return QColor(min(255, round(r * k)), min(255, round(g * k)), min(255, round(b * k)))


def sample(colors: list[RGB], n: int) -> list[QColor]:
    """``n`` cores espalhadas pelos LEDs do aparelho; apagado vira um cinza azulado."""
    if not colors or not any(c.r + c.g + c.b > 12 for c in colors):
        return [QColor(UNLIT) for _ in range(n)]
    out = []
    for i in range(n):
        c = colors[min(len(colors) - 1, i * len(colors) // n)]
        out.append(screen_color(c.r, c.g, c.b) if c.r + c.g + c.b > 12 else QColor(UNLIT))
    return out


def _a(color: QColor, alpha: float) -> QColor:
    c = QColor(color)
    c.setAlphaF(alpha)
    return c


def _fit(r: QRectF, ratio: float) -> QRectF:
    """O maior retângulo de proporção ``ratio`` centrado em ``r``."""
    w, h = r.width(), r.height()
    if w / h > ratio:
        w = h * ratio
    else:
        h = w / ratio
    return QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)


def _body(r: QRectF) -> QLinearGradient:
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, QColor("#2C2E52"))
    g.setColorAt(.5, QColor("#181A34"))
    g.setColorAt(1, QColor("#0D0E20"))
    return g


def _row(colors: list[QColor], x0: float, x1: float) -> QLinearGradient:
    g = QLinearGradient(x0, 0, x1, 0)
    for i, c in enumerate(colors):
        g.setColorAt(i / max(1, len(colors) - 1), c)
    return g


def _halo(g: QPainter, center: QPointF, rx: float, ry: float, color: QColor, alpha: float = .38) -> None:
    g.save()
    g.translate(center)
    g.scale(1.0, ry / max(1.0, rx))
    grad = QRadialGradient(QPointF(0, 0), rx)
    grad.setColorAt(0, _a(color, alpha))
    grad.setColorAt(1, _a(color, 0))
    g.setPen(Qt.NoPen)
    g.setBrush(grad)
    g.drawEllipse(QPointF(0, 0), rx, rx)
    g.restore()


def _outline(g: QPainter, shape, fill, edge: str = "#4A4F86") -> None:
    g.setPen(QPen(QColor(edge), 1.2))
    g.setBrush(fill)
    if isinstance(shape, QPainterPath):
        g.drawPath(shape)
    else:
        g.drawRoundedRect(shape, min(10, shape.height() / 4), min(10, shape.height() / 4))


def _keyboard(g, r, colors):
    r = _fit(r, 2.7)
    cols = 15
    c = sample(colors, cols)
    _halo(g, QPointF(r.center().x(), r.bottom()), r.width() * .55, r.height() * .35, c[cols // 2])
    _outline(g, r, _body(r))
    pad = r.height() * .09
    inner = r.adjusted(pad, pad, -pad, -pad)
    rows = 5
    ch = inner.height() / rows
    cw = inner.width() / cols
    g.setPen(Qt.NoPen)
    for row in range(rows):
        x = 0
        while x < cols:
            span = 6 if row == rows - 1 and x == 4 else 1
            key = QRectF(inner.left() + x * cw + 1, inner.top() + row * ch + 1, cw * span - 2, ch - 2)
            col = c[min(cols - 1, x + span // 2)]
            g.setBrush(_a(col, .85))
            g.drawRoundedRect(key.adjusted(-.4, .6, .4, .6), 2.5, 2.5)
            g.setBrush(QColor("#15172E"))
            g.drawRoundedRect(key.adjusted(.5, 0, -.5, -1.4), 2, 2)
            g.setBrush(_a(col, .9))
            g.drawRect(QRectF(key.center().x() - 1.5, key.top() + key.height() * .28, 3, 2))
            x += span


def _mouse(g, r, colors):
    r = _fit(r, .62)
    c = sample(colors, 4)
    _halo(g, QPointF(r.center().x(), r.bottom() - r.height() * .12), r.width() * .95, r.height() * .3, c[1])
    w, h, x, y = r.width(), r.height(), r.left(), r.top()
    body = QPainterPath(QPointF(x + w * .5, y))
    body.cubicTo(x + w * .86, y, x + w * .93, y + h * .22, x + w * .92, y + h * .42)
    body.cubicTo(x + w, y + h * .82, x + w * .82, y + h, x + w * .5, y + h)
    body.cubicTo(x + w * .18, y + h, x, y + h * .82, x + w * .08, y + h * .42)
    body.cubicTo(x + w * .07, y + h * .22, x + w * .14, y, x + w * .5, y)
    _outline(g, body, _body(r))
    g.setBrush(Qt.NoBrush)
    g.setPen(QPen(QBrush(_row(c, x, x + w)), 3, Qt.SolidLine, Qt.RoundCap))
    glow = QPainterPath(QPointF(x + w * .12, y + h * .7))
    glow.cubicTo(x + w * .22, y + h * 1.0, x + w * .78, y + h * 1.0, x + w * .88, y + h * .7)
    g.drawPath(glow)
    g.setPen(QPen(QColor("#555A92"), 1.2))
    g.drawLine(QPointF(x + w * .5, y + 2), QPointF(x + w * .5, y + h * .4))
    g.setPen(Qt.NoPen)
    g.setBrush(c[0])
    g.drawRoundedRect(QRectF(x + w * .45, y + h * .12, w * .1, h * .17), 3, 3)
    _halo(g, QPointF(x + w * .5, y + h * .68), w * .2, w * .2, c[2], .6)
    g.setBrush(c[2])
    g.drawEllipse(QPointF(x + w * .5, y + h * .68), w * .07, w * .07)


def _headset(g, r, colors):
    r = _fit(r, 1.0)
    c = sample(colors, 2)
    w, h, x, y = r.width(), r.height(), r.left(), r.top()
    _halo(g, r.center(), w * .55, h * .5, c[0], .22)
    g.setBrush(Qt.NoBrush)
    band = QRectF(x + w * .12, y + h * .06, w * .76, h * .9)
    g.setPen(QPen(QColor("#262945"), h * .11, Qt.SolidLine, Qt.RoundCap))
    g.drawArc(band, 8 * 16, 164 * 16)
    g.setPen(QPen(QColor("#4A4F86"), 1.2))
    g.drawArc(band.adjusted(-h * .05, -h * .05, h * .05, h * .05), 10 * 16, 160 * 16)
    for i, cx in enumerate((x + w * .2, x + w * .8)):
        cup = QRectF(cx - w * .15, y + h * .45, w * .3, h * .46)
        _outline(g, cup, _body(cup))
        _halo(g, cup.center(), w * .18, h * .24, c[i], .55)
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(c[i], 2.4))
        g.drawEllipse(cup.center(), w * .085, h * .13)


def _fan_wheel(g, center, radius, color, blades=7):
    _halo(g, center, radius * 1.45, radius * 1.45, color, .35)
    g.setPen(QPen(color, max(1.6, radius * .12)))
    g.setBrush(QColor("#0E1024"))
    g.drawEllipse(center, radius, radius)
    g.setPen(Qt.NoPen)
    g.setBrush(_a(color, .35))
    for i in range(blades):
        a = i * math.tau / blades
        blade = QPainterPath(center)
        blade.quadTo(center + QPointF(math.cos(a) * radius * .9, math.sin(a) * radius * .9),
                     center + QPointF(math.cos(a + .75) * radius * .78, math.sin(a + .75) * radius * .78))
        blade.quadTo(center + QPointF(math.cos(a + .6) * radius * .35, math.sin(a + .6) * radius * .35), center)
        g.drawPath(blade)
    g.setBrush(QColor("#24274A"))
    g.drawEllipse(center, radius * .24, radius * .24)


def _case(g, r, colors):
    r = _fit(r, .86)
    c = sample(colors, 5)
    _halo(g, r.center(), r.width() * .75, r.height() * .6, c[2], .2)
    _outline(g, r, _body(r))
    glass = r.adjusted(r.width() * .07, r.height() * .07, -r.width() * .07, -r.height() * .07)
    g.setPen(QPen(QColor("#3A3E70"), 1))
    g.setBrush(QColor(10, 11, 28, 190))
    g.drawRoundedRect(glass, 5, 5)
    rad = min(glass.height() / 7.2, glass.width() / 8)
    for i in range(3):
        _fan_wheel(g, QPointF(glass.right() - rad * 1.5, glass.top() + glass.height() * (.2 + .3 * i)), rad, c[i])
    _fan_wheel(g, QPointF(glass.left() + glass.width() * .28, glass.top() + glass.height() * .24), rad, c[3])
    g.setPen(QPen(QBrush(_row(c, glass.left(), glass.right())), 3, Qt.SolidLine, Qt.RoundCap))
    g.drawLine(QPointF(glass.left() + 6, glass.top() + glass.height() * .58),
               QPointF(glass.left() + glass.width() * .55, glass.top() + glass.height() * .58))
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#2A2D55"))
    g.drawRoundedRect(QRectF(glass.left() + 5, glass.top() + glass.height() * .66, glass.width() * .55,
                             glass.height() * .2), 3, 3)


def _motherboard(g, r, colors):
    r = _fit(r, .95)
    c = sample(colors, 5)
    _halo(g, QPointF(r.right(), r.center().y()), r.width() * .5, r.height() * .55, c[2], .3)
    _outline(g, r, _body(r))
    w, h, x, y = r.width(), r.height(), r.left(), r.top()
    g.setPen(QPen(QColor(110, 118, 190, 70), 1))
    for i in range(5):
        yy = y + h * (.2 + .13 * i)
        g.drawLine(QPointF(x + w * .08, yy), QPointF(x + w * .35, yy))
        g.drawLine(QPointF(x + w * .35, yy), QPointF(x + w * .45, yy + h * .06))
    g.setPen(QPen(QColor("#565B98"), 1))
    g.setBrush(QColor("#242748"))
    g.drawRoundedRect(QRectF(x + w * .36, y + h * .16, w * .3, h * .28), 3, 3)  # soquete
    g.drawRoundedRect(QRectF(x + w * .08, y + h * .06, w * .18, h * .46), 3, 3)  # dissipador
    for i in range(3):
        g.drawRoundedRect(QRectF(x + w * (.72 + .065 * i), y + h * .1, w * .035, h * .5), 1.5, 1.5)
    for i in range(2):
        g.drawRoundedRect(QRectF(x + w * .12, y + h * (.64 + .14 * i), w * .55, h * .06), 2, 2)
    g.drawRoundedRect(QRectF(x + w * .7, y + h * .68, w * .2, h * .22), 4, 4)
    g.setPen(QPen(QBrush(_row(c, x, x + w)), 3, Qt.SolidLine, Qt.RoundCap))
    g.drawLine(QPointF(x + w - 4, y + h * .12), QPointF(x + w - 4, y + h * .88))
    g.drawLine(QPointF(x + w * .72, y + h * .95), QPointF(x + w * .9, y + h * .95))


def _gpu(g, r, colors):
    r = _fit(r, 2.35)
    c = sample(colors, 4)
    _halo(g, QPointF(r.center().x(), r.top() + 4), r.width() * .55, r.height() * .35, c[1], .3)
    _outline(g, r, _body(r))
    rad = r.height() * .31
    for i in range(3):
        _fan_wheel(g, QPointF(r.left() + r.width() * (.18 + .31 * i), r.center().y() + 3), rad, c[i], 9)
    g.setPen(QPen(QBrush(_row(c, r.left(), r.right())), 3.4, Qt.SolidLine, Qt.RoundCap))
    g.drawLine(QPointF(r.left() + r.width() * .1, r.top() + 5), QPointF(r.right() - r.width() * .1, r.top() + 5))


def _ram(g, r, colors):
    r = _fit(r, 1.7)
    c = sample(colors, 8)
    _halo(g, QPointF(r.center().x(), r.top() + r.height() * .2), r.width() * .55, r.height() * .5, c[4], .3)
    for k in range(2):
        stick = QRectF(r.left() + k * r.width() * .08, r.top() + r.height() * (.08 + .46 * k), r.width() * .92,
                       r.height() * .38)
        _outline(g, stick, _body(stick))
        g.setPen(Qt.NoPen)
        g.setBrush(_row(c if k == 0 else c[::-1], stick.left(), stick.right()))
        g.drawRoundedRect(QRectF(stick.left() + 4, stick.top() + 3, stick.width() - 8, stick.height() * .3), 3, 3)
        g.setBrush(QColor("#B9A25A"))
        for i in range(18):
            g.drawRect(QRectF(stick.left() + 8 + i * (stick.width() - 16) / 18, stick.bottom() - 5, 3, 4))


def _strip(g, r, colors):
    r = _fit(r, 2.2)
    n = 14
    c = sample(colors, n)
    path = QPainterPath(QPointF(r.left(), r.center().y() + r.height() * .2))
    path.cubicTo(r.left() + r.width() * .3, r.top() - r.height() * .1, r.left() + r.width() * .65,
                 r.bottom() + r.height() * .15, r.right(), r.center().y() - r.height() * .2)
    g.setBrush(Qt.NoBrush)
    g.setPen(QPen(QColor("#23264A"), r.height() * .2, Qt.SolidLine, Qt.RoundCap))
    g.drawPath(path)
    g.setPen(Qt.NoPen)
    for i in range(n):
        pt = path.pointAtPercent((i + .5) / n)
        _halo(g, pt, r.height() * .22, r.height() * .22, c[i], .55)
        g.setBrush(c[i])
        g.drawEllipse(pt, r.height() * .055, r.height() * .055)


def _hub(g, r, colors):
    """Controladora ARGB: a caixa com as saídas e um cabo aceso em cada uma."""
    r = _fit(r, 1.55)
    n = 8
    c = sample(colors, n)
    w, h, x, y = r.width(), r.height(), r.left(), r.top()
    box = QRectF(x + w * .08, y + h * .06, w * .84, h * .5)
    _halo(g, QPointF(r.center().x(), y + h * .82), w * .55, h * .3, c[n // 2], .28)
    ports = [box.left() + box.width() * (i + .5) / n for i in range(n)]
    for i, px in enumerate(ports):
        end = QPointF(x + w * (i + .5) / n, y + h * .92)
        cable = QPainterPath(QPointF(px, box.bottom()))
        cable.cubicTo(px, box.bottom() + h * .2, end.x(), end.y() - h * .2, end.x(), end.y())
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(_a(c[i], .7), 2.2, Qt.SolidLine, Qt.RoundCap))
        g.drawPath(cable)
        _halo(g, end, w * .055, w * .055, c[i], .65)
        g.setPen(Qt.NoPen)
        g.setBrush(c[i])
        g.drawEllipse(end, w * .022, w * .022)
    _outline(g, box, _body(box))
    g.setPen(Qt.NoPen)
    for i, px in enumerate(ports):
        g.setBrush(QColor("#3A3E70"))
        g.drawRoundedRect(QRectF(px - box.width() * .037, box.bottom() - box.height() * .3, box.width() * .074,
                                 box.height() * .24), 1.5, 1.5)
        g.setBrush(c[i])
        g.drawRect(QRectF(px - box.width() * .025, box.bottom() - box.height() * .42, box.width() * .05, 2.4))
    g.setPen(QPen(QBrush(_row(c, box.left(), box.right())), 3, Qt.SolidLine, Qt.RoundCap))
    g.drawLine(QPointF(box.left() + 12, box.top() + box.height() * .24),
               QPointF(box.right() - 12, box.top() + box.height() * .24))


def _gamepad(g, r, colors):
    r = _fit(r, 1.55)
    c = sample(colors, 3)
    w, h, x, y = r.width(), r.height(), r.left(), r.top()
    _halo(g, r.center(), w * .55, h * .55, c[1], .28)
    body = QPainterPath(QPointF(x + w * .3, y + h * .14))
    body.lineTo(x + w * .7, y + h * .14)
    body.cubicTo(x + w * .98, y + h * .12, x + w * 1.04, y + h * .95, x + w * .86, y + h * .96)
    body.cubicTo(x + w * .74, y + h * .96, x + w * .7, y + h * .66, x + w * .62, y + h * .66)
    body.lineTo(x + w * .38, y + h * .66)
    body.cubicTo(x + w * .3, y + h * .66, x + w * .26, y + h * .96, x + w * .14, y + h * .96)
    body.cubicTo(x - w * .04, y + h * .95, x + w * .02, y + h * .12, x + w * .3, y + h * .14)
    _outline(g, body, _body(r))
    g.setPen(Qt.NoPen)
    g.setBrush(_row(c, x + w * .35, x + w * .65))
    g.drawRoundedRect(QRectF(x + w * .35, y + h * .15, w * .3, h * .07), 3, 3)
    g.setBrush(QColor("#4A4F86"))
    for cx, cy in ((.34, .5), (.66, .5)):
        g.drawEllipse(QPointF(x + w * cx, y + h * cy), w * .065, w * .065)
    g.drawRect(QRectF(x + w * .17, y + h * .34, w * .13, h * .06))
    g.drawRect(QRectF(x + w * .21, y + h * .27, w * .05, h * .2))
    for dx, dy in ((0, -.07), (0, .07), (-.045, 0), (.045, 0)):
        g.drawEllipse(QPointF(x + w * (.77 + dx), y + h * (.37 + dy * 1.1)), w * .022, w * .022)


def _fan(g, r, colors):
    r = _fit(r, 1.0)
    c = sample(colors, 2)
    frame = r.adjusted(1, 1, -1, -1)
    _outline(g, frame, _body(frame))
    _fan_wheel(g, frame.center(), frame.width() * .4, c[0])


def _speaker(g, r, colors):
    r = _fit(r, .7)
    c = sample(colors, 2)
    _halo(g, r.center(), r.width() * .8, r.height() * .55, c[0], .25)
    _outline(g, r, _body(r))
    for cy, k, col in ((.26, .16, c[0]), (.66, .3, c[1])):
        center = QPointF(r.center().x(), r.top() + r.height() * cy)
        g.setPen(QPen(col, 2.4))
        g.setBrush(QColor("#0E1024"))
        g.drawEllipse(center, r.width() * k, r.width() * k)


def _generic(g, r, colors):
    r = _fit(r, 1.35)
    c = sample(colors, 6)
    _halo(g, r.center(), r.width() * .55, r.height() * .55, c[3], .28)
    _outline(g, r, _body(r))
    g.setPen(Qt.NoPen)
    for i in range(6):
        pt = QPointF(r.left() + r.width() * (.16 + .136 * i), r.center().y())
        _halo(g, pt, r.width() * .08, r.width() * .08, c[i], .6)
        g.setBrush(c[i])
        g.drawEllipse(pt, r.width() * .028, r.width() * .028)


_DRAW = {"keyboard": _keyboard, "mouse": _mouse, "headset": _headset, "case": _case, "motherboard": _motherboard,
         "gpu": _gpu, "ram": _ram, "strip": _strip, "controller": _hub, "game": _gamepad, "fan": _fan,
         "pump": _fan, "cooler": _fan, "speaker": _speaker}


def draw_device(g: QPainter, r: QRectF, kind: str, colors: list[RGB]) -> None:
    g.save()
    g.setRenderHint(QPainter.Antialiasing)
    _DRAW.get(kind, _generic)(g, r, colors)
    g.restore()


def draw_photo(g: QPainter, r: QRectF, img: QImage, colors: list[RGB]) -> None:
    """A foto do produto no lugar do desenho (a cor atual aparece na faixa de luz do card)."""
    g.save()
    g.setRenderHint(QPainter.Antialiasing)
    g.setRenderHint(QPainter.SmoothPixmapTransform)
    box = _fit(r, img.width() / max(1, img.height()))
    if img.pixelColor(0, 0).alpha() > 250:  # foto com fundo: cantos arredondados
        clip = QPainterPath()
        clip.addRoundedRect(box, 9, 9)
        g.setClipPath(clip)
    g.drawImage(box, img)
    g.restore()


def draw_ring(g: QPainter, r: QRectF, colors: list[RGB], phase: float | None = None) -> None:
    """Um anel de LEDs com as cores atuais; com ``phase`` (0..1) um rastro de luz dá a volta."""
    g.save()
    g.setRenderHint(QPainter.Antialiasing)
    g.setPen(Qt.NoPen)
    n = 36
    size = min(r.width(), r.height())
    dot = size * .036
    radius = size / 2 - dot - 1
    for i, color in enumerate(sample(colors, n)):
        alpha = 1.0
        if phase is not None:
            alpha = .28 + .72 * (1 - (phase - i / n) % 1.0) ** 2
        angle = math.tau * i / n - math.pi / 2
        g.setBrush(_a(color, alpha))
        g.drawEllipse(QPointF(r.center().x() + radius * math.cos(angle), r.center().y() + radius * math.sin(angle)),
                      dot, dot)
    g.restore()
