"""Controle total pelo celular: a janela do Syntra vira imagem e os toques viram mouse e teclado.

Só a janela do Syntra (com os menus e diálogos dela) aparece e recebe os toques; nada do resto do Windows. Com a
janela na bandeja ou minimizada, ela é montada sem aparecer no monitor e volta ao que era quando o celular sai."""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import TYPE_CHECKING

import shiboken6
from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QMimeData, QObject, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import (QContextMenuEvent, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QImage,
                           QKeyEvent, QMouseEvent, QPainter, QWheelEvent)
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMenu, QWidget

from ..mobile_server import ActionError

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)

IDLE = 8.0          # segundos sem o celular pedir a tela: volta tudo ao que era
MAX_WIDTH = 1600    # largura máxima da imagem enviada
QUALITY = 75
MAX_TEXT = 500
# nome -> (tecla do Qt, código virtual do Windows, texto)
KEYS = {"enter": (Qt.Key_Return, 0x0D, "\r"), "backspace": (Qt.Key_Backspace, 0x08, "\b"),
        "tab": (Qt.Key_Tab, 0x09, "\t"), "esc": (Qt.Key_Escape, 0x1B, "\x1b"), "delete": (Qt.Key_Delete, 0x2E, ""),
        "left": (Qt.Key_Left, 0x25, ""), "up": (Qt.Key_Up, 0x26, ""), "right": (Qt.Key_Right, 0x27, ""),
        "down": (Qt.Key_Down, 0x28, ""), "home": (Qt.Key_Home, 0x24, ""), "end": (Qt.Key_End, 0x23, ""),
        "space": (Qt.Key_Space, 0x20, " "), "pageup": (Qt.Key_PageUp, 0x21, ""),
        "pagedown": (Qt.Key_PageDown, 0x22, ""), **{f"f{i}": (getattr(Qt, f"Key_F{i}"), 0x6F + i, "") for i in range(1, 13)}}
MODIFIERS = {"ctrl": Qt.ControlModifier, "shift": Qt.ShiftModifier, "alt": Qt.AltModifier, "win": Qt.MetaModifier}

_injecting: "RemoteScreen | None" = None


def take_drag(mime: QMimeData) -> bool:
    """Para quem vai começar um arrastar-e-soltar: se o toque veio do celular, o ``QDrag`` do Windows (que segue o
    mouse de verdade) não serve. Guarda os dados e solta onde o dedo levantar. ``True`` = não criar o ``QDrag``."""
    if _injecting is None:
        return False
    _injecting.drag = mime
    return True


