"""Página de um mouse ou fone identificado pelo Windows (``inventory``): nome, ID USB, foto e o que falta para a luz."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import inventory, jbl_proto, winmouse
from .mouse_card import WinMouseBox
from .device_photos import photo_menu
from .jbl_panel import JblPanel
from .mouse_panel import MousePanel
from .rapoo_panel import RapooPanel
from .pages import page_base, section
from .widgets import SegmentedTabs, ThemedWidget, button, label, paint_device_card

KIND_ICON = {"mouse": "mouse", "headset": "headset", "keyboard": "keyboard"}
KIND_NAME = {"mouse": "Mouse", "headset": "Fone", "keyboard": "Teclado"}
# o que o software oficial de cada aparelho faz (telas enviadas pelo usuário) e o Syntra ainda não
PLANNED = {
    "mouse": ("<b>Botões</b> e <b>macros</b>, <b>DPI</b> (estágios), <b>taxa de polling</b>, <b>perfis</b>, <b>bateria</b> e "
              "<b>luz</b> (fixa, respiração, neon, fluxo, desligada; brilho, velocidade, cor RGB, efeito do logo e do DPI)."),
    "headset": ("<b>Equalizador</b>, <b>Footstep Booster</b>, <b>som espacial</b>, <b>microfone</b> (ganho e tom lateral), "
                "<b>iluminação</b>, volume e bateria."),
}


class _Card(QWidget, ThemedWidget):
    """O mesmo card do Início, em tamanho fixo, com a foto (ou o desenho) do aparelho."""

    def __init__(self, name: str, icon: str, photo) -> None:
        super().__init__()
        self.name, self.icon, self.photo = name, icon, photo
        self.setFixedSize(230, 168)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        paint_device_card(self, g, QRectF(self.rect()).adjusted(3, 3, -3, -3), self.palette_, self.name, self.icon,
                          self.photo(), [], False, "")


class PeriphPage(QWidget):
    def __init__(self, win, periph) -> None:
        super().__init__()
        self.win = win
        self.periph = periph
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        name = win.prefs.device_name(self.dev_id, periph.name)
        page, lay = page_base(label(name, "h1"), f"{KIND_NAME.get(periph.kind, 'Aparelho')} identificado pelo Windows")
        outer.addWidget(page)

        photo = button("Foto…", "quiet")
        photo.clicked.connect(lambda: photo_menu(win, self.dev_id, photo, photo.mapToGlobal(photo.rect().bottomLeft())))
        rows = [("Nome", periph.name), ("ID USB (VID:PID)", periph.ids or "não aparece como USB (conexão sem fio ou Bluetooth)"),
                ("Como foi reconhecido", periph.note or "pelo ID")]
        if periph.kind == "keyboard" or periph.controllable:
            self.card = _Card(name, KIND_ICON.get(periph.kind, "generic"), lambda: win.photos.image(self.dev_id))
            self.card.setParent(self)
            # a foto já aparece na faixa de aparelhos lá em cima: aqui só uma linha, para as abas ficarem logo à vista
            info, il = section()
            il.setContentsMargins(18, 12, 18, 12)
            line = QHBoxLayout()
            line.setSpacing(16)
            line.addWidget(label(" · ".join(f"<b>{k}:</b> {v}" for k, v in rows[:2]) + f"<br>{rows[2][1]}", "small", wrap=True), 1)
            line.addWidget(photo, 0, Qt.AlignVCenter)
            il.addLayout(line)
            self.card.hide()
            lay.addWidget(info)
        else:
            self.card = _Card(name, KIND_ICON.get(periph.kind, "generic"), lambda: win.photos.image(self.dev_id))
            info, il = section("Identificação")
            top = QHBoxLayout()
            top.setSpacing(22)
            top.addWidget(self.card, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(8)
            for k, v in rows:
                col.addWidget(label(f"<b>{k}:</b> {v}", None, wrap=True))
            col.addWidget(photo, 0, Qt.AlignLeft)
            col.addStretch(1)
            top.addLayout(col, 1)
            il.addLayout(top)
            if jbl_proto.USB_ID not in periph.ids:   # o fone JBL tem o próprio cabeçalho, com a foto
                lay.addWidget(info)
            else:
                info.setParent(self)
                info.hide()

        if periph.kind == "mouse" and winmouse.supported() and not (periph.rapoo or periph.controllable):
            lay.addWidget(self._windows_section())
        if periph.kind == "keyboard":
            self._keyboard_tabs(win, periph, lay)
        elif jbl_proto.USB_ID in periph.ids:
            self.panel = JblPanel(win, self.dev_id)
            lay.addWidget(self.panel)
        elif periph.controllable:
            self.panel = MousePanel(win, self.dev_id)
            lay.addWidget(self.panel)
            if winmouse.supported():   # aqui os ajustes do Windows moram na aba Avançado
                self.panel.add_more(self._windows_section())
        elif periph.rapoo:
            self.panel = RapooPanel(win, self.dev_id, periph.ids)
            lay.addWidget(self.panel)
            if winmouse.supported():   # o desenho do mouse vem primeiro; os ajustes do Windows ficam abaixo
                lay.addWidget(self._windows_section())
        elif periph.kind == "mouse":
            plain, pl = section("Recursos do aparelho", "O que o Syntra controla neste mouse.")
            pl.addWidget(label("O Syntra só controla DPI, bateria e luz do <b>Redragon Vampire Elite M686</b>. Neste mouse valem "
                               "os ajustes do Windows acima; nada é enviado ao aparelho.", "small", wrap=True))
            lay.addWidget(plain)
        else:
            light, ll = section("Recursos do aparelho", "O que o software do fabricante faz e o Syntra Studio ainda não.")
            todo = PLANNED.get(periph.kind, "")
            ll.addWidget(label(todo + "<br><br>O protocolo deste aparelho está em estudo: nada é enviado a ele por enquanto. "
                               "A luz, quando chegar, será personalizável (cores e efeitos à sua escolha).", "small", wrap=True))
            lay.addWidget(light)
        lay.addStretch()

    # -- teclado: abas em vez de uma lista comprida ------------------------------------------------------------------
    def _keyboard_tabs(self, win, periph, lay) -> None:
        from .keyboard_boxes import AutoClickBox, MacrosBox, StickyLocksBox

        k619 = periph.name == inventory.K619_NAME
        self.keys_box = StickyLocksBox(win)
        pages: list[tuple[str, str, str, QWidget]] = []
        if k619:
            from . import k619_light

            self.k619_light = k619_light.build(win)
            pages.append(("light", "Luz", "sparkles", self.k619_light))
        elif periph.name != inventory.GENERIC_KEYBOARD:
            note, nl = section("Luz do teclado", "O software oficial deste modelo controla a luz; o Syntra Studio ainda não.")
            nl.addWidget(label("O Syntra reconhece o modelo, mas o protocolo de luz dele ainda não foi mapeado: nada é enviado ao "
                               "teclado. Tecla de Aderência, travas, macros e auto clique funcionam por software, no Windows.",
                               "small", wrap=True))
            pages.append(("light", "Luz", "sparkles", note))
        pages += [("keys", "Teclas e travas", "keyboard", self.keys_box), ("macros", "Macros", "play", MacrosBox(win)),
                  ("click", "Auto clique", "pulse", AutoClickBox(win))]
        if k619:
            from . import k619_box

            box, self.k619 = k619_box.build(win)
            pages.append(("read", "Leitura", "info", box))
        self.tabs = SegmentedTabs([(k, t, i) for k, t, i, _w in pages], pages[0][0])
        self.tabs.changed.connect(self.show_tab)
        lay.addWidget(self.tabs, 0, Qt.AlignLeft)
        self.tab_pages: dict[str, QWidget] = {}
        for key, _t, _i, widget in pages:
            holder = QWidget()
            holder.setObjectName("clear")
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(widget)
            lay.addWidget(holder)
            self.tab_pages[key] = holder
        self.show_tab(pages[0][0])

    def show_tab(self, key: str) -> None:
        self.tabs.set_value(key)
        for k, holder in self.tab_pages.items():
            holder.setVisible(k == key)

    # -- ajustes do Windows (valem para qualquer mouse) --------------------------------------------------------
    def _windows_section(self) -> QWidget:
        box, bl = section("Ajustes do mouse no Windows",
                          "São os mesmos do Painel de Controle e valem para todos os mouses; o Windows guarda sozinho.")
        self.win_box = WinMouseBox()
        self.wm, self._wm_rows, self.precision = self.win_box.wm, self.win_box.rows, self.win_box.precision
        bl.addWidget(self.win_box)
        return box

    def _wm_reset(self) -> None:
        self.win_box.reset()

    @property
    def dev_id(self) -> str:
        return self.periph.key

    def flush(self) -> None:
        panel = getattr(self, "panel", None)
        if panel is not None:
            panel.flush()

    def refresh(self, source=None) -> None:
        self.card.update()

    def tick(self) -> None:
        pass
