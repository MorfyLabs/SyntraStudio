"""Personalização e calibração do Redragon Ucal Pro com gravação explícita na memória."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLineEdit

from .. import __version__, ucal_report
from ..color import RGB
from ..config import config_dir
from ..devices.ucal import SLOTS
from .pages import section
from .widgets import KeyMap, ToggleSwitch, button, label, repolish

if TYPE_CHECKING:
    from .app import MainWindow

MAPPED = RGB(40, 160, 90)
PROBE = RGB(255, 255, 255)


class UcalCalibration:
    """Estado de sincronização com a memória do teclado, gravação explícita e calibração tecla -> slot."""

    def __init__(self, win: "MainWindow", device, editable_sections=None, on_store=None, on_read=None) -> None:
        self.win, self.d = win, device
        self.editable_sections = list(editable_sections or [])
        self.on_store = on_store
        self.on_read = on_read

        self.memory_box, ml = section(
            "Memória do teclado",
            "O Syntra lê o que o teclado já tem gravado e mostra aqui. Edite à vontade: nada é enviado ao USB até "
            "você gravar, uma única vez. O padrão gravado continua no teclado mesmo depois de fechar o Syntra.",
        )
        self.state_pill = label("Conectado", "syncPill")
        self.state_pill.setProperty("tone", "info")
        self.state_pill.setAccessibleName("Estado da sincronização com o teclado")
        pill_row = QHBoxLayout()
        pill_row.addWidget(self.state_pill)
        pill_row.addStretch()
        ml.addLayout(pill_row)
        self.memory_status = label("", "muted", wrap=True)
        ml.addWidget(self.memory_status)
        live_row = QHBoxLayout()
        self.live_switch = ToggleSwitch()
        self.live_switch.setChecked(bool(win.manager.config.ucal_live))
        self.live_switch.setAccessibleName("Modo ao vivo")
        self.live_switch.toggled.connect(self._toggle_live)
        live_row.addWidget(label("Modo ao vivo (teste)"))
        live_row.addWidget(self.live_switch)
        live_row.addStretch()
        ml.addLayout(live_row)
        ml.addWidget(label("Efeitos animados, camadas, pintura e \"Todos\" na hora, como nos outros aparelhos. Não grava "
                           "na memória e só funciona com o Syntra aberto (pode ficar na bandeja).", "muted", wrap=True))
        controls = QHBoxLayout()
        self.save_button = button("Gravar na memória do teclado", "primary")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._store)
        controls.addWidget(self.save_button)
        self.read_button = button("Ler do teclado")
        self.read_button.setToolTip("Lê de novo a memória do teclado (só leitura) e mostra o que está gravado nele.")
        self.read_button.clicked.connect(self._read)
        controls.addWidget(self.read_button)
        controls.addStretch()
        ml.addLayout(controls)
        ml.addWidget(label("Bateria: o teclado mostra nele mesmo. Aperte Fn + Alt e veja as teclas de 1 a 0 (0 a 100%). "
                           "O Syntra ainda não consegue ler esse número.", "muted", wrap=True))
        self._build_report()
        self.calibration_box, lay = section(
            "Calibrar teclas",
            "O teclado não informa qual LED é qual tecla. Clique em Começar: um LED acende em branco; clique no "
            "desenho a tecla que acendeu. Se nenhuma acendeu, pule. A calibração faz gravações de teste pontuais.",
        )
        self.status = label("", "muted", wrap=True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.start = button("Começar", "primary")
        self.start.clicked.connect(self._light)
        self.skip = button("Nenhuma acendeu (pular)")
        self.skip.clicked.connect(lambda: self._advance(self.slot + 1))
        self.undo = button("Desfazer última", "quiet")
        self.undo.clicked.connect(self._undo)
        self.clear = button("Apagar calibração", "quiet")
        self.clear.clicked.connect(self._clear)
        for b in (self.start, self.skip, self.undo, self.clear):
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.keys = KeyMap(device.zones[0])
        self.keys.paint_enabled = True
        self.keys.drag_paint = False
        self.keys.painted.connect(self._clicked)
        win.theme_widget(self.keys)
        lay.addWidget(self.keys)
        self.history: list[str] = []
        self.slot = self._next_free(0)
        self.active = False
        self._restore_snapshot_ready = False
        self._refresh()

    def _toggle_live(self, on: bool) -> None:
        """Liga ou desliga o envio na hora; a página é refeita porque as opções do teclado mudam."""
        win, d = self.win, self.d
        if on:
            self.finish()                       # calibração em andamento grava na memória: encerra antes
            s = win.manager.settings(d)
            mode = s.mode
            if mode.startswith("hw:"):          # modo do próprio teclado: ao vivo vale o efeito equivalente do app
                mode = f"sw:{d.app_effect_for_native(mode[3:]) or 'rainbow'}"
            if not d.start_live():
                self.live_switch.blockSignals(True)
                self.live_switch.setChecked(False)
                self.live_switch.blockSignals(False)
                extra = ""
                if d.live_listing:              # para a pessoa colar na conversa de suporte
                    QGuiApplication.clipboard().setText("Ucal Pro, canal ao vivo não encontrado\n" + d.live_listing)
                    extra = " (copiei a lista de canais: cole para quem for ajustar)"
                win.toast(f"Modo ao vivo: {d.live_error}{extra}", "error")
                return
            s.mode = mode
        win.manager.config.ucal_live = on
        win.request_apply([d], f"live:{d.id}", final=True, quiet=True)
        if not on:
            d.stop_live()
            win.ucal_sync.edited(d)             # o que ficou na tela vira rascunho: dá para gravar na memória
        QTimer.singleShot(0, win, lambda: win.go(f"dev:{d.id}"))

    def set_sync(self, info) -> None:
        """Mostra o estado de sincronização (``ucal_sync.SyncInfo``); o editor só trava enquanto grava ou confere."""
        self.state_pill.setText(info.title)
        if self.state_pill.property("tone") != info.tone:
            self.state_pill.setProperty("tone", info.tone)
            repolish(self.state_pill)
        live = self.d.live
        self.state_pill.setText("Ao vivo" if live else info.title)
        self.memory_status.setText("Modo ao vivo ligado: o que você muda aqui aparece no teclado sem gravar. Para "
                                   "gravar na memória ou calibrar, desligue." + (f" Problema: {self.d.live_error}."
                                   if self.d.live_error else "") if live else info.detail)
        self.save_button.setEnabled(info.can_save and not live)
        self.read_button.setEnabled(info.can_read)
        for widget in self.editable_sections:
            widget.setEnabled(live or not info.busy)
        self.calibration_box.setEnabled(not live)     # calibrar grava na memória e o envio ao vivo cobriria o LED

    # -- relatório: o que o teclado diz x o que a pessoa vê (só leitura) -------------------------------------
    def _build_report(self) -> None:
        self.notes: list[str] = []
        self._effect_text = ""
        self.report_box, rl = section(
            "Conferir efeitos e gerar relatório",
            "Troque o efeito no próprio teclado (Fn + Ins), clique em Ler efeito atual, escreva o que está vendo e "
            "clique em Anotar. No fim, Copiar relatório e cole na conversa. Nada é gravado no teclado.",
        )
        self.report_state = label("Nenhum efeito lido ainda.", "muted", wrap=True)
        rl.addWidget(self.report_state)
        row = QHBoxLayout()
        read = button("Ler efeito atual", "primary")
        read.clicked.connect(self._read_effect)
        row.addWidget(read)
        self.seen = QLineEdit()
        self.seen.setPlaceholderText("O que você vê (ex.: onda da esquerda para a direita)")
        self.seen.setAccessibleName("O que o teclado está mostrando")
        self.seen.returnPressed.connect(self._note)
        row.addWidget(self.seen, 1)
        self.note_button = button("Anotar")
        self.note_button.setEnabled(False)
        self.note_button.clicked.connect(self._note)
        row.addWidget(self.note_button)
        rl.addLayout(row)
        self.copy_report = button("Copiar relatório", "quiet")
        self.copy_report.clicked.connect(self._copy_report)
        rl.addWidget(self.copy_report, 0, Qt.AlignLeft)

    def _read_effect(self) -> None:
        def done(res, exc) -> None:
            if exc is not None:
                self._effect_text = ""
                self.report_state.setText(f"Não consegui ler: {exc}")
            else:
                self._effect_text = res[1]
                self.report_state.setText(f"O teclado diz: {res[1]}")
            self.note_button.setEnabled(exc is None)
        self.win.worker.submit(lambda: ucal_report.current_effect(self.d), done)

    def _note(self) -> None:
        if not self._effect_text:
            return
        seen = self.seen.text().strip() or "igual ao nome"
        self.notes.append(f"- {self._effect_text} -> visto: {seen}")
        self.seen.clear()
        self.report_state.setText(f"Anotado ({len(self.notes)}). Troque o efeito no teclado e leia de novo.")
        self._effect_text = ""
        self.note_button.setEnabled(False)

    def _copy_report(self) -> None:
        notes = list(self.notes)

        def done(text, exc) -> None:
            if exc is not None:
                self.win.toast(f"Ucal Pro: {exc}", "error")
                return
            QGuiApplication.clipboard().setText(text)
            try:
                (config_dir() / "ucal-relatorio.txt").write_text(text, encoding="utf-8")
            except OSError:
                pass   # a cópia na área de transferência já basta
            self.win.toast("Relatório copiado: é só colar na conversa.", "success")
        self.win.worker.submit(lambda: ucal_report.build(self.d, notes, __version__), done)

    def _store(self) -> None:
        if self.on_store is not None and self.save_button.isEnabled():
            self.on_store()

    def _read(self) -> None:
        if self.on_read is not None and self.read_button.isEnabled():
            self.on_read()

    def _next_free(self, n: int) -> int:
        used = set(self.d.mapping.values())
        while n < SLOTS and n in used:
            n += 1
        return n

    def _refresh(self) -> None:
        z = self.d.zones[0]
        done = sum(1 for k in z.keys if k in self.d.mapping)
        total = sum(1 for k in z.keys if k)
        self.keys.colors = [MAPPED if k in self.d.mapping else None for k in z.keys]
        self.keys.update()
        if self.slot >= SLOTS:
            msg = "Todos os slots foram testados."
        elif self.active:
            msg = f"Slot {self.slot} aceso em branco: clique a tecla que acendeu no teclado."
        else:
            msg = "Teclas verdes já estão calibradas; as cinzas ainda não recebem cor."
        self.status.setText(f"{done} de {total} teclas calibradas. {msg}")
        self.start.setText("Acender de novo" if self.active else "Começar")
        self.skip.setEnabled(self.active and self.slot < SLOTS)
        self.undo.setEnabled(bool(self.history))

    def _send(self, slots: dict) -> None:
        def done(_res, exc):
            if exc is not None:
                self.win.toast(f"Ucal Pro: {exc}", "error")
        self.win.worker.submit(lambda: self.d.send_slots(slots), done)

    def _restore_stored(self) -> None:
        def done(_res, exc):
            self._restore_snapshot_ready = False
            if exc is not None:
                self.win.toast(f"Não foi possível restaurar a iluminação original: {exc}", "error")
        self.win.worker.submit(self.d.restore_last_stored, done)

    def _begin_probe(self) -> None:
        if self.slot >= SLOTS:
            return
        self.win.manager.engine.set_job(self.d, None)
        self.active = True
        self._send({self.slot: PROBE})
        self._refresh()

    def _light(self) -> None:
        if self.slot >= SLOTS:
            return
        if getattr(self.d, "macro_supported", False) and not self._restore_snapshot_ready:
            self.start.setEnabled(False)

            def captured(_result, exc):
                self.start.setEnabled(True)
                if exc is not None:
                    self.win.toast(f"Calibração bloqueada: não foi possível preservar o estado atual: {exc}", "error")
                    return
                self._restore_snapshot_ready = True
                self._begin_probe()

            self.win.worker.submit(self.d.capture_state_for_restore, captured)
            return
        self._begin_probe()

    def _advance(self, n: int) -> None:
        self.slot = self._next_free(n)
        if self.slot < SLOTS:
            self._light()
        else:
            self.active = False
            self._restore_stored()
            self._refresh()

    def _clicked(self, i: int) -> None:
        z = self.d.zones[0]
        key = z.keys[i] if i < len(z.keys) else ""
        if not key or not self.active:
            return
        old = next((k for k, v in self.d.mapping.items() if v == self.slot), None)
        if old:
            self.d.mapping.pop(old, None)
        self.d.mapping[key] = self.slot
        self.history.append(key)
        self.win._save_timer.start()
        self.win.toast(f"{key} = slot {self.slot}")
        self._advance(self.slot + 1)

    def _undo(self) -> None:
        if self.history:
            key = self.history.pop()
            n = self.d.mapping.pop(key, None)
            self.win._save_timer.start()
            if n is not None:
                self.slot = n
                self._light()
            self._refresh()

    def _clear(self) -> None:
        self.d.mapping.clear()
        self.history.clear()
        self.win._save_timer.start()
        self.slot, self.active = 0, False
        self._restore_stored()
        self._refresh()

    def finish(self) -> None:
        """Encerra calibração e restaura a última imagem confirmada no controlador."""
        if self.active:
            self.active = False
            self._restore_stored()
