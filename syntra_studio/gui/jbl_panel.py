"""Página do fone JBL Quantum 610: luz do logo, retorno do microfone, desligamento automático e bateria.

Só o que o próprio fone guarda ou executa (``jbl_proto``). Todo acesso USB roda fora da thread da interface.
``JblKeeper`` reenvia a luz escolhida quando o fone volta a ligar, como faz o software da JBL.
"""
from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from .. import jbl_hid, jbl_proto as jp
from .pages import section
from .widgets import ChipGroup, ColorButton, ToggleSwitch, button, label

REFRESH_MS = 5000
KEEPER_MS = 15000
MIC_WORDS = ("quantum", "610")


def mic_gain(value: int | None = None) -> int | None:
    """Ganho do microfone do fone no Windows (0 a 100); ``None`` se não der para ler."""
    if sys.platform != "win32":
        return None
    from .. import audio_win

    try:
        return audio_win.capture_volume(MIC_WORDS, value)
    except OSError as exc:
        jbl_hid.log.warning("JBL: microfone: %s", exc)
        return None


class _Bridge(QObject):
    done = Signal(object, object)


def _background(bridge: _Bridge, tag: object, action) -> None:
    def job() -> None:
        try:
            result = jbl_hid.run(action)
        except Exception as exc:   # USB que caiu no meio não derruba nada
            jbl_hid.log.warning("JBL: %s", exc)
            result = exc
        try:
            bridge.done.emit(tag, result)
        except RuntimeError:
            pass   # a página já foi destruída

    threading.Thread(target=job, name="jbl", daemon=True).start()


class BlockBar(QWidget):
    """Os blocos do efeito, como no programa da JBL: clicar escolhe o bloco."""

    picked = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.keys: tuple = ()
        self.index = 0
        self.setFixedHeight(46)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Blocos do efeito")

    def show_keys(self, keys: tuple, index: int) -> None:
        self.keys, self.index = tuple(keys), index
        self.update()

    def _rect(self, i: int) -> QRectF:
        unit = self.width() / jp.SEGMENTS
        end = self.keys[i + 1].start if i + 1 < len(self.keys) else jp.SEGMENTS
        return QRectF(self.keys[i].start * unit + 2, 2, (end - self.keys[i].start) * unit - 4, self.height() - 4)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        for i, key in enumerate(self.keys):
            g.setBrush(QColor(key.color))
            g.setPen(QPen(QColor("#FFFFFF"), 2.5) if i == self.index else QPen(QColor(255, 255, 255, 60), 1))
            g.drawRoundedRect(self._rect(i), 8, 8)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        for i in range(len(self.keys)):
            if self._rect(i).contains(ev.position()):
                self.picked.emit(i)


