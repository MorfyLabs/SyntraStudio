"""Diálogos dentro da própria janela do app (nada de janela com a barra de título do Windows).

Um fundo escurecido cobre a janela (a barra de título fica livre para mover e minimizar) e o conteúdo aparece num
cartão no centro. ``Dialog`` é a base para qualquer conteúdo, com a mesma forma de usar do ``QDialog``
(``exec``/``accept``/``reject``/``show``/``close``). ``ask``, ``notify`` e ``get_text`` são os
atalhos prontos. Enquanto um diálogo está aberto o teclado fica preso nele.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QEventLoop, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)
from shiboken6 import isValid

from . import glass
from .widgets import button, label

_MARGIN = 16          # folga mínima entre o cartão e a borda da janela
_PAD = (28, 24, 28, 22)


class _Card(QWidget):
    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(glass.current.raised))  # base opaca: o vidro sozinho deixava o texto de trás aparecer
        g.drawRoundedRect(r, 18, 18)
        glass.panel(g, r, glass.current, radius=18)
        g.end()


class _Frameless(QDialog):
    """Só para quando não há janela visível (ex.: erro antes de a janela abrir)."""

    def __init__(self, content: "Dialog") -> None:
        super().__init__(None, Qt.Dialog | Qt.FramelessWindowHint)
        self.content = content

    def reject(self) -> None:
        if self.content.dismissable:
            self.content.reject()


class _Overlay(QWidget):
    """Fundo escurecido com o cartão no centro, dentro da janela."""

    stack: list["_Overlay"] = []

    def __init__(self, host: QWidget, content: "Dialog") -> None:
        super().__init__(host)
        self.host, self.content = host, content
        self._last_focus = None
        self._previous = QApplication.focusWidget()
        self.setAttribute(Qt.WA_NoMousePropagation)
        self.setFocusPolicy(Qt.StrongFocus)
        self.card = _Card(self)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(*_PAD)
        lay.addWidget(content)
        content.show()
        _Overlay.stack.append(self)
        host.installEventFilter(self)
        content.installEventFilter(self)
        QApplication.instance().focusChanged.connect(self._guard)

    # -- geometria ---------------------------------------------------------
    def place(self) -> None:
        bar = getattr(self.host, "titlebar", None)
        top = bar.mapTo(self.host, bar.rect().bottomLeft()).y() + 1 if bar is not None else 0
        self.setGeometry(0, top, self.host.width(), self.host.height() - top)
        w = min(self.content.card_width, self.width() - 2 * _MARGIN)
        inner = w - _PAD[0] - _PAD[2]
        room = self.height() - 2 * _MARGIN - _PAD[1] - _PAD[3]
        h = self.content.fit(inner, room) + _PAD[1] + _PAD[3]
        x, y = (self.width() - w) // 2, max(_MARGIN, (self.height() - h) // 3)
        self.card.setGeometry(x, y, w, h)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if (obj is self.host and ev.type() == QEvent.Resize) or (obj is self.content and ev.type() == QEvent.LayoutRequest):
            self.place()
        return False

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.fillRect(self.rect(), QColor(4, 6, 14, 165))
        g.end()

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        ev.accept()

    def wheelEvent(self, ev) -> None:  # noqa: N802
        ev.accept()

    # -- teclado -----------------------------------------------------------
    def event(self, ev) -> bool:
        if ev.type() == QEvent.ShortcutOverride:  # F5 e outros atalhos da janela não disparam com o diálogo aberto
            ev.accept()
            return True
        return super().event(ev)

    def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802
        """Tab e Shift+Tab dão a volta dentro do diálogo."""
        chain, w = [], self.nextInFocusChain()
        while w is not self:
            if self.isAncestorOf(w) and w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.TabFocus \
                    and w.focusProxy() is None:
                chain.append(w)
            w = w.nextInFocusChain()
        if chain:
            now = QApplication.focusWidget()
            step = 1 if forward else -1
            i = chain.index(now) + step if now in chain else (0 if forward else -1)
            chain[i % len(chain)].setFocus(Qt.TabFocusReason if forward else Qt.BacktabFocusReason)
        return True

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        ev.accept()  # nada sobe para a janela
        if ev.key() == Qt.Key_Escape:
            if self.content.dismissable:
                self.content.reject()
        elif ev.key() in (Qt.Key_Return, Qt.Key_Enter) and not ev.isAutoRepeat():
            self.content.on_return(QApplication.focusWidget())

    def _guard(self, _old, new) -> None:
        if not self.stack or self.stack[-1] is not self:
            return
        if new is not None and self.isAncestorOf(new):
            self._last_focus = new
        elif (new is None and self.host.isActiveWindow()) or (new is not None and new.window() is self.host):
            QTimer.singleShot(0, self, self.take_focus)

    def take_focus(self) -> None:
        if not self.stack or self.stack[-1] is not self:
            return
        now = QApplication.focusWidget()
        if now is not None and self.isAncestorOf(now):
            return
        for w in (self._last_focus, self.content.initial_focus, self):
            if w is not None and isValid(w) and w.isVisible() and w.isEnabled():
                w.setFocus()
                return

    # -- abrir e fechar ----------------------------------------------------
    def open(self) -> None:
        self.ensurePolished()
        self.show()
        self.place()
        self.raise_()
        self.take_focus()

    def _done(self, ok: bool) -> None:
        self.content.done(ok)

    def dismiss(self) -> None:
        """Tira da tela sem destruir o conteúdo (quem chamou ainda lê a escolha depois)."""
        if self in self.stack:
            self.stack.remove(self)
        QApplication.instance().focusChanged.disconnect(self._guard)
        self.host.removeEventFilter(self)
        self.content.removeEventFilter(self)
        self.hide()
        self.content.hide()
        self.content.setParent(None)
        self.deleteLater()
        if self.stack and isValid(self.stack[-1]):
            self.stack[-1].take_focus()
        elif self._previous is not None and isValid(self._previous):
            self._previous.setFocus()


class Dialog(QWidget):
    """Conteúdo de um diálogo. ``card_width`` é a largura do cartão; ``dismissable`` diz se o Esc fecha."""

    card_width = 440
    dismissable = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__()  # sem pai: só vira filho do fundo escurecido quando abre
        self.setObjectName("clear")
        self._anchor = parent
        self._shell = None
        self._loop: QEventLoop | None = None
        self._result: bool | None = None
        self.primary: QPushButton | None = None
        self.initial_focus: QWidget | None = None
        self.min_height = 0
        if parent is not None:
            parent.destroyed.connect(self._parent_gone)

    def setMinimumSize(self, w: int, h: int) -> None:  # noqa: N802 - tamanho preferido do cartão
        self.card_width, self.min_height = w, h

    def setMinimumWidth(self, w: int) -> None:  # noqa: N802
        self.card_width = w

    def buttons_row(self, *buttons: QPushButton) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        for b in buttons:
            row.addWidget(b)
        return row

    def fit(self, width: int, room: int) -> int:
        """Altura do conteúdo para ``width``, sem passar de ``room``."""
        for w in [self] + self.findChildren(QWidget):
            w.ensurePolished()
        lay = self.layout()
        lay.invalidate()
        h = lay.totalHeightForWidth(width) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        return min(room, max(h, self.min_height - _PAD[1] - _PAD[3]))

    def on_return(self, focus: QWidget | None) -> None:
        if isinstance(focus, QAbstractButton) and self.isAncestorOf(focus):
            focus.click()
        elif self.primary is not None and self.primary.isEnabled():
            self.primary.click()

    def on_done(self, ok: bool) -> None:
        """Limpeza de quem herda; roda uma vez por abertura, seja qual for o jeito de fechar."""

    def _host(self) -> QWidget | None:
        a = self._anchor
        host = a.window() if a is not None and isValid(a) else None
        return host if host is not None and host.isVisible() else None

    def show(self) -> None:
        # dentro do fundo escurecido, ``show`` é o do QWidget comum
        if self.parentWidget() is not None:
            super().show()
            return
        self._result = None
        host = self._host()
        if host is None:
            return
        theme = getattr(host, "theme_widget", None)
        if theme:
            theme(self)
        self._shell = _Overlay(host, self)
        self._shell.destroyed.connect(self._shell_gone)
        self._shell.open()

    def exec(self) -> bool:
        self.show()
        if self._shell is None:
            return self._exec_frameless()
        if self._result is None:
            self._loop = QEventLoop()
            self._loop.exec()
            self._loop = None
        return bool(self._result)

    def _exec_frameless(self) -> bool:
        self._result = None
        box = _Frameless(self)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(*_PAD)
        lay.addWidget(self)
        super().show()
        box.resize(self.card_width, self.fit(self.card_width - _PAD[0] - _PAD[2], 700) + _PAD[1] + _PAD[3])
        if self.initial_focus is not None:
            self.initial_focus.setFocus()
        self._shell = box
        box.exec()
        self._shell = None
        self.setParent(None)
        return bool(self._result)

    def done(self, ok: bool) -> None:
        if self._result is not None:
            return
        self._result = bool(ok)
        shell, self._shell = self._shell, None
        if isinstance(shell, _Frameless):
            shell.done(int(ok))
        elif shell is not None and isValid(shell):
            shell.dismiss()
        self.on_done(bool(ok))
        if self._loop is not None:
            self._loop.quit()

    def accept(self) -> None:
        self.done(True)

    def reject(self) -> None:
        self.done(False)

    def close(self) -> bool:
        self.done(False)
        return True

    def _parent_gone(self) -> None:
        if isValid(self):
            self.reject()

    def _shell_gone(self) -> None:
        # a janela inteira foi destruída com o diálogo aberto
        self._shell = None
        if self._result is None:
            self._result = False
            if self._loop is not None:
                self._loop.quit()


class _Text(QScrollArea):
    """Texto do diálogo: sempre inteiro; rola quando não cabe na janela."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.viewport().setObjectName("clear")
        self.setFrameShape(QScrollArea.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWidgetResizable(True)
        self.body = label(text, "muted", wrap=True)
        self.body.setTextFormat(Qt.PlainText)
        self.body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.setFocusPolicy(Qt.NoFocus)
        self.setWidget(self.body)

    def fit(self, width: int, room: int) -> None:
        self.body.ensurePolished()
        need = self.body.heightForWidth(width)
        # a barra de rolagem só existe quando o texto não cabe (senão ela rouba largura e corta o fim)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if need > room else Qt.ScrollBarAlwaysOff)
        if need > room:  # vai ter barra de rolagem: o texto fica um pouco mais estreito
            bar = self.verticalScrollBar().sizeHint().width()
            need = self.body.heightForWidth(width - bar)
            self.setFocusPolicy(Qt.TabFocus)  # rola também pelo teclado
        self.body.setMinimumHeight(need)
        self.setFixedHeight(max(0, min(need, room)))


class _Message(Dialog):
    def __init__(self, parent: QWidget | None, title: str, text: str, ok: str, cancel: str | None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        head = label(title, "h2", wrap=True)
        head.setTextFormat(Qt.PlainText)
        lay.addWidget(head)
        self.text = _Text(text)
        lay.addWidget(self.text)
        lay.addSpacing(12)
        o = button(ok, "primary")
        o.clicked.connect(self.accept)
        self.primary = self.initial_focus = o
        row = [o]
        if cancel:
            c = button(cancel, "quiet")
            c.clicked.connect(self.reject)
            row.insert(0, c)
            # em pergunta o foco inicial fica em "Cancelar" (ações que apagam ou gravam não disparam com Enter)
            self.initial_focus = c
        lay.addLayout(self.buttons_row(*row))

    def fit(self, width: int, room: int) -> int:
        self.text.setFixedHeight(0)
        rest = super().fit(width, 100000)
        self.text.fit(width, max(60, room - rest))
        return super().fit(width, room)


def ask(parent: QWidget | None, title: str, text: str, ok: str = "Continuar", cancel: str = "Cancelar") -> bool:
    """Pergunta de confirmação. Devolve True se a pessoa escolheu ``ok``."""
    return _Message(parent, title, text, ok, cancel).exec()


def notify(parent: QWidget | None, title: str, text: str, ok: str = "Entendi") -> None:
    """Aviso com um botão só."""
    _Message(parent, title, text, ok, None).exec()


class NameDialog(Dialog):
    """Pede um nome (obrigatório, até 40 letras)."""

    def __init__(self, parent: QWidget, title: str, prompt: str, value: str, ok: str) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(label(title, "h2", wrap=True))
        lay.addWidget(label(prompt, "muted", wrap=True))
        self.edit = QLineEdit(value)
        self.edit.setMaxLength(40)
        self.edit.setAccessibleName(prompt)
        lay.addWidget(self.edit)
        self.err = label("", "error")
        lay.addWidget(self.err)
        c = button("Cancelar", "quiet")
        c.clicked.connect(self.reject)
        s = button(ok, "primary")
        s.clicked.connect(self._ok)
        self.primary = s
        self.initial_focus = self.edit
        lay.addLayout(self.buttons_row(c, s))

    def _ok(self) -> None:
        if not self.edit.text().strip():
            self.err.setText("Digite um nome.")
            return
        self.accept()

    @classmethod
    def ask(cls, parent, title, prompt, value="", ok="Salvar") -> str | None:
        d = cls(parent, title, prompt, value, ok)
        d.edit.selectAll()
        return d.edit.text().strip() if d.exec() else None


def get_text(parent: QWidget, title: str, prompt: str, text: str = "") -> tuple[str, bool]:
    """Mesma resposta do ``QInputDialog.getText``: (texto, confirmou)."""
    name = NameDialog.ask(parent, title, prompt, text, "OK")
    return (name, True) if name is not None else ("", False)


# -- atalhos com a mesma forma do QMessageBox (trocar a chamada sem mexer no resto do código) -----------------
def question(parent, title: str, text: str, *_unused):
    """Como ``QMessageBox.question``: devolve ``QMessageBox.Yes`` ou ``QMessageBox.No``."""
    from PySide6.QtWidgets import QMessageBox
    return QMessageBox.Yes if ask(parent, title, text, "Sim", "Não") else QMessageBox.No


def warning(parent, title: str, text: str, *buttons):
    """Aviso (um botão); com botões Sim/Não vira pergunta."""
    if buttons:
        return question(parent, title, text)
    notify(parent, title, text)
    return None


information = warning
critical = warning
