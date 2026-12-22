"""Página do Rapoo VT9 PRO no estilo do controle: o mouse desenhado à esquerda, as funções do software oficial à direita.

Nada aqui é enviado ao mouse: o protocolo HID do software ainda não foi decifrado (``docs/hardware/rapoo-vt9-pro.md``) e o
Syntra não grava palpite em aparelho. O que a pessoa escolhe fica no ``ui.json`` (``rapoo_model.Library``, vários perfis).
O VT9 PRO não tem luz controlável no software (``hasLight: false``): por isso não há aba de luz.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QFileDialog, QHBoxLayout, QListWidget, QSlider, QSpinBox, QVBoxLayout,
                               QWidget)

from . import dialogs
from .. import rapoo_model as rm
from .pages import page_scroll, section
from .rapoo_view import MouseView
from .rapoo_widgets import DpiBars, KeyCapture, RecordButton
from .widgets import ChipGroup, FlowLayout, SegmentedTabs, ToggleSwitch, button, label

NOTE = ("O Syntra reconhece o mouse e reproduz as funções do software oficial da Rapoo, mas <b>ainda não envia nada ao mouse</b>: "
        "o protocolo dele não foi decifrado e o Syntra não grava palpite no aparelho. Tudo abaixo fica guardado aqui como rascunho "
        "(ponto de partida para quando o envio existir).")
NOT_READ = "Não lido: o protocolo do mouse ainda não foi decifrado."


def _slider(lo: int, hi: int, val: int, step: int = 1) -> QSlider:
    sl = QSlider(Qt.Horizontal)
    sl.setRange(lo, hi)
    sl.setSingleStep(step)
    sl.setPageStep(step * 5)
    sl.setValue(val)
    sl.setMinimumWidth(140)
    return sl


def _spin(lo: int, hi: int, suffix: str = "") -> QSpinBox:
    sp = QSpinBox()
    sp.setRange(lo, hi)
    if suffix:
        sp.setSuffix(suffix)
    return sp


def _flow(*widgets: QWidget) -> QWidget:
    """Botões em linha que quebra quando falta largura (a coluna das opções pode ser estreita)."""
    box = QWidget()
    box.setObjectName("clear")
    fl = FlowLayout(8)
    box.setLayout(fl)
    for w in widgets:
        fl.addWidget(w)
    return box


class RapooPanel(QWidget):
    def __init__(self, win, dev_id: str, ids: str = "") -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win, self.dev_id, self.ids = win, dev_id, ids
        self.variant = rm.variant_for(ids)
        self.library = rm.Library.from_dict(win.prefs.devices.get(dev_id, {}).get("rapoo"), self.variant)
        self.sel_key = 0
        self._busy = True
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._flush)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)
        col.addWidget(self._build_memory())
        self.tabs = SegmentedTabs([("dpi", "DPI", "pulse"), ("buttons", "Botões", "mouse"), ("perf", "Desempenho", "settings"),
                                   ("macros", "Macros", "play"), ("profiles", "Perfis", "grid"), ("device", "Dispositivo", "info")],
                                  "dpi")
        self.tabs.changed.connect(self.show_tab)
        col.addWidget(self.tabs, 0, Qt.AlignLeft)

        # -- esquerda: o mouse, sempre à vista -------------------------------------------------------------------
        stage, sl = section("Seu mouse", "Frente e costas do mouse: clique num botão do desenho para escolher a função dele. No modo de teste, aperte os "
                                          "botões do mouse de verdade e veja acender.")
        self.view = MouseView()
        self.view.selected.connect(self._select)
        sl.addWidget(self.view, 1)
        self.test = ToggleSwitch("Testar botões", False)
        self.test.toggled.connect(self._testing)
        sl.addWidget(self.test)
        self.test_note = label("Aperte e solte cada botão e gire a roda sobre o desenho. DPI + / − e o botão DIY o próprio mouse "
                               "trata: o Windows não recebe esses cliques, então eles não acendem aqui.", "small", wrap=True)
        self.test_note.setVisible(False)
        sl.addWidget(self.test_note)

        # -- direita: a aba escolhida ----------------------------------------------------------------------------------
        content = QWidget()
        content.setObjectName("clear")
        rl = QVBoxLayout(content)
        rl.setContentsMargins(0, 0, 6, 0)
        rl.setSpacing(16)
        self.tab_pages: dict[str, QWidget] = {}
        for key, build in (("dpi", self._build_dpi), ("buttons", self._build_buttons), ("perf", self._build_perf),
                           ("macros", self._build_macros), ("profiles", self._build_profiles), ("device", self._build_device)):
            page = QWidget()
            page.setObjectName("clear")
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(16)
            pl.addWidget(build())
            rl.addWidget(page)
            self.tab_pages[key] = page
        rl.addStretch(1)
        right = page_scroll(content)   # o desenho fica parado à esquerda; só as opções rolam
        right.setMinimumWidth(420)
        right.setMaximumWidth(760)
        right.setMinimumHeight(700)
        self.body = QBoxLayout(QBoxLayout.LeftToRight)
        self.body.setSpacing(18)
        self.body.addWidget(stage, 5, Qt.AlignTop)
        self.body.addWidget(right, 4)
        col.addLayout(self.body)
        self._busy = False
        self.show_tab("dpi")
        self._load()

    # -- perfil ativo --------------------------------------------------------------------------------------------
    @property
    def draft(self) -> rm.Draft:
        return self.library.draft

    @draft.setter
    def draft(self, value: rm.Draft) -> None:
        self.library.profiles[self.library.active] = value

    def show_tab(self, key: str) -> None:
        self.tabs.set_value(key)
        for k, page in self.tab_pages.items():
            page.setVisible(k == key)

    # -- estado ------------------------------------------------------------------------------------------------
    def _changed(self) -> None:
        if not self._busy:
            self._refresh_view()
            self._timer.start()

    def _flush(self) -> None:
        self.win.prefs.set_device(self.dev_id, rapoo=self.library.to_dict())
        self.win.prefs.save()

    def flush(self) -> None:
        self._timer.stop()
        self._flush()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """Deixa a janela estreitar o painel; senão ele nunca chega a empilhar as colunas."""
        return QSize(460, super().minimumSizeHint().height())

    def resizeEvent(self, ev) -> None:  # noqa: N802
        """Em janela estreita o desenho fica em cima e as opções embaixo (senão as duas colunas não cabem)."""
        super().resizeEvent(ev)
        want = QBoxLayout.TopToBottom if self.width() < 1100 else QBoxLayout.LeftToRight
        if self.body.direction() != want:
            self.body.setDirection(want)

    def hideEvent(self, ev) -> None:  # noqa: N802
        if self._timer.isActive():
            self.flush()
        super().hideEvent(ev)

    def _refresh_view(self) -> None:
        d = self.draft
        stages = [(s.enabled, s.x) for s in d.dpi]
        self.view.set_functions({k: self._func_text(k) for k, _n, _f in rm.BUTTONS})
        self.view.set_dpi(stages, d.dpi_active)
        self.view.set_polling(d.polling)
        self.dpi_bars.set_stages(stages, d.dpi_active)
        self._show_selected()

    def _load(self) -> None:
        """Mostra o rascunho do perfil ativo em todos os controles."""
        was, self._busy = self._busy, True
        d = self.draft
        self.dpi_xy.setChecked(d.dpi_xy)
        for i, row in enumerate(self.dpi_rows):
            s = d.dpi[i]
            row["on"].setChecked(s.enabled)
            row["x"].setValue(s.x)
            row["xv"].setText(f"{s.x}")
            row["y"].setValue(s.y)
            row["yv"].setText(f"{s.y}")
        self._dpi_visibility()
        self.dpi_active.set_value(str(d.dpi_active))
        self.polling.set_value(str(d.polling))
        self.lod.set_value(str(d.lod_index))
        self.lod_fine_on.setChecked(d.lod_fine_on)
        self.lod_fine.setValue(d.lod_fine)
        self.lod_fine_val.setText(self._lod_text(d.lod_fine))
        self.lod_fine.setEnabled(d.lod_fine_on)
        self.sleep.setValue(d.sleep)
        self.down.setValue(d.down_delay)
        self.up.setValue(d.up_delay)
        self.straight.setChecked(d.straight_line)
        self.corrug.setChecked(d.corrugation)
        self.motion.setChecked(d.motion_sync)
        self.angle.setValue(d.sensor_angle)
        self._fill_macro_list()
        self._refill_button_macros()
        for key, _name, _f in rm.BUTTONS:
            self._show_button(key)
        self._fill_profiles()
        self._busy = was
        self._refresh_view()

    # -- memória -----------------------------------------------------------------------------------------------
    def _build_memory(self) -> QWidget:
        box, bl = section("Memória do mouse", "Rascunho das funções do software oficial da Rapoo.", icon="mouse")
        self.state_pill = label("Somente rascunho: nada é enviado ao mouse", "syncPill")
        self.state_pill.setProperty("tone", "warn")
        self.state_pill.setAccessibleName("Estado da gravação no mouse")
        pill = QHBoxLayout()
        pill.addWidget(self.state_pill)
        self.write_btn = button("Gravar no mouse", "primary")
        self.write_btn.setEnabled(False)
        self.write_btn.setToolTip("Desligado: o protocolo de gravação ainda não foi decifrado.")
        pill.addWidget(self.write_btn)
        pill.addStretch(1)
        bl.addLayout(pill)
        bl.addWidget(label(f"<b>Modelo reconhecido:</b> {self.variant.label} (pelo ID USB; vários IDs da Rapoo se repetem entre "
                           f"modelos, então confira se é o seu). {NOTE}", "small", wrap=True))
        return box

    def _restore(self) -> None:
        self.draft = rm.Draft.defaults(self.variant)
        self._load()
        self._changed()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Exportar perfil", "rapoo-vt9-pro.json", "Perfil (*.json)")
        if path:
            Path(path).write_text(rm.export_draft(self.draft), encoding="utf-8")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar perfil", "", "Perfil (*.json)")
        if not path:
            return
        try:
            self.draft = rm.import_draft(Path(path).read_text(encoding="utf-8"), self.variant)
        except (OSError, ValueError) as e:
            self.win.toast(f"Não deu para importar: {e}")
            return
        self._load()
        self._changed()

    # -- desenho (lado esquerdo) -------------------------------------------------------------------------------
    def _testing(self, on: bool) -> None:
        self.view.set_testing(on)
        self.test_note.setVisible(on)

    # -- DPI ---------------------------------------------------------------------------------------------------
    def _build_dpi(self) -> QWidget:
        box, bl = section("DPI", f"Sete estágios de {rm.DPI_MIN} a {rm.DPI_MAX} DPI, de {rm.DPI_STEP} em {rm.DPI_STEP}; os desligados "
                          "são pulados ao trocar de DPI. Clique numa barra para torná-la o estágio de partida.", icon="pulse")
        self.dpi_bars = DpiBars()
        self.dpi_bars.picked.connect(lambda i: self._dpi_active(str(i)))
        bl.addWidget(self.dpi_bars)
        self.dpi_xy = ToggleSwitch("Eixos X e Y separados", False)
        self.dpi_xy.toggled.connect(self._dpi_xy)
        bl.addWidget(self.dpi_xy)
        self.dpi_rows: list[dict] = []
        for i in range(rm.DPI_STAGES):
            line = QHBoxLayout()
            on = ToggleSwitch(f"Estágio {i + 1}", True)
            on.setMinimumWidth(130)
            x = _slider(rm.DPI_MIN, rm.DPI_MAX, 800, rm.DPI_STEP)
            xv = label("800", "value")
            xv.setMinimumWidth(46)
            y = _slider(rm.DPI_MIN, rm.DPI_MAX, 800, rm.DPI_STEP)
            yv = label("800", "value")
            yv.setMinimumWidth(46)
            on.toggled.connect(lambda v, i=i: self._dpi_on(i, v))
            x.valueChanged.connect(lambda v, i=i: self._dpi_value(i, "x", v))
            y.valueChanged.connect(lambda v, i=i: self._dpi_value(i, "y", v))
            line.addWidget(on)
            line.addWidget(x, 1)
            line.addWidget(xv)
            line.addWidget(y, 1)
            line.addWidget(yv)
            bl.addLayout(line)
            self.dpi_rows.append({"on": on, "x": x, "xv": xv, "y": y, "yv": yv})
        bl.addWidget(label("Estágio ao ligar", "field"))
        self.dpi_active = ChipGroup([(str(i), f"{i + 1}") for i in range(rm.DPI_STAGES)])
        self.dpi_active.changed.connect(self._dpi_active)
        bl.addWidget(self.dpi_active)
        return box

    def _dpi_visibility(self) -> None:
        for row in self.dpi_rows:
            row["y"].setVisible(self.draft.dpi_xy)
            row["yv"].setVisible(self.draft.dpi_xy)

    def _dpi_xy(self, on: bool) -> None:
        if self._busy:
            return
        self.draft.dpi_xy = on
        if not on:   # sem eixos separados o Y acompanha o X
            for s in self.draft.dpi:
                s.y = s.x
            self._load()
        self._dpi_visibility()
        self._changed()

    def _dpi_on(self, i: int, on: bool) -> None:
        if self._busy:
            return
        if not on and len(self.draft.enabled_dpi()) <= 1:   # um estágio ligado é o mínimo
            self._busy = True
            self.dpi_rows[i]["on"].setChecked(True)
            self._busy = False
            return
        self.draft.dpi[i].enabled = on
        if not on and self.draft.dpi_active == i:
            self.draft.dpi_active = self.draft.enabled_dpi()[0]
            self.dpi_active.set_value(str(self.draft.dpi_active))
        self._changed()

    def _dpi_value(self, i: int, axis: str, v: int) -> None:
        v = rm.snap_dpi(v)
        row, s = self.dpi_rows[i], self.draft.dpi[i]
        row[axis + "v"].setText(f"{v}")
        setattr(s, axis, v)
        if axis == "x" and not self.draft.dpi_xy:
            s.y = v
            row["yv"].setText(f"{v}")
            row["y"].blockSignals(True)
            row["y"].setValue(v)
            row["y"].blockSignals(False)
        self._changed()

    def _dpi_active(self, key: str) -> None:
        i = int(key)
        if not self.draft.dpi[i].enabled:
            self.dpi_active.set_value(str(self.draft.dpi_active))
            return
        self.draft.dpi_active = i
        self.dpi_active.set_value(key)
        self._changed()

    # -- botões ------------------------------------------------------------------------------------------------
    def _func_text(self, key: int) -> str:
        d = self.draft
        func = d.buttons.get(key)
        if func == rm.MACRO_FUNC:
            slot = d.macro_of.get(key, -1)
            return f"Macro: {d.macros[slot].name}" if 0 <= slot < len(d.macros) else "Macro"
        if func == rm.COMBO_FUNC:
            return f"Combinação: {d.combo_of.get(key, '')}"
        if func == rm.OFF_FUNC:
            return "Botão desativado"
        return next((t for f, t in rm.FUNCTIONS if f == func), "")

    def _build_buttons(self) -> QWidget:
        box, bl = section("Botões", "Função de cada botão, com as opções do software oficial. Clique no desenho ou numa linha "
                          "para escolher o botão.", icon="mouse")
        # cartão do botão escolhido
        self.sel_title = label("", "h2")
        bl.addWidget(self.sel_title)
        self.sel_func = label("", "muted", wrap=True)
        bl.addWidget(self.sel_func)
        self.combo_btn = KeyCapture()
        self.combo_btn.captured.connect(self._combo_captured)
        bl.addWidget(self.combo_btn, 0, Qt.AlignLeft)
        self.sel_off = button("Desativar botão", "quiet")
        self.sel_off.clicked.connect(lambda: self._set_func(self.sel_key, rm.OFF_FUNC))
        self.sel_factory = button("Função de fábrica", "quiet")
        self.sel_factory.clicked.connect(self._factory)
        bl.addWidget(_flow(self.sel_off, self.sel_factory))
        self.button_rows: dict[int, dict] = {}
        for key, name, _default in rm.BUTTONS:
            line = QHBoxLayout()
            who = button(name, "quiet")
            who.setMinimumWidth(120)
            who.clicked.connect(lambda _=False, k=key: self._select(k))
            line.addWidget(who)
            act = QComboBox()
            for f, t in rm.FUNCTIONS:
                act.addItem(t, f)
            act.addItem("Macro", rm.MACRO_FUNC)
            act.addItem("Combinação de teclas", rm.COMBO_FUNC)
            act.addItem("Botão desativado", rm.OFF_FUNC)
            mac = QComboBox()
            mac.setVisible(False)
            act.currentIndexChanged.connect(lambda _=0, k=key: self._button(k))
            mac.currentIndexChanged.connect(lambda _=0, k=key: self._button(k))
            line.addWidget(act, 1)
            line.addWidget(mac, 1)
            bl.addLayout(line)
            self.button_rows[key] = {"act": act, "mac": mac, "who": who}
        bl.addWidget(label("O botão de baixo do mouse (DIY) é o 'Botão DIY' da lista. Qual botão lateral é Avançar e qual é "
                           "Voltar é presumido pela foto: confira com o seu mouse no modo de teste.", "small", wrap=True))
        return box

    def _select(self, key: int) -> None:
        if key not in self.button_rows:
            return
        self.sel_key = key
        self.view.select(key)
        self._show_selected()

    def _show_selected(self) -> None:
        if not hasattr(self, "sel_title"):
            return
        key = self.sel_key
        name = next(n for k, n, _f in rm.BUTTONS if k == key)
        self.sel_title.setText(name)
        self.sel_func.setText(f"Função agora: <b>{self._func_text(key)}</b>")
        is_combo = self.draft.buttons.get(key) == rm.COMBO_FUNC
        self.combo_btn.setVisible(True)
        self.combo_btn.setText(f"Combinação: {self.draft.combo_of.get(key, '')} (clique para trocar)" if is_combo
                               else KeyCapture.IDLE)
        for k, row in self.button_rows.items():
            f = row["who"].font()
            f.setBold(k == key)
            row["who"].setFont(f)

    def _show_button(self, key: int) -> None:
        row = self.button_rows[key]
        func = self.draft.buttons[key]
        row["act"].setCurrentIndex(max(0, row["act"].findData(func)))
        row["mac"].setVisible(func == rm.MACRO_FUNC)
        row["mac"].setCurrentIndex(max(0, self.draft.macro_of.get(key, 0)))

    def _set_func(self, key: int, func: int) -> None:
        """Muda a função de um botão pelo mesmo caminho do combo da lista."""
        row = self.button_rows[key]
        row["act"].setCurrentIndex(max(0, row["act"].findData(func)))

    def _factory(self) -> None:
        self.draft.combo_of.pop(self.sel_key, None)
        self._set_func(self.sel_key, next(f for k, _n, f in rm.BUTTONS if k == self.sel_key))

    def _combo_captured(self, combo: str) -> None:
        self.draft.combo_of[self.sel_key] = combo
        self.draft.buttons[self.sel_key] = rm.COMBO_FUNC
        self.draft.macro_of.pop(self.sel_key, None)
        self._busy = True
        self._show_button(self.sel_key)
        self._busy = False
        self._changed()

    def _button(self, key: int) -> None:
        if self._busy:
            return
        row = self.button_rows[key]
        func = row["act"].currentData()
        default = next(f for k, _n, f in rm.BUTTONS if k == key)
        if func == rm.MACRO_FUNC and not self.draft.macros:   # sem macro criado não há o que ligar
            self.draft.buttons[key] = default
            self.draft.macro_of.pop(key, None)
            self._busy = True
            self._show_button(key)
            self._busy = False
            self.win.toast("Crie um macro antes de ligá-lo a um botão.")
        elif func == rm.COMBO_FUNC and not self.draft.combo_of.get(key):   # sem combinação não há o que digitar
            self.draft.buttons[key] = default
            self._busy = True
            self._show_button(key)
            self._busy = False
            self.win.toast("Escolha a combinação em 'Clique e aperte a combinação' acima da lista.")
            self._select(key)
            QTimer.singleShot(0, self.combo_btn.arm)   # depois que o menu do combo devolve o foco
        else:
            self.draft.buttons[key] = func
            if func == rm.MACRO_FUNC:
                self.draft.macro_of[key] = max(0, row["mac"].currentIndex())
            else:
                self.draft.macro_of.pop(key, None)
            if func != rm.COMBO_FUNC:
                self.draft.combo_of.pop(key, None)
            row["mac"].setVisible(func == rm.MACRO_FUNC)
        self._changed()

    def _refill_button_macros(self) -> None:
        for _key, row in self.button_rows.items():
            row["mac"].blockSignals(True)
            row["mac"].clear()
            row["mac"].addItems([m.name for m in self.draft.macros])
            row["mac"].blockSignals(False)

    # -- desempenho --------------------------------------------------------------------------------------------
    @staticmethod
    def _lod_text(v: int) -> str:
        return f"{v / 10:.1f} mm".replace(".", ",")

    def _opt(self, bl: QVBoxLayout, title: str, desc: str, *widgets) -> None:
        """Opção com título e explicação; sem título (interruptor, que já tem o nome) a explicação vem depois dele."""
        if title:
            bl.addWidget(label(title, "field"))
            bl.addWidget(label(desc, "small", wrap=True))
        for w in widgets:
            bl.addWidget(w) if isinstance(w, QWidget) else bl.addLayout(w)
        if not title:
            bl.addWidget(label(desc, "small", wrap=True))

    def _build_perf(self) -> QWidget:
        box, bl = section("Desempenho do sensor", "As opções que o software oficial oferece para este modelo.", icon="settings")
        self.polling = ChipGroup([(str(r), f"{r} Hz") for r in self.variant.polling])
        self.polling.changed.connect(self._poll)
        self._opt(bl, "Taxa de polling", "Quantas vezes por segundo o mouse informa a posição ao PC. Mais alta deixa o movimento "
                  "mais suave e usa mais CPU.", self.polling)
        if self.variant.key == "4k":
            bl.addWidget(label("O software oficial também oferece, para o receptor 4K, atualizar o chip sem fio de 4000 para 8000 Hz "
                               "(\"OTA\"). É uma atualização de firmware: o Syntra não faz isso.", "small", wrap=True))
        self.lod = ChipGroup([("0", "1 mm"), ("1", "2 mm")])
        self.lod.changed.connect(self._lod)
        self.lod_fine_on = ToggleSwitch("Ajuste fino do LOD (firmware novo)", False)
        self.lod_fine_on.toggled.connect(self._lod_fine_on)
        line = QHBoxLayout()
        self.lod_fine = _slider(*rm.LOD_FINE, 1)
        self.lod_fine_val = label(self._lod_text(rm.LOD_FINE[0]), "value")
        self.lod_fine.valueChanged.connect(self._lod_fine)
        line.addWidget(self.lod_fine, 1)
        line.addWidget(self.lod_fine_val)
        self._opt(bl, "Altura de descolagem (LOD)", "A que altura o sensor para de rastrear quando você levanta o mouse.",
                  self.lod, self.lod_fine_on, line)
        bl.addWidget(label("A faixa do ajuste fino é 10 a 20 no software; a unidade (0,1 mm) é presumida.", "small", wrap=True))
        self.corrug = ToggleSwitch("Controle de ondulação", False)
        self.straight = ToggleSwitch("Correção de linha reta", False)
        self.motion = ToggleSwitch("Sincronização de movimento", True)
        self._opt(bl, "", "Ajusta a tremedeira do mouse em DPI alto para controlar a velocidade com suavidade.", self.corrug)
        self._opt(bl, "", "Corrige o desvio da trajetória e a tremedeira ao mover o mouse em linha reta.", self.straight)
        self._opt(bl, "", "Correção de trajetória por algoritmo; desligada, o rastreamento fica mais "
                  "preciso.", self.motion)
        for sw, attr in ((self.straight, "straight_line"), (self.corrug, "corrugation"), (self.motion, "motion_sync")):
            sw.toggled.connect(lambda v, a=attr: self._flag(a, v))
        self.sleep, self.down, self.up = _spin(*rm.SLEEP_RANGE), _spin(*rm.DELAY_RANGE), _spin(*rm.DELAY_RANGE)
        self.angle = _spin(*rm.ANGLE_RANGE)
        for title, desc, sp, attr in (
                ("Tempo para dormir", "Depois desse tempo parado o mouse entra em repouso (não ativa com o mouse no cabo).",
                 self.sleep, "sleep"),
                ("Atraso ao apertar (debounce)", "Evita duplo clique sem querer ao apertar o botão.", self.down, "down_delay"),
                ("Atraso ao soltar (debounce)", "Evita duplo clique sem querer ao soltar o botão.", self.up, "up_delay"),
                ("Ângulo do sensor", "Corrige a inclinação do sensor em relação à sua mão.", self.angle, "sensor_angle")):
            row = QHBoxLayout()
            row.addWidget(sp)
            row.addStretch(1)
            self._opt(bl, title, desc, row)
            sp.valueChanged.connect(lambda v, a=attr: self._flag(a, v))
        bl.addWidget(label("Tempo para dormir, atrasos e ângulo: o software só informa o valor de fábrica; a unidade e a faixa "
                           "destas quatro caixas são presumidas.", "small", wrap=True))
        return box

    def _flag(self, attr: str, v) -> None:
        if not self._busy:
            setattr(self.draft, attr, v)
            self._changed()

    def _poll(self, key: str) -> None:
        self.draft.polling = int(key)
        self.polling.set_value(key)
        self._changed()

    def _lod(self, key: str) -> None:
        self.draft.lod_index = int(key)
        self.lod.set_value(key)
        self._changed()

    def _lod_fine_on(self, on: bool) -> None:
        if self._busy:
            return
        self.draft.lod_fine_on = on
        self.lod_fine.setEnabled(on)
        self._changed()

    def _lod_fine(self, v: int) -> None:
        self.lod_fine_val.setText(self._lod_text(v))
        if not self._busy:
            self.draft.lod_fine = v
            self._changed()

    # -- macros ------------------------------------------------------------------------------------------------
    def _build_macros(self) -> QWidget:
        box, bl = section("Macros", "Sequências de teclas com o tempo entre elas. O Syntra guarda a lista; quando o envio ao mouse "
                          "existir, o mouse guarda até 2720 bytes de macros.", icon="play")
        self.macro_list = QListWidget()
        self.macro_list.setFixedHeight(104)
        self.macro_list.currentRowChanged.connect(self._macro_selected)
        bl.addWidget(self.macro_list)
        btns = []
        for text, fn in (("Novo macro", self._macro_new), ("Renomear", self._macro_rename), ("Excluir", self._macro_delete)):
            b = button(text, "quiet")
            b.clicked.connect(fn)
            btns.append(b)
        bl.addWidget(_flow(*btns))
        bl.addWidget(label("Repetição", "field"))
        self.repeat = ChipGroup(list(rm.REPEAT_MODES))
        self.repeat.changed.connect(self._macro_repeat)
        bl.addWidget(self.repeat)
        line = QHBoxLayout()
        line.addWidget(label("Número de vezes", "field"))
        self.times = _spin(1, 999)
        self.times.valueChanged.connect(self._macro_times)
        line.addWidget(self.times)
        line.addStretch(1)
        bl.addLayout(line)
        self.ignore_ev = ToggleSwitch("Ignorar o tempo entre os eventos", False)
        self.ignore_cy = ToggleSwitch("Ignorar o tempo entre as repetições", False)
        self.ignore_ev.toggled.connect(lambda v: self._macro_attr("ignore_event_delay", v))
        self.ignore_cy.toggled.connect(lambda v: self._macro_attr("ignore_cycle_delay", v))
        bl.addWidget(self.ignore_ev)
        bl.addWidget(self.ignore_cy)
        line = QHBoxLayout()
        line.addWidget(label("Atraso inicial", "field"))
        self.first_delay = _spin(0, 60000, " ms")
        self.first_delay.valueChanged.connect(lambda v: self._macro_attr("first_delay", v))
        line.addWidget(self.first_delay)
        line.addStretch(1)
        bl.addLayout(line)
        bl.addWidget(label("Eventos", "field"))
        self.event_list = QListWidget()
        self.event_list.setFixedHeight(130)
        bl.addWidget(self.event_list)
        self.event_count = label("", "small")
        bl.addWidget(self.event_count)
        self.recorder = RecordButton()
        self.recorder.recorded.connect(self._record)
        rm_ev = button("Remover evento", "quiet")
        rm_ev.clicked.connect(self._event_remove)
        clear = button("Limpar eventos", "quiet")
        clear.clicked.connect(self._events_clear)
        bl.addWidget(_flow(self.recorder, rm_ev, clear))
        bl.addWidget(label("A gravação capta só as teclas apertadas aqui dentro do Syntra (com o foco no botão de gravar), não as de "
                           "outros programas.", "small", wrap=True))
        bl.addWidget(label("Atenção: jogos com antitrapaça podem tratar macros como trapaça. O software oficial recomenda ligar o "
                           "macro a outra tecla de troca em vez de deixá-lo sempre ativo.", "small", wrap=True))
        return box

    def _macro_names(self) -> set[str]:
        return {m.name.lower() for m in self.draft.macros}

    def _fill_macro_list(self, keep: int = 0) -> None:
        self.macro_list.blockSignals(True)
        self.macro_list.clear()
        self.macro_list.addItems([m.name for m in self.draft.macros])
        self.macro_list.blockSignals(False)
        if self.draft.macros:
            self.macro_list.setCurrentRow(max(0, min(keep, len(self.draft.macros) - 1)))
        self._macro_selected(self.macro_list.currentRow())

    def _macro_selected(self, row: int) -> None:
        m = self.draft.macros[row] if 0 <= row < len(self.draft.macros) else None
        was, self._busy = self._busy, True
        for w in (self.repeat, self.times, self.ignore_ev, self.ignore_cy, self.first_delay, self.recorder, self.event_list):
            w.setEnabled(m is not None)
        if m:
            self.repeat.set_value(m.repeat)
            self.times.setValue(m.times)
            self.times.setEnabled(m.repeat == "times")
            self.ignore_ev.setChecked(m.ignore_event_delay)
            self.ignore_cy.setChecked(m.ignore_cycle_delay)
            self.first_delay.setValue(m.first_delay)
        self._fill_events()
        self._busy = was

    def _fill_events(self) -> None:
        m = self._cur_macro()
        self.event_list.clear()
        events = m.events if m else []
        for e in events:
            self.event_list.addItem(f"{'▼' if e.down else '▲'}  {e.key}    +{e.delay} ms")
        self.event_count.setText(f"{len(events)} de {rm.MAX_EVENTS} eventos")

    def _cur_macro(self) -> rm.Macro | None:
        r = self.macro_list.currentRow()
        return self.draft.macros[r] if 0 <= r < len(self.draft.macros) else None

    def _macro_attr(self, attr: str, v) -> None:
        if (m := self._cur_macro()) and not self._busy:
            setattr(m, attr, v)
            self._changed()

    def _unique_name(self, base: str) -> str:
        names, name, n = self._macro_names(), base, 2
        while name.lower() in names:
            name, n = f"{base} {n}", n + 1
        return name

    def _macro_new(self) -> None:
        if len(self.draft.macros) >= rm.MAX_MACROS:
            self.win.toast(f"O limite é de {rm.MAX_MACROS} macros.")
            return
        self.draft.macros.append(rm.Macro(name=self._unique_name(f"Macro {len(self.draft.macros) + 1}")))
        self._fill_macro_list(len(self.draft.macros) - 1)
        self._refill_keep()
        self._changed()

    def _macro_rename(self) -> None:
        m = self._cur_macro()
        if not m:
            return
        name, ok = dialogs.get_text(self, "Renomear macro", "Nome do macro:", m.name)
        name = name.strip()[:40]
        if not ok or not name:
            return
        if name.lower() != m.name.lower() and name.lower() in self._macro_names():
            self.win.toast("Os nomes dos macros não podem se repetir.")
            return
        m.name = name
        self._fill_macro_list(self.macro_list.currentRow())
        self._refill_keep()
        self._changed()

    def _macro_delete(self) -> None:
        r = self.macro_list.currentRow()
        if not 0 <= r < len(self.draft.macros):
            return
        del self.draft.macros[r]
        for key, _n, default in rm.BUTTONS:
            if self.draft.buttons[key] == rm.MACRO_FUNC:
                slot = self.draft.macro_of.get(key, -1)
                if slot == r:
                    self.draft.buttons[key] = default
                    self.draft.macro_of.pop(key, None)
                elif slot > r:
                    self.draft.macro_of[key] = slot - 1
        self._load()
        self._changed()

    def _refill_keep(self) -> None:
        was, self._busy = self._busy, True
        self._refill_button_macros()
        for key, _n, _f in rm.BUTTONS:
            self._show_button(key)
        self._busy = was

    def _macro_repeat(self, key: str) -> None:
        if (m := self._cur_macro()):
            m.repeat = key
            self.repeat.set_value(key)
            self.times.setEnabled(key == "times")
            self._changed()

    def _macro_times(self, v: int) -> None:
        if (m := self._cur_macro()) and not self._busy:
            m.times = v
            self._changed()

    def _record(self, key: str, down: bool, delay: int) -> None:
        m = self._cur_macro()
        if m is None:
            return
        if len(m.events) >= rm.MAX_EVENTS:
            self.recorder.setChecked(False)
            self.win.toast(f"O limite é de {rm.MAX_EVENTS} eventos por macro.")
            return
        m.events.append(rm.Event(key, down, 0 if not m.events else min(delay, 60000)))
        self._fill_events()
        self._changed()

    def _event_remove(self) -> None:
        m, r = self._cur_macro(), self.event_list.currentRow()
        if m and 0 <= r < len(m.events):
            del m.events[r]
            self._fill_events()
            self._changed()

    def _events_clear(self) -> None:
        if (m := self._cur_macro()) and m.events:
            m.events.clear()
            self._fill_events()
            self._changed()

    # -- perfis ------------------------------------------------------------------------------------------------
    def _build_profiles(self) -> QWidget:
        box, bl = section("Perfis", f"Até {rm.MAX_PROFILES} configurações guardadas aqui, como os 'arquivos de configuração' do "
                          "software oficial. Escolher um perfil mostra e edita as funções dele.", icon="grid")
        self.profile_list = QListWidget()
        self.profile_list.setFixedHeight(130)
        self.profile_list.currentRowChanged.connect(self._profile_selected)
        bl.addWidget(self.profile_list)
        for group in ((("Novo", self._profile_new), ("Duplicar", self._profile_copy), ("Renomear", self._profile_rename),
                       ("Excluir", self._profile_delete)),
                      (("Importar perfil…", self._import), ("Exportar perfil…", self._export),
                       ("Restaurar padrão do software", self._restore))):
            btns = []
            for text, fn in group:
                b = button(text, "quiet")
                b.clicked.connect(fn)
                btns.append(b)
            bl.addWidget(_flow(*btns))
        bl.addWidget(label("Quando o envio ao mouse existir, o perfil ativo é o que vai para a memória dele. Hoje nenhum perfil é "
                           "enviado.", "small", wrap=True))
        return box

    def _fill_profiles(self) -> None:
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        self.profile_list.addItems([f"{'● ' if i == self.library.active else ''}{n}" for i, n in enumerate(self.library.names)])
        self.profile_list.setCurrentRow(self.library.active)
        self.profile_list.blockSignals(False)

    def _profile_selected(self, row: int) -> None:
        if self._busy or not 0 <= row < len(self.library.profiles) or row == self.library.active:
            return
        self.library.active = row
        self._load()
        self._changed()

    def _profile_new(self, _checked: bool = False) -> None:
        if not self.library.add(self.variant):
            self.win.toast(f"O limite é de {rm.MAX_PROFILES} perfis.")
            return
        self._load()
        self._changed()

    def _profile_copy(self) -> None:
        if len(self.library.profiles) < rm.MAX_PROFILES:
            src = self.library.active
            self.library.add(self.variant, copy=True)
            self.library.names[-1] = f"{self.library.names[src]} (cópia)"[:30]
            self._load()
            self._changed()
        else:
            self.win.toast(f"O limite é de {rm.MAX_PROFILES} perfis.")

    def _profile_rename(self) -> None:
        i = self.library.active
        name, ok = dialogs.get_text(self, "Renomear perfil", "Nome do perfil:", self.library.names[i])
        if ok and name.strip():
            self.library.names[i] = name.strip()[:30]
            self._fill_profiles()
            self._changed()

    def _profile_delete(self) -> None:
        if not self.library.delete(self.library.active):
            self.win.toast("É preciso manter pelo menos um perfil.")
            return
        self._load()
        self._changed()

    # -- dispositivo ---------------------------------------------------------------------------------------------
    def _build_device(self) -> QWidget:
        box, bl = section("Dispositivo", "O que o software oficial mostra do aparelho. O Syntra ainda não consegue ler nada disso "
                          "do mouse.", icon="info")
        conns = rm.connections(self.ids)
        bl.addWidget(label("<b>Conexão (pelo ID USB):</b> " + (", ".join(conns) if conns else "não identificada"), wrap=True))
        self.device_rows: dict[str, object] = {}
        for key, text in (("battery", "Bateria"), ("fw_mouse", "Firmware do mouse"), ("fw_dongle", "Firmware do receptor"),
                          ("mileage", "Quilometragem percorrida")):
            line = QHBoxLayout()
            line.addWidget(label(text, "field"))
            value = label("não lido", "muted")
            value.setToolTip(NOT_READ)
            line.addStretch(1)
            line.addWidget(value)
            bl.addLayout(line)
            self.device_rows[key] = value
        btns = []
        for key, text in (("pair", "Parear receptor"), ("wake", "Acordar o mouse"), ("factory", "Restaurar de fábrica")):
            b = button(text, "quiet")
            b.setEnabled(False)
            b.setToolTip(NOT_READ)
            btns.append(b)
            self.device_rows[key] = b
        bl.addWidget(_flow(*btns))
        bl.addWidget(label(NOT_READ + " Pareamento e restauração de fábrica ficam de fora de propósito: mexem no firmware/memória "
                           "do mouse.", "small", wrap=True))
        return box
