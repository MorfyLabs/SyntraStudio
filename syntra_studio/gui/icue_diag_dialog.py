"""Janela do diagnóstico Corsair: um passo por vez, a pessoa responde o que acendeu, e no fim sai o relatório."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from .. import icue_diag
from .dialogs import Dialog
from .widgets import button, label

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)


class IcueDiagDialog(Dialog):
    def __init__(self, win: "MainWindow", device) -> None:
        super().__init__(win)
        self.win, self.d = win, device
        self.setMinimumWidth(760)
        self.steps = icue_diag.plan(device)
        self.i = -1
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(label(f"Diagnóstico Corsair: {win.device_name(device)}", "small"))
        lay.setSpacing(12)
        self.head = label("", "h2")
        lay.addWidget(self.head)
        self.text = label("", None, wrap=True)
        lay.addWidget(self.text)
        self.out = QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setVisible(False)
        self.out.setMinimumHeight(260)
        lay.addWidget(self.out)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.yes = button("Sim, acendeu certo", "primary")
        self.partial = button("Acendeu só uma parte")
        self.no = button("Não acendeu nada")
        self.skip = button("Pular", "quiet")
        self.start = button("Começar", "primary")
        self.copy = button("Copiar relatório")
        self.open = button("Abrir o arquivo")
        self.close_btn = button("Fechar", "quiet")
        for b, ans in ((self.yes, "sim"), (self.partial, "em parte"), (self.no, "não"), (self.skip, "pulou")):
            b.clicked.connect(lambda _=False, a=ans: self._answer(a))
        self.start.clicked.connect(self._next)
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.out.toPlainText()))
        self.open.clicked.connect(lambda: os.startfile(str(self.path)) if getattr(self, "path", None) else None)
        self.close_btn.clicked.connect(self.close)
        for b in (self.start, self.yes, self.partial, self.no, self.skip, self.copy, self.open):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.close_btn)
        lay.addLayout(row)
        self.timer = QTimer(self, interval=400)  # reenvia as cores do passo (nada pode sobrescrever durante o teste)
        self.timer.timeout.connect(self._send)
        win.manager.engine.set_job(device, None)  # o efeito normal fica parado durante o diagnóstico
        self._show_intro()
        win.theme_widget(self)

    def _buttons(self, stage: str) -> None:
        for b in (self.yes, self.partial, self.no, self.skip):
            b.setVisible(stage == "step")
        self.start.setVisible(stage == "intro")
        self.copy.setVisible(stage == "done")
        self.open.setVisible(stage == "done")

    def _show_intro(self) -> None:
        self.head.setText("Vamos testar as fans")
        self.text.setText(f"São {len(self.steps)} passos rápidos. Em cada um o Syntra acende as fans de um jeito e "
                          "pergunta o que você viu. Deixe o iCUE aberto e olhe para as fans. No fim sai um relatório "
                          "para mandar para quem está ajudando.")
        self._buttons("intro")

    def _send(self) -> None:
        if 0 <= self.i < len(self.steps):
            try:
                icue_diag.run_step(self.d, self.steps[self.i])
            except Exception as exc:  # o diagnóstico nunca pode derrubar o app
                self.steps[self.i].result["falha"] = str(exc)

    def _next(self) -> None:
        self.i += 1
        if self.i >= len(self.steps):
            self._finish()
            return
        st = self.steps[self.i]
        self.head.setText(f"Passo {self.i + 1} de {len(self.steps)}: {st.title}")
        self.text.setText(st.question)
        self._buttons("step")
        self._send()
        self.timer.start()

    def _answer(self, ans: str) -> None:
        self.steps[self.i].answer = ans
        self._next()

    def _finish(self) -> None:
        self.timer.stop()
        text = icue_diag.report(self.d, self.win.manager, self.steps)
        log.info("diagnóstico Corsair:\n%s", text)
        self.head.setText("Pronto! Relatório criado")
        try:
            self.path = icue_diag.save(text)
            where = f"Salvo em {self.path}. Mande esse arquivo (ou copie o texto abaixo)."
        except OSError as exc:
            self.path = None
            where = f"Não consegui salvar o arquivo ({exc}); copie o texto abaixo."
        self.text.setText(where)
        self.out.setPlainText(text)
        self.out.setVisible(True)
        self._buttons("done")

    def on_done(self, ok: bool) -> None:
        self.timer.stop()
        self.win.request_apply([self.d], f"dev:{self.d.id}", True, quiet=True)  # volta o efeito de antes
