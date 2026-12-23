"""Luz do Redragon Horus K619 RGB: 22 modos, ajustes e o teclado inteiro para selecionar teclas e pintar cada uma.

Tudo fica em rascunho (``k619-luz.json``) e a tela mostra uma aproximação. **Só o botão "Gravar no teclado" envia algo** ao aparelho:
modo, brilho, velocidade e cor, no formato decifrado em ``k619_proto.py`` (lê, confere, guarda backup, grava e relê). No modo
Personalizado (pintar tecla a tecla) o mesmo botão grava a imagem inteira: as cores vão nas páginas CC/D0 e o teclado passa para o
modo 21 (as cores em si não podem ser relidas).
"""

from __future__ import annotations

import dataclasses
import threading
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QMessageBox, QSlider, QVBoxLayout, QWidget

from . import dialogs
from .. import config, k619_hid, k619_proto
from .. import k619_model as km
from ..color import RGB
from .effect_tiles import EffectTiles
from .pages import section
from .widgets import ColorButton, FlowLayout, KeyMap, button, label, readable_on, repolish

FRAME_MS = 50


class Pills(QWidget):
    """Escolha única em fichas lado a lado (mesma interface do ``ChipGroup``, sem quebrar linha)."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], value: str | None = None) -> None:
        super().__init__()
        self.setObjectName("clear")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.buttons = {}
        for key, text in options:
            b = button(text, "chip")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: (self.set_value(k), self.changed.emit(k)))
            lay.addWidget(b)
            self.buttons[key] = b
        self.set_value(value)

    def set_value(self, value: str | None) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == value)


class SelectableKeys(KeyMap):
    """Teclado grande, desenhado como o K619 (ANSI, G/M redondos, mídia, roda): selecionadas ganham contorno de destaque."""

    def __init__(self, zone) -> None:
        super().__init__(zone)
        self.selected: set[int] = set()
        self.paint_enabled = True
        self.drag_paint = True
        self._last: int | None = None   # última tecla emitida neste arrasto: cada tecla conta uma vez por arrasto
        self.is_drag = False            # True quando o sinal vem de arrastar (não do clique inicial)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._last, self.is_drag = None, False
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        self._last, self.is_drag = None, False
        super().mouseReleaseEvent(ev)

    def _paint(self, pos) -> None:
        if not self.paint_enabled:
            return
        i = self._hit(pos)
        if i is None or i == self._last:
            return
        self.is_drag = self._last is not None
        self._last = i
        self.painted.emit(i)

    def _decor(self, g: QPainter, x0: float, u: float) -> None:
        """Peças sem LED do desenho: plaqueta, roda de volume, indicadores e botões redondos de mídia."""
        p = self.palette_
        font = QFont(self.font())
        for kind, x, y, w, h, text in getattr(self.zone, "decor", []):
            r = QRectF(x0 + x * u + 2, 2 + y * u + 2, w * u - 4, h * u - 4)
            if kind == "dot":
                r = QRectF(x0 + x * u, 2 + y * u, w * u, h * u)
                lit = text == "1"
                g.setPen(Qt.NoPen)
                g.setBrush(QColor(230, 60, 60) if lit else QColor(p.line))
                g.drawEllipse(r.translated(0, u * 0.28))
                font.setPixelSize(max(6, int(u * 0.2)))
                g.setFont(font)
                g.setPen(QColor(p.muted))
                g.drawText(r.adjusted(-6, -u * 0.34, 6, -u * 0.12), Qt.AlignCenter, text)
                continue
            g.setPen(QPen(QColor(p.line), 1))
            g.setBrush(QColor(p.raised).darker(130))
            if kind == "plate":
                g.setBrush(QColor(40, 12, 16))
                g.drawRoundedRect(r, 3, 3)
                font.setPixelSize(max(7, int(u * 0.2)))
                font.setBold(True)
                g.setFont(font)
                g.setPen(QColor(230, 60, 60))
                g.drawText(r, Qt.AlignCenter, text)
                font.setBold(False)
            elif kind == "wheel":
                g.drawRoundedRect(r, 5, 5)
                g.setPen(QPen(QColor(p.muted), 1))
                for k in range(1, 9):
                    xx = r.left() + r.width() * k / 9
                    g.drawLine(QPointF(xx, r.top() + 3), QPointF(xx, r.bottom() - 3))
            else:  # botão redondo de mídia
                g.drawEllipse(r)
                font.setPixelSize(max(7, int(u * 0.24)))
                g.setFont(font)
                g.setPen(QColor(p.muted))
                g.drawText(r, Qt.AlignCenter, text)

    def paintEvent(self, ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        u = self._unit()
        uw, _uh = self._units()
        x0 = (self.width() - uw * u) / 2
        self._decor(g, x0, u)
        font = QFont(self.font())
        font.setPixelSize(max(7, int(u * 0.24)))
        g.setFont(font)
        rounds = getattr(self.zone, "round", set())
        radius = max(3.0, u * 0.16)
        for i, rect in self._cells():
            if self._empty(i):
                continue
            name = self.zone.keys[i]
            circle = name in rounds
            r = min(rect.width(), rect.height()) / 2 if circle else radius
            c = self.colors[i] if i < len(self.colors) else None
            lit = c is not None and c.r + c.g + c.b > 12
            base = QColor(c.r, c.g, c.b) if lit else QColor(p.raised)
            if lit:
                halo = QColor(base)
                halo.setAlpha(70)
                g.setPen(Qt.NoPen)
                g.setBrush(halo)
                g.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), r + 2, r + 2)
            grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            grad.setColorAt(0, base.lighter(118))
            grad.setColorAt(1, base.darker(106))
            edge = QColor(p.accent) if i == self._hover else (base.lighter(135) if lit else QColor(p.line))
            if not lit and i != self._hover:
                edge.setAlphaF(0.6)
            g.setPen(QPen(edge, 1))
            g.setBrush(grad)
            g.drawRoundedRect(rect, r, r)
            label = self.zone.labels[i] if i < len(self.zone.labels) else ""
            if label and rect.width() > 16:
                f2 = QFont(font)
                if "\n" in label:
                    f2.setPixelSize(max(6, int(u * 0.2)))
                g.setFont(f2)
                g.setPen(readable_on(base) if lit else QColor(p.muted))
                g.drawText(rect, Qt.AlignCenter, label)
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(QColor(p.accent), 2.2))
        for i, rect in self._cells():
            if i in self.selected and not self._empty(i):
                circle = self.zone.keys[i] in rounds
                r = min(rect.width(), rect.height()) / 2 + 1.5 if circle else radius
                g.drawRoundedRect(QRectF(rect).adjusted(-1.5, -1.5, 1.5, 1.5), r, r)
        g.end()


class _Bridge(QObject):
    done = Signal(str, object)


class K619Light(QWidget):
    """Seção completa: teclado inteiro, modos, ajustes e a memória do teclado (gravar, ler, voltar)."""

    def __init__(self, win, draft: km.Draft | None = None, persist: bool = True) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win = win
        self.persist = persist
        self.draft = draft if draft is not None else km.load()
        self.zone = km.layout_zone()
        self.mirror = km.mirror_map(self.zone)
        self.index = {k: i for i, k in enumerate(self.zone.keys) if k}
        self.tool = "paint"
        self.t = 0.0
        self._block = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # ----- teclado inteiro (sempre à vista: mostra o modo escolhido e deixa pintar tecla a tecla) -------------------
        self.keys_box, kl = section("Teclado", "Prévia do modo escolhido. Clique numa tecla para pintar ou selecionar (isso passa o modo "
                                               "para Personalizado). \"Gravar no teclado\" deixa a imagem fixa no teclado.")
        tools_box = QWidget()          # quebra linha quando a janela é estreita, em vez de empurrar a página para o lado
        tools_box.setObjectName("clear")
        tools = FlowLayout(8)
        tools_box.setLayout(tools)
        self.tools = Pills([("paint", "Pintar"), ("select", "Selecionar")], "paint")
        self.tools.changed.connect(self._set_tool)
        tools.addWidget(self.tools)
        self.btn_all = button("Selecionar tudo")
        self.btn_none = button("Limpar seleção", "quiet")
        self.btn_apply = button("Pintar seleção com a cor", "primary")
        self.btn_fill = button("Pintar todas")
        self.btn_off = button("Apagar todas", "quiet")
        self.btn_rainbow = button("Arco-íris por coluna")
        for b, fn in ((self.btn_all, self._select_all), (self.btn_none, self._select_none), (self.btn_apply, self._apply_selection),
                      (self.btn_fill, self._fill_all), (self.btn_off, self._clear_all), (self.btn_rainbow, self._rainbow)):
            b.clicked.connect(fn)
            tools.addWidget(b)
        kl.addWidget(tools_box)
        self.keys = SelectableKeys(self.zone)
        self.keys.painted.connect(self._key_clicked)
        win.theme_widget(self.keys)
        kl.addWidget(self.keys)
        self.sel_info = label("", "muted", wrap=True)
        kl.addWidget(self.sel_info)
        root.addWidget(self.keys_box)

        # ----- embaixo: modos à esquerda; ajustes e memória do teclado à direita -------------------------------------------
        self.modes_box, ml = section("Modos de luz", "Os 22 modos do software oficial.")
        self.tiles = EffectTiles([(str(i), n) for i, n in km.MODES], columns=4)
        self.tiles.changed.connect(lambda k: self._set_mode(int(k)))
        ml.addWidget(self.tiles)

        self.adjust_box, al = section("Cor, brilho e velocidade")
        recent = lambda: win.prefs.recent_colors
        pal = lambda: win.palette
        crow = QHBoxLayout()
        crow.setSpacing(10)
        self.color_label = label("Cor", "field")
        self.color = ColorButton(self.draft.color, "Cor do efeito", recent, pal)
        self.color.committed.connect(self._color_committed)
        self.color.changing.connect(self._color_changing)
        self.multi = Pills([("one", "Uma cor"), ("multi", "Colorido")])
        self.multi.changed.connect(lambda k: self._set("multicolor", k == "multi"))
        crow.addWidget(self.color_label)
        crow.addWidget(self.color)
        crow.addWidget(self.multi)
        crow.addStretch()
        al.addLayout(crow)
        # o teclado só tem 10 níveis de brilho (0-9) e 4 de velocidade (1-4): a barra anda nesses passos, e a prévia mostra o mesmo
        self.bright, self.bright_v = self._slider(al, "Brilho", 0, k619_proto.MAX_BRIGHT,
                                                  lambda v: self._set("brightness", k619_proto.bright_value(v)), f"/{k619_proto.MAX_BRIGHT}")
        self.speed, self.speed_v = self._slider(al, "Velocidade", 1, k619_proto.SPEED_LEVELS,
                                                lambda v: self._set("speed", k619_proto.speed_value(v)), f"/{k619_proto.SPEED_LEVELS}")
        self.levels = label("", "muted", wrap=True)
        al.addWidget(self.levels)

        self.memory_box, mm = section("Memória do teclado")
        self.pill = label("Rascunho: ainda não gravado no teclado", "syncPill")
        self.pill.setProperty("tone", "info")
        pill_row = QHBoxLayout()
        pill_row.addWidget(self.pill)
        pill_row.addStretch()
        mm.addLayout(pill_row)
        self.memory_note = label("Nada vai ao teclado enquanto você não apertar \"Gravar no teclado\". O Syntra lê o que o teclado "
                                 "guarda, guarda um backup, troca só o modo, a cor, o brilho e a velocidade (ou, no Personalizado, "
                                 "as cores das teclas), grava e confere. Feche o software do fabricante antes.", "small", wrap=True)
        mm.addWidget(self.memory_note)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.store_btn = button("Gravar no teclado", "primary")
        self.store_btn.clicked.connect(self.store)
        self.read_btn = button("Ler luz do teclado")
        self.read_btn.clicked.connect(self.read_from_keyboard)
        self.undo_btn = button("Voltar ao que estava", "quiet")
        self.undo_btn.clicked.connect(self.restore)
        self.undo_btn.setEnabled(False)
        self.undo_btn.setToolTip("Devolve o perfil de luz que o teclado tinha antes da primeira gravação desta sessão.")
        for b in (self.store_btn, self.read_btn, self.undo_btn):
            row.addWidget(b)
        row.addStretch()
        mm.addLayout(row)
        self.result = label("", "muted", wrap=True)
        mm.addWidget(self.result)

        right = QVBoxLayout()
        right.setSpacing(14)
        right.addWidget(self.adjust_box)
        right.addWidget(self.memory_box)
        right.addStretch(1)
        self.body = QBoxLayout(QBoxLayout.LeftToRight)
        self.body.setSpacing(14)
        self.body.addWidget(self.modes_box, 5, Qt.AlignTop)
        self.body.addLayout(right, 4)
        root.addLayout(self.body)

        self.busy = False
        self.restore_data: bytes | None = None
        self._bridge = _Bridge()
        self._bridge.done.connect(self._finished)

        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._tick)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._save)
        self.refresh()

    # -- construção -----------------------------------------------------------------------------------
    def _slider(self, lay, name: str, lo: int, hi: int, fn, suffix: str = "%"):
        row = QHBoxLayout()
        caption = label(name, "field")
        caption.setMinimumWidth(90)
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setAccessibleName(name)
        v = label("", "value")
        v.setMinimumWidth(44)
        v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        s.setPageStep(1)
        s.valueChanged.connect(lambda x: (v.setText(f"{x}{suffix}"), None if self._block else fn(x)))
        row.addWidget(caption)
        row.addWidget(s, 1)
        row.addWidget(v)
        lay.addLayout(row)
        s.caption = caption  # type: ignore[attr-defined]
        return s, v

    # -- estado -----------------------------------------------------------------------------------------
    def _set(self, field: str, value) -> None:
        setattr(self.draft, field, value)
        self._changed()

    def _set_mode(self, mode: int) -> None:
        self.draft.mode = mode
        self._changed()

    def _set_tool(self, tool: str) -> None:
        self.tool = tool
        self.refresh()

    def _color_changing(self, c: str) -> None:
        self.draft.color = QColor(c).name()
        self._frame()

    def _color_committed(self, c: str) -> None:
        self.draft.color = QColor(c).name()
        self._changed()

    def _changed(self) -> None:
        if self.pill.text() in ("Gravado no teclado", "Enviado ao teclado", "Lido do teclado") and not self.busy:
            self._tone("Rascunho: ainda não gravado no teclado", "info")
        self.refresh()
        if self.persist:
            self._save_timer.start()

    def _save(self) -> None:
        try:
            km.save(self.draft)
        except OSError as exc:  # sem gravar o rascunho a pessoa perde só a escolha, nada mais
            self.win.toast(f"Não foi possível salvar a luz do K619: {exc}", "error")

    def refresh(self) -> None:
        d, mode = self.draft, self.draft.mode
        self._block = True
        self.tiles.set_value(str(mode))
        self.color.set_color(d.color)
        self.multi.set_value("multi" if d.multicolor else "one")
        self.bright.setValue(k619_proto.bright_level(d.brightness))
        self.speed.setValue(k619_proto.speed_level(d.speed))
        self._block = False
        has_color = mode not in km.NO_COLOR
        for w in (self.color_label, self.color):
            w.setEnabled(has_color or mode == km.CUSTOM)
        self.multi.setEnabled(has_color)
        self.bright.setEnabled(mode not in (km.OFF, km.CUSTOM))   # no Personalizado vale a cor exata de cada tecla
        self.bright.caption.setEnabled(mode not in (km.OFF, km.CUSTOM))  # type: ignore[attr-defined]
        self.speed.setEnabled(mode not in km.NO_SPEED)
        self.speed.caption.setEnabled(mode not in km.NO_SPEED)  # type: ignore[attr-defined]
        self._levels_text()
        self.store_btn.setEnabled(km.writable(d) and not self.busy)
        self.store_btn.setToolTip("Grava a imagem pintada no teclado (modo Personalizado)." if mode == km.CUSTOM else "")
        self.btn_apply.setEnabled(bool(self.keys.selected))
        self.btn_none.setEnabled(bool(self.keys.selected))
        self._selection_text()
        self._frame()
        animated = mode not in (km.CUSTOM, km.OFF, 1) and self.isVisible()
        if animated and not self.timer.isActive():
            self.timer.start()
        elif not animated:
            self.timer.stop()

    def _levels_text(self) -> None:
        """Mostra o que o teclado realmente guarda: ele só tem 4 velocidades e 10 níveis de brilho."""
        d = self.draft
        if d.mode == km.CUSTOM:
            skipped = km.skipped_keys(d)
            note = "Cada tecla grava a cor exata que você pintou; tecla sem cor fica apagada."
            if skipped:
                note += f" {', '.join(skipped)}: o software oficial não tem LED para elas, então não são gravadas."
            self.levels.setText(note)
            self.levels.setVisible(True)
            return
        parts = []
        if d.mode != km.OFF:
            parts.append(f"brilho {k619_proto.bright_level(d.brightness)} de {k619_proto.MAX_BRIGHT}")
        if d.mode not in km.NO_SPEED:
            parts.append(f"velocidade {k619_proto.speed_level(d.speed)} de {k619_proto.SPEED_LEVELS}")
        self.levels.setText("No teclado: " + ", ".join(parts) + "." if parts else "")
        self.levels.setVisible(bool(parts))

    def _selection_text(self) -> None:
        n = len(self.keys.selected)
        if self.draft.mode == km.CUSTOM:
            painted = sum(1 for k, v in self.draft.keys.items() if v.lower() != "#000000")
            base = f"Personalizado: {painted} teclas com cor."
        else:
            base = f"{km.MODE_NAME.get(self.draft.mode, '')}: prévia aproximada do que o teclado faz sozinho."
        self.sel_info.setText(base + (f" {n} selecionadas." if n else ""))

    # -- memória do teclado ------------------------------------------------------------------------------------
    def _tone(self, text: str, tone: str) -> None:
        self.pill.setText(text)
        if self.pill.property("tone") != tone:
            self.pill.setProperty("tone", tone)
            repolish(self.pill)

    def _busy(self, on: bool, text: str = "") -> None:
        self.busy = on
        self.read_btn.setEnabled(not on)
        self.undo_btn.setEnabled(not on and self.restore_data is not None)
        self.store_btn.setEnabled(not on and km.writable(self.draft))
        if text:
            self.result.setText(text)

    def _run(self, kind: str, fn) -> None:
        def work() -> None:
            try:
                out = fn()
            except Exception as e:  # noqa: BLE001 - qualquer falha vira texto na tela, nunca derruba o app
                out = k619_hid.WriteResult(False, f"Falhou: {e}")
            try:
                self._bridge.done.emit(kind, out)
            except RuntimeError:   # a janela foi destruída no meio
                pass

        threading.Thread(target=work, name=f"k619-{kind}", daemon=True).start()

    @staticmethod
    def _backup(data: bytes) -> object:
        """Guarda o C6 lido antes de gravar (arquivo de texto com os bytes), para poder voltar mesmo depois de fechar o app."""
        target = config.config_dir() / f"k619-luz-backup-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = ["Redragon Horus K619 RGB: perfil de luz (bloco C6) antes de uma gravação do Syntra Studio", ""]
        lines += [f"{i:04X}: {data[i:i + 16].hex(' ')}" for i in range(0, len(data), 16)]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return target

    # Cada pedido devolve (título, pergunta, o que fazer) ou None: a tela do PC e o celular usam o mesmo texto e código.
    def _ask_and_run(self, request) -> None:
        if request is not None and dialogs.question(self, request[0], request[1]) == QMessageBox.Yes:
            request[2]()

    def _start(self, kind: str, text: str, work) -> None:
        self._busy(True, text)
        self._run(kind, work)

    def store(self) -> None:
        """Grava modo, brilho, velocidade e cor na memória do teclado (só pelo botão, depois de confirmar)."""
        self._ask_and_run(self.store_request())

    def store_request(self):
        d = self.draft
        if self.busy or not km.writable(d):
            return None
        if d.mode == km.CUSTOM:
            return self._custom_request()
        look, custom = km.look_for(d), km.palette_for(d)
        what = [f"modo {d.mode} ({km.MODE_NAME[d.mode]})"]
        if d.mode != km.OFF:
            what.append(f"brilho {look.bright} de {k619_proto.MAX_BRIGHT}")
        if d.mode not in km.NO_SPEED:
            what.append(f"velocidade {look.speed} de {k619_proto.SPEED_LEVELS}")
        if d.mode in k619_proto.MODE_OPTS and k619_proto.MODE_OPTS[d.mode].color:
            what.append("colorido" if look.color == k619_proto.MULTI else f"cor {d.color}")
        ask = (
            "O Syntra vai ler o perfil de luz do K619, guardar um backup e gravar: " + ", ".join(what) + ".\n"
            "Depois relê a memória do teclado para conferir. Nada além da luz é alterado (teclas e macros ficam como estão)."
            + ("\n\nAtenção: a paleta de cores de TODOS os modos será regravada (as 7 cores padrão do software oficial, com a sua "
               "cor no modo escolhido). A paleta não dá para ler de volta nem desfazer; \"Voltar ao que estava\" só devolve o modo, "
               "o brilho e a velocidade." if custom else "")
            + "\n\nContinuar?")
        mode = d.mode
        return "Gravar no teclado", ask, lambda: self._start(
            "write", "Gravando…", lambda: k619_hid.write_keyboard_light(mode, look, custom, self._backup))

    def _custom_request(self):
        """Grava a imagem pintada (modo Personalizado): cores das teclas e modo 21, depois de confirmar."""
        d = self.draft
        colors = km.custom_colors(d)
        skipped = km.skipped_keys(d)
        ask = (
            f"O Syntra vai gravar no K619 a imagem pintada ({len(colors)} teclas com cor) e passar o teclado para o modo "
            "Personalizado, depois de guardar um backup do perfil de luz.\n"
            "A mesma imagem vai para os 5 grupos de cor por tecla da memória do teclado (os que vieram de fábrica são "
            "substituídos) e as cores não podem ser relidas nem desfeitas por aqui: \"Voltar ao que estava\" só devolve o modo. "
            "Nada além da luz é alterado (teclas e macros ficam como estão)."
            + (f"\n\nSem LED no software oficial, não serão gravadas: {', '.join(skipped)}." if skipped else "")
            + "\n\nContinuar?")
        return "Gravar no teclado", ask, lambda: self._start(
            "write", "Gravando…", lambda: k619_hid.write_keyboard_custom(colors, self._backup))

    def read_from_keyboard(self) -> None:
        """Lê o perfil de luz que o teclado guarda e passa para a tela (só leitura)."""
        if self.busy:
            return
        self._busy(True, "Lendo o teclado…")
        self._run("read", lambda: k619_hid.read_keyboard_light())

    def restore(self) -> None:
        self._ask_and_run(self.restore_request())

    def restore_request(self):
        if self.busy or self.restore_data is None:
            return None
        data = self.restore_data
        return ("Voltar ao que estava",
                "Devolver ao teclado o perfil de luz que ele tinha antes da primeira gravação desta sessão?",
                lambda: self._start("restore", "Restaurando…", lambda: k619_hid.restore_keyboard_light(data)))

    def _finished(self, kind: str, out) -> None:
        self._busy(False)
        if kind == "read":
            data, why = out
            if data is None:
                self._tone("Não consegui ler o teclado", "error")
                self.result.setText(why)
                return
            if self.restore_data is None:
                self.restore_data = data
            ok = km.adopt(self.draft, data)
            self._changed()
            self._tone("Lido do teclado" if ok else "Bloco de luz desconhecido", "ok" if ok else "warn")
            if ok and self.draft.mode == km.CUSTOM:
                self.result.setText("O teclado está no modo Personalizado. As cores das teclas não podem ser lidas de volta: a tela "
                                    "mostra o que você pintou aqui.")
            else:
                self.result.setText("A tela agora mostra o que o teclado guarda (a cor vem da paleta padrão do software oficial)."
                                    if ok else "O teclado devolveu um modo que o Syntra não conhece; nada foi alterado na tela.")
            return
        res = out
        if res.before and self.restore_data is None:
            self.restore_data = res.before
        self.undo_btn.setEnabled(self.restore_data is not None)
        if res.ok:
            if kind == "write":
                km.remember_sent_color(self.draft)     # no Personalizado não há cor de paleta: não faz nada
                self._changed()
            self._tone("Gravado no teclado" if res.verified else "Enviado ao teclado", "ok" if res.verified else "warn")
        else:
            self._tone("Não gravou", "error")
        self.result.setText(res.message)
        self.win.toast(res.message, "success" if res.ok and res.verified else "error" if not res.ok else "info")

    # -- layout ---------------------------------------------------------------------------------------------------
    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        want = QBoxLayout.LeftToRight if self.width() >= 980 else QBoxLayout.TopToBottom
        if self.body.direction() != want:
            self.body.setDirection(want)

    # -- animação -------------------------------------------------------------------------------------------
    def _frame(self) -> None:
        self.keys.colors = km.preview(self.draft, self.zone, self.t, self.mirror)
        self.keys.update()

    def _tick(self) -> None:
        self.t += FRAME_MS / 1000
        self._frame()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.refresh()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self.timer.stop()
        super().hideEvent(ev)

    # -- teclas -----------------------------------------------------------------------------------------------
    def _enter_custom(self) -> None:
        """Pintar ou apagar tecla vira Personalizado; ao entrar, o que está na tela vira ponto de partida."""
        if self.draft.mode != km.CUSTOM:
            if not self.draft.keys:
                shown = dataclasses.replace(self.draft, brightness=1.0)  # o brilho vale uma vez só, na prévia
                for i, c in enumerate(km.preview(shown, self.zone, self.t, self.mirror)):
                    k = self.zone.keys[i]
                    if k and (c.r + c.g + c.b) > 12 and self.draft.mode != km.OFF:
                        self.draft.keys[k] = c.to_hex()
            self.draft.mode = km.CUSTOM

    def _key_clicked(self, i: int) -> None:
        name = self.zone.keys[i] if i < len(self.zone.keys) else ""
        if not name:
            return
        if self.tool == "select":
            if self.keys.is_drag:   # arrastar por cima de outras teclas só soma à seleção
                self.keys.selected.add(i)
            else:
                self.keys.selected ^= {i}
            self.keys.update()
            self.btn_apply.setEnabled(bool(self.keys.selected))
            self.btn_none.setEnabled(bool(self.keys.selected))
            self._selection_text()
            return
        self._enter_custom()
        self.draft.keys[name] = self.draft.color
        self._changed()

    def _select_all(self) -> None:
        self.tool = "select"
        self.tools.set_value("select")
        self.keys.selected = {i for i, k in enumerate(self.zone.keys) if k}
        self.refresh()
        self.keys.update()

    def _select_none(self) -> None:
        self.keys.selected = set()
        self.refresh()
        self.keys.update()

    def _apply_selection(self) -> None:
        if not self.keys.selected:
            return
        self._enter_custom()
        for i in self.keys.selected:
            self.draft.keys[self.zone.keys[i]] = self.draft.color
        self._changed()

    def _fill_all(self) -> None:
        self._enter_custom()
        self.draft.keys = {k: self.draft.color for k in self.zone.keys if k}
        self._changed()

    def _clear_all(self) -> None:
        self._enter_custom()
        self.draft.keys = {}
        self._changed()

    def _rainbow(self) -> None:
        self._enter_custom()
        width = max(g[0] + g[2] for g in self.zone.geometry if g)
        self.draft.keys = {k: RGB.from_hsv(g[0] / width).to_hex()
                           for k, g in zip(self.zone.keys, self.zone.geometry) if k and g}
        self._changed()


def build(win, draft: km.Draft | None = None, persist: bool = True) -> K619Light:
    return K619Light(win, draft, persist)

