"""Desenho animado do Rapoo VT9 PRO: a foto do mouse com os botões como áreas clicáveis (QPainter, sem efeitos do Qt).

As áreas ficam em coordenadas normalizadas (0..1 da foto); o mesmo caminho serve para acertar o clique e para acender.
Frente (foto) e costas ficam lado a lado. As costas (botão DIY) são um **esquema ilustrativo**: o software da Rapoo não traz foto nem posição dela.
Posição dos botões laterais (qual é Avançar e qual é Voltar) é presumida pela foto.

Animação só quando há o que animar: transição de brilho ao passar o mouse/selecionar, pulso do botão selecionado e do indicador
de polling. O temporizador (40 ms) para sozinho quando a janela perde o foco, está minimizada ou o widget some.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
                           QTransform)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import rapoo_model as rm
from .glass import alpha
from .widgets import ThemedWidget

PHOTO = Path(__file__).resolve().parent.parent / "assets" / "devices" / "rapoo-vt9-pro.png"
ASPECT = 451 / 781
NAMES = {k: n for k, n, _f in rm.BUTTONS}

LEFT, RIGHT, MIDDLE, SIDE_FWD, SIDE_BACK, DPI_UP, DPI_DOWN, WHEEL_UP, WHEEL_DOWN, DIY = 0, 1, 2, 7, 8, 5, 6, 11, 12, 13
TOP_ORDER = (LEFT, MIDDLE, RIGHT, WHEEL_UP, WHEEL_DOWN, SIDE_FWD, SIDE_BACK, DPI_UP, DPI_DOWN)
BOTTOM_ORDER = (DIY,)
# botões do Windows (Qt) -> botão do mouse; DPI± e DIY o mouse trata sozinho e nunca chegam ao Windows
QT_TO_KEY = {Qt.LeftButton: LEFT, Qt.RightButton: RIGHT, Qt.MiddleButton: MIDDLE, Qt.BackButton: SIDE_BACK,
             Qt.ForwardButton: SIDE_FWD}


def _smooth(points: list[tuple[float, float]]) -> QPainterPath:
    """Polígono fechado com cantos arredondados (curva quadrática pelos pontos médios)."""
    n = len(points)
    mid = [((points[i][0] + points[(i + 1) % n][0]) / 2, (points[i][1] + points[(i + 1) % n][1]) / 2) for i in range(n)]
    path = QPainterPath()
    path.moveTo(*mid[-1])
    for i in range(n):
        path.quadTo(QPointF(*points[i]), QPointF(*mid[i]))
    path.closeSubpath()
    return path


def _rrect(x: float, y: float, w: float, h: float, r: float = 0.4) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, w, h), r * 100, r * 100, Qt.RelativeSize)
    return path


_LEFT_PTS = [(0.15, 0.17), (0.22, 0.075), (0.34, 0.035), (0.45, 0.03), (0.45, 0.36), (0.30, 0.355), (0.20, 0.30)]


def top_shapes() -> dict[int, QPainterPath]:
    """Áreas da vista de cima (coordenadas 0..1 da foto)."""
    mirror = [(0.98 - x, y) for x, y in _LEFT_PTS]
    return {
        LEFT: _smooth(_LEFT_PTS), RIGHT: _smooth(mirror),
        WHEEL_UP: _rrect(0.43, 0.125, 0.12, 0.055, 0.45), MIDDLE: _rrect(0.43, 0.18, 0.12, 0.06, 0.3),
        WHEEL_DOWN: _rrect(0.43, 0.24, 0.12, 0.055, 0.45),
        SIDE_FWD: _rrect(0.028, 0.37, 0.075, 0.145, 0.45), SIDE_BACK: _rrect(0.045, 0.52, 0.07, 0.14, 0.45),
        DPI_UP: _rrect(0.472, 0.372, 0.056, 0.072, 0.35), DPI_DOWN: _rrect(0.472, 0.449, 0.056, 0.072, 0.35),
    }


class MouseView(QWidget, ThemedWidget):
    selected = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(256, 400)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Desenho do mouse Rapoo VT9 PRO")
        self._photo = QPixmap(str(PHOTO)) if PHOTO.exists() else QPixmap()
        self._scaled: tuple[tuple, QPixmap] | None = None
        self._shapes_n = top_shapes()
        self._px: dict[tuple, dict[int, QPainterPath]] = {}
        self.sel: int | None = None
        self.hover: int | None = None
        self.functions: dict[int, str] = {}
        self.testing = False
        self.pressed: set[int] = set()
        self.seen: set[int] = set()          # botões que já foram apertados no teste
        self._flash: dict[int, float] = {}   # roda: instante em que o brilho acaba
        self._glow: dict[int, float] = {}
        self.stages: list[tuple[bool, int]] = [(True, d) for d in rm.DEFAULT_DPI]
        self.active = 3
        self.polling = 1000
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    # -- estado vindo da página ---------------------------------------------------------------------------------
    def set_functions(self, funcs: dict[int, str]) -> None:
        self.functions = dict(funcs)
        self.update()

    def set_dpi(self, stages: list[tuple[bool, int]], active: int) -> None:
        self.stages, self.active = list(stages), active
        self.update()

    def set_polling(self, hz: int) -> None:
        self.polling = hz
        self.update()

    def set_testing(self, on: bool) -> None:
        self.testing = on
        self.pressed.clear()
        self.seen.clear()
        self._flash.clear()
        if on:
            self.setFocus()
        self.update()
        self._ensure_timer()

    def select(self, key: int | None, emit: bool = False) -> None:
        if key is not None and key not in NAMES:
            return
        self.sel = key
        if emit and key is not None:
            self.selected.emit(key)
        self.update()
        self._ensure_timer()

    def order(self) -> tuple[int, ...]:
        return TOP_ORDER + BOTTOM_ORDER

    # -- geometria ------------------------------------------------------------------------------------------------
    def _rects(self) -> tuple[QRectF, QRectF]:
        """Frente (foto) e costas (esquema) lado a lado, no mesmo tamanho."""
        top, bottom, gap = 70.0, 80.0, 14.0
        area = QRectF(8, top, self.width() - 16, max(60.0, self.height() - top - bottom))
        slot_w = (area.width() - gap) / 2
        h = min(area.height(), slot_w / ASPECT)
        w = h * ASPECT
        y = area.top() + (area.height() - h) / 2
        return (QRectF(area.left() + (slot_w - w) / 2, y, w, h),
                QRectF(area.left() + slot_w + gap + (slot_w - w) / 2, y, w, h))

    def _img_rect(self) -> QRectF:
        return self._rects()[0]

    def _shapes(self) -> dict[int, QPainterPath]:
        front, back = self._rects()
        key = (round(front.x(), 1), round(front.y(), 1), round(front.width(), 1), round(back.x(), 1))
        cached = self._px.get(key)
        if cached is None:
            self._px.clear()
            cached = {}
            tr = QTransform()
            tr.translate(front.x(), front.y())
            tr.scale(front.width(), front.height())
            cached.update({k: tr.map(p) for k, p in self._shapes_n.items()})
            tb = QTransform()
            tb.translate(back.x(), back.y())
            tb.scale(back.width(), back.height())
            cached[DIY] = tb.map(_rrect(0.37, 0.27, 0.26, 0.075, 0.4))
            self._px[key] = cached
        return cached

    def hit(self, pos) -> int | None:
        p = QPointF(pos)
        shapes = self._shapes()
        for key in (MIDDLE, WHEEL_UP, WHEEL_DOWN, DPI_UP, DPI_DOWN, SIDE_FWD, SIDE_BACK, DIY, LEFT, RIGHT):   # menores antes
            path = shapes.get(key)
            if path is not None and path.contains(p):
                return key
        return None

    def anchor(self, key: int) -> QPointF:
        """Centro da área, em pixels do widget (para testes e para a legenda)."""
        return self._shapes()[key].boundingRect().center()

    # -- animação -------------------------------------------------------------------------------------------------
    def _pulse_ok(self) -> bool:
        w = self.window()
        return self.isVisible() and w.isActiveWindow() and not w.isMinimized()

    def _target(self, key: int) -> float:
        if key in self.pressed or self._flash.get(key, 0) > time.monotonic():
            return 1.0
        if key == self.sel:
            return 0.85
        return 0.55 if key == self.hover else 0.0

    def _animating(self) -> bool:
        if not self.isVisible():
            return False
        if any(abs(self._glow.get(k, 0.0) - self._target(k)) > 0.01 for k in NAMES) or self._flash:
            return True
        return self._pulse_ok()

    def _ensure_timer(self) -> None:
        if self._animating():
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _tick(self) -> None:
        now = time.monotonic()
        for k in [k for k, t in self._flash.items() if t <= now]:
            del self._flash[k]
        for k in NAMES:
            cur, tgt = self._glow.get(k, 0.0), self._target(k)
            self._glow[k] = tgt if abs(tgt - cur) < 0.02 else cur + (tgt - cur) * 0.3
        self._phase = (self._phase + 0.11) % (2 * math.pi)
        self.update()
        if not self._animating():
            self._timer.stop()

    def event(self, ev) -> bool:  # noqa: A003
        if ev.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate):
            self._ensure_timer()
        return super().event(ev)

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._ensure_timer()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(ev)

    # -- entrada ----------------------------------------------------------------------------------------------------
    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        key = None if self.testing else self.hit(ev.position())
        if key != self.hover:
            self.hover = key
            self.setCursor(Qt.PointingHandCursor if key is not None else Qt.ArrowCursor)
            self.update()
            self._ensure_timer()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        if self.hover is not None:
            self.hover = None
            self.update()
            self._ensure_timer()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if self.testing:
            key = QT_TO_KEY.get(ev.button())
            if key is not None:
                self.pressed.add(key)
                self.seen.add(key)
                self.update()
                self._ensure_timer()
            ev.accept()
            return
        key = self.hit(ev.position())
        if key is not None and ev.button() == Qt.LeftButton:
            self.select(key, emit=True)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self.testing:
            key = QT_TO_KEY.get(ev.button())
            if key is not None:
                self.pressed.discard(key)
                self._ensure_timer()
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def wheelEvent(self, ev) -> None:  # noqa: N802
        if self.testing and ev.angleDelta().y():
            key = WHEEL_UP if ev.angleDelta().y() > 0 else WHEEL_DOWN
            self.seen.add(key)
            self._flash[key] = time.monotonic() + 0.35
            self.update()
            self._ensure_timer()
            ev.accept()
            return
        super().wheelEvent(ev)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if self.testing:
            return super().keyPressEvent(ev)
        order = self.order()
        if ev.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            step = 1 if ev.key() in (Qt.Key_Right, Qt.Key_Down) else -1
            cur = order.index(self.sel) if self.sel in order else (-1 if step > 0 else 0)
            self.select(order[(cur + step) % len(order)], emit=True)
            ev.accept()
            return
        super().keyPressEvent(ev)

    # -- desenho ------------------------------------------------------------------------------------------------------
    def _photo_for(self, r: QRectF) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = (round(r.width()), round(r.height()), dpr)
        if self._scaled is None or self._scaled[0] != key:
            pm = self._photo.scaled(int(r.width() * dpr), int(r.height() * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._scaled = (key, pm)
        return self._scaled[1]

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        r, back = self._rects()
        pulse = (math.sin(self._phase) + 1) / 2
        for rr in (r, back):
            glow = QRadialGradient(rr.center(), rr.width() * 1.05)
            glow.setColorAt(0, alpha(p.accent, 0.20 + (0.06 * pulse if not p.flat else 0)))
            glow.setColorAt(0.55, alpha(p.fill2, 0.10))
            glow.setColorAt(1, QColor(0, 0, 0, 0))
            g.fillRect(self.rect(), glow)
        if not self._photo.isNull():
            g.drawPixmap(QPointF(r.x(), r.y()), self._photo_for(r))
        else:
            g.setPen(QPen(alpha(p.line, 1), 2))
            g.setBrush(alpha(p.raised, 1))
            g.drawRoundedRect(r, r.width() * 0.3, r.width() * 0.3)
        self._paint_bottom(g, back, p)
        cap = QFont(self.font())
        cap.setPointSizeF(8.5)
        g.setFont(cap)
        g.setPen(alpha(p.muted, 1))
        g.drawText(QRectF(r.x(), r.bottom() + 4, r.width(), 16), Qt.AlignHCenter, "FRENTE")
        g.drawText(QRectF(back.x(), back.bottom() + 4, back.width(), 16), Qt.AlignHCenter, "COSTAS (esquema)")
        self._paint_hotspots(g, p, pulse)
        self._paint_hud(g, p, pulse)
        self._paint_bar(g, p)
        g.end()

    def _paint_bottom(self, g: QPainter, r: QRectF, p) -> None:
        body = QPainterPath()
        body.addRoundedRect(r.adjusted(r.width() * 0.06, 0, -r.width() * 0.06, 0), r.width() * 0.34, r.width() * 0.34)
        fill = QLinearGradient(r.topLeft(), r.bottomRight())
        fill.setColorAt(0, QColor("#2a2c3a"))
        fill.setColorAt(1, QColor("#14151e"))
        g.setPen(QPen(alpha(p.line, 1), 1.5))
        g.setBrush(fill)
        g.drawPath(body)
        g.setPen(Qt.NoPen)
        g.setBrush(alpha(p.faint, 0.45))   # patinhas
        for u, v, w, h in ((0.24, 0.06, 0.12, 0.07), (0.64, 0.06, 0.12, 0.07), (0.30, 0.86, 0.40, 0.06)):
            g.drawRoundedRect(QRectF(r.x() + u * r.width(), r.y() + v * r.height(), w * r.width(), h * r.height()), 6, 6)
        c = QPointF(r.center().x(), r.y() + r.height() * 0.58)   # sensor
        rad = r.width() * 0.12
        g.setBrush(QColor("#07080d"))
        g.setPen(QPen(alpha(p.accent, 0.7), 2))
        g.drawEllipse(c, rad, rad)
        g.setPen(Qt.NoPen)
        g.setBrush(alpha(p.accent, 0.5))
        g.drawEllipse(c, rad * 0.35, rad * 0.35)
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        g.setFont(f)
        g.setPen(alpha(p.muted, 1))
        g.drawText(QRectF(r.x(), r.y() + r.height() * 0.70, r.width(), 20), Qt.AlignHCenter, "sensor")
        if r.width() < 170:  # não cabe no desenho pequeno; "COSTAS (esquema)" já avisa embaixo
            return
        g.setPen(alpha(p.faint, 1))
        g.drawText(QRectF(r.x(), r.y() + r.height() * 0.76, r.width(), 36), Qt.AlignHCenter | Qt.TextWordWrap,
                   "ilustrativo\n(sem foto do fabricante)")

    def _paint_hotspots(self, g: QPainter, p, pulse: float) -> None:
        shapes = self._shapes()
        for key, path in shapes.items():
            lvl = self._glow.get(key, self._target(key))
            sel = key == self.sel
            hot = key in self.pressed or self._flash.get(key, 0) > time.monotonic()
            if self.testing and key in self.seen and not hot:
                g.setPen(QPen(alpha(p.ok, 0.8), 1.4))
                g.setBrush(alpha(p.ok, 0.18))
                g.drawPath(path)
                continue
            if lvl > 0.02:
                fill = QLinearGradient(path.boundingRect().topLeft(), path.boundingRect().bottomRight())
                fill.setColorAt(0, alpha(p.accent, 0.62 * lvl))
                fill.setColorAt(1, alpha(p.fill2, 0.55 * lvl))
                g.setBrush(fill)
            else:
                g.setBrush(Qt.NoBrush)
            edge = 0.16 + 0.7 * lvl
            g.setPen(QPen(alpha(p.accent if not hot else "#FFFFFF", min(1.0, edge)), 1.2 + 1.2 * lvl))
            g.drawPath(path)
            if sel and not self.testing:   # anel que pulsa só no botão escolhido
                ring = QPen(alpha(p.accent, 0.55 * (1 - pulse)), 2 + 5 * pulse)
                g.setBrush(Qt.NoBrush)
                g.setPen(ring)
                g.drawPath(path)
            if key in (WHEEL_UP, WHEEL_DOWN) and lvl > 0.1:
                c = path.boundingRect().center()
                s = 4.0 * (1 if key == WHEEL_DOWN else -1)
                g.setPen(QPen(alpha("#FFFFFF", min(1, lvl)), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                g.drawPolyline([QPointF(c.x() - 5, c.y() - s / 2), QPointF(c.x(), c.y() + s / 2), QPointF(c.x() + 5, c.y() - s / 2)])

    def _paint_hud(self, g: QPainter, p, pulse: float) -> None:
        on, dpi = self.stages[self.active] if 0 <= self.active < len(self.stages) else (True, 800)
        big = QFont(self.font())
        big.setPointSizeF(21)
        big.setBold(True)
        small = QFont(self.font())
        small.setPointSizeF(8.5)
        g.setFont(small)
        g.setPen(alpha(p.muted, 1))
        g.drawText(QPointF(14, 22), "DPI ATUAL")
        g.setFont(big)
        g.setPen(alpha(p.text, 1))
        g.drawText(QPointF(14, 50), f"{dpi}")
        x0 = 14.0 + g.fontMetrics().horizontalAdvance(f"{dpi}") + 14
        for i, (en, _d) in enumerate(self.stages):   # os sete estágios
            c = QPointF(x0 + i * 15, 38)
            if i == self.active:
                g.setPen(Qt.NoPen)
                g.setBrush(alpha(p.accent, 0.25 + 0.25 * pulse))
                g.drawEllipse(c, 8, 8)
                g.setBrush(alpha(p.accent, 1))
                g.drawEllipse(c, 4.5, 4.5)
            else:
                g.setPen(QPen(alpha(p.faint, 1), 1.2))
                g.setBrush(alpha(p.muted, 0.9) if en else Qt.NoBrush)
                g.drawEllipse(c, 3.2, 3.2)
        if self.width() < 320:
            return
        # polling: ponto que pulsa (decoração: o Syntra não lê a taxa real do mouse)
        text = f"{self.polling} Hz"
        g.setFont(small)
        w = g.fontMetrics().horizontalAdvance(text) + 36
        box = QRectF(self.width() - w - 12, 14, w, 26)
        g.setPen(QPen(alpha(p.line, 1), 1))
        g.setBrush(alpha(p.raised, 0.9))
        g.drawRoundedRect(box, 13, 13)
        c = QPointF(box.left() + 14, box.center().y())
        g.setPen(Qt.NoPen)
        g.setBrush(alpha(p.ok, 0.25 * (1 - pulse)))
        g.drawEllipse(c, 4 + 5 * pulse, 4 + 5 * pulse)
        g.setBrush(alpha(p.ok, 1))
        g.drawEllipse(c, 3.2, 3.2)
        g.setPen(alpha(p.text, 1))
        g.drawText(QRectF(box.left() + 24, box.top(), w - 28, box.height()), Qt.AlignVCenter | Qt.AlignLeft, text)

    def _paint_bar(self, g: QPainter, p) -> None:
        bar = QRectF(10, self.height() - 50, self.width() - 20, 38)
        g.setPen(QPen(alpha(p.line, 1), 1))
        g.setBrush(alpha(p.raised, 0.92))
        g.drawRoundedRect(bar, 12, 12)
        key = self.hover if self.hover is not None else self.sel
        f = QFont(self.font())
        f.setPointSizeF(9.5)
        g.setFont(f)
        if self.testing:
            n, total = len(self.seen), 7
            txt = f"Aperte os botões e gire a roda ({n}/{total})"
            g.setPen(alpha(p.text, 1))
            g.drawText(bar.adjusted(14, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
            return
        if key is None:
            g.setPen(alpha(p.muted, 1))
            g.drawText(bar.adjusted(14, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, "Clique num botão do desenho")
            return
        name = NAMES.get(key, "")
        f.setBold(True)
        g.setFont(f)
        g.setPen(alpha(p.accent, 1))
        g.drawText(bar.adjusted(14, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, name)
        w = g.fontMetrics().horizontalAdvance(name)
        f.setBold(False)
        g.setFont(f)
        g.setPen(alpha(p.text, 1))
        func = self.functions.get(key, "")
        g.drawText(bar.adjusted(14 + w + 10, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft,
                   g.fontMetrics().elidedText("→  " + func, Qt.ElideRight, int(bar.width() - w - 40)))
