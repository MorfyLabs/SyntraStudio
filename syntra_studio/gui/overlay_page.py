"""Tela Overlay: liga o overlay de desempenho e personaliza tudo (tema, fonte, cores, posição, linhas, alertas,
RivaTuner, atalho), com prévia ao vivo."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from .. import overlay, rtss
from .overlay_window import OverlayWindow
from .pages import page_base, section
from .widgets import ChipGroup, ColorButton, Stepper, ToggleSwitch, button, label

if TYPE_CHECKING:
    from .app import MainWindow

COLOR_NAMES = [("fps", "FPS"), ("gpu", "GPU"), ("cpu", "CPU"), ("ram", "RAM"), ("clock", "Hora"),
               ("value", "Valores"), ("unit", "Unidades"), ("bg", "Fundo"), ("graph", "Gráfico"), ("alarm", "Alerta")]
ALARMS = [("fps", "FPS abaixo de", 1, 500), ("gpu_temp", "GPU acima de (°C)", 30, 110),
          ("cpu_temp", "CPU acima de (°C)", 30, 110), ("gpu_load", "Uso da GPU acima de (%)", 1, 101),
          ("cpu_load", "Uso da CPU acima de (%)", 1, 101)]


class OverlayPage(QWidget):
    def resizeEvent(self, ev) -> None:  # noqa: N802
        """Janela estreita: as cores vão em 4 colunas (com 5 a página passava da largura)."""
        super().resizeEvent(ev)
        cols = 5 if self.width() >= 1100 else 4
        grid = getattr(self, "_color_grid", None)
        if grid is None or cols == self._color_cols:
            return
        self._color_cols = cols
        for cell in self._color_cells:
            grid.removeItem(cell)
        for n, cell in enumerate(self._color_cells):
            grid.addLayout(cell, n // cols, n % cols)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        ctl = win.overlay
        cfg = ctl.cfg
        self.master = ToggleSwitch("Mostrar overlay", ctl.enabled)
        self.master.toggled.connect(self._toggle)
        page, lay = page_base(label("Overlay", "h1"),
                              "FPS, temperaturas e uso por cima do jogo. Personalize tudo "
                              "abaixo; a prévia mostra na hora.", [self.master])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.state = label("", "small", wrap=True)
        lay.addWidget(self.state)

        # prévia + tema
        rsec, fl = section("RivaTuner", "Com o RivaTuner, o overlay aparece dentro de qualquer jogo, até em tela "
                                        "cheia exclusiva. Sem ele, o Syntra usa o overlay próprio.")
        self.use_rtss = ToggleSwitch("Usar o RivaTuner só em tela cheia exclusiva", bool(cfg.get("use_rtss", True)))
        self.use_rtss.setMaximumWidth(380)
        self.use_rtss.setToolTip("O RivaTuner desenha dentro de qualquer jogo, até em tela "
                                 "cheia exclusiva. O Syntra só manda o texto para ele.")
        self.use_rtss.toggled.connect(lambda on: self._set("use_rtss", on))
        win.theme_widget(self.use_rtss)
        fl.addWidget(self.use_rtss)
        rrow = QHBoxLayout()
        self.rtss_state = label("", "small", wrap=True)
        rrow.addWidget(self.rtss_state, 1)
        self.rtss_btn = button("Instalar o RivaTuner", "primary")
        self.rtss_btn.setToolTip("Baixa o pacote oficial (Guru3D) pelo winget. É gratuito.")
        self.rtss_btn.clicked.connect(self._install_rtss)
        rrow.addWidget(self.rtss_btn)
        fl.addLayout(rrow)
        self.rtss_open = button("Abrir o RivaTuner")
        self.rtss_open.clicked.connect(lambda: (rtss.launch(), self.refresh()))
        rrow.addWidget(self.rtss_open)
        lay.addWidget(rsec)

        psec, pl = section("Prévia")
        self.preview = OverlayWindow(preview=True)
        pl.addWidget(self.preview, 0, Qt.AlignLeft)
        pl.addWidget(label("Tema", "field"))
        self.preset = ChipGroup(overlay.PRESET_NAMES, "")
        self.preset.changed.connect(self._preset)
        pl.addWidget(self.preset)
        lay.addWidget(psec)

        # aparência
        asec, al = section("Aparência")
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(10)
        g.addWidget(label("Fonte", "field"), 0, 0)
        self.font = QComboBox()
        self.font.addItems(overlay.FONTS)
        self.font.setCurrentText(cfg["font"])
        self.font.currentTextChanged.connect(lambda v: self._set("font", v))
        g.addWidget(self.font, 0, 1)
        g.addWidget(label("Formato", "field"), 0, 2)
        self.layout_chips = ChipGroup([("vertical", "Em coluna"), ("horizontal", "Em linha")], cfg["layout"])
        self.layout_chips.changed.connect(lambda v: self._set("layout", v))
        g.addWidget(self.layout_chips, 0, 3)
        self.sliders: dict[str, tuple[QSlider, int]] = {}
        specs = [("scale", "Tamanho", 60, 200, 100), ("opacity", "Fundo (opacidade)", 0, 100, 100),
                 ("radius", "Cantos arredondados", 0, 24, 1), ("graph_height", "Altura do gráfico", 14, 90, 1)]
        for n, (key, name, lo, hi, mul) in enumerate(specs):
            r, c = 1 + n // 2, (n % 2) * 2
            g.addWidget(label(name, "field"), r, c)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(round(float(cfg[key]) * mul))
            sl.setMinimumWidth(180)
            sl.valueChanged.connect(lambda v, key=key, mul=mul: self._set(key, v / mul if mul != 1 else v))
            g.addWidget(sl, r, c + 1)
            self.sliders[key] = (sl, mul)
        al.addLayout(g)
        tog = QHBoxLayout()
        self.toggles: dict[str, ToggleSwitch] = {}
        for key, name in (("background", "Fundo atrás do texto"), ("outline", "Contorno no texto"),
                          ("units", "Mostrar unidades")):
            t = ToggleSwitch(name, bool(cfg[key]))
            t.setMaximumWidth(260)
            t.toggled.connect(lambda on, key=key: self._set(key, on))
            win.theme_widget(t)
            tog.addWidget(t)
            self.toggles[key] = t
        tog.addStretch()
        al.addLayout(tog)
        al.addWidget(label("Cores", "field"))
        cg = QGridLayout()
        cg.setHorizontalSpacing(14)
        self.color_btns: dict[str, ColorButton] = {}
        self._color_cells: list[QHBoxLayout] = []
        for i, (key, name) in enumerate(COLOR_NAMES):
            b = ColorButton(cfg["colors"][key], f"Cor: {name}", lambda: win.prefs.recent_colors, lambda: win.palette)
            b.committed.connect(lambda c, key=key: self._color(key, c))
            b.changing.connect(lambda c, key=key: self._color(key, c, save=False))
            cell = QHBoxLayout()
            cell.addWidget(b)
            cell.addWidget(label(name, "small"))
            cell.addStretch()
            cg.addLayout(cell, i // 5, i % 5)
            self.color_btns[key] = b
            self._color_cells.append(cell)
        self._color_grid, self._color_cols = cg, 5
        al.addLayout(cg)
        lay.addWidget(asec)

        # posição
        osec, ol = section("Posição")
        self.pos = ChipGroup(overlay.POSITIONS, cfg["position"])
        self.pos.changed.connect(lambda v: self._set("position", v))
        ol.addWidget(self.pos)
        pg = QHBoxLayout()
        for key, name in (("offset_x", "Distância da lateral"), ("offset_y", "Distância do topo/base")):
            pg.addWidget(label(name, "field"))
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 600)
            sl.setValue(int(cfg[key]))
            sl.setMaximumWidth(200)
            sl.valueChanged.connect(lambda v, key=key: self._set(key, v))
            pg.addWidget(sl)
            self.sliders[key] = (sl, 1)
        pg.addWidget(label("Monitor", "field"))
        self.monitor = QComboBox()
        self.monitor.addItem("Onde o jogo estiver", -1)
        for i, sc in enumerate(QGuiApplication.screens()):
            self.monitor.addItem(f"{i + 1}: {sc.name()}", i)
        self.monitor.setCurrentIndex(max(0, self.monitor.findData(int(cfg["monitor"]))))
        self.monitor.currentIndexChanged.connect(lambda _i: self._set("monitor", self.monitor.currentData()))
        pg.addWidget(self.monitor)
        pg.addStretch()
        ol.addLayout(pg)
        self.only = ToggleSwitch("Só dentro dos jogos", bool(cfg["only_games"]))
        self.only.setMaximumWidth(260)
        self.only.setToolTip("Aparece só com um jogo (ou outra janela em tela cheia) na frente")
        self.only.toggled.connect(lambda on: self._set("only_games", on))
        win.theme_widget(self.only)
        ol.addWidget(self.only)
        lay.addWidget(osec)

        # linhas: o que mostrar, nome e ordem
        isec, il = section("Linhas", "Marque o que aparece, dê o nome que quiser a cada linha e mude a ordem.")
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(6)
        il.addLayout(self.rows_box)
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        groups = list(dict.fromkeys(gr for _i, _n, gr in overlay.ITEMS))
        self.checks: dict[str, QCheckBox] = {}
        for col, gr in enumerate(groups):
            grid.addWidget(label(gr, "field"), 0, col)
            for r, (iid, name, _g) in enumerate([it for it in overlay.ITEMS if it[2] == gr], 1):
                cb = QCheckBox(name)
                cb.setChecked(iid in cfg["items"])
                cb.toggled.connect(lambda on, iid=iid: self._item(iid, on))
                grid.addWidget(cb, r, col)
                self.checks[iid] = cb
        il.addLayout(grid)
        lay.addWidget(isec)
        self._build_rows()

        # alertas
        lsec, ll = section("Alertas", "O número fica na cor de alerta quando passa do limite.")
        self.alarm_on = ToggleSwitch("Usar alertas", bool(cfg["alarms_on"]))
        self.alarm_on.setMaximumWidth(220)
        self.alarm_on.toggled.connect(lambda on: self._set("alarms_on", on))
        win.theme_widget(self.alarm_on)
        ll.addWidget(self.alarm_on)
        ag = QGridLayout()
        ag.setHorizontalSpacing(12)
        self.spins: dict[str, Stepper] = {}
        for n, (key, name, lo, hi) in enumerate(ALARMS):
            ag.addWidget(label(name, "field"), n // 3, (n % 3) * 2)
            sp = Stepper(lo, hi, int(cfg["alarms"][key]), "", name)
            sp.valueChanged.connect(lambda v, key=key: self._alarm(key, v))
            ag.addWidget(sp, n // 3, (n % 3) * 2 + 1)
            self.spins[key] = sp
        ll.addLayout(ag)
        lay.addWidget(lsec)

        # funcionamento
        fsec, fl = section("Funcionamento")
        fr = QHBoxLayout()
        fr.addWidget(label("Atualizar a cada", "field"))
        self.interval = QSlider(Qt.Horizontal)
        self.interval.setRange(100, 1000)
        self.interval.setSingleStep(50)
        self.interval.setValue(int(cfg["interval"]))
        self.interval.setMaximumWidth(200)
        self.interval_lbl = label(f"{int(cfg['interval'])} ms", "value")
        self.interval.valueChanged.connect(lambda v: (self.interval_lbl.setText(f"{v} ms"), self._set("interval", v)))
        fr.addWidget(self.interval)
        fr.addWidget(self.interval_lbl)
        fr.addSpacing(24)
        fr.addWidget(label("Atalho para ligar/desligar", "field"))
        self.hotkey = HotkeyButton(cfg["hotkey"], self._hotkey)
        fr.addWidget(self.hotkey)
        fr.addStretch()
        fl.addLayout(fr)
        fl.addWidget(label(
            "Como funciona: o FPS vem dos eventos que o próprio Windows registra a cada quadro (o método do "
            "PresentMon), sem injetar nada no jogo. Sem o RivaTuner, o overlay é uma janela sempre por cima: aparece "
            "em janela, janela sem bordas e na tela cheia dos jogos atuais. Com o RivaTuner aberto, aparece também em "
            "tela cheia exclusiva, jogos antigos, Vulkan e OpenGL.", "muted", wrap=True))
        lay.addWidget(fsec)
        lay.addStretch()

    # -- linhas (nome e ordem) ------------------------------------------------
    def _build_rows(self) -> None:
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        cfg = self.win.overlay.cfg
        order = cfg["order"]
        for i, rid in enumerate(order):
            w = QWidget()
            w.setObjectName("clear")
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            dot = label("●", None)
            dot.setStyleSheet(f"color:{cfg['colors'][rid]}; font-size:16px;")
            h.addWidget(dot)
            name = QLineEdit(cfg["names"][rid])
            name.setMaximumWidth(220)
            name.setPlaceholderText(dict(overlay.ROWS)[rid])
            name.editingFinished.connect(lambda rid=rid, name=name: self._name(rid, name.text()))
            h.addWidget(name)
            for text, d in (("↑", -1), ("↓", 1)):
                b = button(text, "square", tip="Subir" if d < 0 else "Descer")
                b.setFixedSize(30, 30)
                b.setEnabled(0 <= i + d < len(order))
                b.clicked.connect(lambda _=False, i=i, d=d: self._move(i, d))
                h.addWidget(b)
            h.addStretch()
            self.win.theme_widget(w)
            self.rows_box.addWidget(w)

    def _move(self, i: int, d: int) -> None:
        order = self.win.overlay.cfg["order"]
        order[i], order[i + d] = order[i + d], order[i]
        self._build_rows()
        self._changed()

    def _name(self, rid: str, text: str) -> None:
        self.win.overlay.cfg["names"][rid] = text.strip() or dict(overlay.ROWS)[rid]
        self._changed()

    # -- mudanças -----------------------------------------------------------
    def _changed(self) -> None:
        self.win._save_timer.start()
        if self.win.overlay.enabled:
            self.win.overlay.refresh()
        self.tick(force=True)

    def _set(self, key: str, value) -> None:
        self.win.overlay.cfg[key] = value
        self._changed()

    def _color(self, key: str, color: str, save: bool = True) -> None:
        self.win.overlay.cfg["colors"][key] = color
        if save:
            self.win.remember_color(color)
            self._build_rows()
        self._changed()

    def _alarm(self, key: str, v: int) -> None:
        self.win.overlay.cfg["alarms"][key] = v
        self._changed()

    def _item(self, iid: str, on: bool) -> None:
        items = [i for i, _n, _g in overlay.ITEMS
                 if (i == iid and on) or (i != iid and i in self.win.overlay.cfg["items"])]
        self._set("items", items)

    def _hotkey(self, text: str, vk: int) -> None:
        cfg = self.win.overlay.cfg
        cfg["hotkey"], cfg["hotkey_vk"] = text, vk
        self.win._save_timer.start()
        self.win.toast(f"Atalho do overlay: {text}")
        self.refresh()

    def _install_rtss(self) -> None:
        from .. import rtss

        self.rtss_btn.setEnabled(False)
        self.rtss_btn.setText("Instalando…")

        def done(res, exc):
            ok, msg = res if exc is None else (False, str(exc))
            self.win.toast(msg if ok else f"Não deu para instalar o RivaTuner: {msg}", "info" if ok else "error")
            if ok:
                rtss.launch()
            self.rtss_btn.setText("Instalar o RivaTuner")
            self.rtss_btn.setEnabled(True)
            self.refresh()
        self.win.worker.submit(rtss.install_with_winget, done)

    def _preset(self, preset: str) -> None:
        overlay.apply_preset(self.win.overlay.cfg, preset)
        self._reload()
        self._build_rows()
        self._changed()

    def _reload(self) -> None:
        """Relê os controles depois de aplicar um tema (sem disparar as mudanças de novo)."""
        cfg = self.win.overlay.cfg
        ws = [self.font, self.layout_chips, *self.toggles.values(), *(s for s, _m in self.sliders.values())]
        for w in ws:
            w.blockSignals(True)
        self.font.setCurrentText(cfg["font"])
        self.layout_chips.set_value(cfg["layout"])
        for key, t in self.toggles.items():
            t.setChecked(bool(cfg[key]))
        for key, (sl, mul) in self.sliders.items():
            sl.setValue(round(float(cfg[key]) * mul))
        for w in ws:
            w.blockSignals(False)
        for key, b in self.color_btns.items():
            b.set_color(cfg["colors"][key])

    def _toggle(self, on: bool) -> None:
        self.win.overlay.set_enabled(on)
        self.refresh()

    def refresh(self, source=None) -> None:
        ctl = self.win.overlay
        inst, up = rtss.installed(), rtss.running()
        self.rtss_btn.setVisible(not inst)
        self.rtss_open.setVisible(inst and not up)
        if not inst:
            txt = "● Não instalado: o Syntra usa o overlay próprio (janela por cima do jogo)."
        elif not ctl.cfg.get("use_rtss", True):
            txt = "● Instalado, mas desligado aqui: o Syntra usa o overlay próprio."
        elif ctl.via_rtss:
            txt = "● Em uso agora: o overlay está indo pelo RivaTuner (aparece dentro do jogo)."
        elif up:
            txt = "● Instalado e aberto: o overlay aparece dentro dos jogos (ligue o overlay acima)."
        else:
            txt = "● Instalado: o Syntra abre o RivaTuner sozinho quando o overlay está ligado."
        self.rtss_state.setText(txt)
        self.master.blockSignals(True)
        self.master.setChecked(ctl.enabled)
        self.master.blockSignals(False)
        hk = ctl.cfg["hotkey"]
        if not ctl.enabled:
            text = f"Desligado. Ligue aqui ou aperte {hk} durante o jogo."
        elif ctl.via_rtss:
            text = f"Ligado pelo RivaTuner: aparece dentro de qualquer jogo. Atalho: {hk}."
        else:
            hint = "" if rtss.running() else " (abra o RivaTuner para aparecer também em tela cheia exclusiva)"
            text = f"Ligado: janela por cima do jogo da frente{hint}. Atalho: {hk}."
        if ctl.enabled and ctl.fps.error:
            text += f" Sem FPS: {ctl.fps.error}."
        self.state.setText(text)
        self.tick(force=True)

    def tick(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - getattr(self, "_last", 0.0) < 0.25:  # a prévia não precisa de 25 quadros por segundo
            return
        self._last = now
        rows, times = self.win.overlay.data()
        self.preview.set_content(rows, times or [7.0 + (i % 9) * 0.3 for i in range(60)], self.win.overlay.cfg)


class HotkeyButton(QPushButton):
    """Clique e aperte a combinação que quiser (qualquer tecla, com ou sem Ctrl/Shift/Alt/Win). Esc cancela."""

    MODS = ((Qt.ControlModifier, "Ctrl"), (Qt.ShiftModifier, "Shift"), (Qt.AltModifier, "Alt"), (Qt.MetaModifier, "Win"))

    def __init__(self, text: str, on_done) -> None:
        super().__init__(text)
        self.on_done = on_done
        self.current = text
        self.recording = False
        self.setMinimumWidth(170)
        self.setToolTip("Clique e aperte a combinação de teclas")
        self.clicked.connect(self._start)

    def _start(self) -> None:
        self.recording = True
        self.setText("Aperte o atalho…")
        self.grabKeyboard()

    def _stop(self, text: str) -> None:
        self.recording = False
        self.releaseKeyboard()
        self.setText(text)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if not self.recording:
            return super().keyPressEvent(ev)
        key = ev.key()
        if key == Qt.Key_Escape:
            self._stop(self.current)
            return
        if key in (Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr):
            return  # espera a tecla principal
        mods = [name for flag, name in self.MODS if ev.modifiers() & flag]
        name = QKeySequence(key).toString() or f"Tecla {ev.nativeVirtualKey()}"
        text = "+".join(mods + [name])
        self.current = text
        self._stop(text)
        self.on_done(text, int(ev.nativeVirtualKey()))

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        if self.recording:
            self._stop(self.current)
        super().focusOutEvent(ev)