class RemoteScreen(QObject):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.active = False
        self.drag: QMimeData | None = None
        self._offscreen = False
        self._before = "visible"
        self._native = False
        self._seen = 0.0
        self._image: QImage | None = None
        self._jpeg = b""
        self._frame = int(time.time()) % 100000 * 10  # não repete o número depois de reabrir o app
        self._queue: deque = deque()
        self._grab: QWidget | None = None
        self._last_tap = (0.0, None, QPoint())
        self._marked: list[QWidget] = []
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._expire)

    # ================================================================ sessão
    def touch(self) -> None:
        self._seen = time.monotonic()
        if not self.active:
            app = QApplication.instance()
            self.active = True
            self._native = app.testAttribute(Qt.AA_DontUseNativeDialogs)
            app.setAttribute(Qt.AA_DontUseNativeDialogs, True)  # diálogos do Windows não entram na imagem
            self._before = ("hidden" if not self.win.isVisible()
                            else "minimized" if self.win.isMinimized() else "visible")
            app.installEventFilter(self)
            self._timer.start()
            log.info("Syntra Mobile: controle total em uso")
        if not self.win.isVisible() or self.win.isMinimized():
            self._go_offscreen()

    def _go_offscreen(self) -> None:
        win = self.win
        size = win.size()
        self._offscreen = True
        win.hide()
        win.setAttribute(Qt.WA_DontShowOnScreen, True)
        win.setWindowState(Qt.WindowNoState)
        if size.width() < 1000 or size.height() < 640:
            size.setWidth(1280)
            size.setHeight(800)
        win.resize(size)
        win.show()

    def release(self) -> None:
        """Fim do controle remoto (celular saiu, a pessoa abriu a janela no PC ou o app vai fechar)."""
        if not self.active:
            return
        self.active = False
        self._timer.stop()
        self._queue.clear()
        self.drag = self._grab = None
        self._image, self._jpeg = None, b""
        app = QApplication.instance()
        app.removeEventFilter(self)
        app.setAttribute(Qt.AA_DontUseNativeDialogs, self._native)
        for w in self._marked:
            if shiboken6.isValid(w):
                w.setAttribute(Qt.WA_DontShowOnScreen, False)
        self._marked.clear()
        if self._offscreen:
            self._offscreen = False
            self.win.hide()
            self.win.setAttribute(Qt.WA_DontShowOnScreen, False)
            if self._before == "minimized":
                self.win.showMinimized()

    def _expire(self) -> None:
        if time.monotonic() - self._seen > IDLE:
            self.release()

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        # com a janela fora do monitor, os menus e diálogos dela também não podem aparecer lá
        if ev.type() == QEvent.Show and self._offscreen and isinstance(obj, QWidget) and self._is_extra(obj):
            obj.setAttribute(Qt.WA_DontShowOnScreen, True)
            self._marked.append(obj)
        return False

    # ================================================================ imagem
    def _is_extra(self, w: QWidget) -> bool:
        return (w is not self.win and w.isWindow()
                and (isinstance(w, (QDialog, QMenu)) or w.windowType() == Qt.Popup))

    def layers(self) -> list[tuple[QWidget, QPoint]]:
        """(janela, posição dentro da imagem), do fundo para a frente: a principal, diálogos e menus."""
        win = self.win
        origin = win.mapToGlobal(QPoint(0, 0))
        extra = [w for w in QApplication.topLevelWidgets() if w.isVisible() and self._is_extra(w)]
        modal, popup = QApplication.activeModalWidget(), QApplication.activePopupWidget()
        extra.sort(key=lambda w: (w is popup, w.windowType() == Qt.Popup, w is modal))
        out = [(win, QPoint(0, 0))]
        for w in extra:
            p = w.mapToGlobal(QPoint(0, 0)) - origin
            out.append((w, QPoint(max(0, min(p.x(), win.width() - w.width())),
                                  max(0, min(p.y(), win.height() - w.height())))))
        return out

    def frame(self, since: int) -> tuple[int, bytes] | None:
        """(número do quadro, JPEG) ou ``None`` se nada mudou desde ``since``."""
        self.touch()
        layers = self.layers()
        image = self.win.grab().toImage()
        if len(layers) > 1:
            g = QPainter(image)
            for w, at in layers[1:]:
                g.drawPixmap(at, w.grab())
            g.end()
        if self._image is None or image != self._image:
            self._image = image
            out = image if image.width() <= MAX_WIDTH else image.scaledToWidth(MAX_WIDTH, Qt.SmoothTransformation)
            data = QByteArray()
            buf = QBuffer(data)
            buf.open(QIODevice.WriteOnly)
            out.save(buf, "JPG", QUALITY)
            self._jpeg = bytes(data.data())
            self._frame += 1
        return None if since == self._frame else (self._frame, self._jpeg)

    # ================================================================ toques e teclas
    def input(self, args: dict) -> None:
        """Valida e põe na fila. Roda depois de responder: um clique pode abrir um diálogo que espera resposta."""
        kind = args.get("type")
        if kind in ("tap", "menu", "down", "move", "up", "wheel"):
            x, y = args.get("x"), args.get("y")
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in (x, y)):
                raise ActionError("Toque fora da tela.")
            item = (kind, float(x), float(y), 0)
            if kind == "wheel":
                dy = args.get("dy")
                if not isinstance(dy, (int, float)) or isinstance(dy, bool):
                    raise ActionError("Rolagem inválida.")
                item = (kind, float(x), float(y), max(-2400, min(2400, int(dy))))
        elif kind == "text":
            text = args.get("text")
            if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
                raise ActionError("Texto inválido.")
            item = (kind, text)
        elif kind == "key":
            key = str(args.get("key", "")).lower()
            mods = args.get("mods") or []
            single = len(key) == 1 and key.isascii() and key.isalnum()
            if not (key in KEYS or single) or not isinstance(mods, list) or any(m not in MODIFIERS for m in mods):
                raise ActionError("Tecla desconhecida.")
            item = (kind, key, mods)
        else:
            raise ActionError("Comando de tela desconhecido.")
        self.touch()
        if len(self._queue) > 200:
            raise ActionError("O PC ainda está respondendo aos toques anteriores.")
        self._queue.append(item)
        QTimer.singleShot(0, self._drain)

    def _drain(self) -> None:
        global _injecting
        if not self._queue or not self.active:
            return
        item = self._queue.popleft()
        if self._queue:  # agenda antes: se o toque abrir um diálogo, o laço dele continua a fila
            QTimer.singleShot(0, self._drain)
        previous, _injecting = _injecting, self
        try:
            if item[0] == "text":
                for ch in item[1]:
                    self._send_key(ord(ch.upper()) if ch.isascii() else 0, 0, ch, Qt.NoModifier)
            elif item[0] == "key":
                self._key(item[1], item[2])
            else:
                self._pointer(*item)
        finally:
            _injecting = previous

    def _hit(self, fx: float, fy: float) -> tuple[QWidget, QWidget, QPoint] | None:
        """(janela, componente, posição global) debaixo do ponto da imagem."""
        p = QPoint(round(fx * (self.win.width() - 1)), round(fy * (self.win.height() - 1)))
        for top, at in reversed(self.layers()):
            if QRect(at, top.size()).contains(p):
                local = p - at
                return top, top.childAt(local) or top, top.mapToGlobal(local)
        return None

    def _pointer(self, kind: str, fx: float, fy: float, dy: int) -> None:
        hit = self._hit(fx, fy)
        if hit is None:
            return
        top, widget, at = hit
        if kind == "move":
            if self.drag is None and self._alive():
                self._mouse(self._grab, QEvent.MouseMove, at, Qt.NoButton, Qt.LeftButton)
            return
        if kind == "up":
            mime, self.drag = self.drag, None
            self._release(at)
            self._pick_item(top, at)
            if mime is not None:
                self._drop(widget, at, mime)
            return
        popup = QApplication.activePopupWidget()
        if popup is not None and top.windowType() != Qt.Popup:
            if kind in ("tap", "down", "menu"):
                popup.close()  # como no PC: clicar fora fecha o menu
            return
        modal = QApplication.activeModalWidget()
        if popup is None and modal is not None and top is self.win:
            return
        if kind == "wheel":
            event = QWheelEvent(QPointF(widget.mapFromGlobal(at)), QPointF(at), QPoint(), QPoint(0, dy),
                                Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            QApplication.sendEvent(widget, event)
            return
        self._mouse(widget, QEvent.MouseMove, at, Qt.NoButton, Qt.NoButton)
        self._focus(widget)
        if kind == "menu":
            self._mouse(widget, QEvent.MouseButtonPress, at, Qt.RightButton, Qt.RightButton)
            if shiboken6.isValid(widget):
                self._mouse(widget, QEvent.MouseButtonRelease, at, Qt.RightButton, Qt.NoButton)
            if shiboken6.isValid(widget):
                QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Mouse, widget.mapFromGlobal(at), at))
            return
        when, last, where = self._last_tap
        double = last is widget and time.monotonic() - when < 0.45 and (at - where).manhattanLength() < 12
        self._last_tap = (0.0 if double else time.monotonic(), widget, at)
        self._grab = widget
        self._mouse(widget, QEvent.MouseButtonDblClick if double else QEvent.MouseButtonPress, at,
                    Qt.LeftButton, Qt.LeftButton)
        if kind == "tap":
            self.drag = None
            self._release(at)
            self._pick_item(top, at)

    def _alive(self) -> bool:
        return self._grab is not None and shiboken6.isValid(self._grab)

    def _release(self, at: QPoint) -> None:
        # o dedo sai antes de mandar o evento: o clique pode abrir um diálogo que só devolve depois, e os
        # próximos toques (os do próprio diálogo) já chegam enquanto isso
        grabbed = self._grab if self._alive() else None
        self._grab = None
        if grabbed is not None:
            self._mouse(grabbed, QEvent.MouseButtonRelease, at, Qt.LeftButton, Qt.NoButton)

    @staticmethod
    def _pick_item(popup: QWidget, at: QPoint) -> None:
        """Lista suspensa que ficou aberta depois do toque num item: escolhe o item. No Windows a lista pode ignorar
        um soltar que chega logo depois de abrir ou conforme onde está o ponteiro de verdade do PC."""
        if not shiboken6.isValid(popup) or not popup.isVisible():
            return
        combo = popup.parentWidget()
        if not isinstance(combo, QComboBox):
            return
        viewport = combo.view().viewport()
        local = viewport.mapFromGlobal(at)
        if not viewport.rect().contains(local):
            return
        index = combo.view().indexAt(local)
        if not index.isValid():
            index = combo.view().currentIndex()  # entre duas linhas: vale o item marcado, como no Qt
        if not index.isValid() or not index.flags() & Qt.ItemIsEnabled:
            return
        row = index.row()
        combo.hidePopup()
        combo.setCurrentIndex(row)
        combo.activated.emit(row)
        combo.textActivated.emit(combo.itemText(row))

    @staticmethod
    def _mouse(widget: QWidget, kind, at: QPoint, button, buttons) -> None:
        event = QMouseEvent(kind, QPointF(widget.mapFromGlobal(at)), QPointF(widget.window().mapFromGlobal(at)),
                            QPointF(at), button, buttons, Qt.NoModifier)
        QApplication.sendEvent(widget, event)

    @staticmethod
    def _focus(widget: QWidget) -> None:
        w = widget
        while w is not None:
            if w.isEnabled() and w.focusPolicy() & Qt.ClickFocus:
                w.setFocus(Qt.MouseFocusReason)
                return
            if w.isWindow():
                return
            w = w.parentWidget()

    @staticmethod
    def _drop(widget: QWidget, at: QPoint, mime: QMimeData) -> None:
        while widget is not None and not widget.acceptDrops():
            widget = widget.parentWidget()
        if widget is None:
            return
        local = widget.mapFromGlobal(at)
        enter = QDragEnterEvent(local, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(widget, enter)
        if not enter.isAccepted():
            QApplication.sendEvent(widget, QDragLeaveEvent())
            return
        QApplication.sendEvent(widget, QDragMoveEvent(local, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))
        QApplication.sendEvent(widget, QDropEvent(QPointF(local), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier))

    def _key(self, key: str, mods: list[str]) -> None:
        flags = Qt.NoModifier
        for m in mods:
            flags |= MODIFIERS[m]
        if key in KEYS:
            code, vk, text = KEYS[key]
        else:
            code, vk, text = ord(key.upper()), ord(key.upper()), key.upper() if "shift" in mods else key
        if flags & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            text = ""  # atalho não digita letra
        self._send_key(int(code), vk, text, flags)

    def _send_key(self, code: int, vk: int, text: str, flags) -> None:
        target = QWidget.keyboardGrabber()
        if target is None:
            top = QApplication.activePopupWidget() or QApplication.activeModalWidget() or self.win
            target = top.focusWidget() or top
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            if not shiboken6.isValid(target):
                return
            QApplication.sendEvent(target, QKeyEvent(kind, code, flags, 0, vk, 0, text))
