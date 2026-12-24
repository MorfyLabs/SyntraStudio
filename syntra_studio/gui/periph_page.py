"""Página de um mouse ou fone identificado pelo Windows (``inventory``): nome, ID USB, foto e o que falta para a luz."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import inventory, jbl_proto, winmouse
from .mouse_card import WinMouseBox
from .device_photos import photo_menu
from .jbl_panel import JblPanel
from .mouse_panel import MousePanel
from .rapoo_panel import RapooPanel
from .pages import DeviceArt, page_base, section
from .widgets import DeviceHead, SegmentedTabs, button, label, state_pill

KIND_ICON = {"mouse": "mouse", "headset": "headset", "keyboard": "keyboard"}
# o que o software oficial de cada aparelho faz (telas enviadas pelo usuário) e o Syntra ainda não
PLANNED = {
    "mouse": ("<b>Botões</b> e <b>macros</b>, <b>DPI</b> (estágios), <b>taxa de polling</b>, <b>perfis</b>, <b>bateria</b> e "
              "<b>luz</b> (fixa, respiração, neon, fluxo, desligada; brilho, velocidade, cor RGB, efeito do logo e do DPI)."),
    "headset": ("<b>Equalizador</b>, <b>Footstep Booster</b>, <b>som espacial</b>, <b>microfone</b> (ganho e tom lateral), "
                "<b>iluminação</b>, volume e bateria."),
}


class PeriphPage(QWidget):
    def __init__(self, win, periph) -> None:
        super().__init__()
        self.win = win
        self.periph = periph
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        name = label(win.prefs.device_name(self.dev_id, periph.name), "devTitle")
        name.setToolTip(f"{periph.name}\nID USB (VID:PID): "
                        f"{periph.ids or 'não aparece como USB (conexão sem fio ou Bluetooth)'}\n"
                        f"Reconhecido por: {periph.note or 'pelo ID'}")
        photo = button("Trocar foto")
        photo.clicked.connect(lambda: photo_menu(win, self.dev_id, photo, photo.mapToGlobal(photo.rect().bottomLeft())))

        self.art = DeviceArt(lambda: KIND_ICON.get(periph.kind, "generic"), lambda: win.photos.image(self.dev_id))
        self.art.setFixedSize(234, 250)
        pointer = []
        if periph.kind == "mouse" and winmouse.supported():
            pointer = [("pointer", "Ponteiro e rolagem", "cycle", self._windows_section())]
        actions, body, pill = [photo], None, None
        if periph.kind == "keyboard":
            pill = state_pill("A luz é gravada só pelo botão" if periph.name == inventory.K619_NAME
                              else "Funciona pelo Windows, sem controle de luz", "info")
        elif jbl_proto.USB_ID in periph.ids:     # o fone JBL tem o próprio cabeçalho, com a foto
            self.panel = body = JblPanel(win, self.dev_id)
        elif periph.controllable:                # o estado e os botões moram no painel da memória do mouse
            self.panel = body = MousePanel(win, self.dev_id, pointer)
        elif periph.rapoo:
            self.panel = body = RapooPanel(win, self.dev_id, periph.ids, pointer)
            pill, actions = self.panel.state_pill, [photo, self.panel.write_btn]
        else:
            pill = state_pill("Só ajustes do Windows" if periph.kind == "mouse" else "O Syntra ainda não controla este aparelho")
            body = self._plain()
        page, lay = page_base(DeviceHead(name, pill, actions))
        outer.addWidget(page)
        if body is not None:
            lay.addWidget(body)
        else:
            self._keyboard_tabs(win, periph, lay)
        lay.addStretch()

    def _plain(self) -> QWidget:
        """Mouse ou fone que o Syntra só reconhece: a foto e o que dá para ajustar."""
        periph = self.periph
        body = QWidget()
        body.setObjectName("clear")
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        card, cl = section()
        cl.addWidget(self.art)
        row.addWidget(card, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(14)
        if periph.kind == "mouse":
            if hasattr(self, "win_section"):
                col.addWidget(self.win_section)
            col.addWidget(label("O Syntra só controla DPI, bateria e luz do <b>Redragon Vampire Elite M686</b>. Neste mouse "
                                "valem os ajustes do Windows; nada é enviado ao aparelho.", "small", wrap=True))
        else:
            light, ll = section("Recursos do aparelho", "O que o software do fabricante faz e o Syntra Studio ainda não.")
            ll.addWidget(label(PLANNED.get(periph.kind, "") + "<br><br>O protocolo deste aparelho está em estudo: nada é enviado "
                               "a ele por enquanto. A luz, quando chegar, será personalizável (cores e efeitos à sua escolha).",
                               "small", wrap=True))
            col.addWidget(light)
        col.addStretch()
        row.addLayout(col, 1)
        return body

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
        self.win_section = box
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
        self.art.update()

    def photo_changed(self) -> None:
        self.art.update()

    def tick(self) -> None:
        pass
