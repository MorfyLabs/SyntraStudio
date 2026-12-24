"""Cartão do mouse: foto com contorno em cada botão (acende ao clicar), setas da roda, luz ao vivo no logo, e a caixa
com os ajustes do Windows (ponteiro, rolagem, duplo clique, aceleração).

Tudo aqui é só visual/Qt: o teste de botões usa os eventos que o Qt recebe e nada é enviado ao mouse. O botão de DPI e os
botões que o próprio mouse trata sozinho não chegam ao Windows, então esse contorno só acende na foto ao passar o cursor.
Os contornos ficam em coordenadas normalizadas (0..1 da foto); só o G203 tem desenho por enquanto.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
                           QTransform)
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSlider, QVBoxLayout, QWidget, QGridLayout

from .. import winmouse
from .glass import alpha
from .raw_mouse import MouseKeys
from .widgets import ThemedWidget, ToggleSwitch, button, label

ASSETS = Path(__file__).resolve().parent.parent / "assets"
LIBRARY = Path(__file__).resolve().parent.parent / "assets" / "devices"


# ----------------------------------------------------------------------------------------------------- geometria
def _poly(pts: list[tuple]) -> QPainterPath:
    path = QPainterPath()
    path.moveTo(*pts[0][:2])
    for q in pts[1:]:
        if len(q) == 4:
            path.quadTo(*q)
        else:
            path.lineTo(*q)
    path.closeSubpath()
    return path


def _rr(x: float, y: float, w: float, h: float, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, w, h), r, r)
    return path


def _mirror(pts: list[tuple]) -> list[tuple]:
    return [tuple((1 - v) if i % 2 == 0 else v for i, v in enumerate(q)) for q in pts]


_G203_LEFT = [(0.428, 0.160), (0.185, 0.212), (0.125, 0.224, 0.098, 0.262), (0.066, 0.36), (0.047, 0.45),
              (0.042, 0.522), (0.428, 0.452)]


@dataclass(frozen=True)
class MouseSpec:
    photo: str
    buttons: dict[str, QPainterPath]          # nome -> contorno (0..1)
    qt: dict                                  # botão do Qt -> nome
    wheel: QRectF                             # onde a roda rola (0..1), para as setas
    logo: tuple[float, float, float, float] | None   # caixa do logo (x0, y0, x1, y1), 0..1; None: sem luz ao vivo
    presumed: str = ""
    underside: bool = False                    # tem o desenho da parte de baixo
    glow: tuple[str, str] | None = None        # (foto com a luz apagada, máscara: R = faixas, G = roda, B = símbolo)


def g203() -> MouseSpec:
    return MouseSpec(
        "logitech-g203-lightsync.png",
        {"Esquerdo": _poly(_G203_LEFT), "Direito": _poly(_mirror(_G203_LEFT)),
         "Roda": _rr(0.447, 0.222, 0.106, 0.165, 0.05), "DPI": _rr(0.452, 0.402, 0.096, 0.088, 0.045),
         "Lateral 1": _rr(-0.012, 0.441, 0.058, 0.072, 0.02), "Lateral 2": _rr(-0.012, 0.52, 0.062, 0.095, 0.02)},
        {Qt.LeftButton: "Esquerdo", Qt.RightButton: "Direito", Qt.MiddleButton: "Roda",
         Qt.ForwardButton: "Lateral 1", Qt.BackButton: "Lateral 2"},
        QRectF(0.447, 0.222, 0.106, 0.165), (0.38, 0.80, 0.62, 0.93),
        "Lateral 1 = Avançar e Lateral 2 = Voltar é uma presunção pela foto.")


def m686() -> MouseSpec:
    def right(pts):   # o eixo da foto fica em 0,49, não no meio
        return [tuple(0.98 - v if i % 2 == 0 else v for i, v in enumerate(q)) for q in pts]

    left = [(0.425, 0.070), (0.200, 0.103), (0.150, 0.112, 0.146, 0.140), (0.155, 0.250), (0.190, 0.375), (0.425, 0.335)]
    return MouseSpec(
        "redragon-vampire-elite-m686.png",
        {"Esquerdo": _poly(left), "Direito": _poly(right(left)), "Roda": _rr(0.436, 0.105, 0.108, 0.160, 0.05),
         "DPI +": _rr(0.445, 0.326, 0.090, 0.070, 0.015), "DPI −": _rr(0.445, 0.413, 0.090, 0.070, 0.015),
         # as três partes da lâmina lateral, separadas pelos dois riscos da foto (liso, pontilhado, com ranhuras)
         "Lateral 1": _poly([(0.118, 0.297), (0.139, 0.296), (0.153, 0.423), (0.134, 0.425)]),
         "Lateral 2": _poly([(0.130, 0.429), (0.154, 0.428), (0.180, 0.575), (0.150, 0.578)]),
         "Lateral 3": _poly([(0.150, 0.582), (0.180, 0.580), (0.214, 0.731), (0.196, 0.735), (0.172, 0.698),
                             (0.145, 0.650)])},
        {Qt.LeftButton: "Esquerdo", Qt.RightButton: "Direito", Qt.MiddleButton: "Roda",
         Qt.ForwardButton: "Lateral 1", Qt.BackButton: "Lateral 2"},
        QRectF(0.436, 0.105, 0.108, 0.160), None,
        "Lateral 1 = Avançar e Lateral 2 = Voltar é presunção; a Lateral 3 só acende se ela mandar uma tecla.", underside=True,
        glow=("m686-apagado.png", "m686-luz.png"))


def spec_for(device) -> MouseSpec | None:
    """O desenho do mouse (G203 e M686); None para os outros."""
    name = str(getattr(device, "name", "")).upper()
    if "G203" in name:
        return g203()
    if "M686" in name or "VAMPIRE ELITE" in name:
        return m686()
    return None


# ------------------------------------------------------------------------------------------------ logo (G) colorido
_LOGO_CACHE: dict[str, tuple[QPixmap, QImage, QRectF]] = {}


def _prepare(spec: MouseSpec) -> tuple[QPixmap, QImage, QRectF]:
    """(foto com o G apagado, máscara do G do tamanho da caixa, caixa em pixels). A máscara sai da própria foto: a
    cobertura de cada pixel é o quanto ele é amarelo (R-B), o que acompanha o contorno do desenho sem vazar."""
    hit = _LOGO_CACHE.get(spec.photo)
    if hit is not None:
        return hit
    img = QImage(str(ASSETS / spec.glow[0] if spec.glow else LIBRARY / spec.photo)).convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    if spec.logo is None:
        out = (QPixmap.fromImage(img), QImage(), QRectF())
        _LOGO_CACHE[spec.photo] = out
        return out
    x0, y0, x1, y1 = (int(spec.logo[0] * w), int(spec.logo[1] * h), int(spec.logo[2] * w) + 1, int(spec.logo[3] * h) + 1)
    box = QRectF(x0, y0, x1 - x0, y1 - y0)
    mask = QImage(x1 - x0, y1 - y0, QImage.Format_ARGB32)
    mask.fill(0)
    for y in range(y0, y1):
        for x in range(x0, x1):
            c = img.pixelColor(x, y)
            if c.alpha() < 200:
                continue
            cov = (c.red() - c.blue()) / 190.0
            if cov < 0.08 or c.red() < 60:
                continue
            cov = min(1.0, cov)
            mask.setPixelColor(x - x0, y - y0, QColor(255, 255, 255, int(cov * 255)))
            dark = QColor(int(c.red() * (1 - cov) + 12 * cov), int(c.green() * (1 - cov) + 12 * cov),
                          int(c.blue() * (1 - cov) + 12 * cov), c.alpha())
            img.setPixelColor(x, y, dark)
    out = (QPixmap.fromImage(img), mask, box)
    _LOGO_CACHE[spec.photo] = out
    return out


def _colorize(mask: QImage, colors: list[QColor]) -> QPixmap:
    """O G pintado com as cores (um degradê da esquerda para a direita), recortado pela máscara."""
    layer = QImage(mask.size(), QImage.Format_ARGB32_Premultiplied)
    layer.fill(0)
    q = QPainter(layer)
    if len(colors) == 1:
        q.fillRect(layer.rect(), colors[0])
    else:
        grad = QLinearGradient(0, 0, layer.width(), 0)
        for i, c in enumerate(colors):
            grad.setColorAt(i / (len(colors) - 1), c)
        q.fillRect(layer.rect(), grad)
    q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    q.drawImage(0, 0, mask)
    q.end()
    return QPixmap.fromImage(layer)


GLOW_ZONES = ("strips", "wheel", "logo")       # canais R, G e B da máscara


def _glow_masks(name: str, w: int, h: int) -> dict[str, tuple[QImage, QImage]]:
    """Por zona: (máscara nítida, máscara borrada para o brilho em volta), no tamanho pedido em pixels da tela."""
    img = QImage(str(ASSETS / name)).scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    raw = bytes(img.convertToFormat(QImage.Format_RGB32).constBits())     # B, G, R, X
    out = {}
    for zone, offset in zip(GLOW_ZONES, (2, 1, 0)):
        sharp = QImage(raw[offset::4], w, h, w, QImage.Format_Alpha8).copy()
        small = sharp.scaled(max(1, w // 9), max(1, h // 9), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        out[zone] = sharp, small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return out


def _light_layer(mask: QImage, colors: list, strength: float = 1.0) -> QImage:
    """As cores de cima para baixo, recortadas pela máscara. O brilho da cor vira transparência: luz fraca não pinta de preto."""
    layer = QImage(mask.size(), QImage.Format_ARGB32_Premultiplied)
    layer.fill(0)
    q = QPainter(layer)
    grad = QLinearGradient(0, layer.height() * .1, 0, layer.height() * .95)
    for i, c in enumerate(colors):
        top = max(c.r, c.g, c.b)
        full = QColor(*(round(v * 255 / top) for v in (c.r, c.g, c.b))) if top else QColor(0, 0, 0)
        full.setAlphaF(min(1.0, top / 255 * strength))
        grad.setColorAt(i / max(1, len(colors) - 1), full)
    q.fillRect(layer.rect(), grad)
    q.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    q.drawImage(0, 0, mask)
    q.end()
    return layer


# --------------------------------------------------------------------------------------------------- foto do mouse
class MouseShot(QWidget, ThemedWidget):
    """A foto do mouse: cada botão tem um contorno que acende ao clicar; a roda mostra a seta de quem rola."""

    def __init__(self, spec: MouseSpec, height: int = 340) -> None:
        super().__init__()
        self.spec = spec
        self.setAccessibleName("Desenho do mouse")
        self.photo, self.mask, self.box = _prepare(spec)
        self.h = height
        self.w = round(height * self.photo.width() / self.photo.height())
        self.pad = 14
        self.setFixedSize(self.w + 2 * self.pad, self.h + 10)
        self.setMouseTracking(True)
        self.testing = True
        self.pressed: set[str] = set()
        self.seen: set[str] = set()
        self.hover: str | None = None
        self._scroll: tuple[int, float] | None = None   # (+1 cima / -1 baixo, instante em que some)
        self.released: dict[str, float] = {}     # nome -> quando foi solto (o brilho some aos poucos)
        self.colors: list[QColor] = [QColor("#ffffff")]
        self._scaled: QPixmap | None = None
        self.light = None                        # t (segundos) -> {zona: [RGB]}
        self._masks: tuple[float, dict] | None = None
        self._light_timer = QTimer(self)         # só roda com efeito animado e o desenho na tela
        self._light_timer.setInterval(40)
        self._light_timer.timeout.connect(self.update)
        self._light_moves = False
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    # estado ------------------------------------------------------------------------------------------------------
    def set_testing(self, on: bool) -> None:
        self.testing = on
        self.pressed.clear()
        self.seen.clear()
        self.released.clear()
        self._scroll = None
        self.update()

    def set_colors(self, colors) -> None:
        """Cores ao vivo da luz: ``RGB`` do motor, texto "#rrggbb" ou QColor."""
        new = [QColor(c.r, c.g, c.b) if hasattr(c, "r") else QColor(c) for c in colors] or [QColor("#000000")]
        if [c.rgb() for c in new] != [c.rgb() for c in self.colors]:
            self.colors = new
            self.update()

    def set_light(self, colors_at, animated: bool) -> None:
        """Luz ao vivo por zona: ``colors_at(t)`` devolve {"strips"|"wheel"|"logo": [RGB]}."""
        self.light, self._light_moves = colors_at, animated
        if not animated:
            self._light_timer.stop()
        elif self.isVisible():
            self._light_timer.start()
        self.update()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if self._light_moves:
            self._light_timer.start()

    def press(self, name: str) -> None:
        if self.testing and name in self.spec.buttons:
            self.pressed.add(name)
            self.seen.add(name)
            self.update()

    def release(self, name: str) -> None:
        if name in self.pressed:
            self.pressed.discard(name)
            self.released[name] = time.monotonic()
            self._timer.start()
            self.update()

    def flash(self, name: str) -> None:
        """Um toque sem soltar separado (botão que o próprio mouse trata e só avisa)."""
        self.press(name)
        self.release(name)

    def scroll(self, direction: int) -> None:
        if self.testing and direction:
            self._scroll = (1 if direction > 0 else -1, time.monotonic() + 0.45)
            self.seen.add("Roda")
            self._timer.start()
            self.update()

    def level(self, name: str) -> float:
        """1 com o botão apertado, caindo até 0 logo depois de soltar."""
        if name in self.pressed:
            return 1.0
        at = self.released.get(name)
        return 0.0 if at is None else max(0.0, 1.0 - (time.monotonic() - at) / 0.35)

    def path(self, name: str) -> QPainterPath:
        return QTransform().translate(self.pad, 5).scale(self.w, self.h).map(self.spec.buttons[name])

    def hit(self, pos: QPointF) -> str | None:
        for name in sorted(self.spec.buttons, key=lambda n: n in ("Esquerdo", "Direito")):   # os grandes por último
            if self.path(name).contains(pos):
                return name
        return None

    # entrada -----------------------------------------------------------------------------------------------------
    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        name = self.hit(ev.position())
        if name != self.hover:
            self.hover = name
            self.update()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        if self.hover is not None:
            self.hover = None
            self.update()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        name = self.spec.qt.get(ev.button()) if self.testing else None
        if name is not None:
            self.press(name)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        self.release(self.spec.qt.get(ev.button()))
        super().mouseReleaseEvent(ev)

    def wheelEvent(self, ev) -> None:  # noqa: N802
        dy = ev.angleDelta().y()
        if self.testing and dy:
            self.scroll(dy)
            ev.accept()
            return
        super().wheelEvent(ev)

    def _tick(self) -> None:
        now = time.monotonic()
        if self._scroll and self._scroll[1] <= now:
            self._scroll = None
        self.released = {k: t for k, t in self.released.items() if now - t < 0.35}
        if self._scroll is None and not self.released:
            self._timer.stop()
        self.update()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._timer.stop()
        self._light_timer.stop()
        super().hideEvent(ev)

    # desenho -----------------------------------------------------------------------------------------------------
    def _photo_scaled(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        if self._scaled is None or self._scaled.devicePixelRatio() != dpr:
            pm = self.photo.scaled(int(self.w * dpr), int(self.h * dpr), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._scaled = pm
        return self._scaled

    def _paint_light(self, g: QPainter) -> None:
        dpr = self.devicePixelRatioF()
        if self._masks is None or self._masks[0] != dpr:
            self._masks = dpr, _glow_masks(self.spec.glow[1], int(self.w * dpr), int(self.h * dpr))
        target = QRectF(0, 0, self.w, self.h)
        for zone, colors in self.light(time.monotonic()).items():
            if not any(c.r or c.g or c.b for c in colors):
                continue
            sharp, soft = self._masks[1][zone]
            g.drawImage(target, _light_layer(soft, colors, .9))
            g.drawImage(target, _light_layer(sharp, colors))

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        g.translate(self.pad, 5)
        g.drawPixmap(0, 0, self._photo_scaled())
        if self.spec.glow and self.light is not None:
            self._paint_light(g)
        if self.spec.logo is not None:
            # logo: o G inteiro na cor da luz, só dentro do desenho dele
            sx, sy = self.w / self.photo.width(), self.h / self.photo.height()
            target = QRectF(self.box.x() * sx, self.box.y() * sy, self.box.width() * sx, self.box.height() * sy)
            base = self.colors[len(self.colors) // 2]
            if base.value() > 8:
                halo = QRadialGradient(target.center(), target.width() * 0.75)
                halo.setColorAt(0, alpha(base, 0.16))
                halo.setColorAt(1, QColor(0, 0, 0, 0))
                g.fillRect(target.adjusted(-8, -8, 8, 8), halo)
            g.drawPixmap(target, _colorize(self.mask, self.colors), QRectF(0, 0, self.mask.width(), self.mask.height()))
        g.resetTransform()
        # contornos
        accent = QColor(p.accent)
        for name in self.spec.buttons:
            path = self.path(name)
            level = self.level(name)
            if level > 0:
                c = path.boundingRect().center()      # o botão "afunda": encolhe um pouco para o centro
                k = 1.0 - 0.08 * level
                path = QTransform().translate(c.x(), c.y()).scale(k, k).translate(-c.x(), -c.y()).map(path)
                for width, a in ((9.0, 0.10), (5.0, 0.24)):
                    g.setPen(QPen(alpha(accent, a * level), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    g.setBrush(Qt.NoBrush)
                    g.drawPath(path)
                g.setPen(QPen(alpha(accent.lighter(150), level), 1.6))
                g.setBrush(alpha(accent, 0.45 * level))
            elif name == self.hover and self.testing:
                g.setPen(QPen(alpha(accent, 0.55), 1.0))
                g.setBrush(Qt.NoBrush)
            else:
                g.setPen(QPen(QColor(255, 255, 255, 34), 0.8))
                g.setBrush(Qt.NoBrush)
            g.drawPath(path)
        self._paint_scroll(g, accent)

    def _paint_scroll(self, g: QPainter, accent) -> None:
        """Setinha para cima/para baixo ao lado da roda enquanto ela rola."""
        if self._scroll is None:
            return
        direction, until = self._scroll
        fade = max(0.0, min(1.0, (until - time.monotonic()) / 0.45))
        wheel = self.path("Roda").boundingRect()
        cx = wheel.center().x()
        for sign in (1, -1):
            on = sign == direction
            y = wheel.top() + 12 if sign == 1 else wheel.bottom() - 12   # dentro da roda: não invade o botão de DPI
            a = (0.35 + 0.65 * fade) if on else 0.14
            g.setPen(QPen(alpha(accent.lighter(150) if on else QColor("#ffffff"), a), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.setBrush(Qt.NoBrush)
            path = QPainterPath()
            d = 5.5 * sign
            path.moveTo(cx - 6, y + d)
            path.lineTo(cx, y - d)
            path.lineTo(cx + 6, y + d)
            g.drawPath(path)


# ------------------------------------------------------------------------------------------------- parte de baixo
class MouseUnderside(QWidget):
    """Imagem da parte de baixo do M686 (escolhida pelo usuário): chave ECO/OFF/ON, sensor, botão Mode e encaixe do
    receptor. A posição da chave não é lida: o Syntra ainda não sabe perguntar."""

    PHOTO = "redragon-m686-embaixo.png"

    def __init__(self, height: int) -> None:
        super().__init__()
        self.photo = QPixmap(str(LIBRARY / self.PHOTO))
        ratio = self.photo.width() / self.photo.height() if not self.photo.isNull() else 0.74
        self.setFixedSize(round(height * ratio), height)
        self.setAccessibleName("Parte de baixo do mouse: sensor, botão Mode e chave ECO, OFF e ON")

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        dpr = self.devicePixelRatioF()
        pm = self.photo.scaled(int(self.width() * dpr), int(self.height() * dpr), Qt.IgnoreAspectRatio,
                               Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        g.drawPixmap(0, 0, pm)


# ------------------------------------------------------------------------------------------------- cartão do mouse
class MouseCard(QWidget):
    """Foto + legenda dos botões + interruptor de teste."""

    def __init__(self, spec: MouseSpec, height: int = 340) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.shot = MouseShot(spec, height)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.shot, 0, Qt.AlignHCenter)
        self.underside = None
        if spec.underside:
            self.underside = MouseUnderside(self.shot.height())
            row.addWidget(self.underside, 0, Qt.AlignHCenter)
        self.legend: dict[str, object] = {}
        leg = QGridLayout() if spec.underside else QVBoxLayout()      # com os dois lados, a legenda vai embaixo
        leg.setSpacing(5)
        for i, name in enumerate(spec.buttons):
            lb = label("○ " + name, "small")
            self.legend[name] = lb
            if spec.underside:
                leg.addWidget(lb, i // 4, i % 4)
            else:
                leg.addWidget(lb)
        if spec.underside:
            row.insertStretch(0, 1)
            row.addStretch(1)
            v.addLayout(row)
            v.addLayout(leg)
        else:
            leg.addStretch()
            row.addLayout(leg)
            row.addStretch(1)
            v.addLayout(row)
        self.test = ToggleSwitch("Testar botões", True)
        self.test.toggled.connect(self._testing)
        v.addWidget(self.test)
        note = "Clique ou role a rodinha em qualquer lugar desta página: o botão acende aqui. É só um teste visual; nada é enviado ao mouse. " \
               "Os botões de DPI são tratados pelo próprio mouse e não chegam ao Windows."
        if spec.presumed:
            note += " " + spec.presumed
        if spec.underside:
            note += " Com a chave em ECO só a luz da rodinha fica acesa; o Syntra ainda não lê a posição da chave nem o botão Mode."
        if spec.underside:      # coluna estreita: texto curto na tela, o resto na dica
            self.test.setToolTip(note)
            note = ("Clique ou role a rodinha em qualquer lugar: o botão acende. Os de DPI dependem do aviso do mouse. "
                    "Em ECO só a luz da rodinha fica acesa.")
        v.addWidget(label(note, "small", wrap=True))
        # o 3º lateral do M686 vem configurado como tecla/multimídia: chega pelo teclado do próprio mouse
        self.keys = MouseKeys(lambda: self.shot.flash("Lateral 3")) if "Lateral 3" in spec.buttons else None
        self._poll = QTimer(self)     # só roda com o cartão na tela
        self._poll.setInterval(120)
        self._poll.timeout.connect(self._refresh_legend)
        self._shown: tuple = ()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._poll.start()
        QApplication.instance().installEventFilter(self)    # vale o clique em qualquer lugar da janela
        if self.keys is not None:
            self.keys.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._poll.stop()
        QApplication.instance().removeEventFilter(self)
        if self.keys is not None:
            self.keys.stop()
        super().hideEvent(ev)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        """Só olha: nunca consome o clique."""
        kind = ev.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease, QEvent.Wheel) \
                and isinstance(obj, QWidget) and obj.window() is self.window():
            if kind == QEvent.Wheel:
                self.shot.scroll(ev.angleDelta().y())
            else:
                name = self.shot.spec.qt.get(ev.button())
                if kind == QEvent.MouseButtonRelease:
                    self.shot.release(name)
                else:
                    self.shot.press(name)
        return False

    def _testing(self, on: bool) -> None:
        self.shot.set_testing(on)
        self._refresh_legend()

    def _refresh_legend(self) -> None:
        if not self.isVisible():
            return
        state = (frozenset(self.shot.pressed), frozenset(self.shot.seen))
        if state == self._shown:
            return
        self._shown = state
        for name, lb in self.legend.items():
            mark = "●" if name in self.shot.pressed else ("✓" if name in self.shot.seen else "○")
            lb.setText(f"{mark} {name}")

    def set_colors(self, colors) -> None:
        self.shot.set_colors(colors)


# --------------------------------------------------------------------------------- ajustes do mouse no Windows
class WinMouseBox(QWidget):
    """Velocidade do ponteiro, rolagem, duplo clique e aceleração: os mesmos do Painel de Controle (valem p/ todo mouse)."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.wm = winmouse.WinMouse()
        cur = self.wm.read()
        self._busy = True
        self.rows: list = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(20)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._add(grid, 0, 0, "Velocidade do ponteiro", winmouse.SPEED_RANGE, cur.speed, "", self.wm.set_speed)
        self._add(grid, 0, 1, "Rolagem (linhas por clique)", winmouse.SCROLL_RANGE, cur.scroll, "", self.wm.set_scroll)
        self._add(grid, 1, 0, "Duplo clique", winmouse.DOUBLE_CLICK_RANGE, cur.double_click, " ms", self.wm.set_double_click)
        box = QWidget()
        box.setObjectName("clear")
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(4)
        self.precision = ToggleSwitch("Aceleração do ponteiro", cur.precision)
        self.precision.toggled.connect(lambda on: None if self._busy else self.wm.set_precision(on))
        bv.addWidget(self.precision)
        bv.addWidget(label("“Aprimorar a precisão do ponteiro” do Windows", "small", wrap=True))
        grid.addWidget(box, 1, 1, Qt.AlignTop)
        self.reset_btn = button("Restaurar padrão do Windows", "quiet")
        self.reset_btn.clicked.connect(self.reset)
        grid.addWidget(self.reset_btn, 2, 0, 1, 2, Qt.AlignLeft)
        self._busy = False

    def _add(self, grid, r: int, c: int, text: str, rng: tuple[int, int], val: int, unit: str, on_change) -> None:
        box = QWidget()
        box.setObjectName("clear")
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(label(text, "field"))
        top.addStretch()
        vl = label(f"{val}{unit}", "value")
        top.addWidget(vl)
        v.addLayout(top)
        sl = QSlider(Qt.Horizontal)
        sl.setRange(*rng)
        sl.setValue(val)
        sl.setMinimumWidth(100)
        sl.valueChanged.connect(lambda x: vl.setText(f"{x}{unit}"))
        sl.valueChanged.connect(lambda x: None if self._busy or sl.isSliderDown() else on_change(x))
        sl.sliderReleased.connect(lambda: on_change(sl.value()))
        v.addWidget(sl)
        grid.addWidget(box, r, c)
        self.rows.append((sl, vl, unit))

    def reset(self) -> None:
        self.wm.reset()
        cur = self.wm.read()
        self._busy = True
        for (sl, vl, unit), v in zip(self.rows, (cur.speed, cur.scroll, cur.double_click)):
            sl.setValue(v)
            vl.setText(f"{v}{unit}")
        self.precision.setChecked(cur.precision)
        self._busy = False
