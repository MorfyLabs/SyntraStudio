"""Cartão "Syntra Mobile" dos Ajustes: liga a ponte, mostra o QR code, o endereço e o PIN."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .dialogs import ask
from .widgets import ToggleSwitch, button, label

if TYPE_CHECKING:
    from .app import MainWindow

QR_SIZE = 168


def qr_pixmap(text: str) -> QPixmap | None:
    """QR code preto no branco (o que a câmera do celular lê melhor, em qualquer tema)."""
    try:
        import segno
    except ImportError:
        return None
    matrix = segno.make(text, error="m").matrix
    n = len(matrix)
    border = 3
    img = QImage(n + 2 * border, n + 2 * border, QImage.Format_RGB32)
    img.fill(QColor("white"))
    g = QPainter(img)
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            if dark:
                g.fillRect(x + border, y + border, 1, 1, QColor("black"))
    g.end()
    return QPixmap.fromImage(img).scaled(QR_SIZE, QR_SIZE, Qt.KeepAspectRatio, Qt.FastTransformation)


class MobileBox(QWidget):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self.setObjectName("clear")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        col.addWidget(label("Controle o Syntra pelo navegador do celular, na mesma rede Wi-Fi deste PC. Não precisa "
                            "instalar nada no celular.", "small", wrap=True))
        self.switch = ToggleSwitch("Ligar o Syntra Mobile", win.prefs.mobile)
        self.switch.toggled.connect(self._toggle)
        col.addWidget(self.switch)
        self.full = ToggleSwitch("Controle total (a janela do PC no celular)", win.prefs.mobile_screen)
        self.full.toggled.connect(win.mobile.set_screen_enabled)
        col.addWidget(self.full)
        col.addWidget(label("Com o controle total, o celular pareado faz tudo o que se faz aqui com o mouse, com as "
                            "permissões de administrador do Syntra: apagar arquivos, gravar no teclado e no mouse e "
                            "criar macros que abrem programas.", "small", wrap=True))

        self.info = QWidget()
        self.info.setObjectName("clear")
        row = QHBoxLayout(self.info)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.qr = label()
        self.qr.setFixedSize(QR_SIZE, QR_SIZE)
        self.qr.setAccessibleName("QR code para abrir o Syntra Mobile no celular")
        row.addWidget(self.qr, 0, Qt.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(4)
        side.addWidget(label("Aponte a câmera para o QR code ou abra:", "small"))
        self.address = label("", "rowTitle")
        self.address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        side.addWidget(self.address)
        side.addWidget(label("PIN", "field"))
        self.pin = label("", "h1")
        self.pin.setTextInteractionFlags(Qt.TextSelectableByMouse)
        side.addWidget(self.pin)
        self.phones = label("", "small")
        side.addWidget(self.phones)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        new_pin = button("Gerar outro PIN")
        new_pin.clicked.connect(self._new_pin)
        self.forget = button("Desconectar celulares", "quiet")
        self.forget.clicked.connect(self._forget)
        buttons.addWidget(new_pin)
        buttons.addWidget(self.forget)
        buttons.addStretch()
        side.addLayout(buttons)
        side.addStretch()
        row.addLayout(side, 1)
        col.addWidget(self.info)

        self.note = label("", "small", wrap=True)
        col.addWidget(self.note)
        self.error = label("", "error", wrap=True)
        col.addWidget(self.error)
        self._shown = ""
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.refresh()
        self._timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(ev)

    def _toggle(self, on: bool) -> None:
        self.win.mobile.set_enabled(on)
        self.refresh()

    def _new_pin(self) -> None:
        self.win.mobile.pairing.new_pin()
        self.refresh()

    def _forget(self) -> None:
        if ask(self.win, "Desconectar celulares",
               "Todos os celulares pareados vão precisar do PIN de novo.", "Desconectar"):
            self.win.mobile.pairing.forget_all()
            self.refresh()

    def refresh(self) -> None:
        for switch, on in ((self.switch, self.win.prefs.mobile), (self.full, self.win.prefs.mobile_screen)):
            if switch.isChecked() != on:
                switch.blockSignals(True)
                switch.setChecked(on)
                switch.blockSignals(False)
                switch.update()
        mobile = self.win.mobile
        running = mobile.server.running
        urls = mobile.server.urls() if running else []
        self.info.setVisible(running and bool(urls))
        self.error.setText(mobile.error or ("Este PC não está em uma rede local (Wi-Fi ou cabo)."
                                            if running and not urls else ""))
        self.error.setVisible(bool(self.error.text()))
        self.note.setText("O Syntra libera a porta no Firewall só para a rede local marcada como Privada no Windows. "
                          "A conexão não é criptografada: use só na sua rede de casa." if running else "")
        self.note.setVisible(running)
        if not (running and urls):
            return
        pin = mobile.pairing.pin
        others = f"\nOutros endereços deste PC: {', '.join(urls[1:])}" if len(urls) > 1 else ""
        self.address.setText(urls[0] + others)
        self.pin.setText(f"{pin[:3]} {pin[3:]}")
        n = len(mobile.pairing.phones)
        names = ", ".join(str(p.get("name"))[:16] for p in mobile.pairing.phones[-3:])
        self.phones.setText(f"{n} celular{'es' if n != 1 else ''} pareado{'s' if n != 1 else ''}"
                            + (f": {names}" if n else ""))
        self.forget.setEnabled(n > 0)
        text = f"{urls[0]}#pin={pin}"
        if text != self._shown:
            self._shown = text
            pixmap = qr_pixmap(text)
            self.qr.setVisible(pixmap is not None)
            if pixmap is not None:
                self.qr.setPixmap(pixmap)
