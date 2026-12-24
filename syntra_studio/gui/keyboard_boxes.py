"""Caixas do teclado: Tecla de Aderência e Num/Scroll/Caps Lock, macros por combinação e auto clique.

Valem para o teclado inteiro (são do Windows, não de um aparelho): a página do "Teclado Genérico" mostra as três e os
teclados com luz mostram só o auto clique. A configuração fica em ``config.keyboard`` e é aplicada por
``KeyboardService`` (``win.keyboard_service``); o estado do Windows é lido/gravado por ``win.kb_tools``.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from .. import keyboard_model as km
from .pages import EmptyArt, empty_state, section
from .smooth_buttons import SoftButton
from .widgets import ToggleSwitch, button, label

_NAMED = {Qt.Key_Space: 0x20, Qt.Key_Tab: 0x09, Qt.Key_Return: 0x0D, Qt.Key_Enter: 0x0D, Qt.Key_Backspace: 0x08,
          Qt.Key_Escape: 0x1B, Qt.Key_Insert: 0x2D, Qt.Key_Delete: 0x2E, Qt.Key_Home: 0x24, Qt.Key_End: 0x23,
          Qt.Key_PageUp: 0x21, Qt.Key_PageDown: 0x22, Qt.Key_Left: 0x25, Qt.Key_Up: 0x26, Qt.Key_Right: 0x27,
          Qt.Key_Down: 0x28, Qt.Key_Pause: 0x13, Qt.Key_ScrollLock: 0x91, Qt.Key_Print: 0x2C, Qt.Key_Semicolon: 0xBA,
          Qt.Key_Equal: 0xBB, Qt.Key_Comma: 0xBC, Qt.Key_Minus: 0xBD, Qt.Key_Period: 0xBE, Qt.Key_Slash: 0xBF,
          Qt.Key_QuoteLeft: 0xC0, Qt.Key_BracketLeft: 0xDB, Qt.Key_Backslash: 0xDC, Qt.Key_BracketRight: 0xDD,
          Qt.Key_Apostrophe: 0xDE}
_MODS = ((Qt.ControlModifier, "Ctrl"), (Qt.ShiftModifier, "Shift"), (Qt.AltModifier, "Alt"), (Qt.MetaModifier, "Win"))
_MOD_KEYS = (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_CapsLock, Qt.Key_NumLock)


def qt_vk(ev) -> int:
    """Código VK da tecla apertada: o do Windows quando dá, senão pelo código do Qt."""
    native = int(ev.nativeVirtualKey())
    if sys.platform == "win32" and native in km.VK_NAMES:
        return native
    k, keypad = int(ev.key()), bool(ev.modifiers() & Qt.KeypadModifier)
    if int(Qt.Key_A) <= k <= int(Qt.Key_Z):
        return k
    if int(Qt.Key_0) <= k <= int(Qt.Key_9):
        return 0x60 + k - int(Qt.Key_0) if keypad else k
    if int(Qt.Key_F1) <= k <= int(Qt.Key_F24):
        return 0x70 + k - int(Qt.Key_F1)
    return _NAMED.get(k, 0)


class ComboButton(SoftButton):
    """Clique e aperte a combinação (Ctrl/Shift/Alt/Win + tecla). Esc cancela."""

    def __init__(self, text: str, on_done, service=None) -> None:
        super().__init__(text or "Definir combinação")
        self.on_done, self.current, self.recording, self.service = on_done, text, False, service
        self.setMinimumWidth(170)
        self.setToolTip("Clique e aperte a combinação de teclas")
        self.clicked.connect(self._start)

    def set_combo(self, text: str) -> None:
        self.current = text
        if not self.recording:
            self.setText(text or "Definir combinação")

    def _start(self) -> None:
        self.recording = True
        self.setText("Aperte as teclas…")
        if self.service is not None:
            self.service.pause()  # combinação já registrada não chegaria aqui: o Windows a entrega ao Syntra, não à tela
        self.grabKeyboard()

    def _stop(self) -> None:
        was = self.recording
        self.recording = False
        self.releaseKeyboard()
        self.setText(self.current or "Definir combinação")
        if was and self.service is not None:
            self.service.resume()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if not self.recording:
            return super().keyPressEvent(ev)
        key = ev.key()
        if key == Qt.Key_Escape and not ev.modifiers():
            self._stop()
            return
        if key in _MOD_KEYS:
            return  # espera a tecla principal
        combo = km.combo_from_capture([n for flag, n in _MODS if ev.modifiers() & flag], qt_vk(ev))
        if combo is None:
            self.setText("Tecla não suportada: tente outra")
            return
        self.current = combo.label
        self._stop()
        self.on_done(combo.label)

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        if self.recording:
            self._stop()
        super().focusOutEvent(ev)


class _Box(QWidget):
    """Um cartão (``section``) dentro de um widget sem margens, para encaixar em qualquer página."""

    def __init__(self, win, title: str, hint: str, icon: str = "keyboard") -> None:
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame, self.body = section(title, hint, icon=icon)
        outer.addWidget(self.frame)

    @property
    def service(self):
        return self.win.keyboard_service

    def persist(self) -> dict[str, str]:
        errors = self.service.changed()
        self.win._save_config()
        return errors


# ======================================================================================= teclas do Windows
class StickyLocksBox(_Box):
    """Liga/desliga a Tecla de Aderência e mostra/troca Num Lock, Scroll Lock e Caps Lock (o estado real do teclado)."""

    ROWS = (("sticky", "Tecla de Aderência", "Deixa Ctrl, Shift e Alt \"grudados\" até apertar a próxima tecla."),
            ("num", "Num Lock", "Liga ou desliga o teclado numérico."),
            ("scroll", "Scroll Lock", "Troca o estado da tecla Scroll Lock."),
            ("caps", "Caps Lock", "Letras maiúsculas."))

    def __init__(self, win) -> None:
        super().__init__(win, "Teclas do Windows", "Valem para qualquer teclado conectado: são ajustes do Windows, não do aparelho.")
        self.switches: dict[str, ToggleSwitch] = {}
        for key, title, hint in self.ROWS:
            line = QHBoxLayout()
            sw = ToggleSwitch(title)
            sw.toggled.connect(lambda on, k=key: self._set(k, on))
            self.switches[key] = sw
            line.addWidget(sw)
            line.addWidget(label(hint, "small"), 1)
            self.body.addLayout(line)
        self._busy = False
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, ev) -> None:  # noqa: N802
        self.timer.start()
        self.refresh()
        super().showEvent(ev)

    def hideEvent(self, ev) -> None:  # noqa: N802
        self.timer.stop()
        super().hideEvent(ev)

    def refresh(self) -> None:
        tools = self.win.kb_tools
        self._busy = True
        try:
            for key, sw in self.switches.items():
                state = tools.sticky() if key == "sticky" else tools.lock(key)
                sw.setEnabled(state is not None)
                if state is not None:
                    sw.setChecked(bool(state))
        finally:
            self._busy = False

    def _set(self, key: str, on: bool) -> None:
        if self._busy:
            return
        tools = self.win.kb_tools
        ok = tools.set_sticky(on) if key == "sticky" else tools.set_lock(key, on)
        if not ok:
            self.win.toast("O Windows não aceitou a mudança.", "error")
        QTimer.singleShot(150, self.refresh)  # o estado real pode demorar um instante para mudar


# ======================================================================================= macros
class MacroRow(QFrame):
    HINTS = {"text": "Texto que será digitado", "keys": "Teclas, ex.: Ctrl+C  ou  Ctrl+Shift+Esc  (varias separadas por espaço)",
             "open": "Caminho do programa ou arquivo, ou endereço do site"}

    def __init__(self, box: "MacrosBox", macro: km.Macro) -> None:
        super().__init__()
        self.box, self.macro = box, macro
        self.setObjectName("macroRow")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(8)
        top = QHBoxLayout()
        self.enabled = ToggleSwitch("", macro.enabled)
        self.enabled.toggled.connect(self._enabled)
        top.addWidget(self.enabled)
        self.name = QLineEdit(macro.name)
        self.name.setPlaceholderText("Nome do macro")
        self.name.editingFinished.connect(self._name)
        top.addWidget(self.name, 1)
        self.combo = ComboButton(macro.combo, self._combo, box.service)
        top.addWidget(self.combo)
        self.remove = button("Remover", "quiet")
        self.remove.clicked.connect(lambda: box.remove(macro.id))
        top.addWidget(self.remove)
        lay.addLayout(top)
        bottom = QHBoxLayout()
        self.kind = QComboBox()
        for k, text in km.MACRO_KINDS:
            self.kind.addItem(text, k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(macro.kind)))
        self.kind.currentIndexChanged.connect(self._kind)
        bottom.addWidget(self.kind)
        self.value = QLineEdit(macro.value)
        self.value.setPlaceholderText(self.HINTS[macro.kind])
        self.value.editingFinished.connect(self._value)
        bottom.addWidget(self.value, 1)
        lay.addLayout(bottom)
        self.status = label("", "small", wrap=True)
        lay.addWidget(self.status)
        self.show_error("")

    def show_error(self, text: str) -> None:
        text = text or (self.macro.problem() if self.macro.enabled else "")
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _changed(self) -> None:
        self.box.changed()

    def _enabled(self, on: bool) -> None:
        self.macro.enabled = on
        self._changed()

    def _name(self) -> None:
        self.macro.name = self.name.text().strip()[:60]
        self._changed()

    def _combo(self, text: str) -> None:
        self.macro.combo = text
        self._changed()

    def _kind(self) -> None:
        self.macro.kind = self.kind.currentData()
        self.value.setPlaceholderText(self.HINTS[self.macro.kind])
        self._changed()

    def _value(self) -> None:
        self.macro.value = self.value.text()[:km.TEXT_LIMIT]
        self._changed()


class MacrosBox(_Box):
    def __init__(self, win) -> None:
        super().__init__(win, "Macros", "Aperte uma combinação em qualquer lugar do Windows e o Syntra digita um texto, aperta "
                                        "teclas ou abre um programa. A combinação deixa de chegar ao programa em foco.")
        self.rows: dict[str, MacroRow] = {}
        self.list = QVBoxLayout()
        self.list.setSpacing(4)
        self.body.addLayout(self.list)
        first = button("Nova macro", "primary")
        first.clicked.connect(self._add)
        self.empty = empty_state(EmptyArt("keyboard"), "Crie sua primeira macro",
                                 "Escolha uma combinação de teclas e o que ela faz: escrever um texto, apertar teclas ou "
                                 "abrir um programa.", [first], height=340)
        self.layout().addWidget(self.empty)
        self.add = button("Nova macro", "primary")
        self.add.clicked.connect(self._add)
        self.body.addWidget(self.add, 0, Qt.AlignLeft)
        self.note = label("Use Ctrl, Shift, Alt ou Win junto da tecla (ex.: Ctrl+Shift+K). Sozinhas só valem as teclas F1–F24, "
                          "Insert, Delete, Home, End, PgUp, PgDn, Pause e o teclado numérico.", "small", wrap=True)
        self.body.addWidget(self.note)
        for m in self.service.cfg.macros:
            self._row(m)
        win.kb_bridge.event.connect(self._event)
        self._update_empty()

    def _row(self, macro: km.Macro) -> MacroRow:
        row = MacroRow(self, macro)
        self.rows[macro.id] = row
        self.list.addWidget(row)
        return row

    def _update_empty(self) -> None:
        self.empty.setVisible(not self.rows)
        self.frame.setVisible(bool(self.rows))
        self.add.setEnabled(len(self.rows) < km.MACRO_LIMIT)

    def _add(self) -> None:
        macros = self.service.cfg.macros
        macro = km.Macro(km.new_id({m.id for m in macros}), "", "", "text", "")
        macros.append(macro)
        self._row(macro)
        self._update_empty()
        self.changed()

    def remove(self, mid: str) -> None:
        cfg = self.service.cfg
        cfg.macros = [m for m in cfg.macros if m.id != mid]
        row = self.rows.pop(mid, None)
        if row is not None:
            self.list.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._update_empty()
        self.changed()

    def changed(self) -> None:
        self.persist()  # o resultado chega também por ``_event``

    def _event(self, kind: str, data) -> None:
        if kind != "bindings":
            return
        for mid, row in list(self.rows.items()):
            row.show_error(data.get(f"macro:{mid}", ""))


# ======================================================================================= auto clique
class AutoClickBox(_Box):
    def __init__(self, win) -> None:
        super().__init__(win, "Auto clique", "Aperte a combinação para começar a clicar e a mesma combinação para parar. "
                                             "Vale para todos os teclados.", icon="mouse")
        cfg = self.service.cfg.autoclick
        self.enabled = ToggleSwitch("Ativar auto clique", cfg.enabled)
        self.enabled.toggled.connect(self._enabled)
        self.body.addWidget(self.enabled)
        line = QHBoxLayout()
        line.addWidget(label("Combinação", "field"))
        self.combo = ComboButton(cfg.combo, self._combo, self.service)
        line.addWidget(self.combo)
        line.addSpacing(16)
        line.addWidget(label("Botão", "field"))
        self.button = QComboBox()
        for k, text in km.CLICK_BUTTONS:
            self.button.addItem(text, k)
        self.button.setCurrentIndex(max(0, self.button.findData(cfg.button)))
        self.button.currentIndexChanged.connect(self._button)
        line.addWidget(self.button)
        line.addSpacing(16)
        line.addWidget(label("Intervalo", "field"))
        self.interval = QSpinBox()
        self.interval.setRange(*km.INTERVAL_RANGE)
        self.interval.setSuffix(" ms")
        self.interval.setValue(cfg.interval_ms)
        self.interval.editingFinished.connect(self._interval)
        line.addWidget(self.interval)
        line.addStretch(1)
        self.body.addLayout(line)
        self.status = label("", "small", wrap=True)
        self.body.addWidget(self.status)
        self.body.addWidget(label("O Windows trabalha em passos de uns 15 ms: abaixo disso o clique sai no passo mais próximo. "
                                  "Jogos online com antifraude podem barrar cliques automáticos: use por sua conta.",
                                  "small", wrap=True))
        win.kb_bridge.event.connect(self._event)
        self._show(self.service.errors.get("autoclick", ""))

    def _show(self, error: str) -> None:
        cfg = self.service.cfg.autoclick
        if error:
            text = error
        elif self.service.clicker.running:
            text = f"Clicando… aperte {cfg.combo} para parar."
        elif cfg.enabled:
            text = f"Pronto: aperte {cfg.combo} para começar a clicar."
        else:
            text = "Desligado."
        self.status.setText(text)

    def _apply(self) -> None:
        errors = self.persist()
        self._show(errors.get("autoclick", ""))

    def _enabled(self, on: bool) -> None:
        self.service.cfg.autoclick.enabled = on
        self._apply()

    def _combo(self, text: str) -> None:
        self.service.cfg.autoclick.combo = text
        self._apply()

    def _button(self) -> None:
        self.service.cfg.autoclick.button = self.button.currentData()
        self._apply()

    def _interval(self) -> None:
        self.service.cfg.autoclick.interval_ms = self.interval.value()
        self._apply()

    def _event(self, kind: str, data) -> None:
        if kind == "autoclick":
            self._show(self.service.errors.get("autoclick", ""))
        elif kind == "bindings":
            self._show(data.get("autoclick", ""))
