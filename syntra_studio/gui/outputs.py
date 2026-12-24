"""Saídas de um aparelho (pentes, fans, conectores da placa) como cartões: clicar escolhe, arrastar troca de lugar."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QDrag, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF)
from PySide6.QtWidgets import QAbstractButton, QApplication, QGridLayout, QSizePolicy, QWidget

from ..devices import commander_xt
from ..devices.base import Device
from . import art, glass
from .widgets import ThemedWidget

if TYPE_CHECKING:
    from .app import MainWindow

# Placas Gigabyte: o núcleo mostra "Name for Led N" quando não reconhece o modelo. Nomes da Z390 AORUS ELITE
# conforme o próprio driver do OpenRGB (layout 8 do RGB Fusion 2 USB).
_Z390_ELITE = {1: "Tampa do I/O", 2: "Luz da RAM", 3: "Chipset", 4: "Luz do PCIe", 5: "Conector LED_C"}


def device_title(device: Device, board: str = "") -> str:
    """Nome de fábrica para mostrar: a placa Gigabyte que só se apresenta pelo chip ganha o modelo dela."""
    if device.name.startswith("IT8297-GIGABYTE") and "gigabyte" in board.lower():
        return re.sub(r"-CF$", "", board.replace("Technology Co., Ltd. ", "")).strip()
    return device.name


def output_name(device: Device, zi: int, board: str = "") -> str:
    """Nome curto da saída, sem os nomes técnicos do driver."""
    raw = device.zones[zi].name
    if commander_xt.is_xt(device.name):
        return "Entrada RGB" if raw == commander_xt.HEADER else f"Fan {zi}"
    if m := re.fullmatch(r"D_LED(\d)", raw):
        return f"ARGB {m[1]}"
    if m := re.fullmatch(r"Name for Led (\d+)", raw):
        n = int(m[1])
        return _Z390_ELITE.get(n, f"LED {n}") if "Z390 AORUS ELITE" in board.upper() else f"LED {n}"
    return raw


def default_kind(device: Device, zi: int) -> str:
    if device.type_name == "Memória RAM":
        return "ram"
    if commander_xt.is_xt(device.name):
        return "strip" if zi == 0 else "fan"
    lo_hi = {z: (lo, hi) for z, lo, hi in device.resizable_zones()}
    return "light" if zi not in lo_hi and device.zones[zi].led_count <= 1 else "strip"


_BOARD_WORDS = (("aorus", {"aorus"}), ("eagle", {"aguia", "eagle"}), ("ramslot", {"ram", "memoria", "dimm"}),
                ("pcie", {"pcie", "pci"}))


def kind_from_name(name: str) -> str | None:
    """O desenho que o nome da luz da placa pede ("Águia", "Memória RAM", "Luz do PCIe"...)."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = set(re.findall(r"[a-z0-9]+", plain))
    return next((kind for kind, keys in _BOARD_WORDS if words & keys), None)


def card_kind(device: Device, zi: int, meta: dict, shown: str) -> str:
    """A escolha da pessoa vence; senão o nome da luz da placa; senão o tipo automático. ``shown`` é o nome na tela."""
    own = default_kind(device, zi)
    if own == "ram":
        return own
    return meta.get("kind") or (kind_from_name(shown) if own == "light" else None) or own


def can_move(device: Device, i: int, j: int) -> bool:
    if not hasattr(device, "move_zone"):
        return False
    check = getattr(device, "can_move", None)
    return check(i, j) if check is not None else i != j and 0 <= i < len(device.zones) and 0 <= j < len(device.zones)


_STICK = Path(__file__).resolve().parents[1] / "assets" / "devices" / "corsair-dominator-pente.png"
_STICK_BAR = (.078, .106, .9186, .1925)   # onde fica a barra de luz no recorte (esquerda, topo, direita, base)


@lru_cache(maxsize=8)
def _stick_photo(width: int) -> QImage:
    """O pente recortado da foto da Dominator, na largura pedida em pixels da tela."""
    img = QImage(str(_STICK))
    return img if img.isNull() else img.scaledToWidth(width, Qt.SmoothTransformation)


