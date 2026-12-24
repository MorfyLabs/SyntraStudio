"""A roda do mouse só rola a página: não muda deslizantes, números nem listas de escolha.

Sem isto, passar o mouse por cima de um controle enquanto se rola a tela mudava o valor sem querer.
O giro é entregue à área de rolagem mais próxima, como se o controle não existisse.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QWheelEvent, QWindow
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox,
                               QScrollBar, QWidget)

GUARDED = (QAbstractSlider, QAbstractSpinBox, QComboBox)


def guarded_owner(w: QObject | None) -> QWidget | None:
    """O controle protegido a que ``w`` pertence (ele mesmo, ou o campo de texto dentro de um número/lista)."""
    while isinstance(w, QWidget):
        if isinstance(w, QScrollBar):
            return None  # a barra de rolagem continua respondendo à roda
        if isinstance(w, GUARDED):
            return w
        if isinstance(w, QAbstractScrollArea):
            return None  # listas e áreas de rolagem de verdade rolam normalmente
        w = w.parentWidget()
    return None


def scroll_target(w: QWidget) -> QAbstractScrollArea | None:
    p = w.parentWidget()
    while p is not None and not isinstance(p, QAbstractScrollArea):
        p = p.parentWidget()
    return p


class WheelGuard(QObject):
    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() != QEvent.Wheel:
            return False
        if isinstance(obj, QWindow):  # o giro chega primeiro à janela: daqui se acha o componente embaixo do mouse
            obj = QApplication.widgetAt(event.globalPosition().toPoint())
        if not isinstance(obj, QWidget):
            return False
        owner = guarded_owner(obj)
        if owner is None:
            return False
        area = scroll_target(owner)
        if area is not None:
            view = area.viewport()
            pos = view.mapFromGlobal(event.globalPosition().toPoint())
            forwarded = QWheelEvent(pos, event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                                    event.buttons(), event.modifiers(), event.phase(), event.inverted())
            QApplication.sendEvent(view, forwarded)
        return True  # o controle nunca recebe o giro


def install(target) -> WheelGuard:
    """``target``: a janela nativa (``windowHandle()``). No aplicativo inteiro, o Python acordaria a cada evento."""
    guard = WheelGuard(target)
    target.installEventFilter(guard)
    return guard
