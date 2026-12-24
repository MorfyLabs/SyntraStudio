"""Mostrador de bateria usado nas páginas do mouse, do fone e do controle."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import theme

LOW, MIDDLE = 20, 45


class BatteryGauge(QWidget):
    def __init__(self, win=None, width: int = 190, low: int = LOW, middle: int = MIDDLE) -> None:
        super().__init__()
        self.low, self.middle = low, middle
        self.win = win
        self.level: int | None = None
        self.charging = False
        self.caption = ""     # texto no lugar da porcentagem (controle que só informa faixas)
        self.setFixedSize(width, 34)
        self._name()

    def set_level(self, level: int | None, charging: bool = False, caption: str = "") -> None:
        level = None if level is None else max(0, min(100, int(level)))
        if (level, charging, caption) != (self.level, self.charging, self.caption):
            self.level, self.charging, self.caption = level, charging, caption
            self._name()
            self.update()

    def text(self) -> str:
        if self.caption:
            return self.caption
        if self.level is None:
            return "Sem leitura"
        return f"{self.level}%" + (" · carregando" if self.charging else "")

    def _name(self) -> None:
        self.setAccessibleName(f"Bateria: {self.text()}")

    def tone(self, level: int) -> str:
        return "#FF5A6E" if level <= self.low else "#FFB648" if level <= self.middle else "#3DE28B"

    def paintEvent(self, _ev) -> None:  # noqa: N802
        pal = getattr(self.win, "palette", None) or theme.SYNTRA
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        body = QRectF(2, 6, 56, 22)
        g.setPen(QPen(QColor(pal.muted), 2))
        g.setBrush(Qt.NoBrush)
        g.drawRoundedRect(body, 6, 6)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(pal.muted))
        g.drawRoundedRect(QRectF(body.right() + 2, 12, 4, 10), 2, 2)
        level = 100 if self.level is None and self.charging else self.level     # no cabo sem nível: cheia e verde
        if level:
            tone = QColor(self.tone(level))
            fill = QLinearGradient(body.left(), 0, body.right(), 0)
            fill.setColorAt(0, tone.darker(135))
            fill.setColorAt(1, tone)
            g.setBrush(fill)
            g.drawRoundedRect(QRectF(body.left() + 3, body.top() + 3, (body.width() - 6) * level / 100,
                                     body.height() - 6), 3, 3)
        g.setPen(QColor(pal.text))
        g.setFont(theme.display_font(12, QFont.Bold))
        g.drawText(QRectF(72, 0, self.width() - 72, 34), Qt.AlignVCenter | Qt.AlignLeft, self.text())