def _draw_dominator(g: QPainter, r: QRectF, colors: list) -> bool:
    """A foto de um pente com a barra acesa pelas cores ao vivo. ``False`` se a foto não abrir."""
    ratio = 447 / 183
    w = min(r.width(), r.height() * ratio)
    h = w / ratio
    dpr = g.device().devicePixelRatioF()
    img = _stick_photo(max(1, round(w * dpr)))
    if img.isNull():
        return False
    box = QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)
    g.setRenderHint(QPainter.SmoothPixmapTransform)
    g.drawImage(box, img)
    x0, y0, x1, y1 = _STICK_BAR
    bar = QRectF(box.left() + x0 * w, box.top() + y0 * h, (x1 - x0) * w, (y1 - y0) * h)
    slits = 36                                  # as aletas da barra: 3 por LED
    lit = art.sample(colors, 12)
    on = bool(colors) and any(c.r + c.g + c.b > 12 for c in colors)
    step = bar.width() / slits
    g.setPen(Qt.NoPen)
    if on:   # brilho no metal em volta da barra
        for i, color in enumerate(lit):
            art._halo(g, QPointF(bar.left() + (i + .5) * bar.width() / 12, bar.center().y()), step * 3.4, h * .15,
                      color, .5)
    for i in range(slits):
        color = lit[i * 12 // slits]
        g.setBrush(color if on else QColor("#33353D"))
        g.drawRect(QRectF(bar.left() + (i + .16) * step, bar.top(), step * .68, bar.height()))
    return True


def _draw_stick(g: QPainter, r: QRectF, colors: list) -> None:
    """Pente de memória de frente: dissipador escovado, barra de LEDs em cima e contatos dourados embaixo."""
    w = min(r.width() * .86, 230.0)
    h = min(r.height() - 8, w * .34)
    top = r.center().y() - h / 2 + 2
    left, right = r.center().x() - w / 2, r.center().x() + w / 2
    pcb = QRectF(left + w * .03, top + h * .5, w * .94, h * .5)
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#15171F"))
    g.drawRoundedRect(pcb, 2, 2)
    # contatos, com o entalhe fora do centro como na DDR4
    g.setBrush(QColor("#C9A54E"))
    pins, notch = 46, 25
    step = (pcb.width() - 8) / pins
    for i in range(pins):
        if i != notch:
            g.drawRect(QRectF(pcb.left() + 4 + i * step, pcb.bottom() - h * .11, step * .62, h * .1))
    # dissipador: corpo com as pontas chanfradas
    cut = h * .16
    y0, y1 = top + h * .13, top + h * .84
    body = QPolygonF([QPointF(left + cut, y0), QPointF(right - cut, y0), QPointF(right, y0 + cut), QPointF(right, y1 - cut),
                      QPointF(right - cut, y1), QPointF(left + cut, y1), QPointF(left, y1 - cut), QPointF(left, y0 + cut)])
    metal = QLinearGradient(0, y0, 0, y1)
    for at, tone in ((0, "#5A5F6E"), (.12, "#3B3F4C"), (.55, "#2A2D38"), (1, "#1B1D26")):
        metal.setColorAt(at, QColor(tone))
    g.setPen(QPen(QColor(255, 255, 255, 40), 1))
    g.setBrush(metal)
    g.drawPolygon(body)
    # placa central lisa e ranhuras nas laterais
    plate = QRectF(left + w * .3, y0 + (y1 - y0) * .36, w * .4, (y1 - y0) * .46)
    g.setPen(QPen(QColor(0, 0, 0, 90), 1))
    for k in range(4):
        y = plate.top() + (k + .5) * plate.height() / 4
        g.drawLine(QPointF(left + w * .06, y), QPointF(plate.left() - w * .03, y))
        g.drawLine(QPointF(plate.right() + w * .03, y), QPointF(right - w * .06, y))
    g.setPen(QPen(QColor(255, 255, 255, 26), 1))
    g.setBrush(QColor(0, 0, 0, 70))
    g.drawRoundedRect(plate, 3, 3)
    # a luz cai sobre o metal e a barra fica por cima
    n = 12
    lit = art.sample(colors, n)
    on = bool(colors) and any(c.r + c.g + c.b > 12 for c in colors)
    bar = QRectF(left + w * .05, top, w * .9, h * .24)
    seg = bar.width() / n
    g.setPen(Qt.NoPen)
    if on:
        for i, color in enumerate(lit):
            c = QPointF(bar.left() + (i + .5) * seg, bar.center().y())
            art._halo(g, c, seg * 1.5, h * .42, color, .42)
    g.setBrush(QColor("#0B0C12"))
    g.drawRoundedRect(bar.adjusted(-3, -3, 3, 3), 5, 5)
    for i, color in enumerate(lit):
        cell = QRectF(bar.left() + i * seg + 1, bar.top(), seg - 2, bar.height())
        g.setBrush(color)
        g.drawRoundedRect(cell, 2, 2)
        if on:
            g.setBrush(QColor(255, 255, 255, 70))
            g.drawRoundedRect(QRectF(cell.left() + 1, cell.top() + 1, cell.width() - 2, cell.height() * .3), 1, 1)


def _draw_lettering(g: QPainter, r: QRectF, color: QColor, lit: bool) -> None:
    """O letreiro AORUS aceso, como vem escrito na placa."""
    font = QFont(g.font())
    font.setPixelSize(40)
    font.setWeight(QFont.Black)
    font.setItalic(True)
    font.setLetterSpacing(QFont.PercentageSpacing, 112)
    path = QPainterPath()
    path.addText(0, 0, font, "AORUS")
    box = path.boundingRect()
    k = min((r.width() - 4) / box.width(), r.height() * .62 / box.height())
    g.save()
    g.translate(r.center())
    g.scale(k, k)
    g.translate(-box.center())
    if lit:
        for width, alpha in ((9, .12), (5, .22)):
            g.setPen(QPen(art._a(color, alpha), width / k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.drawPath(path)
    g.setPen(Qt.NoPen)
    g.setBrush(color)
    g.drawPath(path)
    g.restore()


# Cabeça de águia de perfil, em coordenadas de 0 a 100 (desenho próprio, não é a arte da marca).
_EAGLE = ((4, 58), (20, 34), (44, 20), (70, 18), (96, 6), (84, 30), (98, 28), (80, 48), (94, 50), (70, 64),
          (82, 70), (54, 76), (40, 96), (36, 68), (48, 56), (30, 54), (22, 70), (20, 52))


def _draw_eagle(g: QPainter, r: QRectF, color: QColor, lit: bool) -> None:
    k = min(r.width(), r.height()) / 100
    o = QPointF(r.center().x() - 50 * k, r.center().y() - 50 * k)
    head = QPolygonF([o + QPointF(x * k, y * k) for x, y in _EAGLE])
    if lit:
        art._halo(g, r.center(), 56 * k, 46 * k, color, .4)
    g.setPen(QPen(art._a(color, .55), 3 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    g.setBrush(color)
    g.drawPolygon(head)
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#0E1024"))
    g.drawEllipse(o + QPointF(43 * k, 36 * k), 4.6 * k, 4.6 * k)   # o olho


def _draw_ram_slots(g: QPainter, r: QRectF, color: QColor, lit: bool) -> None:
    """Quatro encaixes de memória em pé, com a luz correndo ao lado de cada um."""
    h = min(r.height(), 96.0)
    w = min(r.width(), h * 1.05)
    left, top = r.center().x() - w / 2, r.center().y() - h / 2
    step = w / 4
    for i in range(4):
        x = left + i * step + step * .14
        if lit:
            art._halo(g, QPointF(x + step * .58, r.center().y()), step * .5, h * .5, color, .34)
        g.setPen(QPen(QColor(255, 255, 255, 60), 1))
        g.setBrush(QColor("#171A2E"))
        g.drawRoundedRect(QRectF(x, top + 7, step * .42, h - 14), 2, 2)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor("#6E7491"))
        for y in (top, top + h - 9):                                   # as travas
            g.drawRoundedRect(QRectF(x - 1, y, step * .42 + 2, 9), 2, 2)
        g.setBrush(color)
        g.drawRoundedRect(QRectF(x + step * .52, top + 9, step * .13, h - 18), 2, 2)


def _draw_pcie(g: QPainter, r: QRectF, color: QColor, lit: bool) -> None:
    """O encaixe longo da placa de vídeo, com a trava na ponta e a luz na borda."""
    w = min(r.width(), 190.0)
    left, y = r.center().x() - w / 2, r.center().y()
    slot = QRectF(left, y - 9, w - 13, 18)
    if lit:
        art._halo(g, QPointF(slot.center().x(), slot.bottom() + 5), w * .5, 20, color, .5)
    g.setPen(QPen(QColor(255, 255, 255, 80), 1))
    g.setBrush(QColor("#171A2E"))
    g.drawRoundedRect(slot, 3, 3)
    g.setPen(Qt.NoPen)
    g.setBrush(QColor("#050610"))
    groove = slot.adjusted(6, 6, -6, -6)
    g.drawRect(groove)
    g.setBrush(QColor("#6E7491"))
    g.drawRect(QRectF(groove.left() + groove.width() * .15, groove.top() - 1, 3, groove.height() + 2))  # a chave
    g.drawRoundedRect(QRectF(slot.right() + 3, y - 14, 10, 28), 3, 3)                                  # a trava
    g.setBrush(color)
    g.drawRoundedRect(QRectF(slot.left() + 4, slot.bottom() + 4, slot.width() - 8, 4), 2, 2)


_BOARD_ART = {"aorus": _draw_lettering, "eagle": _draw_eagle, "ramslot": _draw_ram_slots, "pcie": _draw_pcie}


def _draw(g: QPainter, r: QRectF, kind: str, colors: list, dark: bool, photo: bool = False) -> None:
    """A peça acesa com as cores que estão saindo agora."""
    body = QColor("#0E1024" if dark else "#2A2F4A")
    if kind == "ram":
        if not (photo and _draw_dominator(g, r, colors)):
            _draw_stick(g, r, colors)
    elif kind in _BOARD_ART:
        lit = bool(colors) and any(c.r + c.g + c.b > 12 for c in colors)
        _BOARD_ART[kind](g, r, art.sample(colors, 1)[0], lit)
    elif kind in ("fan", "pump", "cooler"):
        size = min(r.width(), r.height())
        ring = QRectF(r.center().x() - size / 2, r.center().y() - size / 2, size, size)
        g.setPen(QPen(QColor(255, 255, 255, 46), 1))     # a moldura aparece mesmo com a luz fraca
        g.setBrush(body)
        g.drawEllipse(ring)
        art.draw_ring(g, ring, colors)
        mid = art.sample(colors, 1)[0]
        art._fan_wheel(g, r.center(), size * .27, mid)
    elif kind == "light":
        color = art.sample(colors, 1)[0]
        c, k = r.center(), min(r.width(), r.height())
        art._halo(g, c, k * .5, k * .5, color, .45)
        g.setPen(Qt.NoPen)
        g.setBrush(color)
        g.drawEllipse(c, k * .2, k * .2)
    else:
        n = 10
        h = 16.0
        bar = QRectF(r.left() + 4, r.center().y() - h / 2, r.width() - 8, h)
        g.setPen(QPen(QColor(255, 255, 255, 46), 1))
        g.setBrush(body)
        g.drawRoundedRect(bar, h / 2, h / 2)
        g.setPen(Qt.NoPen)
        step = (bar.width() - 12) / n
        for i, color in enumerate(art.sample(colors, n)):
            g.setBrush(color)
            g.drawEllipse(QPointF(bar.left() + 6 + (i + .5) * step, bar.center().y()), 3.6, 3.6)


class OutputCard(QAbstractButton, ThemedWidget):
    MIME = "application/x-syntra-output"
    swapped = Signal(int, int)

    def __init__(self, device: Device, zi: int, number: str) -> None:
        super().__init__()
        self.device, self.zi, self.number = device, zi, number
        self.kind = "strip"
        self.name = self.caption = ""
        self.dim = False
        self.colors: list = []
        self._press = None
        self._over = False
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(150)
        self.setMinimumWidth(112)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(150, 150)

    def set_info(self, name: str, caption: str, kind: str, dim: bool) -> None:
        self.name, self.caption, self.kind, self.dim = name, caption, kind, dim
        self.setFixedHeight(176 if kind == "ram" else 150)
        self.setAccessibleName(f"{name}, {caption}")
        self.setToolTip(f"{name}\nClique para ajustar; arraste sobre outro para trocar os dois de lugar"
                        if hasattr(self.device, "move_zone") else name)
        self.update()

    def set_colors(self, colors: list) -> None:
        if colors != self.colors:
            self.colors = list(colors)
            self.update()

    # -- arrastar para trocar ------------------------------------------------
    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._press = ev.position().toPoint() if ev.button() == Qt.LeftButton else None
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if (self._press is None or not hasattr(self.device, "move_zone")
                or (ev.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance()):
            return super().mouseMoveEvent(ev)
        spot, self._press = self._press, None
        self.setDown(False)
        md = QMimeData()
        md.setData(self.MIME, f"{self.device.id}|{self.zi}".encode())
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.setPixmap(self.grab())
        drag.setHotSpot(spot)
        drag.exec(Qt.DropAction.MoveAction)

    def _source(self, ev) -> int | None:
        if not ev.mimeData().hasFormat(self.MIME):
            return None
        dev, zi = bytes(ev.mimeData().data(self.MIME)).decode().rsplit("|", 1)
        return int(zi) if dev == self.device.id and can_move(self.device, int(zi), self.zi) else None

    def dragEnterEvent(self, ev) -> None:  # noqa: N802
        if self._source(ev) is not None:
            self._over = True
            self.update()
            ev.acceptProposedAction()

    def dragLeaveEvent(self, _ev) -> None:  # noqa: N802
        self._over = False
        self.update()

    def dropEvent(self, ev) -> None:  # noqa: N802
        src = self._source(ev)
        self._over = False
        self.update()
        if src is not None:
            ev.acceptProposedAction()
            self.swapped.emit(src, self.zi)

    # -- desenho ---------------------------------------------------------------
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on = self.isChecked()
        g.setBrush(QColor(glass.alpha(p.accent, .10) if on else glass.alpha(p.raised, .95 if self.underMouse() else .6)))
        edge = p.accent if on or self._over or self.hasFocus() else p.line
        g.setPen(QPen(QColor(edge), 2 if self._over else 1.4 if on else 1, Qt.DashLine if self._over else Qt.SolidLine))
        g.drawRoundedRect(r, 14, 14)
        g.save()
        if self.dim:
            g.setOpacity(.35)
        _draw(g, QRectF(r.left() + 14, r.top() + 14, r.width() - 28, r.height() - 66), self.kind, self.colors, p.dark,
              "dominator" in self.device.name.lower())
        g.restore()
        font = self.font()
        font.setPixelSize(12)
        font.setBold(True)
        g.setFont(font)
        g.setPen(QColor(p.accent if on else p.faint))
        g.drawText(QRectF(r.left() + 11, r.top() + 7, 30, 18), Qt.AlignLeft | Qt.AlignVCenter, self.number)
        font.setPixelSize(13)
        g.setFont(font)
        g.setPen(QColor(p.muted if self.dim else p.text))
        line = QRectF(r.left() + 8, r.bottom() - 45, r.width() - 16, 19)
        g.drawText(line, Qt.AlignCenter, QFontMetricsF(font).elidedText(self.name, Qt.ElideRight, line.width()))
        font.setPixelSize(11)
        font.setBold(False)
        g.setFont(font)
        g.setPen(QColor(p.muted))
        line = QRectF(r.left() + 8, r.bottom() - 26, r.width() - 16, 16)
        g.drawText(line, Qt.AlignCenter, QFontMetricsF(font).elidedText(self.caption, Qt.ElideRight, line.width()))
        g.end()


class OutputGrid(QWidget):
    """Os cartões em linhas iguais (8 em uma linha, ou 4 + 4 se a janela for estreita)."""

    MIN = 126

    def __init__(self, cards: list[OutputCard]) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.cards = cards
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        self._cols = 0
        self._arrange(min(4, len(cards)))

    def _arrange(self, cols: int) -> None:
        if cols == self._cols:
            return
        for k in range(self._cols):
            self.grid.setColumnStretch(k, 0)
        self._cols = cols
        for c in self.cards:
            self.grid.removeWidget(c)
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        n = len(self.cards)
        least = 200 if self.cards and self.cards[0].kind == "ram" else self.MIN
        fit = max(1, min(n, (self.width() + 10) // (least + 10)))
        rows = -(-n // fit)
        self._arrange(-(-n // rows))