class JblPanel(QWidget):
    def __init__(self, win, dev_id: str) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win, self.dev_id = win, dev_id
        self.light = jp.Light.from_dict(win.prefs.devices.get(dev_id, {}).get("jbl_light"))
        self._busy = False
        self._error = ""
        self._pending: list = []
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)
        status, sl = section("Fone")
        self.status = label("Lendo o fone…", None, wrap=True)
        sl.addWidget(self.status)
        sl.addWidget(label("Deixe o JBL QuantumENGINE fechado (também na bandeja), senão ele desfaz o que for escolhido aqui.",
                           "small", wrap=True))
        col.addWidget(status)

        # cartões lado a lado, como no programa da JBL
        cards = QGridLayout()
        cards.setSpacing(16)
        cards.addWidget(self._light_section(), 0, 0, 2, 1)
        cards.addWidget(self._mic_section(), 0, 1)
        power, pl = section("Desligar sozinho", "Tempo sem uso até o fone desligar.")
        self.auto_off = ChipGroup(list(jp.AUTO_OFF_CHOICES))
        self.auto_off.changed.connect(lambda k: self._write(lambda h: h.set_auto_off(int(k))))
        pl.addWidget(self.auto_off)
        cards.addWidget(power, 1, 1)
        cards.setColumnStretch(0, 1)
        cards.setColumnStretch(1, 1)
        col.addLayout(cards)
        col.addWidget(label("Equalizador, som espacial, Footstep Booster e redução de ruído são feitos pelo programa da "
                            "JBL no computador, não pelo fone: o Syntra ainda não os faz.", "small", wrap=True))

        self._send_timer = QTimer(self, singleShot=True, interval=350)
        self._send_timer.timeout.connect(self._send_light)
        self._refresh_timer = QTimer(self, interval=REFRESH_MS)
        self._refresh_timer.timeout.connect(self.refresh_state)

    def _mic_section(self) -> QWidget:
        box, bl = section("Microfone")
        head = QHBoxLayout()
        head.addWidget(label("Ganho", "field"))
        head.addStretch(1)
        self.gain_value = label("—", "value")
        head.addWidget(self.gain_value)
        bl.addLayout(head)
        self.gain = QSlider(Qt.Horizontal)
        self.gain.setRange(0, 100)
        self.gain.setAccessibleName("Ganho do microfone")
        self.gain.setEnabled(False)
        self.gain.valueChanged.connect(self._set_gain)
        bl.addWidget(self.gain)
        bl.addWidget(label("Tom lateral (sua voz nos fones)", "field"))
        self.sidetone = ChipGroup(list(jp.SIDETONE))
        self.sidetone.changed.connect(lambda k: self._write(lambda h: h.set_sidetone(int(k))))
        bl.addWidget(self.sidetone)
        return box

    def _set_gain(self, value: int) -> None:
        now = mic_gain(value)
        self.gain_value.setText("—" if now is None else f"{now}%")

    def _show_gain(self) -> None:
        if self.gain.isSliderDown():
            return
        now = mic_gain()
        self.gain.setEnabled(now is not None)
        self.gain_value.setText("microfone não encontrado" if now is None else f"{now}%")
        if now is not None:
            self.gain.blockSignals(True)
            self.gain.setValue(now)
            self.gain.blockSignals(False)

    def _light_section(self) -> QWidget:
        box, bl = section("Luz do logo")
        self.on = ToggleSwitch("Luz ligada", self.light.on)
        self.on.toggled.connect(lambda v: self._change(on=v))
        bl.addWidget(self.on)
        names = [(k, v[0]) for k, v in jp.PRESETS.items()] + [("custom", "Personalizada")]
        self.preset = ChipGroup(names, self.light.preset)
        self.preset.changed.connect(lambda k: self._change(preset=k))
        bl.addWidget(self.preset)

        self.block = 0
        self.bar = BlockBar()
        self.bar.picked.connect(self._pick_block)
        bl.addWidget(self.bar)
        tools = QHBoxLayout()
        self.cut = button("✂ Dividir", "quiet", "Divide o bloco escolhido em dois")
        self.cut.clicked.connect(self._split)
        self.trash = button("Apagar bloco", "quiet", "O bloco vizinho ocupa o lugar")
        self.trash.clicked.connect(self._remove)
        tools.addWidget(self.cut)
        tools.addWidget(self.trash)
        tools.addStretch(1)
        bl.addLayout(tools)
        row = QHBoxLayout()
        row.addWidget(label("Cor", "field"))
        win = self.win
        self.well = ColorButton("#ff6a00", "Cor do bloco", lambda: win.prefs.recent_colors, lambda: win.palette)
        self.well.committed.connect(self._color)
        row.addWidget(self.well)
        row.addStretch(1)
        bl.addLayout(row)
        bl.addWidget(label("Efeito do bloco", "small"))
        self.effect = ChipGroup([(k, n) for k, n, _v in jp.EFFECTS])
        self.effect.changed.connect(self._effect)
        bl.addWidget(self.effect)
        bl.addWidget(label("Velocidade", "small"))
        self.speed = ChipGroup([(str(v), n) for n, v in jp.SPEEDS])
        self.speed.changed.connect(self._speed)
        bl.addWidget(self.speed)
        self._show_blocks()
        return box

    def _show_blocks(self) -> None:
        speed, keys = self.light.frames()
        self.block = min(self.block, len(keys) - 1)
        key = keys[self.block]
        self.bar.show_keys(keys, self.block)
        self.well.set_color(key.color)
        self.effect.set_value(key.effect)
        self.speed.set_value(str(min((v for _n, v in jp.SPEEDS), key=lambda v: abs(v - speed))))
        self.preset.set_value(self.light.preset)
        self.cut.setEnabled(self.light.length(self.block) > 1)
        self.trash.setEnabled(len(keys) > 1)

    # -- escolhas ----------------------------------------------------------------------------------------------
    def _pick_block(self, i: int) -> None:
        self.block = i
        self._show_blocks()

    def _split(self) -> None:
        if self.light.split(self.block):
            self._change()

    def _remove(self) -> None:
        if self.light.remove(self.block):
            self.block = max(0, self.block - 1)
            self._change()

    def _color(self, color: str) -> None:
        self.light.set_key(self.block, color=color)
        self._change()

    def _effect(self, effect: str) -> None:
        self.light.set_key(self.block, effect=effect)
        self._change()

    def _speed(self, value: str) -> None:
        self.light.customize()
        self._change(speed=int(value))

    def _change(self, **values) -> None:
        for k, v in values.items():
            setattr(self.light, k, v)
        self._show_blocks()
        self.win.prefs.set_device(self.dev_id, jbl_light=self.light.to_dict())
        self.win.prefs.save()
        self._send_timer.start()

    def _send_light(self) -> None:
        light = jp.Light.from_dict(self.light.to_dict())
        self._write(lambda h: h.set_light(light))

    # -- USB ---------------------------------------------------------------------------------------------------
    def _write(self, action) -> None:
        """Só escreve com o fone respondendo que está ligado."""
        self._error = ""
        self._queue("write", lambda h: h.connected() is True and action(h))

    def _queue(self, tag: str, action) -> None:
        if self._busy:
            if tag == "write":
                self._pending.append(action)
            return
        self._busy = True
        _background(self._bridge, tag, action)

    def refresh_state(self) -> None:
        self._show_gain()
        self._queue("read", lambda h: h.read())

    def _done(self, tag: str, result) -> None:
        self._busy = False
        if result is None:
            self.status.setText("Não achei o dongle do fone (0ECB:205C).")
        elif isinstance(result, Exception):
            self.status.setText("Não consegui falar com o fone. O registro do Syntra guarda o motivo.")
        elif tag == "read":
            self._show(result)
        elif result is False:
            self._error = "O fone não aceitou a última mudança: confira se ele está ligado."
            self.status.setText(self._error)
        if self._pending:
            self._queue("write", self._pending.pop(0))
        elif tag == "write":
            self.refresh_state()

    def _show(self, state: jbl_hid.State) -> None:
        if state.connected is None:
            self.status.setText("O dongle não respondeu à leitura. O registro do Syntra guarda o que veio.")
            return
        if not state.connected:
            self.status.setText("O dongle está no PC, mas o fone está desligado.")
            return
        if state.light_on is not None and not self.win.prefs.devices.get(self.dev_id, {}).get("jbl_light"):
            self.light.on = state.light_on   # nada escolhido ainda: a chave mostra o que o fone diz
            self.on.blockSignals(True)
            self.on.setChecked(state.light_on)
            self.on.blockSignals(False)
        parts = ["<b>Fone ligado</b>"]
        if state.battery is not None:
            parts.append(f"bateria {state.battery}%")
        if state.firmware:
            parts.append(f"firmware {state.firmware}")
        if self._error:
            parts.append(self._error)
        self.status.setText(" · ".join(parts))
        self.sidetone.set_value(None if state.sidetone is None else str(state.sidetone))
        self.auto_off.set_value(None if state.auto_off is None else str(state.auto_off))

    def flush(self) -> None:
        if self._send_timer.isActive():
            self._send_timer.stop()
            self._send_light()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.refresh_state()
        self._refresh_timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._refresh_timer.stop()
        super().hideEvent(ev)


class JblKeeper(QObject):
    """Com uma luz já escolhida, reenvia a luz quando o fone sai de desligado para ligado.

    Não depende da lista de aparelhos: com o fone desligado ele some dela, e é aí que o reenvio precisa estar atento."""

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self._was: bool | None = None
        self._busy = False
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)
        self.timer = QTimer(self, interval=KEEPER_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def _saved(self) -> dict | None:
        return next((d["jbl_light"] for d in self.win.prefs.devices.values() if d.get("jbl_light")), None)

    def tick(self) -> None:
        saved = self._saved()
        if saved is None or self._busy:
            return
        self._busy = True
        was, light = self._was, jp.Light.from_dict(saved)

        def action(head):
            connected = head.connected()
            if connected is True and was is not True:
                head.set_light(light)
            return connected

        _background(self._bridge, "keep", action)

    def _done(self, _tag, result) -> None:
        self._busy = False
        self._was = result if isinstance(result, bool) else None
