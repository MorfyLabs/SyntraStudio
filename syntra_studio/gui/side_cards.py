"""Cartões do pé da barra lateral: estado da detecção e versão do app (com aviso de atualização)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .widgets import icon_pixmap


class SideCard(QWidget):
    """Cartão: selo com ícone à esquerda, título e detalhe, e um ponto de estado ou uma etiqueta à direita."""

    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(64)
        self.setAttribute(Qt.WA_Hover, True)
        self._p = None
        self._color = "#888888"
        self._icon, self._title, self._detail, self._tag = "info", "", "", ""
        self._dot = True
        self._clickable = False
        self._hover = False
        self.compact = False  # janela estreita: só o selo com o ícone; o texto fica na dica
        self._tip = ""

    def set_compact(self, on: bool) -> None:
        self.compact = on
        self._set_tip()
        self.update()

    def _set_tip(self) -> None:
        self.setToolTip("\n".join(t for t in (self._title, self._detail, self._tip) if t) if self.compact else self._tip)

    def show_state(self, p, color: str, icon: str, title: str, detail: str, tip: str = "", clickable: bool = False,
                   tag: str = "", dot: bool = True) -> None:
        self._p, self._color, self._icon = p, color, icon
        self._title, self._detail, self._tag, self._dot = title, detail, tag, dot
        self._clickable = clickable
        self._tip = tip
        self._set_tip()
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
        self.setAccessibleName(f"{title}. {detail}")
        self.update()

    # -- eventos ---------------------------------------------------------------
    def enterEvent(self, ev) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._clickable and ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)

    # -- desenho ---------------------------------------------------------------
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self._p
        if p is None:
            return
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        accent = QColor(self._color)
        card = QRectF(self.rect()).adjusted(*((1, 1, -1, -1) if self.compact else (6, 1, -6, -1)))
        fill = QColor(p.raised)
        fill.setAlpha(150 if not self._hover or not self._clickable else 210)
        g.setBrush(fill)
        edge = QColor(p.line)
        if self._hover and self._clickable:
            edge = QColor(accent)
            edge.setAlpha(150)
        g.setPen(QPen(edge, 1))
        g.drawRoundedRect(card, 14, 14)

        badge = QRectF(card.center().x() - 19 if self.compact else card.left() + 11, card.center().y() - 19, 38, 38)
        tint = QColor(accent)
        tint.setAlpha(40)
        g.setPen(Qt.NoPen)
        g.setBrush(tint)
        g.drawRoundedRect(badge, 11, 11)
        pm = icon_pixmap(self._icon, accent, 20)
        g.drawPixmap(int(badge.center().x() - 10), int(badge.center().y() - 10), pm)
        if self.compact:
            if self._tag:  # versão nova: um ponto no canto do selo
                g.setBrush(accent)
                g.drawEllipse(QRectF(badge.right() - 6, badge.top() - 2, 9, 9))
            g.end()
            return

        right = card.right() - 12
        if self._tag:
            f = QFont()
            f.setPixelSize(10)
            f.setBold(True)
            f.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
            w = QFontMetricsF(f).horizontalAdvance(self._tag) + 14
            pill = QRectF(right - w, card.center().y() - 9, w, 18)
            g.setBrush(accent)
            g.drawRoundedRect(pill, 9, 9)
            g.setFont(f)
            g.setPen(QColor(p.on_accent))
            g.drawText(pill, Qt.AlignCenter, self._tag)
            right -= w + 8
        elif self._dot:
            g.setPen(Qt.NoPen)
            g.setBrush(accent)
            g.drawEllipse(QRectF(right - 8, card.center().y() - 4, 8, 8))
            right -= 18

        left = badge.right() + 11
        tf, df = QFont(), QFont()
        tf.setPixelSize(14)
        tf.setBold(True)
        df.setPixelSize(12)
        width = max(10.0, right - left)
        g.setFont(tf)
        g.setPen(QColor(p.text))
        title = QFontMetricsF(tf).elidedText(self._title, Qt.ElideRight, width)
        g.drawText(QRectF(left, card.center().y() - 19, width, 20), Qt.AlignLeft | Qt.AlignVCenter, title)
        g.setFont(df)
        g.setPen(QColor(p.muted))
        detail = QFontMetricsF(df).elidedText(self._detail, Qt.ElideRight, width)
        g.drawText(QRectF(left, card.center().y() + 1, width, 18), Qt.AlignLeft | Qt.AlignVCenter, detail)
        g.end()
