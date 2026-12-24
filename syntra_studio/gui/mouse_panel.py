"""Rascunho das funções do Redragon Vampire Elite M686 (as do software oficial), no estilo do Syntra.

Nada aqui é enviado ao mouse: o protocolo ainda está em estudo (``docs/hardware/redragon-m686-mouse.md``). O que a pessoa
escolhe fica guardado no ``ui.json`` (``mouse_model.MouseDraft``) e vale como ponto de partida quando o envio existir.
"""
from __future__ import annotations

from pathlib import Path

import logging
import threading

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QBoxLayout, QColorDialog, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QListWidget,
                               QMessageBox, QPlainTextEdit, QSlider, QSpinBox, QVBoxLayout, QWidget)

from . import dialogs
from .. import config, mouse_hid, mouse_mem, mouse_model as mm
from .effect_tiles import SWATCHES, EffectTiles, HueStrip, Swatch
from .mouse_card import MouseCard, m686
from .pages import section
from .battery import BatteryGauge
from .widgets import ChipGroup, FlowLayout, LightBar, SegmentedTabs, ToggleSwitch, button, label, repolish

BUTTON_NAMES = ("Esquerdo", "Direito", "Roda (clique)", "Lateral 1", "Lateral 2", "Lateral 3", "DPI +", "DPI −")
NOTE = ("Aperte <b>Ler do mouse</b> primeiro. O botão <b>Gravar no mouse</b> leva DPI, luz, luz do DPI, polling e botões. "
        "Macros e logo ficam guardados aqui como rascunho.")


log = logging.getLogger(__name__)


class _DiagBridge(QObject):
    done = Signal(str)
    event = Signal(bytes)
    status = Signal(object)


def _slider(lo: int, hi: int, val: int, step: int = 1) -> QSlider:
    sl = QSlider(Qt.Horizontal)
    sl.setRange(lo, hi)
    sl.setSingleStep(step)
    sl.setPageStep(step * 5)
    sl.setValue(val)
    sl.setMinimumWidth(180)
    return sl


