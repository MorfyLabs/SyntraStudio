"""Página do fone JBL Quantum 610: luz do logo, retorno do microfone, desligamento automático e bateria.

Só o que o próprio fone guarda ou executa (``jbl_proto``). Todo acesso USB roda fora da thread da interface.
``JblKeeper`` reenvia a luz escolhida quando o fone volta a ligar, como faz o software da JBL.
"""
from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal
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

        self.custom = QWidget()
        self.custom.setObjectName("clear")
        cl = QVBoxLayout(self.custom)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        self.effect = ChipGroup([(k, n) for k, n, _v in jp.EFFECTS], self.light.effect)
        self.effect.changed.connect(lambda k: self._change(effect=k))
        cl.addWidget(label("Efeito", "small"))
        cl.addWidget(self.effect)
        self.speed = ChipGroup([(str(v), n) for n, v in jp.SPEEDS], str(self.light.speed))
        self.speed.changed.connect(lambda k: self._change(speed=int(k)))
        cl.addWidget(label("Velocidade", "small"))
        cl.addWidget(self.speed)
        cl.addWidget(label("Cores (até 5)", "small"))
        self.colors_row = QHBoxLayout()
        self.colors_row.setSpacing(8)
        cl.addLayout(self.colors_row)
        bl.addWidget(self.custom)
        self._build_colors()
        self.custom.setVisible(self.light.preset == "custom")
        return box

    def _build_colors(self) -> None:
        while self.colors_row.count():
            widget = self.colors_row.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        win = self.win
        for i, color in enumerate(self.light.colors):
            well = ColorButton(color, f"Cor {i + 1} do fone", lambda: win.prefs.recent_colors, lambda: win.palette)
            well.committed.connect(lambda c, i=i: self._color(i, c))
            self.colors_row.addWidget(well)
        for text, ok, delta in (("+ cor", len(self.light.colors) < jp.MAX_COLORS, 1),
                                ("− cor", len(self.light.colors) > 1, -1)):
            if ok:
                b = button(text, "quiet")
                b.clicked.connect(lambda _=False, d=delta: self._count(d))
                self.colors_row.addWidget(b)
        self.colors_row.addStretch(1)

    # -- escolhas ----------------------------------------------------------------------------------------------
    def _color(self, i: int, color: str) -> None:
        colors = list(self.light.colors)
        colors[i] = color.lower()
        self._change(colors=colors)

    def _count(self, delta: int) -> None:
        colors = list(self.light.colors)
        self._change(colors=colors + [colors[-1]] if delta > 0 else colors[:-1])
        self._build_colors()

    def _change(self, **values) -> None:
        for k, v in values.items():
            setattr(self.light, k, v)
        self.custom.setVisible(self.light.preset == "custom")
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
