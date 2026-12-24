"""Peças da página do Rapoo: barras de DPI animadas, captura de combinação de teclas e gravador de macro (só dentro do Syntra)."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy

from .. import rapoo_model as rm
from .glass import alpha
from .smooth_buttons import SoftButton
from .widgets import ThemedWidget

MODIFIER_KEYS = (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr)


def key_name(key: int) -> str:
    """Nome da tecla ("A", "F5", "Enter"); vazio para modificadoras e teclas sem nome."""
    if key in MODIFIER_KEYS or key == Qt.Key_unknown:
        return ""
    return QKeySequence(key).toString()


def combo_name(mods, key: int) -> str:
    name = key_name(key)
    if not name:
        return ""
    parts = [t for flag, t in ((Qt.ControlModifier, "Ctrl"), (Qt.ShiftModifier, "Shift"), (Qt.AltModifier, "Alt"),
                               (Qt.MetaModifier, "Win")) if mods & flag]
    return "+".join(parts + [name])


class DpiBars(QPushButton, ThemedWidget):
    """Os sete estágios de DPI como barras (altura em escala logarítmica). Clicar numa barra ligada a torna a ativa."""

    picked = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.setFlat(True)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Estágios de DPI")
        self.stages: list[tuple[bool, int]] = [(True, d) for d in rm.DEFAULT_DPI]
        self.active = 3
        self._shown = [self._frac(d) for _e, d in self.stages]
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    @staticmethod
    def _frac(dpi: int) -> float:
        return math.log(max(dpi, rm.DPI_MIN) / rm.DPI_MIN) / math.log(rm.DPI_MAX / rm.DPI_MIN)

    def set_stages(self, stages: list[tuple[bool, int]], active: int) -> None:
        self.stages, self.active = list(stages), active
        if self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._shown = [self._frac(d) for _e, d in self.stages]
        self.update()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(ev)

    def event(self, ev) -> bool:  # noqa: A003
        if ev.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate) and self.isVisible():
            self._timer.start()
        return super().event(ev)

    def _tick(self) -> None:
        moving = False
        for i, (_e, d) in enumerate(self.stages):
            tgt = self._frac(d)
            if abs(self._shown[i] - tgt) > 0.002:
                self._shown[i] += (tgt - self._shown[i]) * 0.3
                moving = True
            else:
                self._shown[i] = tgt
        w = self.window()
        pulsing = w.isActiveWindow() and not w.isMinimized()
        if pulsing:
            self._phase = (self._phase + 0.12) % (2 * math.pi)
        self.update()
        if not moving and not pulsing:
            self._timer.stop()

    def _slot(self, i: int) -> QRectF:
        n = len(self.stages)
        w = (self.width() - 8) / n
        return QRectF(4 + i * w, 0, w, self.height())

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        for i in range(len(self.stages)):
            if self._slot(i).contains(ev.position()):
                self.picked.emit(i)
                break
        ev.accept()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        small = QFont(self.font())
        small.setPointSizeF(8.5)
        g.setFont(small)
        pulse = (math.sin(self._phase) + 1) / 2
        top, bottom = 22.0, 20.0
        for i, (en, dpi) in enumerate(self.stages):
            slot = self._slot(i)
            bw = slot.width() * 0.56
            h = max(8.0, (self.height() - top - bottom) * (0.12 + 0.88 * self._shown[i]))
            bar = QRectF(slot.center().x() - bw / 2, self.height() - bottom - h, bw, h)
            is_act = i == self.active and en
            if not en:
                g.setPen(QPen(alpha(p.faint, 0.8), 1.2, Qt.DashLine))
                g.setBrush(Qt.NoBrush)
            elif is_act:
                g.setPen(QPen(alpha(p.accent, 0.35 + 0.4 * pulse), 2 + 3 * pulse))
                g.drawRoundedRect(bar.adjusted(-1, -1, 1, 1), 7, 7)
                g.setPen(Qt.NoPen)
                g.setBrush(alpha(p.accent, 0.95))
            else:
                g.setPen(Qt.NoPen)
                g.setBrush(alpha(p.fill2 if not p.flat else p.muted, 0.75))
            g.drawRoundedRect(bar, 6, 6)
            g.setPen(alpha(p.text if en else p.faint, 1))
            g.drawText(QRectF(slot.x(), bar.top() - 18, slot.width(), 16), Qt.AlignHCenter | Qt.AlignVCenter, f"{dpi}")
            g.setPen(alpha(p.accent if is_act else p.muted, 1))
            g.drawText(QRectF(slot.x(), self.height() - 17, slot.width(), 16), Qt.AlignHCenter | Qt.AlignVCenter, str(i + 1))
        g.end()


class KeyCapture(SoftButton):
    """Botão que, ao clicar, espera uma combinação (Ctrl+Shift+X) e a devolve em ``captured``. Esc cancela."""

    captured = Signal(str)
    IDLE = "Clique e aperte a combinação…"

    def __init__(self) -> None:
        self.armed = False
        super().__init__(self.IDLE)
        self.setObjectName("quiet")
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self.arm)

    def arm(self) -> None:
        self.armed = True
        self.setText("Aperte as teclas…  (Esc cancela)")
        self.setFocus()

    def _disarm(self) -> None:
        self.armed = False
        self.setText(self.IDLE)

    def focusNextPrevChild(self, nxt: bool) -> bool:  # noqa: N802, ARG002
        return False if self.armed else super().focusNextPrevChild(nxt)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        self._disarm()
        super().focusOutEvent(ev)

    def event(self, ev) -> bool:  # noqa: A003
        if self.armed and ev.type() == QEvent.ShortcutOverride:   # Tab, Esc e atalhos chegam aqui em vez de agir
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if not self.armed:
            return super().keyPressEvent(ev)
        if ev.key() == Qt.Key_Escape:
            self._disarm()
            return
        name = combo_name(ev.modifiers(), ev.key())
        if name:
            self._disarm()
            self.captured.emit(name)


class RecordButton(SoftButton):
    """Grava as teclas apertadas/soltas **dentro do Syntra** (com o foco neste botão), com o tempo entre elas."""

    recorded = Signal(str, bool, int)   # tecla, apertada?, atraso em ms
    state = Signal(bool)

    def __init__(self) -> None:
        self._last = 0.0
        super().__init__("Gravar teclas")
        self.setObjectName("quiet")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.toggled.connect(self._toggled)

    def _toggled(self, on: bool) -> None:
        self.setText("Parar gravação" if on else "Gravar teclas")
        if on:
            self._last = time.monotonic()
            self.setFocus()
        self.state.emit(on)

    def focusNextPrevChild(self, nxt: bool) -> bool:  # noqa: N802, ARG002
        return False if self.isChecked() else super().focusNextPrevChild(nxt)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        if self.isChecked():
            self.setChecked(False)
        super().focusOutEvent(ev)

    def event(self, ev) -> bool:  # noqa: A003
        if self.isChecked() and ev.type() == QEvent.ShortcutOverride:
            ev.accept()
            return True
        return super().event(ev)

    def _emit(self, ev, down: bool) -> None:
        name = key_name(ev.key()) or {Qt.Key_Control: "Ctrl", Qt.Key_Shift: "Shift", Qt.Key_Alt: "Alt",
                                      Qt.Key_Meta: "Win"}.get(ev.key(), "")
        if not name or ev.isAutoRepeat():
            return
        now = time.monotonic()
        delay = min(60000, int((now - self._last) * 1000))
        self._last = now
        self.recorded.emit(name, down, delay)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if not self.isChecked():
            return super().keyPressEvent(ev)
        if ev.key() == Qt.Key_Escape:
            self.setChecked(False)
            return
        self._emit(ev, True)

    def keyReleaseEvent(self, ev) -> None:  # noqa: N802
        if not self.isChecked():
            return super().keyReleaseEvent(ev)
        self._emit(ev, False)