class MousePanel(QWidget):
    def __init__(self, win, dev_id: str) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win, self.dev_id = win, dev_id
        self.draft = mm.MouseDraft.from_dict(win.prefs.devices.get(dev_id, {}).get("mouse"))
        self._busy = True
        self._diag = _DiagBridge()
        self._diag.done.connect(self._diag_done)
        self._diag.event.connect(self._mouse_event)
        self._diag.status.connect(self._status_done)
        self._status_busy = False
        self._live_stage: int | None = None
        self._events = 0                         # avisos de DPI recebidos (leitura começada antes de um aviso é velha)
        self._asked_at = 0
        self._look: tuple | None = None          # cores e efeito da luz do DPI como o mouse guarda (só o desenho usa)
        self._read_active: int | None = None
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(2500)
        self._status_timer.timeout.connect(self._poll_status)
        self._listening: threading.Event | None = None
        self._diag_busy = False
        self._base_img: bytes | None = None      # última memória lida e conferida do mouse
        self._combo_blocks: dict = {}
        self._base_profile = 0                   # perfil do rascunho que recebeu a leitura (só ele pode gravar)
        self._backup_img: bytes | None = None    # a primeira leitura da sessão: o que o mouse tinha antes de tudo
        self._result = None                      # resultado do trabalho em segundo plano (lido na thread da janela)
        self._fail = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._flush)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)
        self._outer = QBoxLayout(QBoxLayout.LeftToRight)
        self._outer.setSpacing(16)
        side = QVBoxLayout()
        side.setSpacing(16)
        side.addWidget(self._build_shot())
        side.addStretch(1)
        self._outer.addLayout(side)
        col = QVBoxLayout()
        col.setSpacing(16)
        self._outer.addLayout(col, 1)
        col.addWidget(self._build_profile())
        self.tabs = SegmentedTabs([("light", "Luz", "sparkles"), ("dpi", "DPI", "pulse"), ("buttons", "Botões", "mouse"),
                                   ("macros", "Macros", "play"), ("more", "Avançado", "settings")], "light")
        self.tabs.changed.connect(self.show_tab)
        root.addWidget(self.tabs, 0, Qt.AlignLeft)
        root.addLayout(self._outer)
        self.tab_pages: dict[str, QWidget] = {}
        for key, builders in (("light", (self._build_light,)), ("dpi", (self._build_dpi,)),
                              ("buttons", (self._build_buttons,)), ("macros", (self._build_macros,)),
                              ("more", (self._build_polling, self._build_files, self._build_diag))):
            page = QWidget()
            page.setObjectName("clear")
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(16)
            for build in builders:
                pl.addWidget(build())
            pl.addStretch(1)
            col.addWidget(page)
            self.tab_pages[key] = page
        col.addStretch(1)
        self._busy = False
        self.show_tab("light")
        self._load()

    def add_more(self, widget: QWidget) -> None:
        """Acrescenta uma caixa na aba Avançado (os ajustes do Windows)."""
        layout = self.tab_pages["more"].layout()
        layout.insertWidget(layout.count() - 1, widget)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        side_by_side = ev.size().width() >= 860
        for box in self._side_boxes:
            box.setMinimumWidth(400 if side_by_side else 0)
            box.setMaximumWidth(400 if side_by_side else 16777215)
        self._outer.setDirection(QBoxLayout.LeftToRight if side_by_side else QBoxLayout.TopToBottom)
        super().resizeEvent(ev)

    def show_tab(self, key: str) -> None:
        self.tabs.set_value(key)
        for k, page in self.tab_pages.items():
            page.setVisible(k == key)

    # -- estado ------------------------------------------------------------------------------------------------
    @property
    def prof(self) -> mm.MouseProfile:
        return self.draft.current

    def _changed(self) -> None:
        if not self._busy:
            self._timer.start()
            self._fail = ""
            self._refresh_sync()

    def _flush(self) -> None:
        self.win.prefs.set_device(self.dev_id, mouse=self.draft.to_dict())
        self.win.prefs.save()

    def flush(self) -> None:
        """Grava já (a página fecha ou os testes conferem)."""
        self._timer.stop()
        self._flush()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._status_timer.start()
        self._poll_status()
        if self._listening is None:
            stop = self._listening = threading.Event()

            def heard(payload: bytes) -> None:
                try:
                    self._diag.event.emit(payload)
                except RuntimeError:   # a janela foi destruída no meio
                    stop.set()

            threading.Thread(target=mouse_hid.listen, args=(stop, heard), name="mouse-events", daemon=True).start()

    def _poll_status(self) -> None:
        """Bateria e DPI em uso (só leitura), enquanto a página está aberta e nada mais fala com o mouse."""
        if self._status_busy or self._diag_busy:
            return
        self._status_busy = True

        self._asked_at, need_look = self._events, self._look is None

        def work() -> None:
            try:
                found = mouse_hid.read_status()
                if need_look and found[2] is not None:
                    found = (*found, mouse_hid.read_dpi_look())
                self._diag.status.emit(found)
            except RuntimeError:   # a janela foi destruída no meio
                pass
            except OSError as e:
                log.info("estado do mouse: %s", e)
                self._diag.status.emit((None, None, None))

        threading.Thread(target=work, name="mouse-status", daemon=True).start()

    def _status_done(self, found) -> None:
        self._status_busy = False
        level, charging, active = found[:3]
        if len(found) > 3 and found[3] is not None and self._look is None:
            self._look = found[3]
            self._shot_light()               # a rodinha pode animar mesmo com o resto da tela parado
        if self._asked_at != self._events:   # o mouse avisou outro estágio depois que esta leitura começou
            active = self._live_stage
        if level is not None:
            self.set_battery(level, bool(charging))
        before = self._live_stage
        if active is not None and before is not None and active != before:   # reserva caso o mouse não avise
            self.card.shot.flash("DPI +" if active > before else "DPI −")
        self.set_live_dpi(active)

    def set_live_dpi(self, active: int | None) -> None:
        """Mostra o estágio que o mouse está usando agora (só a tela; o rascunho não muda)."""
        if active is not None:               # uma leitura que falha não muda a cor da rodinha
            self._live_stage = active
            self.card.shot.update()
        else:
            self.live_dpi.setText("DPI em uso: sem leitura")
            return
        stage = self.prof.dpi[active]
        self.live_dpi.setText(f"<span style='color:{stage.color}'>●</span> DPI em uso: <b>estágio {active + 1}</b> · "
                              f"{stage.value}")

    def _mouse_event(self, payload: bytes) -> None:
        """Aviso do mouse. Bit 0 do byte 5 = o botão de DPI mudou o estágio (byte 6); formato da família CompX."""
        self.diag_out.appendPlainText("aviso do mouse: " + payload.hex(" "))
        if len(payload) > 6 and payload[5] & 0x01 and payload[6] & 0x0F < len(self.prof.dpi):
            stage = payload[6] & 0x0F
            before, self._live_stage = self._live_stage, stage
            self._events += 1
            if before is not None and before != stage:
                self.card.shot.flash("DPI +" if stage > before else "DPI −")
            else:
                for name in ("DPI +", "DPI −"):
                    self.card.shot.flash(name)
            self.set_live_dpi(stage)
        self._poll_status()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._status_timer.stop()
        if self._listening is not None:
            self._listening.set()
            self._listening = None
        if self._timer.isActive():   # a edição não se perde ao sair da página nem ao minimizar/fechar a janela
            self.flush()
        super().hideEvent(ev)

    def _load(self) -> None:
        """Mostra o perfil atual em todos os controles."""
        self._busy = True
        p = self.prof
        self.profile_chips.set_value(str(self.draft.active))
        self.effects.set_value("m:" + p.light.effect)
        self.bright.setValue(p.light.brightness)
        self.speed.setValue(p.light.speed)
        self.logo.set_value(p.light.logo_effect)
        self._set_color(p.light.color, store=False)
        for i, row in enumerate(self.dpi_rows):
            s = p.dpi[i]
            row["on"].setChecked(s.enabled)
            row["sw"].color = s.color
            row["sw"].update()
            row["sl"].setValue(s.value)
            row["val"].setText(f"{s.value}")
        self.dpi_active.set_value(str(p.dpi_active))
        self.dpi_effect.set_value(p.dpi_effect)
        self.dpi_speed.setValue(p.dpi_effect_speed)
        self.polling.set_value(str(p.polling))
        self._fill_macro_list()
        self._refill_button_macros()
        for i, row in enumerate(self.button_rows):
            keys = [k for k, _ in mm.BUTTON_ACTIONS]
            row["act"].setCurrentIndex(keys.index(p.buttons[i].action))
            row["mac"].setVisible(p.buttons[i].action == "macro")
            row["mac"].setCurrentIndex(max(0, p.buttons[i].macro))
        self._preview()
        self._busy = False
        self._refresh_sync()

    # -- desenho e memória --------------------------------------------------------------------------------------
    def _build_shot(self) -> QWidget:
        box, bl = section("Redragon M686")
        self._side_boxes = [box]
        self.card = MouseCard(m686(), height=228)
        bl.addWidget(self.card)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("Chave embaixo do mouse", "field"))
        self.eco = ChipGroup([("on", "ON"), ("eco", "ECO")])
        self.eco.set_value("eco" if self.win.prefs.devices.get(self.dev_id, {}).get("eco") else "on")
        self.eco.setToolTip("Marque à mão: o Syntra ainda não lê a posição da chave. Em ECO só a rodinha fica acesa.")
        self.eco.changed.connect(self._eco)
        row.addWidget(self.eco)
        row.addStretch(1)
        bl.addLayout(row)
        return box

    def _eco(self, key: str) -> None:
        self.eco.set_value(key)
        self.win.prefs.set_device(self.dev_id, eco=key == "eco")
        self.win.prefs.save()
        self._shot_light()

    def _build_profile(self) -> QWidget:
        """Memória do mouse num painel pequeno, em cima do conteúdo da aba."""
        box, bl = section("")
        bl.setContentsMargins(16, 12, 16, 14)
        bl.setSpacing(8)
        head = FlowLayout(spacing=10)
        head.addWidget(label("Memória do mouse", "field"))
        self.state_pill = label("Não lido: leia o mouse antes de gravar", "syncPill")
        self.state_pill.setProperty("tone", "warn")
        self.state_pill.setAccessibleName("Estado da gravação no mouse")
        self.state_pill.setToolTip(NOTE)
        head.addWidget(self.state_pill)
        bl.addLayout(head)
        main = FlowLayout(spacing=8)
        self.diag_read = button("Ler do mouse", "quiet", tip="Envia ao mouse só comandos de LEITURA (como o software do fabricante faz ao abrir).")
        self.diag_read.clicked.connect(self._diag_read)
        self.write_btn = button("Gravar no mouse", "primary")
        self.write_btn.setEnabled(False)
        self.write_btn.setToolTip("Grava DPI, luz e polling. Pede confirmação, grava bloco a bloco e relê o mouse para conferir.")
        self.write_btn.clicked.connect(self._write)
        self.restore_btn = button("Restaurar", "quiet",
                                  tip="Devolve o mouse ao que ele tinha na primeira leitura desta sessão.")
        self.restore_btn.setEnabled(False)
        self.restore_btn.clicked.connect(self._restore_mouse)
        self.battery_btn = button("Ler bateria", "quiet", tip="Pergunta só o nível da bateria (comando de leitura, como o software do fabricante).")
        self.battery_btn.clicked.connect(self._battery_read)
        for b in (self.diag_read, self.write_btn, self.restore_btn):
            main.addWidget(b)
        bl.addLayout(main)
        status = QHBoxLayout()
        status.setSpacing(14)
        self.live_dpi = label("DPI em uso: sem leitura")
        self.live_dpi.setTextFormat(Qt.RichText)
        self.battery = BatteryGauge(self.win)
        status.addWidget(self.live_dpi, 1)
        status.addWidget(self.battery_btn)
        bl.addLayout(status)
        bl.addWidget(self.battery)
        self.profile_chips = ChipGroup([(str(i), p.name) for i, p in enumerate(self.draft.profiles)])
        self.profile_chips.changed.connect(self._pick_profile)
        bl.addWidget(self.profile_chips)
        bl.addWidget(label("Aperte Ler do mouse antes de gravar. Vão: DPI, luz, polling e botões. Macros ficam como rascunho.", "small", wrap=True))
        self.read_note = label("", "small", wrap=True)
        self.read_note.setVisible(False)
        bl.addWidget(self.read_note)
        return box

    def _build_diag(self) -> QWidget:
        box, bl = section("Diagnóstico", "Só leitura: o que o mouse e o Windows respondem.")
        row = FlowLayout(spacing=8)
        self.diag_list = button("Listar interfaces HID", "quiet", tip="Só lê o que o Windows enumera; não envia nada.")
        self.diag_copy = button("Copiar resultado", "quiet")
        self.diag_list.clicked.connect(self._diag_list)
        self.diag_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.diag_out.toPlainText()))
        row.addWidget(self.diag_list)
        row.addWidget(self.diag_copy)
        bl.addLayout(row)
        self.diag_out = QPlainTextEdit()
        self.diag_out.setReadOnly(True)
        self.diag_out.setMinimumHeight(140)
        self.diag_out.setPlaceholderText("O resultado aparece aqui. Cole no chat para eu conferir.")
        bl.addWidget(self.diag_out)
        return box

    def _build_files(self) -> QWidget:
        box, bl = section("Perfil", "Nome, arquivo e padrão do perfil escolhido acima.", icon="settings")
        row = QHBoxLayout()
        for text, fn in (("Renomear", self._rename), ("Importar perfil…", self._import), ("Exportar perfil…", self._export),
                         ("Restaurar padrão", self._restore)):
            b = button(text, "quiet")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        bl.addLayout(row)
        return box

    def _pick_profile(self, key: str) -> None:
        self.draft.active = int(key)
        self._load()
        self._changed()

    def _rename(self) -> None:
        name, ok = dialogs.get_text(self, "Renomear perfil", "Nome do perfil:", self.prof.name)
        if ok and name.strip():
            self.prof.name = name.strip()[:40]
            self.profile_chips.buttons[str(self.draft.active)].setText(self.prof.name)
            self._changed()

    def _restore(self) -> None:
        i = self.draft.active
        self.draft.profiles[i] = mm.MouseProfile(name=f"Perfil {i + 1}")
        self.profile_chips.buttons[str(i)].setText(self.prof.name)
        self._load()
        self._changed()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Exportar perfil", f"{self.prof.name}.json", "Perfil (*.json)")
        if path:
            Path(path).write_text(mm.export_profile(self.prof), encoding="utf-8")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar perfil", "", "Perfil (*.json)")
        if not path:
            return
        try:
            prof = mm.import_profile(Path(path).read_text(encoding="utf-8"), self.draft.active)
        except (OSError, ValueError) as e:
            self.win.toast(f"Não deu para importar: {e}")
            return
        self.draft.profiles[self.draft.active] = prof
        self.profile_chips.buttons[str(self.draft.active)].setText(prof.name)
        self._load()
        self._changed()

    # -- luz ---------------------------------------------------------------------------------------------------
    def _build_light(self) -> QWidget:
        box, bl = section("Luz", "Efeito, brilho, velocidade e cor vão para o mouse pelo botão Gravar (Neon e logo ainda não).", icon="sparkles")
        self.effects = EffectTiles([("m:" + k, t) for k, t in mm.LED_EFFECTS], columns=3)
        self.effects.changed.connect(self._effect)
        bl.addWidget(self.effects)
        self.preview = LightBar(16)
        bl.addWidget(self.preview)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.bright = _slider(0, 100, 100)
        self.speed = _slider(0, 100, 50)
        self.bright_v, self.speed_v = label("100%", "value"), label("50%", "value")
        for r, (text, sl, vl) in enumerate((("Brilho", self.bright, self.bright_v), ("Velocidade", self.speed, self.speed_v))):
            grid.addWidget(label(text, "field"), r, 0)
            grid.addWidget(sl, r, 1)
            grid.addWidget(vl, r, 2)
        self.bright.valueChanged.connect(self._bright)
        self.speed.valueChanged.connect(self._speed)
        grid.setColumnStretch(1, 1)
        bl.addLayout(grid)
        bl.addWidget(label("Cor", "field"))
        self.hue = HueStrip()
        self.hue.picked.connect(lambda c: self._set_color(c))
        bl.addWidget(self.hue)
        sw = QHBoxLayout()
        for c in SWATCHES:
            s = Swatch(c)
            s.clicked.connect(lambda _=False, c=c: self._set_color(c))
            sw.addWidget(s)
        sw.addStretch(1)
        bl.addLayout(sw)
        sw = QHBoxLayout()
        self.rgb_spins = []
        for ch in "RGB":
            sw.addWidget(label(ch, "field"))
            sp = QSpinBox()
            sp.setRange(0, 255)
            sp.valueChanged.connect(self._rgb_typed)
            sw.addWidget(sp)
            self.rgb_spins.append(sp)
        sw.addStretch(1)
        bl.addLayout(sw)
        bl.addWidget(label("Logo", "field"))
        self.logo = ChipGroup(list(mm.LED_EFFECTS))
        self.logo.changed.connect(self._logo)
        bl.addWidget(self.logo)
        return box

    def _effect(self, key: str) -> None:
        self.prof.light.effect = key.removeprefix("m:")
        self.effects.set_value(key)
        self._preview()
        self._changed()

    def _bright(self, v: int) -> None:
        self.bright_v.setText(f"{v}%")
        self.prof.light.brightness = v
        self._preview()
        self._changed()

    def _speed(self, v: int) -> None:
        self.speed_v.setText(f"{v}%")
        self.prof.light.speed = v
        self._changed()

    def _logo(self, key: str) -> None:
        self.prof.light.logo_effect = key
        self.logo.set_value(key)
        self._shot_light()
        self._changed()

    def _set_color(self, color: str, store: bool = True) -> None:
        c = QColor(color)
        was, self._busy = self._busy, True
        for sp, v in zip(self.rgb_spins, (c.red(), c.green(), c.blue())):
            sp.setValue(v)
        self.hue.set_color(c.name())
        self._busy = was
        if store:
            self.prof.light.color = c.name()
            self._preview()
            self._changed()

    def _rgb_typed(self, _v: int) -> None:
        if self._busy:
            return
        c = QColor(*(sp.value() for sp in self.rgb_spins))
        self.prof.light.color = c.name()
        self.hue.set_color(c.name())
        self._preview()
        self._changed()

    def _preview(self) -> None:
        self.preview.set_colors(mm.preview_colors(self.prof.light))
        self._shot_light()

    def _shot_light(self) -> None:
        """Acende a foto como a tela está configurada: faixas = efeito, símbolo = logo, rodinha = cor do DPI em uso."""
        eco = bool(self.win.prefs.devices.get(self.dev_id, {}).get("eco"))

        def at(t: float) -> dict:
            p, li = self.prof, self.prof.light
            i = p.dpi_active if self._live_stage is None else self._live_stage
            colors, mode = self._look or ([None] * len(p.dpi), None)      # o que o mouse guarda vale mais que a tela
            wheel = mm.live_colors(mode or p.dpi_effect, colors[i] or p.dpi[i].color, 100, p.dpi_effect_speed, t, 2)
            if eco:
                return {"wheel": wheel}
            return {"wheel": wheel,"strips": mm.live_colors(li.effect, li.color, li.brightness, li.speed, t),
                    "logo": mm.live_colors(li.logo_effect, li.color, li.brightness, li.speed, t, 2)}

        p = self.prof
        wheel = (self._look[1] if self._look else None) or p.dpi_effect
        moving = (wheel,) if eco else (p.light.effect, p.light.logo_effect, wheel)
        self.card.shot.set_light(at, any(e in mm.ANIMATED for e in moving))

    # -- DPI ---------------------------------------------------------------------------------------------------
    def _build_dpi(self) -> QWidget:
        box, bl = section("DPI", "Cinco estágios, cada um com a sua cor; os desligados são pulados ao trocar de DPI. Valor, cor e quais estágios "
                          "ficam ligados e o DPI em uso vão para o mouse; o efeito da luz do DPI também (a velocidade dela não).",
                          icon="pulse")
        self.dpi_rows: list[dict] = []
        for i in range(mm.DPI_STAGE_COUNT):
            line = QHBoxLayout()
            on = ToggleSwitch(f"Estágio {i + 1}", True)
            on.setMinimumWidth(150)
            sw = Swatch("#ff1744")
            sl = _slider(mm.DPI_MIN, mm.DPI_MAX, 1000, mm.DPI_STEP)
            val = label("1000", "value")
            val.setMinimumWidth(46)
            on.toggled.connect(lambda v, i=i: self._dpi_on(i, v))
            sw.clicked.connect(lambda _=False, i=i: self._dpi_color(i))
            sl.valueChanged.connect(lambda v, i=i: self._dpi_value(i, v))
            for w in (on, sw):
                line.addWidget(w)
            line.addWidget(sl, 1)
            line.addWidget(val)
            bl.addLayout(line)
            self.dpi_rows.append({"on": on, "sw": sw, "sl": sl, "val": val})
        bl.addWidget(label("DPI em uso (escolha e grave no mouse)", "field"))
        self.dpi_active = ChipGroup([(str(i), f"{i + 1}") for i in range(mm.DPI_STAGE_COUNT)])
        self.dpi_active.changed.connect(self._dpi_active)
        bl.addWidget(self.dpi_active)
        bl.addWidget(label("Efeito da luz do DPI", "field"))
        self.dpi_effect = ChipGroup(list(mm.DPI_EFFECTS))
        self.dpi_effect.changed.connect(self._dpi_effect)
        bl.addWidget(self.dpi_effect)
        line = QHBoxLayout()
        line.addWidget(label("Velocidade", "field"))
        self.dpi_speed = _slider(0, 100, 50)
        self.dpi_speed.valueChanged.connect(self._dpi_speed)
        line.addWidget(self.dpi_speed, 1)
        bl.addLayout(line)
        return box

    def _dpi_on(self, i: int, on: bool) -> None:
        if self._busy:
            return
        if not on and len(self.prof.enabled_dpi()) <= 1:   # o software oficial também exige um estágio ligado
            self._busy = True
            self.dpi_rows[i]["on"].setChecked(True)
            self._busy = False
            return
        self.prof.dpi[i].enabled = on
        if not on and self.prof.dpi_active == i:
            self.prof.dpi_active = self.prof.enabled_dpi()[0]
            self.dpi_active.set_value(str(self.prof.dpi_active))
        self._changed()

    def _dpi_value(self, i: int, v: int) -> None:
        v = mm.snap_dpi(v)
        self.dpi_rows[i]["val"].setText(f"{v}")
        self.prof.dpi[i].value = v
        self._changed()

    def _dpi_color(self, i: int) -> None:
        c = QColorDialog.getColor(QColor(self.prof.dpi[i].color), self, f"Cor do estágio {i + 1}")
        if c.isValid():
            self.set_dpi_color(i, c.name())

    def set_dpi_color(self, i: int, color: str) -> None:
        self.prof.dpi[i].color = color
        self.dpi_rows[i]["sw"].color = color
        self.dpi_rows[i]["sw"].update()
        self.card.shot.update()
        self._changed()

    def _dpi_active(self, key: str) -> None:
        i = int(key)
        if not self.prof.dpi[i].enabled:
            self.dpi_active.set_value(str(self.prof.dpi_active))
            return
        self.prof.dpi_active = i
        self.dpi_active.set_value(key)
        self.card.shot.update()
        self._changed()

    def _dpi_effect(self, key: str) -> None:
        self.prof.dpi_effect = key
        self.dpi_effect.set_value(key)
        self._shot_light()
        self._changed()

    def _dpi_speed(self, v: int) -> None:
        self.prof.dpi_effect_speed = v
        self._changed()

    # -- botões ------------------------------------------------------------------------------------------------
    def _build_buttons(self) -> QWidget:
        box, bl = section("Botões", "Função de cada botão. Leia o mouse para ver o que cada um faz hoje.", icon="mouse")
        self.button_rows: list[dict] = []
        for i in range(mm.BUTTON_COUNT):
            line = QHBoxLayout()
            line.addWidget(label(BUTTON_NAMES[i], "field"))
            act = QComboBox()
            for k, t in mm.BUTTON_ACTIONS:
                act.addItem(t if k == "keep" or k in mouse_mem.BUTTON_CODES else f"{t} (ainda não grava)", k)
            mac = QComboBox()
            mac.setVisible(False)
            act.currentIndexChanged.connect(lambda _=0, i=i: self._button(i))
            mac.currentIndexChanged.connect(lambda _=0, i=i: self._button(i))
            line.addWidget(act, 1)
            line.addWidget(mac, 1)
            bl.addLayout(line)
            now = label("", "small")
            now.setVisible(False)
            bl.addWidget(now)
            self.button_rows.append({"act": act, "mac": mac, "now": now})
        bl.addWidget(label("Vai para o mouse pelo botão Gravar no mouse. Combinação de teclas, multimídia e macro ainda "
                           "não são criados pelo Syntra: o botão que já tem um deles fica como está.", "small", wrap=True))
        return box

    def _button(self, i: int) -> None:
        if self._busy:
            return
        row = self.button_rows[i]
        action = row["act"].currentData()
        row["mac"].setVisible(action == "macro")
        b = self.prof.buttons[i]
        b.action = action
        b.macro = row["mac"].currentIndex() if action == "macro" and self.prof.macros else -1
        if action == "macro" and not self.prof.macros:   # sem macro criado não há o que ligar
            b.action = mm.DEFAULT_BUTTONS[i]
            self._busy = True
            row["act"].setCurrentIndex([k for k, _ in mm.BUTTON_ACTIONS].index(b.action))
            row["mac"].setVisible(False)
            self._busy = False
            self.win.toast("Crie um macro antes de ligá-lo a um botão.")
        self._changed()

    def _refill_button_macros(self) -> None:
        for row in self.button_rows:
            row["mac"].blockSignals(True)
            row["mac"].clear()
            row["mac"].addItems([m.name for m in self.prof.macros])
            row["mac"].blockSignals(False)

    # -- polling e bateria -------------------------------------------------------------------------------------
    def _build_polling(self) -> QWidget:
        box, bl = section("Taxa de polling", icon="pulse")
        self.polling = ChipGroup([(str(r), f"{r} Hz") for r in mm.POLLING_RATES])
        self.polling.changed.connect(self._poll)
        bl.addWidget(self.polling)
        return box

    def set_battery(self, level: int | None, charging: bool = False) -> None:
        """Mostra a bateria (0-100) lida do mouse; ``None`` = sem leitura."""
        self.battery.set_level(level, charging)

    def _poll(self, key: str) -> None:
        self.prof.polling = int(key)
        self.polling.set_value(key)
        self._changed()

    # -- macros ------------------------------------------------------------------------------------------------
    def _build_macros(self) -> QWidget:
        box, bl = section("Macros", "Lista e repetição. A gravação das teclas chega junto com o envio ao mouse.", icon="play")
        self.macro_list = QListWidget()
        self.macro_list.setMinimumHeight(110)
        self.macro_list.currentRowChanged.connect(self._macro_selected)
        bl.addWidget(self.macro_list)
        row = QHBoxLayout()
        for text, fn in (("Novo macro", self._macro_new), ("Renomear", self._macro_rename), ("Excluir", self._macro_delete)):
            b = button(text, "quiet")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        bl.addLayout(row)
        self.repeat = ChipGroup(list(mm.REPEAT_MODES))
        self.repeat.changed.connect(self._macro_repeat)
        bl.addWidget(self.repeat)
        line = QHBoxLayout()
        line.addWidget(label("Número de vezes", "field"))
        self.times = QSpinBox()
        self.times.setRange(1, 999)
        self.times.valueChanged.connect(self._macro_times)
        line.addWidget(self.times)
        line.addStretch(1)
        bl.addLayout(line)
        self.auto_delay = ToggleSwitch("Gravar o tempo entre as teclas automaticamente", True)
        self.auto_delay.toggled.connect(self._macro_delay)
        bl.addWidget(self.auto_delay)
        return box

    def _fill_macro_list(self, keep: int = 0) -> None:
        self.macro_list.blockSignals(True)
        self.macro_list.clear()
        self.macro_list.addItems([m.name for m in self.prof.macros])
        self.macro_list.blockSignals(False)
        if self.prof.macros:
            self.macro_list.setCurrentRow(max(0, min(keep, len(self.prof.macros) - 1)))
        self._macro_selected(self.macro_list.currentRow())

    def _macro_selected(self, row: int) -> None:
        m = self.prof.macros[row] if 0 <= row < len(self.prof.macros) else None
        was, self._busy = self._busy, True
        for w in (self.repeat, self.times, self.auto_delay):
            w.setEnabled(m is not None)
        if m:
            self.repeat.set_value(m.repeat)
            self.times.setValue(m.times)
            self.auto_delay.setChecked(m.auto_delay)
        self._busy = was

    def _cur_macro(self) -> mm.Macro | None:
        r = self.macro_list.currentRow()
        return self.prof.macros[r] if 0 <= r < len(self.prof.macros) else None

    def _macro_new(self) -> None:
        self.prof.macros.append(mm.Macro(name=f"Macro {len(self.prof.macros) + 1}"))
        self._fill_macro_list(len(self.prof.macros) - 1)
        self._refill_button_macros()
        self._changed()

    def _macro_rename(self) -> None:
        m = self._cur_macro()
        if not m:
            return
        name, ok = dialogs.get_text(self, "Renomear macro", "Nome do macro:", m.name)
        if ok and name.strip():
            m.name = name.strip()[:40]
            self._fill_macro_list(self.macro_list.currentRow())
            self._refill_buttons_keep()
            self._changed()

    def _macro_delete(self) -> None:
        r = self.macro_list.currentRow()
        if not 0 <= r < len(self.prof.macros):
            return
        del self.prof.macros[r]
        for i, b in enumerate(self.prof.buttons):
            if b.action == "macro":
                if b.macro == r:
                    b.action, b.macro = mm.DEFAULT_BUTTONS[i], -1
                elif b.macro > r:
                    b.macro -= 1
        self._load()
        self._changed()

    def _refill_buttons_keep(self) -> None:
        self._busy = True
        self._refill_button_macros()
        for i, row in enumerate(self.button_rows):
            row["mac"].setCurrentIndex(max(0, self.prof.buttons[i].macro))
        self._busy = False

    def _macro_repeat(self, key: str) -> None:
        if (m := self._cur_macro()):
            m.repeat = key
            self.repeat.set_value(key)
            self._changed()

    def _macro_times(self, v: int) -> None:
        if (m := self._cur_macro()) and not self._busy:
            m.times = v
            self._changed()

    def _macro_delay(self, on: bool) -> None:
        if (m := self._cur_macro()) and not self._busy:
            m.auto_delay = on
            self._changed()

    # -- diagnóstico (somente leitura) -------------------------------------------------------------------------
    def _diag_start(self, text: str, work) -> None:
        if self._diag_busy:
            return
        self._diag_busy = True
        self._result = None
        self.diag_list.setEnabled(False)
        self.diag_read.setEnabled(False)
        self.battery_btn.setEnabled(False)
        self._refresh_sync()
        self.diag_out.setPlainText(text)

        def run() -> None:
            try:
                result = work()
            except Exception as e:  # noqa: BLE001 - qualquer falha vira texto na tela, nunca derruba o app
                result = f"Falhou: {e}"
            try:
                self._diag.done.emit(result)
            except RuntimeError:   # a janela foi destruída no meio
                pass

        threading.Thread(target=run, name="mouse-diag", daemon=True).start()

    def _diag_done(self, text: str) -> None:
        self._diag_busy = False
        self.diag_list.setEnabled(True)
        self.diag_read.setEnabled(True)
        self.diag_out.setPlainText(text)
        kind, res = self._result or (None, None)
        self._result = None
        self.battery_btn.setEnabled(True)
        if kind == "battery":
            self.set_battery(res)
        elif kind == "read":
            self.set_battery(res.battery)
            said = self._after_read(res)
            self.diag_out.appendPlainText("\n" + said)
            self._say(said)
        elif kind in ("write", "restore"):
            self._after_write(res)
            self._say(res.message if res is not None else text)
            if kind == "restore" and res is not None and res.ok and res.after is not None:
                self._adopt_dpi(res.after)
        if kind is None and not text.startswith(("Nenhuma interface", "Coleç", "Par de")):
            self._say(text if len(text) < 300 else "O resultado está em Avançado > Diagnóstico.")
        self._refresh_sync()

    def _say(self, text: str) -> None:
        """A resposta da última ação, no cartão que fica sempre à vista."""
        self.read_note.setText(text)
        self.read_note.setVisible(bool(text))

    # -- DPI: ler, adotar, gravar, conferir ----------------------------------------------------------------------
    def _dpi_stages(self) -> list[tuple[bool, int, str]]:
        return [(s.enabled, s.value, s.color) for s in self.prof.dpi]

    def _save_backup(self, img: bytes) -> str:
        """Guarda a primeira leitura da sessão em disco (para restaurar mesmo depois de fechar o Syntra)."""
        import time
        name = config.config_dir() / f"mouse-backup-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        try:
            name.parent.mkdir(parents=True, exist_ok=True)
            lines = [f"{a:04x}: " + " ".join(f"{b:02x}" for b in img[a:a + 16]) for a in range(0, mouse_mem.IMAGE_SIZE, 16)]
            name.write_text("Memória do mouse M686 lida pelo Syntra (antes de qualquer gravação)\n" + "\n".join(lines) + "\n",
                            encoding="utf-8")
        except OSError as e:
            return f"não consegui salvar a cópia em disco ({e})"
        return f"cópia salva em {name}"

    def _after_read(self, dump) -> str:
        img = mouse_mem.image_from_blocks(dump.blocks)
        if img is None or not all(b.ok for b in mouse_mem.decode(img)):
            self._base_img = None
            return "Leitura incompleta ou com checksum errado: o rascunho não foi alterado e a gravação continua desligada."
        if mouse_mem.adopt_dpi(img) is None:
            self._base_img = None
            return "A memória do mouse está num formato que o Syntra não reconhece: nada foi alterado e a gravação continua desligada."
        self._base_img = img
        self._set_look(img)
        self._base_profile = self.draft.active
        self._fail = ""
        msg = ["O DPI da tela passou a ser o que o mouse guarda.", mouse_mem.light_text(img)]
        if self._backup_img is None:
            self._backup_img = img
            msg.append(self._save_backup(img))
        self._combo_blocks = dict(dump.blocks)     # o conteúdo das combinações só vem na leitura (o Syntra nunca o escreve)
        self._adopt_dpi(img)
        return " ".join(msg)

    def _set_look(self, img: bytes) -> None:
        self._look = mouse_mem.dpi_look(img[0x2C:0x40], img[mouse_mem.LED_DPI_ADDR:mouse_mem.LED_DPI_ADDR + 2])
        self._shot_light()

    def _adopt_dpi(self, img: bytes) -> None:
        stages = mouse_mem.adopt_dpi(img)
        if stages is None:
            return
        for st, (on, dpi, color) in zip(self.prof.dpi, stages):
            st.enabled, st.value, st.color = on, dpi, color
        active = mouse_mem.active_stage(img[mouse_mem.ACTIVE_ADDR:mouse_mem.ACTIVE_ADDR + 2])
        if active is not None:
            self.prof.dpi_active = active
        self._read_active = active
        found = mouse_mem.read_settings(img)
        self._adopt_buttons(img)
        self.prof.polling = found.get("polling", self.prof.polling)
        self.prof.dpi_effect = found.get("dpi_effect", self.prof.dpi_effect)
        for key in ("effect", "color", "speed", "brightness"):
            if key in found:
                setattr(self.prof.light, key, found[key])
        if not self.prof.dpi[self.prof.dpi_active].enabled:
            self.prof.dpi_active = self.prof.enabled_dpi()[0]
        self.flush()
        self._load()

    def _adopt_buttons(self, img: bytes) -> None:
        for i, b in enumerate(self.prof.buttons):
            found = mouse_mem.button_at(img, i)
            b.action, b.macro = ("keep" if found == "combo" else found), -1
        self._show_combos(img, self._combo_blocks)

    def _show_combos(self, img: bytes, blocks: dict) -> None:
        for i, row in enumerate(getattr(self, "button_rows", [])):
            text = ""
            if mouse_mem.button_at(img, i) == "combo":
                base = mouse_mem.combo_address(mouse_mem.BUTTON_SLOTS[i])
                payload = b"".join(blocks.get(base + o) or b"" for o in (0, 10, 20))
                text = "No mouse: " + (mouse_mem.combo_text(payload) or "combinação de teclas ou multimídia")
            row["now"].setText(text)
            row["now"].setVisible(bool(text))

    def _after_write(self, res) -> None:
        if res is None:
            return
        self._base_img = res.after            # sem releitura não dá para saber o que o mouse tem: pede nova leitura
        if res.after is not None:
            self._set_look(res.after)
        else:
            self._look = None
        if res.before is not None and self._backup_img is None:
            self._backup_img = res.before
            self._save_backup(res.before)
        self._fail = "" if res.ok else res.message

    def _refresh_sync(self) -> None:
        busy = self._diag_busy
        tone, text, can = "warn", "Não lido: leia o mouse antes de gravar", False
        if self._base_img is not None and self._base_profile != self.draft.active:
            tone, text = "warn", "Leia o mouse com este perfil selecionado para poder gravar"
        elif self._base_img is not None:
            ops, problem = self._plan(self._base_img, *self._wanted())
            if problem:
                tone, text = "warn", f"Não dá para gravar: {problem}"
            elif ops:
                tone, text, can = "info", f"{len(ops)} alteração(ões) para gravar", True
            else:
                tone, text = "ok", "Tudo igual ao que está no mouse"
        left_out = [f"{BUTTON_NAMES[i]}: {dict(mm.BUTTON_ACTIONS)[b.action]}" for i, b in enumerate(self.prof.buttons)
                    if b.action != "keep" and b.action not in mouse_mem.BUTTON_CODES]
        if self.prof.light.effect == "neon":
            left_out.append("luz Neon")
        if left_out and self._base_img is not None:
            text += " · ainda não vai para o mouse: " + ", ".join(left_out)
        if self._fail:
            tone, text = "error", "Falha: " + self._fail
        self.state_pill.setText(text)
        if self.state_pill.property("tone") != tone:
            self.state_pill.setProperty("tone", tone)
            repolish(self.state_pill)
        self.write_btn.setEnabled(can and not busy)
        restorable = (self._base_img is not None and self._backup_img is not None
                      and self._base_profile == self.draft.active
                      and bool(mouse_mem.plan_restore(self._base_img, self._backup_img)))
        self.restore_btn.setEnabled(restorable and not busy)

    # Cada pedido devolve (título, pergunta, o que fazer) ou None: a tela do PC e o celular usam o mesmo texto e código.
    def _ask_and_run(self, request) -> None:
        if request is not None and dialogs.question(self, request[0], request[1]) == QMessageBox.Yes:
            request[2]()

    def _write(self) -> None:
        self._ask_and_run(self.write_request())

    def _wanted(self) -> tuple:
        """O que a tela quer no mouse: estágios de DPI, o em uso, luz, luz do DPI e polling."""
        p, light = self.prof, self.prof.light
        # o estágio em uso só vai se a pessoa escolheu outro (ou o que o mouse usa vai ser desligado): o botão de DPI
        # do próprio mouse muda esse valor a toda hora
        base, active = self._base_img, p.dpi_active
        if base is not None:
            count = sum(1 for on, *_ in self._dpi_stages() if on)
            current = mouse_mem.active_stage(base[mouse_mem.ACTIVE_ADDR:mouse_mem.ACTIVE_ADDR + 2])
            if active == self._read_active and current is not None and current < count:
                active = None
        return (self._dpi_stages(), active, (light.effect, light.color, light.brightness, light.speed),
                p.dpi_effect, p.polling, [b.action for b in p.buttons])

    @staticmethod
    def _plan(img: bytes, stages, active, light, dpi_effect, polling, buttons):
        ops, problem = mouse_mem.plan_dpi(img, stages, active)
        if problem:
            return ops, problem
        keys, problem = mouse_mem.plan_buttons(img, buttons)
        if problem:
            return [], problem
        names = [mouse_mem.Op(o.addr, o.data, f"botão {BUTTON_NAMES[mouse_mem.BUTTON_SLOTS.index((o.addr - 0x60) // 4)]}")
                 for o in keys]
        return ops + mouse_mem.plan_settings(img, light, dpi_effect, polling) + names, None

    def write_request(self):
        if self._base_img is None or self._diag_busy or self._base_profile != self.draft.active:
            return None
        base, wanted = self._base_img, self._wanted()
        ops, problem = self._plan(base, *wanted)
        if problem or not ops:
            return None
        ask = ("O Syntra vai gravar na memória do mouse:\n\n" + "\n".join("• " + o.label for o in ops)
               + "\n\nEle grava bloco a bloco, relê o mouse para conferir e guarda uma cópia do que o mouse tinha antes "
                 "(o botão Restaurar volta a isso). Feche o software do fabricante antes. Continuar?")

        def plan(img: bytes):
            if not mouse_mem.same_blocks(img, base):   # só grava o que a pessoa viu e confirmou
                return [], "o mouse mudou desde a leitura; leia de novo"
            return self._plan(img, *wanted)

        def work() -> str:
            res = mouse_hid.write_and_verify(plan)
            self._result = ("write", res)
            detail = ["gravado: " + o.label for o in res.done]
            if res.after is not None:
                detail += ["como o mouse ficou:", *mouse_mem.summary(res.after)]
            return "\n".join([res.message, *detail])

        if self.prof.light.effect == "neon":
            ask += "\n\nO efeito Neon ainda não sei gravar: a luz fica como está."
        return "Gravar no mouse", ask, lambda: self._diag_start("Gravando…", work)

    def _restore_mouse(self) -> None:
        self._ask_and_run(self.restore_request())

    def restore_request(self):
        if self._base_img is None or self._backup_img is None or self._diag_busy or self._base_profile != self.draft.active:
            return None
        base, backup = self._base_img, self._backup_img
        ops = mouse_mem.plan_restore(base, backup)
        if not ops:
            return None
        ask = ("Devolver ao mouse o que ele tinha na primeira leitura desta sessão?\n\n"
               + "\n".join("• " + o.label for o in ops))

        def work() -> str:
            res = mouse_hid.write_and_verify(
                lambda img: ([], "o mouse mudou desde a leitura; leia de novo") if not mouse_mem.same_blocks(img, base)
                else (mouse_mem.plan_restore(img, backup), None))
            self._result = ("restore", res)
            return res.message

        return "Restaurar o mouse", ask, lambda: self._diag_start("Restaurando…", work)

    def _diag_list(self) -> None:
        def work() -> str:
            cols = mouse_hid.list_collections()
            if not cols:
                return "Nenhuma interface HID do mouse (VID 25A7 ou 3554) apareceu no Windows."
            send, recv = mouse_hid.pick(cols)
            lines = [c.line() for c in cols]
            lines.append("Par de envio e resposta do mouse (25A7:FA35/FA34, páginas 0xFF02 e 0xFF01, 17 bytes): "
                         + ("achado." if send and recv else "NÃO achado; nada será enviado."))
            return "\n".join(lines)

        self._diag_start("Listando…", work)

    def _battery_read(self) -> None:
        def work() -> str:
            level, msg = mouse_hid.read_battery()
            self._result = ("battery", level)
            return f"Bateria: {level}%" if level is not None else msg

        self._diag_start("Perguntando a bateria…", work)

    def _diag_read(self) -> None:
        self._ask_and_run(self.read_request())

    def read_request(self):
        if self._diag_busy:
            return None
        ask = (
            "O Syntra vai enviar ao mouse só comandos de LEITURA da memória (nada é gravado) e mostrar o que ele responder. "
            "O DPI da tela passa a ser o que o mouse guarda (alterações de DPI ainda não gravadas, nesta tela, são trocadas).\n\n"
            "Feche o software do fabricante antes, e deixe o mouse ligado (cabo ou receptor).\n\nContinuar?")

        def work() -> str:
            dump, msg = mouse_hid.read_memory()
            if dump is None:
                return msg
            self._result = ("read", dump)
            return ("Memória do mouse (somente leitura):\n" + dump.text()
                    + ("\nBateria: %d%%" % dump.battery if dump.battery is not None else "\nBateria: sem resposta")
                    + "\n\nConferência dos blocos:\n" + mouse_mem.report(dump.blocks))

        return "Ler memória do mouse", ask, lambda: self._diag_start("Lendo…", work)
