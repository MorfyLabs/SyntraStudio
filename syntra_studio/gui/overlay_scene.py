"""Prévia do overlay sobre um cenário de jogo, com a escolha da posição, e as miniaturas dos temas.

Tudo é desenhado pelo mesmo código que vai para a tela do jogo (``OverlayWindow``), com números de exemplo.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QSizePolicy, QWidget

from .. import overlay
from .overlay_window import OverlayWindow
from .widgets import ThemedWidget

SAMPLE_FPS = {"fps": 144, "frametime": 6.9, "low1": 118, "times": [6.6 + (i * 7 % 11) * 0.12 for i in range(60)]}
SAMPLE = overlay.Readings(
    gpu={"temp": 64, "load": 97, "clock": 1905, "vram": 6860, "power": 286, "hotspot": 76, "memclock": 1188, "fan": 58},
    cpu={"temp": 58, "load": 41, "clock": 4450, "power": 72}, ram=11.7, ram_total=15.9)


def sample_rows(cfg: dict, items: list[str] | None = None) -> list[tuple]:
    return overlay.rows(cfg["items"] if items is None else items, SAMPLE, SAMPLE_FPS, cfg=cfg)


def paint_scene(g: QPainter, r: QRectF) -> None:
    """Uma cidade ao entardecer: tons médios, para o overlay ser julgado como num jogo de verdade."""
    horizon = r.top() + r.height() * .53
    sky = QLinearGradient(r.topLeft(), QPointF(r.left(), horizon))
    sky.setColorAt(0, QColor("#20324b"))
    sky.setColorAt(1, QColor("#5a6c75"))
    g.fillRect(r, sky)
    g.setPen(Qt.NoPen)
    for x, w, h, color in ((0, .13, .20, "#26343f"), (.10, .11, .24, "#1c2833"), (.20, .08, .15, "#2a3843"),
                           (.34, .09, .36, "#22303b"), (.42, .10, .19, "#2a3843"), (.50, .14, .27, "#1a2530"),
                           (.66, .10, .16, "#2a3843"), (.78, .10, .32, "#1e2a35"), (.87, .13, .22, "#26343f")):
        g.setBrush(QColor(color))
        g.drawRect(QRectF(r.left() + r.width() * x, horizon - r.height() * h, r.width() * w + 1, r.height() * h + 1))
    ground = QLinearGradient(QPointF(r.left(), horizon), r.bottomLeft())
    ground.setColorAt(0, QColor("#39413b"))
    ground.setColorAt(1, QColor("#141816"))
    g.fillRect(QRectF(r.left(), horizon, r.width(), r.bottom() - horizon + 1), ground)
    road = QPainterPath(QPointF(r.center().x() - r.width() * .03, horizon))
    road.lineTo(r.center().x() + r.width() * .03, horizon)
    road.lineTo(r.center().x() + r.width() * .30, r.bottom() + 1)
    road.lineTo(r.center().x() - r.width() * .30, r.bottom() + 1)
    g.setBrush(QColor(20, 24, 26, 130))
    g.drawPath(road)


class _PosCell(QAbstractButton, ThemedWidget):
    """Um dos seis lugares da tela."""

    def __init__(self, key: str, name: str) -> None:
        super().__init__()
        self.key = key
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedSize(30, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(name)
        self.setAccessibleName(f"Posição: {name}")

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        accent = QColor(self.palette_.accent)
        on, hot = self.isChecked(), self.underMouse() or self.hasFocus()
        g.setPen(QPen(accent if on or hot else QColor(255, 255, 255, 110), 1.4))
        g.setBrush(accent if on else Qt.NoBrush)
        g.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        g.end()


class _Picker(QWidget):
    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(0, 0, 0, 160))
        g.drawRoundedRect(QRectF(self.rect()), 9, 9)
        g.end()


class OverlayScene(QWidget):
    """O cenário com o overlay no lugar escolhido; os seis botões do canto trocam a posição."""

    moved = Signal(str)
    EDGE = 14

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(330)
        self._bg: QPixmap | None = None
        self.preview = OverlayWindow(preview=True)
        self.preview.setParent(self)
        self.preview.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.preview.setAccessibleName("Prévia do overlay")
        self.picker = _Picker(self)
        grid = QGridLayout(self.picker)
        grid.setContentsMargins(7, 7, 7, 7)
        grid.setSpacing(4)
        self.cells: dict[str, _PosCell] = {}
        for i, (key, name) in enumerate(overlay.POSITIONS):
            cell = _PosCell(key, name)
            cell.clicked.connect(lambda _=False, k=key: self.moved.emit(k))
            grid.addWidget(cell, i // 3, i % 3)
            self.cells[key] = cell
        self.picker.adjustSize()
        self._cfg: dict | None = None

    def show_config(self, cfg: dict) -> None:
        self._cfg = cfg
        rows, times = sample_rows(cfg), SAMPLE_FPS["times"]
        self.preview.set_content(rows, times, cfg)
        room = self.width() - 2 * self.EDGE
        if room > 60 and self.preview.width() > room:  # tudo em linha e grande: a prévia encolhe para caber
            small = float(cfg.get("scale", 1.0)) * room / self.preview.width()
            self.preview.set_content(rows, times, {**cfg, "scale": small * .985})
        self.place()

    def place(self) -> None:
        pos = (self._cfg or {}).get("position", "tl")
        w, h, e, pv = self.width(), self.height(), self.EDGE, self.preview
        x = e if pos[1] == "l" else w - pv.width() - e if pos[1] == "r" else (w - pv.width()) // 2
        pv.move(x, e if pos[0] == "t" else h - pv.height() - e)
        pv.show()
        pk = self.picker  # os botões ficam no canto de baixo que o overlay não ocupa
        spots = [QPoint(w - pk.width() - 12, h - pk.height() - 12), QPoint(12, h - pk.height() - 12),
                 QPoint(w - pk.width() - 12, 12), QPoint(12, 12)]
        free = [s for s in spots if not pv.geometry().intersects(pk.rect().translated(s))]
        pk.move((free or spots)[0])
        pk.raise_()
        if pos in self.cells:
            self.cells[pos].setChecked(True)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._bg = None
        if self._cfg is not None:
            self.show_config(self._cfg)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        dpr = self.devicePixelRatioF()
        if self._bg is None or self._bg.devicePixelRatio() != dpr:
            pm = QPixmap(self.size() * dpr)
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            g = QPainter(pm)
            g.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()), 14, 14)
            g.setClipPath(clip)
            paint_scene(g, QRectF(self.rect()))
            g.end()
            self._bg = pm
        g = QPainter(self)
        g.drawPixmap(0, 0, self._bg)
        g.end()


class ThemeTile(QAbstractButton, ThemedWidget):
    """Miniatura de um tema, com as cores e a fonte de verdade."""

    ART = 70

    def __init__(self, key: str, name: str) -> None:
        super().__init__()
        self.key = key
        self.setText(name)
        self.setAccessibleName(f"Tema {name}")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(self.ART + 36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._pm: tuple[tuple, QPixmap] | None = None

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, self.ART + 36)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(96, self.ART + 36)

    def _art(self) -> QPixmap:
        """Desenhada uma vez por tamanho: depois é só colar a imagem."""
        dpr, w = self.devicePixelRatioF(), self.width() - 12
        if self._pm is not None and self._pm[0] == (w, dpr):
            return self._pm[1]
        pm = QPixmap(QSize(w, self.ART) * dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        g = QPainter(pm)
        g.setRenderHint(QPainter.Antialiasing)
        area = QRectF(0, 0, w, self.ART)
        clip = QPainterPath()
        clip.addRoundedRect(area, 8, 8)
        g.setClipPath(clip)
        sky = QLinearGradient(area.topLeft(), area.bottomLeft())
        sky.setColorAt(0, QColor("#3a4d61"))
        sky.setColorAt(1, QColor("#26302f"))
        g.fillRect(area, sky)
        cfg = overlay.settings({"items": ["fps", "gpu_temp"], "layout": "vertical"})
        overlay.apply_preset(cfg, self.key)
        cfg.update(layout="vertical", alarms_on=False)  # em linha não caberia na miniatura
        win = OverlayWindow(preview=True)
        win.set_content(sample_rows(cfg), [], cfg)
        fit = min(1.0, (w - 14) / win.width(), (self.ART - 10) / win.height())
        g.translate(area.center().x() - win.width() * fit / 2, area.center().y() - win.height() * fit / 2)
        g.scale(fit, fit)
        win.paint(g)
        g.end()
        win.deleteLater()
        self._pm = ((w, dpr), pm)
        return pm

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p, on = self.palette_, self.isChecked()
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        hot = self.underMouse() or self.hasFocus()
        g.setPen(QPen(QColor(p.accent if on or hot else p.line), 2 if on else 1))
        g.setBrush(QColor(p.raised if on else p.surface))
        g.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        g.drawPixmap(6, 6, self._art())
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold)
        g.setFont(f)
        g.setPen(QColor(p.text))
        g.drawText(QRectF(4, self.ART + 6, self.width() - 8, 28), Qt.AlignCenter,
                   g.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width() - 14))
        g.end()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(ev)


class ThemeGrid(QWidget):
    """Os temas prontos: 6 por linha (4 em janela estreita)."""

    changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        self.tiles: dict[str, ThemeTile] = {}
        for key, name in overlay.PRESET_NAMES:
            tile = ThemeTile(key, name)
            tile.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.tiles[key] = tile
        self.columns = 0
        self.set_columns(6)

    def set_columns(self, n: int) -> None:
        if n == self.columns:
            return
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        for c in range(max(n, self.columns)):
            self.grid.setColumnStretch(c, 1 if c < n else 0)
        self.columns = n
        for i, tile in enumerate(self.tiles.values()):
            self.grid.addWidget(tile, i // n, i % n)

    def show_config(self, cfg: dict) -> None:
        """Marca o tema que está em uso (nenhum, se a pessoa mudou alguma coisa dele)."""
        for key, tile in self.tiles.items():
            tile.setChecked(all(cfg.get(k) == v for k, v in overlay.PRESETS[key].items()))
