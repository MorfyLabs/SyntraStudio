"""Cartões da vibração do controle: interruptor, texto, desenho do efeito e controles na mesma peça."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from . import theme
from .widgets import ToggleSwitch, button, label


class Wave(QWidget):
    """A força do efeito ao longo do tempo: motor esquerdo para cima, direito para baixo."""

    def __init__(self, win, steps) -> None:
        super().__init__()
        self.win = win
        self.steps = steps
        self.lit = False
        self.setFixedHeight(30)
        self.setMinimumWidth(80)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        pal = getattr(self.win, "palette", None) or theme.SYNTRA
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        total = sum(s for _l, _r, s in self.steps) or 1.0
        width, middle = self.width() - 2.0, self.height() / 2
        bars = max(12, int(width // 6))
        fade = QLinearGradient(0, 0, width, 0)
        fade.setColorAt(0, QColor(pal.accent if self.lit else pal.muted))
        fade.setColorAt(1, QColor(pal.amber if self.lit else pal.muted))
        g.setPen(Qt.NoPen)
        g.setBrush(fade)
        g.setOpacity(1.0 if self.lit else .55)
        for i in range(bars):
            at = (i + .5) / bars * total
            up = down = 0.0
            for left, right, seconds in self.steps:
                if at < seconds:
                    up, down = left, right              # motor esquerdo para cima, direito para baixo
                    break
                at -= seconds
            high, low = max(1.5, up * (middle - 2)), max(1.5, down * (middle - 2))
            g.drawRoundedRect(QRectF(1 + i * width / bars, middle - high, width / bars * .6, high + low), 1.5, 1.5)


class MotorIcon(QWidget):
    """Controle em miniatura com os pontos que vão vibrar."""

    def __init__(self, win, spots) -> None:
        super().__init__()
        self.win = win
        self.spots = spots
        self.lit = False
        self.setFixedSize(54, 40)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        pal = getattr(self.win, "palette", None) or theme.SYNTRA
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        body = QPainterPath(QPointF(15, 9))
        body.cubicTo(QPointF(24, 6), QPointF(30, 6), QPointF(39, 9))
        body.cubicTo(QPointF(48, 9), QPointF(53, 34), QPointF(46, 36))
        body.cubicTo(QPointF(40, 38), QPointF(38, 27), QPointF(33, 27))
        body.lineTo(21, 27)
        body.cubicTo(QPointF(16, 27), QPointF(14, 38), QPointF(8, 36))
        body.cubicTo(QPointF(1, 34), QPointF(6, 9), QPointF(15, 9))
        g.setPen(QPen(QColor(pal.muted), 1.6))
        g.setBrush(Qt.NoBrush)
        g.drawPath(body)
        g.setPen(Qt.NoPen)
        tone = QColor(pal.accent if self.lit else pal.muted)
        for x, y in self.spots:
            halo = QColor(tone)
            halo.setAlpha(70 if self.lit else 0)
            g.setBrush(halo)
            g.drawEllipse(QPointF(x, y), 8, 8)
            g.setBrush(tone)
            g.drawEllipse(QPointF(x, y), 4, 4)


class VibeCard(QFrame):
    toggled = Signal(bool)

    def __init__(self, title: str, hint: str, checked: bool, art: QWidget) -> None:
        super().__init__()
        self.setObjectName("vibeCard")
        self.art = art
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(14, 12, 14, 12)
        self.column.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label(title, "h2"))
        if hint:
            words.addWidget(label(hint, "muted", wrap=True))
        self.switch = ToggleSwitch(checked=checked)
        self.switch.setAccessibleName(title)
        if isinstance(art, MotorIcon):
            top.addWidget(art)
        top.addLayout(words, 1)
        top.addWidget(self.switch)
        self.column.addLayout(top)
        self.switch.toggled.connect(self._show)
        self.switch.toggled.connect(self.toggled)
        self._show(checked)

    def add_effect_row(self, buttons: dict, current: str) -> tuple[QComboBox, QWidget]:
        """Desenho do efeito, o botão que dispara e o teste."""
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self.art, 1)
        combo = QComboBox()
        for key, name in buttons.items():
            combo.addItem(f"Botão {name}", key)
        combo.setCurrentIndex(combo.findData(current))
        row.addWidget(combo)
        test = button("Testar")
        row.addWidget(test)
        self.column.addLayout(row)
        return combo, test

    def _show(self, on: bool) -> None:
        self.art.lit = on
        self.art.update()
        self.setProperty("on", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
