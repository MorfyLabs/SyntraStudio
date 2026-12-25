"""Marcar a barra de vida: fotografa o jogo, a pessoa arrasta um retângulo em cima da barra cheia."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import hud, screen_fx
from .widgets import button, label

WAIT = 7  # segundos para voltar ao jogo


class Picker(QWidget):
    """A foto da tela reduzida à largura do cartão; arrastar escolhe o retângulo (frações da foto)."""

    picked = Signal(tuple)

    def __init__(self) -> None:
        super().__init__()
        self._pix = QPixmap()
        self._from: QPoint | None = None
        self._box = QRect()
        self.setCursor(Qt.CrossCursor)
        self.setAccessibleName("Arraste em cima da barra de vida")

    def show_image(self, width: int, height: int, rgb: bytes) -> None:
        self._pix = QPixmap.fromImage(QImage(rgb, width, height, width * 3, QImage.Format_RGB888).copy())
        self._box = QRect()
        self._fit()
        self.update()

    def _fit(self) -> None:
        if not self._pix.isNull() and self.width() > 0:
            self.setFixedHeight(round(self.width() * self._pix.height() / self._pix.width()))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(640, 360)

    def resizeEvent(self, e) -> None:  # noqa: N802
        self._fit()
        super().resizeEvent(e)

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), self._pix)
        if not self._box.isEmpty():
            p.setPen(QPen(QColor("#00e5ff"), 2))
            p.drawRect(self._box)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self._from = e.position().toPoint()
        self._box = QRect()
        self.update()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._from is not None:
            self._box = QRect(self._from, e.position().toPoint()).normalized() & self.rect()
            self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self._from = None
        if self._box.width() >= 6 and self._box.height() >= 2:
            self.choose(self._box)

    def choose(self, box: QRect) -> None:
        self.picked.emit((box.x() / self.width(), box.y() / self.height(), box.width() / self.width(),
                          box.height() / self.height()))


class HealthMarker(QWidget):
    def __init__(self, win, info, save) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win, self.info, self._save = win, info, save
        self.capture = screen_fx.capture_full
        self.shot: tuple[int, int, bytes] | None = None
        self.left = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(label("Vida do personagem", "field"))
        self.status = label("", "muted", wrap=True)
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.mark_button = button("Marcar a barra de vida")
        self.mark_button.clicked.connect(self.start)
        row.addWidget(self.mark_button)
        self.remove_button = button("Remover marcação", "quiet")
        self.remove_button.clicked.connect(self._remove)
        row.addWidget(self.remove_button)
        row.addStretch()
        root.addLayout(row)
        self.picker = Picker()
        self.picker.picked.connect(self._picked)
        self.picker.hide()
        root.addWidget(self.picker)
        self._describe()

    def _describe(self, text: str = "") -> None:
        marked = self.win.games.health_mark(self.info.id) is not None
        self.remove_button.setVisible(marked)
        self.status.setText(text or (
            "Barra marcada: a vida aparece no teclado (fileira F), nas fans e nas fitas, com efeito de dano e de "
            "vida baixa." if marked else
            "Com a vida cheia na tela, clique no botão, volte ao jogo e espere a foto. Depois arraste em cima da "
            "barra (ou anel, ou corações) aqui no Syntra."))

    def start(self) -> None:
        self.picker.hide()
        self.left = WAIT
        self.mark_button.setEnabled(False)
        self._describe(f"Volte para o jogo com a vida cheia. Foto em {self.left} s…")
        self.timer.start(1000)

    def _tick(self) -> None:
        self.left -= 1
        if self.left > 0:
            self._describe(f"Volte para o jogo com a vida cheia. Foto em {self.left} s…")
            return
        self.timer.stop()
        self.mark_button.setEnabled(True)
        self.shot = self.capture()
        if self.shot is None or max(self.shot[2][::997]) < 20:
            self.shot = None
            self._describe("A foto saiu preta. Ponha o jogo em tela cheia sem borda e tente de novo.")
            return
        self.picker.show_image(*self.shot)
        self.picker.show()
        self._describe("Agora arraste em cima da barra de vida cheia, justo nas bordas dela.")

    def _picked(self, rect) -> None:
        if self.shot is None:
            return
        width, height, rgb = self.shot
        size = hud.crop_size(rect, width, height)
        mark = hud.calibrate(hud.crop(rgb, width, height, rect, size), rect, size)
        if mark is None:
            self._describe("Não achei uma cor de barra nesse retângulo. Arraste de novo, só em cima dela.")
            return
        self.win.games.set_health_mark(self.info.id, mark)
        self._save()
        self.picker.hide()
        self.shot = None
        self._describe()

    def _remove(self) -> None:
        self.win.games.set_health_mark(self.info.id, None)
        self._save()
        self._describe()
