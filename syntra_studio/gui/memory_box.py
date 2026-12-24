"""Seção "Luz ao ligar o PC": grava um efeito na memória do próprio aparelho, só pelo botão."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout

from .. import memory_light
from ..devices import commander_xt
from .widgets import Section, button, label

if TYPE_CHECKING:
    from .app import MainWindow

XT_NOTE = "Na Commander, a luz gravada é uma só para todas as fans e a entrada RGB."
BOARD_NOTE = "O controlador desta placa-mãe não informou que aceita gravar a luz, então o Syntra não tenta."


def _note(device) -> str:
    return BOARD_NOTE if getattr(device, "type_name", "") == "Placa-mãe" else ""


def available(device) -> bool:
    return bool(device.memory_effects() or _note(device))


def store_request(win: "MainWindow", device, choice: str) -> tuple[str, str]:
    """(nome do efeito, texto de confirmação): o mesmo na janela e no celular."""
    name = dict(memory_light.options(device.memory_effects())).get(choice, choice)
    what = "" if choice == memory_light.OFF else " com as cores, a velocidade e o brilho escolhidos na página"
    return name, (f"Gravar \"{name}\"{what} na memória de {win.device_name(device)}? Substitui o que está gravado lá. "
                  "É essa luz que aparece ao ligar o PC, até o Syntra abrir.")


def store(win: "MainWindow", device, choice: str, finished=None) -> None:
    """Grava em segundo plano; fora a Commander, o aparelho não devolve o que guardou: quem confere é a pessoa."""
    def done(_result, exc) -> None:
        checked = commander_xt.is_xt(device.name)   # a única que o Syntra relê depois de gravar
        if exc is not None:
            win.toast(f"Não deu para gravar em {win.device_name(device)}: {exc}", "error")
        elif checked:
            win.toast(f"Gravado e conferido em {win.device_name(device)}. Aparece ao fechar o Syntra ou ligar o PC.", "ok")
        else:
            win.toast(f"Enviado para a memória de {win.device_name(device)}. Desligue e ligue o PC para conferir.")
        if finished is not None:
            finished()

    win.worker.submit(lambda: win.manager.store_memory(device, choice), done)


class MemoryBox(Section):
    def __init__(self, win: "MainWindow", device) -> None:
        super().__init__()
        self.win, self.device = win, device
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 20)
        lay.setSpacing(10)
        lay.addWidget(label("Luz ao ligar o PC", "h2"))
        effects = device.memory_effects()
        self.combo = self.save = None
        if not effects:
            lay.addWidget(label(_note(device), "small", wrap=True))
            return
        lay.addWidget(label("Fica guardada no aparelho e acende antes de o Syntra abrir. Usa as cores, a velocidade e o "
                            "brilho escolhidos nesta página.", "small", wrap=True))
        if commander_xt.is_xt(device.name):
            lay.addWidget(label(XT_NOTE, "small", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.combo = QComboBox()
        self.combo.setAccessibleName("Luz gravada na memória do aparelho")
        for key, name in memory_light.options(effects):
            self.combo.addItem(name, key)
        self.combo.setCurrentIndex(max(0, self.combo.findData(
            memory_light.suggest(effects, win.manager.settings(device).mode))))
        row.addWidget(self.combo, 1)
        self.save = button("Gravar na memória", "primary")
        self.save.clicked.connect(self._store)
        row.addWidget(self.save)
        lay.addLayout(row)

    def _store(self) -> None:
        from .dialogs import ask

        choice = self.combo.currentData()
        _name, text = store_request(self.win, self.device, choice)
        if not ask(self, "Gravar na memória", text, "Gravar"):
            return
        self.save.setEnabled(False)
        self.save.setText("Gravando…")
        store(self.win, self.device, choice, self._finished)

    def _finished(self) -> None:
        try:
            self.save.setText("Gravar na memória")
            self.save.setEnabled(True)
        except RuntimeError:   # a página já foi trocada
            pass
