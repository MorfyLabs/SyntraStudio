"""Telas do Syntra Studio: Todos os dispositivos, um dispositivo, Perfis e Ajustes."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from .. import __version__, autostart, canvas_fx, elevation, updater
from ..config import DeviceSettings
from ..devices.base import Device
from ..devices import commander_xt
from .dialogs import NameDialog
from . import art
from .device_photos import photo_menu
from .editor import LightingEditor, Target, mode_info, norm_mode, settings_target
from .mobile_card import MobileBox
from . import memory_box, outputs
from .effect_tiles import EffectTiles, SyncPreview
from .store import Profile
from .widgets import (
    DEVICE_ICONS, ZONE_KINDS, ChipGroup, DeviceHead, HeaderIcon, Section, SegmentedTabs, ElidedLabel, IconBadge, KeyMap, LightBar, Stepper, ToggleSwitch, button, clear_layout,
    hline, icon_pixmap, label, make_icon, repolish, state_pill, ThemedWidget,
)

if TYPE_CHECKING:
    from .app import MainWindow


# ================================================================ ajudantes
class _PageContent(QWidget):
    """Conteúdo rolável com a altura certa para a largura atual.

    O Qt calcula o mínimo como se os textos que quebram linha estivessem na largura menor, e a página
    ganhava uma rolagem sem ter o que mostrar.
    """

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        lay = self.layout()
        if lay is not None and lay.hasHeightForWidth() and self.width() > hint.width():
            hint.setHeight(min(hint.height(), lay.totalHeightForWidth(self.width())))
        return hint


def page_scroll(content: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    # sempre presente: se aparecesse/sumisse ao abrir um painel, a largura mudaria e o texto/cards pulariam
    sc.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    content.setObjectName("clear")
    sc.setWidget(content)
    bar = sc.verticalScrollBar()

    def quiet(_min: int, top: int) -> None:  # sem nada para rolar, a barra some de vista (mas guarda o lugar)
        css = "" if top > _min else "QScrollBar::handle:vertical { background: transparent; }"
        if bar.styleSheet() != css:
            bar.setStyleSheet(css)

    bar.rangeChanged.connect(quiet)
    quiet(bar.minimum(), bar.maximum())
    return sc


def section(title: str | None = None, hint: str | None = None, action: QWidget | None = None,
            icon: str = "", tone: str = "amber") -> tuple[QFrame, QVBoxLayout]:
    f = Section()
    lay = QVBoxLayout(f)
    lay.setContentsMargins(22, 18, 22, 20)
    lay.setSpacing(14)
    if title:
        head = QHBoxLayout()
        head.setSpacing(12)
        if icon:
            head.addWidget(HeaderIcon(icon, 24, tone), 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label(title, "h2"))
        if hint:
            col.addWidget(label(hint, "muted", wrap=True))
        head.addLayout(col, 1)
        if action is not None:
            head.addWidget(action, 0, Qt.AlignTop)
        lay.addLayout(head)
    return f, lay


def page_base(title_widget: QWidget, subtitle: str | QWidget = "", actions: list[QWidget] = ()) -> tuple[QWidget, QVBoxLayout]:
    """Página com rolagem e o cabeçalho igual em todas as telas: título, uma linha curta e as ações à direita."""
    page = QWidget()
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    content = _PageContent()
    outer.addWidget(page_scroll(content))
    wrap = QHBoxLayout(content)
    wrap.setContentsMargins(28, 12, 22, 18)
    col = QWidget()
    col.setObjectName("clear")
    col.setMaximumWidth(1700)
    wrap.addWidget(col, 1)
    lay = QVBoxLayout(col)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(16)
    head = QHBoxLayout()
    head.setSpacing(14)
    t = QVBoxLayout()
    t.setSpacing(0)
    t.addWidget(title_widget)
    if isinstance(subtitle, QWidget):
        t.addWidget(subtitle)
    elif subtitle:
        t.addWidget(label(subtitle, "lead", wrap=True))
    head.addLayout(t, 1)
    for a in actions:
        head.addWidget(a, 0, Qt.AlignVCenter)
    lay.addLayout(head)
    return page, lay


class EmptyArt(QWidget, ThemedWidget):
    """Desenho de uma tela vazia: um ícone grande, ou três perfis de exemplo com as luzes deles."""

    CARDS = (("#22D3EE", "#9577F7"), ("#FF5D5D", "#FFB020"), ("#4DFFA6", "#22D3EE"))

    def __init__(self, icon: str = "") -> None:
        super().__init__()
        self.icon = icon
        self.setFixedSize(*((92, 92) if icon else (408, 80)))

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        if self.icon:
            g.drawPixmap(4, 4, icon_pixmap(self.icon, p.accent, 84, 1.0))
            g.end()
            return
        for i, (a, b) in enumerate(self.CARDS):
            r = QRectF(1 + i * 139, 1, 128, 78)
            g.setPen(QPen(QColor(p.line), 1))
            g.setBrush(QColor(p.raised))
            g.drawRoundedRect(r, 12, 12)
            light = QLinearGradient(r.left() + 9, 0, r.right() - 9, 0)
            light.setColorAt(0, QColor(a))
            light.setColorAt(1, QColor(b))
            g.setPen(Qt.NoPen)
            g.setBrush(light)
            g.drawRoundedRect(r.adjusted(9, 9, -9, -34), 7, 7)
            g.setBrush(QColor(p.line))
            g.drawRoundedRect(QRectF(r.left() + 9, r.bottom() - 17, 70, 6), 3, 3)
        g.end()


def empty_state(drawing: QWidget, title: str, text: str, buttons: list[QWidget] = (),
                checks: list[str] = (), height: int = 420) -> QFrame:
    """Tela sem conteúdo: diz o que falta e já traz o botão para resolver."""
    box, lay = section()
    box.setMinimumHeight(height)
    lay.setSpacing(8)
    lay.addStretch()
    lay.addWidget(drawing, 0, Qt.AlignHCenter)
    lay.addSpacing(10)
    head = label(title, "devTitle")
    head.setAlignment(Qt.AlignHCenter)
    lay.addWidget(head)
    body = label(text, "muted", wrap=True)
    body.setAlignment(Qt.AlignHCenter)
    lay.addWidget(body)
    if checks:
        lay.addSpacing(6)
        lay.addWidget(label("<br>".join(f"✓&nbsp;&nbsp;{c}" for c in checks), "muted"), 0, Qt.AlignHCenter)
    if buttons:
        lay.addSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(9)
        row.addStretch()
        for b in buttons:
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
    lay.addStretch()
    return box


def confirm(parent: QWidget, title: str, text: str, ok: str) -> bool:
    from .dialogs import ask
    return ask(parent, title, text, ok)


class _ClickCard(QFrame):
    """Card inteiro clicável (a chave e outros controles dentro dele continuam funcionando)."""

    def __init__(self, on_click) -> None:
        super().__init__()
        self._on_click = on_click

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self._on_click()
        super().mouseReleaseEvent(ev)


def _zone_leds(z) -> int:
    if not (z.matrix and (z.labels or z.keys)):
        return z.led_count
    # tecla com nome mas sem rótulo curto (a barra de espaço do Ucal) também é um LED
    return sum(1 for i in range(z.led_count)
               if (z.labels[i] if i < len(z.labels) else "") or (z.keys[i] if i < len(z.keys) else ""))


def led_count(d: Device) -> int:
    return sum(_zone_leds(z) for z in d.zones)


# ======================================================== Todos os dispositivos
class AllPage(QWidget):
    """Um efeito para todos os dispositivos marcados, de uma vez.

    À esquerda os efeitos e os controles; à direita a prévia da mesa, as cores e quem segue o efeito.
    """

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        outer.addWidget(page_scroll(content))
        lay = QVBoxLayout(content)
        lay.setContentsMargins(28, 10, 22, 22)
        lay.setSpacing(14)

        self.empty, el = section("Nenhum dispositivo encontrado")
        self.empty_text = label("", "muted", wrap=True)
        el.addWidget(self.empty_text)
        retry = button("Procurar de novo", "primary")
        retry.clicked.connect(lambda: win.scan(rescan=True))
        el.addWidget(retry, 0, Qt.AlignLeft)
        lay.addWidget(self.empty)

        self.lighting, outer_lay = section()
        outer_lay.setContentsMargins(20, 18, 20, 18)
        self.columns = QGridLayout()
        self.columns.setHorizontalSpacing(18)
        self.columns.setVerticalSpacing(16)
        outer_lay.addLayout(self.columns)
        lay.addWidget(self.lighting)
        lay.addStretch()

        g = win.manager.config.global_settings
        self.editor = LightingEditor(win, settings_target(g), self._changed, studio=True)

        # -- esquerda: abas, efeitos e controles
        self.left = QWidget()
        self.left.setObjectName("clear")
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)
        self.tabs = SegmentedTabs([("fx", "Efeitos", "pulse"), ("custom", "Personalizado", "settings"),
                                   ("dyn", "Dinâmico", "sparkles")], "fx")
        self.tabs.changed.connect(self._tab)
        left.addWidget(self.tabs, 0, Qt.AlignLeft)
        self.fx_title = label("Efeito de iluminação", "h2")
        left.addWidget(self.fx_title)
        left.addWidget(self.editor.chips)
        self.dynamic = EffectTiles([(f"fx:{fx.id}", fx.name) for fx in canvas_fx.EFFECTS], 5)
        self.editor.add_gallery(self.dynamic)
        left.addWidget(self.dynamic)
        self.custom_box = QWidget()
        self.custom_box.setObjectName("clear")
        cb = QVBoxLayout(self.custom_box)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(10)
        cb.addWidget(label("Monte o seu: posicione os aparelhos no Canvas para o efeito atravessar a mesa, use um "
                           "vídeo ou GIF, ou pinte tecla por tecla.", "muted", wrap=True))
        canvas = button("Abrir o Canvas", "primary")
        canvas.clicked.connect(lambda: win.go("canvas"))
        cb.addWidget(canvas, 0, Qt.AlignLeft)
        self.paint_buttons = QVBoxLayout()
        cb.addLayout(self.paint_buttons)
        left.addWidget(self.custom_box)
        left.addWidget(self.editor.sliders)
        left.addWidget(self.editor.note)
        left.addStretch()

        # -- direita: prévia, cores e sincronização
        self.right = QWidget()
        self.right.setObjectName("clear")
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        self.preview = SyncPreview(lambda: not win.reduce_motion)
        right.addWidget(self.preview)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        colors, cl = section("Cores", icon="drop")
        cl.addWidget(self.editor.colors_box)
        cl.addWidget(self.editor.pad)
        cl.addWidget(self.editor.no_colors)
        cl.addStretch()
        bottom.addWidget(colors, 1)

        side = QVBoxLayout()
        side.setSpacing(10)
        sync, sl = section("Quem segue o efeito", icon="link")
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        sl.addLayout(self.rows)
        sl.addStretch()
        side.addWidget(sync, 1)
        reset = button("Restaurar padrões")
        reset.setToolTip("Cor fixa padrão, brilho e velocidade em 100%")
        reset.clicked.connect(self._reset)
        self.reset_btn = reset
        side.addWidget(reset)
        holder = QWidget()
        holder.setObjectName("clear")
        holder.setLayout(side)
        side.setContentsMargins(0, 0, 0, 0)
        holder.setFixedWidth(300)
        bottom.addWidget(holder)
        right.addLayout(bottom)
        right.addStretch()

        self.columns.addWidget(self.left, 0, 0)
        self.columns.addWidget(self.right, 0, 1)
        self.columns.setColumnStretch(1, 1)
        self._narrow = None
        self._built: tuple = ()
        self._tab("fx")

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        narrow = self.width() < 1180  # janela menor: a prévia e as cores descem para baixo dos efeitos
        if narrow == self._narrow:
            return
        self._narrow = narrow
        self.columns.removeWidget(self.right)
        self.columns.addWidget(self.right, 1 if narrow else 0, 0 if narrow else 1)
        self.columns.setColumnStretch(0, 1 if narrow else 0)
        self.columns.setColumnStretch(1, 0 if narrow else 1)
        self.left.setMaximumWidth(16777215 if narrow else 600)
        self.left.setMinimumWidth(0 if narrow else 540)

    def _tab(self, key: str) -> None:
        self.tabs.set_value(key)
        self.fx_title.setVisible(key != "custom")
        self.fx_title.setText("Efeito de iluminação" if key == "fx" else "Efeitos que atravessam a mesa")
        self.editor.chips.setVisible(key == "fx")
        self.dynamic.setVisible(key == "dyn")
        self.custom_box.setVisible(key == "custom")

    def _reset(self) -> None:
        base = DeviceSettings()
        g = self.win.manager.config.global_settings
        g.mode, g.colors, g.speed, g.brightness = "sw:static", list(base.colors), base.speed, base.brightness
        self.win.apply_to_all(True)
        self.refresh()

    def _include(self, d, on: bool) -> None:
        if on and getattr(d, "static_only", False) and not self.win.set_ucal_live(d, True):
            QTimer.singleShot(0, self, self.rebuild)   # não ligou: a chave volta
            return
        self.win.set_included(d.id, on)
        if on and getattr(d, "kind", "") == "ucal":    # entra já com o efeito dos outros
            self.win.follow_all(d)
        self._summary()

    def _memory_state(self) -> tuple:
        return tuple((d.id, getattr(d, "static_only", False)) for d in self.win.devices)

    def rebuild(self) -> None:
        win = self.win
        self._built = self._memory_state()
        clear_layout(self.rows)
        clear_layout(self.paint_buttons)
        for d in win.devices:
            name = win.device_name(d)
            row = QWidget()
            row.setObjectName("clear")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            text = ElidedLabel(name)
            text.setObjectName("field")
            s = win.manager.settings(d)
            state = ("Com o software do fabricante" if getattr(s, "released", False)
                     else mode_info(d, s.mode)["name"])
            text.setToolTip(f"{name}: {state}")
            rl.addWidget(text, 1)
            off = norm_mode(s.mode) == "sw:off"
            pw = button("", "icon", tip="Ligar este dispositivo" if off else "Desligar só este dispositivo", size=30,
                        icon=make_icon("power", win.palette.error if off else win.palette.text, 16))
            pw.setAccessibleName(f"Ligar ou desligar {name}")
            pw.clicked.connect(lambda _=False, d=d: win.toggle_device_power(d))
            rl.addWidget(pw)
            memory = getattr(d, "static_only", False)  # Ucal fora do modo ao vivo: não segue "Todos"
            sw = ToggleSwitch("", d.id not in win.prefs.all_excluded and not memory)
            sw.setAccessibleName(f"Incluir {name} no efeito de todos")
            sw.setToolTip("Ligar o modo ao vivo do teclado e seguir o efeito de todos" if memory
                          else "Segue o efeito de todos")
            if memory:
                pw.setEnabled(False)
                pw.setToolTip("Guarda a luz na memória do teclado: ajuste na página dele")
            sw.toggled.connect(lambda on, d=d: self._include(d, on))
            win.theme_widget(sw)
            rl.addWidget(sw)
            self.rows.addWidget(row)
            if any(z.matrix and z.labels for z in d.zones):
                paint = button(f"Pintar as teclas do {name}")
                paint.clicked.connect(lambda _=False, d=d: win.go(f"dev:{d.id}"))
                self.paint_buttons.addWidget(paint, 0, Qt.AlignLeft)
        self.refresh()

    def refresh(self, source=None) -> None:
        win = self.win
        has = bool(win.devices)
        self.empty.setVisible(not has)
        self.empty_text.setText("Procurando dispositivos…" if win.scanning else (
            f"A detecção de dispositivos não está disponível: {win.manager.openrgb_error}." if win.manager.openrgb_error else
            "Feche o Razer Synapse, o software da Nollie e outros programas de RGB (eles disputam o USB) e procure de novo."))
        self.lighting.setVisible(has)
        if source is not self.editor:
            self.editor.refresh()
        self._summary()

    def _summary(self) -> None:
        g = self.win.manager.config.global_settings
        info = mode_info(None, g.mode)
        name = info["name"]
        if info["effect"] == "canvas":
            fx = canvas_fx.BY_ID.get(self.win.manager.canvas.source)
            name = fx.name if fx else name
        self.preview.set_info(name, len(self.win.included_devices()))

    def _changed(self, final: bool) -> None:
        self.win.apply_to_all(final)
        self._summary()

    def tick(self) -> None:
        if self._built != self._memory_state():   # o modo ao vivo do teclado ligou ou desligou
            self.rebuild()
        cols: list = []
        for d in self.win.included_devices():
            frame = self.win.frames.get(d.id)
            if frame:
                cols += [c for zi in sorted(frame) for c in frame[zi]][:48]
        self.preview.set_colors(cols)


# ================================================================== Dispositivo
def fan_type_combo(leds: int, name: str, chosen) -> QComboBox:
    """Tipo de fan de uma porta da Commander Core XT; ``chosen`` recebe os LEDs do tipo escolhido pela pessoa."""
    box = QComboBox()
    for n, text in commander_xt.FAN_TYPES:
        box.addItem(text, n)
    box.setCurrentIndex(box.findData(commander_xt.port_size(leds)) if leds >= 0 else -1)
    box.setAccessibleName(name)
    box.setToolTip("O mesmo que escolher a série da ventoinha no iCUE. Fan comum com adaptador: LL; se não acender, "
                   "tente 8 LEDs, HD ou QL")
    box.activated.connect(lambda i: chosen(box.itemData(i)))
    return box


class ZoneRow(QFrame):
    """Uma saída do dispositivo (ex.: canal da Nollie): nome, tipo, LEDs, efeito próprio."""

    MIME = "application/x-syntra-zone"

    def _start_drag(self, _ev) -> None:
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QDrag
        md = QMimeData()
        md.setData(self.MIME, f"{self.device.id}|{self.zi}".encode())
        drag = QDrag(self)
        drag.setMimeData(md)
        drag.setPixmap(self.grab().scaledToWidth(min(self.width(), 480)))
        drag.exec(Qt.DropAction.MoveAction)

    def _src(self, ev):
        if not ev.mimeData().hasFormat(self.MIME):
            return None
        dev, zi = bytes(ev.mimeData().data(self.MIME)).decode().rsplit("|", 1)
        return int(zi) if dev == self.device.id else None

    def dragEnterEvent(self, ev) -> None:  # noqa: N802
        if self._src(ev) is not None:
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:  # noqa: N802
        src = self._src(ev)
        if src is None or src == self.zi:
            return
        ev.acceptProposedAction()
        QTimer.singleShot(0, lambda: self.win.move_zone(self.device, src, self.zi))

    def __init__(self, page: "DevicePage", zi: int, first: bool, card: outputs.OutputCard | None = None) -> None:
        """``card``: a saída aparece como cartão e esta linha é só o painel de ajustes dela."""
        super().__init__()
        self.card = card
        self.setObjectName("row")
        self.setProperty("first", first)
        self.page = page
        self.win = win = page.win
        self.device = d = page.device
        self.zi = zi
        zone = d.zones[zi]
        meta = win.prefs.zone_meta(d.id, zi)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        if card is None and hasattr(d, "move_zone") and len(d.zones) > 1:  # alça para arrastar a saída
            grip = label("⠿", "channel")
            grip.setToolTip("Arraste para mudar a ordem")
            grip.setCursor(Qt.CursorShape.OpenHandCursor)
            grip.mousePressEvent = self._start_drag
            top.addWidget(grip)
            self.setAcceptDrops(True)
        num = label(card.number if card else str(zi + 1), "channel")
        num.setFixedWidth(18)
        num.setToolTip(f"Saída {zi + 1} ({zone.name})")
        top.addWidget(num)
        self.kind = button("", "icon", tip="Tipo da saída", size=34)
        self.kind.setIconSize(QSize(20, 20))
        menu = QMenu(self.kind)
        for key, text in ZONE_KINDS:
            menu.addAction(QIcon(icon_pixmap(key, win.palette.text, 18)), text, lambda k=key: self._set_kind(k))
        self.kind.setMenu(menu)
        self.kind.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0; }")
        top.addWidget(self.kind)
        self.name = QLineEdit(meta.get("name", ""))
        self.name.setObjectName("inline")
        self.name.setPlaceholderText(page.output_name(zi) if card else zone.name)
        self.name.setAccessibleName(f"Nome da saída {zi + 1}")
        self.name.setToolTip("Dê um nome para esta saída (ex.: Bomba do water cooler)")
        self.name.editingFinished.connect(self._rename)
        top.addWidget(self.name, 1)
        resizable = {z: (lo, hi) for z, lo, hi in d.resizable_zones()}
        self.spin = None
        if zi in resizable and commander_xt.is_xt(d.name) and zone.name != commander_xt.HEADER:
            top.addWidget(fan_type_combo(zone.led_count, f"Tipo de fan da saída {zi + 1}",
                                         lambda n: n != d.zones[zi].led_count and win.resize_zones(d, {zi: n})))
        elif zi in resizable:
            lo, hi = resizable[zi]
            self.spin = Stepper(lo, hi, zone.led_count, "LEDs", f"Quantidade de LEDs da saída {zi + 1}")
            self.spin.setToolTip(f"Quantos LEDs estão ligados nesta saída ({lo} a {hi})")
            self._resize_timer = QTimer(self, singleShot=True, interval=700)
            self._resize_timer.timeout.connect(self._resize)
            self.spin.valueChanged.connect(lambda *_: self._resize_timer.start())
            top.addWidget(self.spin)
        else:
            top.addWidget(label(f"{zone.led_count} LEDs", "value"))
        if hasattr(d, "move_zone") and len(d.zones) > 1:  # trocar a ordem: a saída 1 passa a ser a peça certa
            for text, delta, tip in ((("◀", -1, "Trocar com a da esquerda"), ("▶", 1, "Trocar com a da direita")) if card else
                                     (("↑", -1, "Subir esta saída"), ("↓", 1, "Descer esta saída"))):
                mv = button(text, "square", tip=tip)
                mv.setFixedSize(30, 30)
                to = zi + delta
                mv.setAccessibleName(tip)
                mv.setEnabled(outputs.can_move(d, zi, to))
                mv.clicked.connect(lambda _=False, to=to: win.move_zone(d, zi, to))
                top.addWidget(mv)
        blink = button("", "icon", tip="Piscar só esta saída", size=34, icon=make_icon("light", win.palette.text, 18))
        blink.setAccessibleName(f"Piscar a saída {zi + 1}")
        blink.clicked.connect(lambda: win.identify(d, zi))
        top.addWidget(blink)
        self.power = button("", "icon", tip="Desligar só esta saída", size=34)
        self.power.setCheckable(True)
        self.power.setAccessibleName(f"Desligar a saída {zi + 1}")
        self.power.clicked.connect(self._toggle_power)
        top.addWidget(self.power)
        self.own = ToggleSwitch("Efeito próprio", str(zi) in (win.manager.settings(d).zones or {}))
        self.own.toggled.connect(self._toggle_own)
        win.theme_widget(self.own)
        top.addWidget(self.own)
        lay.addLayout(top)
        self.bar = LightBar(14)
        win.theme_widget(self.bar)
        bl = QHBoxLayout()
        bl.setContentsMargins(28, 0, 0, 0)
        bl.addWidget(self.bar)
        lay.addLayout(bl)
        if card is not None:  # a luz já está no cartão
            self.bar.hide()
            lay.setContentsMargins(0, 0, 0, 0)
        self.editor_box = None
        self._update_kind()
        self._build_editor()
        self._sync_power()

    def _update_kind(self) -> None:
        meta = self.win.prefs.zone_meta(self.device.id, self.zi)
        kind = (outputs.card_kind(self.device, self.zi, meta, meta.get("name") or self.page.output_name(self.zi))
                if self.card is not None else meta.get("kind") or "strip")
        self.kind.setIcon(make_icon(kind, self.win.palette.text, 20))
        self.kind.setToolTip(f"Tipo: {dict(ZONE_KINDS).get(kind, 'Outro')} (clique para mudar)")

    def _set_kind(self, kind: str) -> None:
        self.win.prefs.set_zone(self.device.id, self.zi, kind=kind)
        self.win.save_prefs()
        self._update_kind()
        self._update_card()

    def _rename(self) -> None:
        self.win.prefs.set_zone(self.device.id, self.zi, name=self.name.text().strip())
        self.win.save_prefs()
        self._update_card()
        self._update_kind()
        self.win.canvas_page.refresh()

    def _update_card(self) -> None:
        """Nome, situação e desenho do cartão desta saída."""
        if self.card is None:
            return
        d, zi = self.device, self.zi
        n = d.zones[zi].led_count
        meta = self.win.prefs.zone_meta(d.id, zi)
        if not n:
            state = "Nada ligado"
        elif self._is_off():
            state = "Desligada"
        elif self.own.isChecked():
            state = "Efeito próprio"
        elif commander_xt.is_xt(d.name) and zi:
            state = dict(commander_xt.FAN_TYPES).get(n, f"{n} LEDs").split(" (")[0]
        else:
            state = f"{n} LED{'s' if n != 1 else ''}"
        name = meta.get("name") or self.page.output_name(zi)
        self.card.set_info(name, state, outputs.card_kind(d, zi, meta, name), not n or self._is_off())

    def _resize(self) -> None:
        if self.spin.value() != self.device.zones[self.zi].led_count:
            self.win.resize_zones(self.device, {self.zi: self.spin.value()})

    def _zones(self) -> dict:
        s = self.win.manager.settings(self.device)
        if s.zones is None:
            s.zones = {}
        return s.zones

    def _is_off(self) -> bool:
        z = (self.win.manager.settings(self.device).zones or {}).get(str(self.zi))
        return bool(z) and norm_mode(z.get("mode")) == "sw:off"

    def _sync_power(self) -> None:
        off = self._is_off()
        self.power.setChecked(off)
        self.power.setIcon(make_icon("power", self.win.palette.error if off else self.win.palette.text, 18))
        self.power.setToolTip("Ligar esta saída de novo" if off else "Desligar só esta saída")

    def _toggle_power(self) -> None:
        """Apaga só esta saída (um pente, uma fan); clicar de novo volta a seguir o dispositivo."""
        zones = self._zones()
        if self._is_off():
            zones.pop(str(self.zi), None)
        else:
            s = self.win.manager.settings(self.device)
            zones[str(self.zi)] = {"mode": "sw:off", "colors": list(s.colors[:2]), "speed": s.speed,
                                   "brightness": s.brightness}
        self.own.blockSignals(True)
        self.own.setChecked(str(self.zi) in zones)
        self.own.blockSignals(False)
        self._sync_power()
        self._build_editor()
        self.win.request_apply([self.device], f"zone:{self.device.id}", final=True, quiet=True)

    def _toggle_own(self, on: bool) -> None:
        s = self.win.manager.settings(self.device)
        zones = self._zones()
        if on:
            base = s.mode if not mode_info(self.device, s.mode)["hw"] else "sw:static"
            zones[str(self.zi)] = {"mode": norm_mode(base), "colors": list(s.colors[:2]), "speed": s.speed,
                                   "brightness": s.brightness}
        else:
            zones.pop(str(self.zi), None)
        self._build_editor()
        self.win.request_apply([self.device], f"zone:{self.device.id}", final=True, quiet=True)

    def _build_editor(self) -> None:
        self._update_card()
        if self.editor_box is not None:
            self.editor_box.hide()
            self.editor_box.deleteLater()
            self.editor_box = None
        hw_device = mode_info(self.device, self.win.manager.settings(self.device).mode)["hw"]
        self.own.setEnabled(not hw_device)
        self.own.setToolTip("Para usar efeito por saída, escolha um efeito do app no dispositivo (não um modo do dispositivo)."
                            if hw_device else "Esta saída deixa de seguir o dispositivo e ganha cor e efeito próprios.")
        if not self.own.isChecked() or hw_device:
            return
        z = self._zones().setdefault(str(self.zi), {})

        def get():
            s = self.win.manager.settings(self.device)
            return {"mode": z.get("mode", "sw:static"), "colors": list(z.get("colors") or s.colors),
                    "speed": z.get("speed", s.speed), "brightness": z.get("brightness", s.brightness), "direction": 1}

        def put(changes):
            z.update({k: v for k, v in changes.items() if k != "direction"})

        box = QFrame()
        box.setObjectName("zoneEditor")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(16, 14, 16, 14)
        ed = LightingEditor(self.win, Target(get, put),
                            lambda final: self.win.request_apply([self.device], f"zone:{self.device.id}:{self.zi}", final, quiet=True))
        bl.addWidget(ed)
        self.win.theme_widget(box)
        self.layout().addWidget(box)
        self.editor_box = box


class DeviceArt(QWidget, ThemedWidget):
    """A foto (ou o desenho aceso) do aparelho no alto da página dele."""

    def __init__(self, icon, photo) -> None:
        super().__init__()
        self.icon, self.photo = icon, photo
        self.colors: list = []
        self.setFixedSize(210, 118)

    def set_colors(self, colors: list) -> None:
        if colors != self.colors:
            self.colors = colors
            if self.photo() is None:  # a foto não muda com a luz
                self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        img = self.photo()
        if img is None:
            art.draw_device(g, area, self.icon(), self.colors)
        else:
            art.draw_photo(g, area, img, self.colors)
        g.end()


class DevicePage(QWidget):
    def __init__(self, win: "MainWindow", device: Device) -> None:
        super().__init__()
        self.win = win
        self.device = d = device
        self.badge = IconBadge(win.device_icon(d), 34)
        self.icon_btn = button("", "icon", tip="Trocar o ícone", size=34)
        self.icon_btn.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0; }")
        ib = QHBoxLayout(self.icon_btn)
        ib.setContentsMargins(0, 0, 0, 0)
        ib.addWidget(self.badge)
        self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
        menu = QMenu(self.icon_btn)
        for key, text in DEVICE_ICONS:
            menu.addAction(QIcon(icon_pixmap(key, win.palette.text, 18)), text, lambda k=key: self._set_icon(k))
        menu.addSeparator()
        menu.addAction("Usar o ícone automático", lambda: self._set_icon(None))
        self.icon_btn.setMenu(menu)
        self.title = QLineEdit(win.device_name(d))
        self.title.setCursorPosition(0)  # nome comprido aparece do começo
        self.title.setObjectName("title")
        self.title.setPlaceholderText(win.factory_name(d))
        self.title.setAccessibleName("Nome do dispositivo")
        self.title.setToolTip("Clique para renomear; apague o nome para voltar ao original")
        self.title.editingFinished.connect(self._rename)
        self.title.textChanged.connect(self._fit_title)
        n = led_count(d)
        self.sub = ((f"{win.factory_name(d)}, " if win.device_name(d) != win.factory_name(d) else "")
                    + f"{n} LED{'s' if n != 1 else ''}" + (f" em {len(d.zones)} saídas" if len(d.zones) > 1 else ""))
        name = QWidget()
        name.setObjectName("clear")
        name_row = QHBoxLayout(name)
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(8)
        name_row.addWidget(self.icon_btn)
        name_row.addWidget(self.title)
        # o Syntra Studio pode soltar o dispositivo para o software do fabricante
        self.control = ToggleSwitch("Controlar pelo Syntra", not win.manager.settings(d).released)
        self.control.setToolTip("Desligado: o Syntra Studio para de enviar cores e o software do fabricante assume")
        self.control.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.control.toggled.connect(self._toggle_control)
        ident = button("Identificar", None, tip="Pisca o dispositivo em branco por 3 segundos para você achá-lo")
        ident.setIcon(make_icon("light", win.palette.text, 16))
        ident.setEnabled(not getattr(d, "static_only", False))
        if getattr(d, "static_only", False):
            ident.setToolTip("Este teclado grava na memória interna; use o botão Gravar na memória.")
        ident.clicked.connect(lambda: win.identify(d))
        photo = button("Trocar foto", None, tip="Escolher a foto deste aparelho")
        photo.clicked.connect(lambda: photo_menu(win, d.id, photo, photo.mapToGlobal(QPoint(0, photo.height() + 4))))
        self.state = state_pill("Luz ligada", "ok")
        self.state.setToolTip(getattr(getattr(d, "ctrl", None), "location", ""))
        hero = QWidget()
        hero.setObjectName("clear")
        hv = QVBoxLayout(hero)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(8)
        hv.addWidget(DeviceHead(name, self.state, [self.control, ident, photo]))
        self.bar = LightBar(8)
        hv.addWidget(self.bar)

        page, lay = page_base(hero)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.err = label("", "error", wrap=True)
        lay.addWidget(self.err)
        self.released_note = label("O Syntra Studio não está mandando nada para este dispositivo: ele fica com o software "
                                   "do fabricante (ex.: Razer Synapse, software da placa de vídeo). Ligue de novo para retomar.",
                                   "muted", wrap=True)
        lay.addWidget(self.released_note)

        # Iluminação: efeitos à esquerda; cores e controles à direita
        has_matrix = bool(d.zones and d.zones[0].matrix)
        self.editor = LightingEditor(win, settings_target(win.manager.settings(d)), self._changed, d,
                                     allow_hw=True, allow_custom=has_matrix, loose=True)
        self.main = QWidget()
        self.main.setObjectName("clear")
        self.columns = QGridLayout(self.main)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(16)
        effects, fl = section("Efeito", icon="sparkles")
        fl.addWidget(self.editor.chips)
        if self.editor.hw is not None:
            line = QFrame()
            line.setObjectName("line")
            fl.addWidget(line)
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(label("Modo do próprio aparelho", "field"))
            row.addWidget(self.editor.hw, 1)
            fl.addLayout(row)
            fl.addWidget(self.editor.hw_note)
        fl.addWidget(self.editor.note)
        fl.addStretch()
        self.side = QWidget()
        self.side.setObjectName("clear")
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(16)
        colors, cl = section("Cores", icon="drop")
        cl.addWidget(self.editor.colors_box)
        cl.addWidget(self.editor.pad)
        if self.editor.palette_box is not None:
            cl.addWidget(self.editor.palette_box)
        cl.addWidget(self.editor.no_colors)
        cl.addStretch()
        side.addWidget(colors, 1)
        side.addWidget(self.editor.sliders)
        left = QWidget()
        left.setObjectName("clear")
        stack = QVBoxLayout(left)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(16)
        stack.addWidget(effects, 1)
        self.is_mouse = getattr(d, "type_name", "") == "Mouse"
        # várias saídas (pentes, fans, placa-mãe): cartões no alto e os ajustes só da saída escolhida
        self.cards: list[outputs.OutputCard] = []
        self.use_cards = len(d.zones) > 1 and not has_matrix and not self.is_mouse
        self.calibration = None
        if not getattr(d, "static_only", False):  # o Ucal grava na memória interna: sem correção ao vivo
            from .calibration_box import CalibrationBox

            if self.is_mouse:   # mouse: linha só com o resumo, depois de cores e controles
                self.calibration = CalibrationBox(win, d, collapsed=True)
            elif self.use_cards:
                stack.addWidget(CalibrationBox(win, d, collapsed=True))
            else:
                stack.addWidget(CalibrationBox(win, d))
        self.columns.addWidget(left, 0, 0)
        self.columns.addWidget(self.side, 0, 1)
        self._narrow = None
        # mouse: foto à esquerda e abas Luz | Ponteiro e rolagem (os ajustes do Windows), tudo numa tela só
        self.mouse_card = None
        self.mouse_tabs = None
        self.pointer_box = None
        self._arrange(False)
        if self.is_mouse:
            self._mouse_layout(lay)
        else:
            lay.addWidget(self.main)
        self._controlled: list[QWidget] = [self.bar, self.main]
        if self.mouse_card is not None:   # a luz ao vivo já está no logo do cartão
            self._controlled.remove(self.bar)
        self._ucal_edit_sections = [effects, colors, self.editor.sliders] if getattr(d, "kind", "") == "ucal" else []

        self.layers_box = None
        if has_matrix and not getattr(d, "static_only", False):  # efeito personalizado: efeito + camadas
            from .layers_box import LayersBox

            ls, ll = section("Efeito personalizado", "Combine o efeito com camadas por cima, como no Razer Chroma "
                                                     "Studio: ex.: Arco-íris + a tecla acende em branco ao apertar.")
            self.layers_box = LayersBox(win, d, self._changed)
            ll.addWidget(self.layers_box)
            lay.addWidget(ls)
            self._controlled.append(ls)

        self.keys = None
        if has_matrix:
            ks, kl = section("Teclas", "Escolha o efeito Pintar teclas e clique ou arraste sobre as teclas para pintá-las com a cor principal.")
            self.keys = KeyMap(d.zones[0])
            self.keys.setAccessibleName("Mapa de teclas")
            self.keys.painted.connect(self._paint)
            win.theme_widget(self.keys)
            kl.addWidget(self.keys)
            tools = QHBoxLayout()
            self.fill = button("Pintar todas")
            self.fill.clicked.connect(self._fill)
            self.clear_btn = button("Apagar todas", "quiet")
            self.clear_btn.clicked.connect(self._clear)
            tools.addWidget(self.fill)
            tools.addWidget(self.clear_btn)
            tools.addStretch()
            kl.addLayout(tools)
            lay.addWidget(ks)
            self._controlled.append(ks)
            if getattr(d, "kind", "") == "ucal":
                self._ucal_edit_sections.append(ks)

        self.zone_rows: list[ZoneRow] = []
        empty = [d.zones[zi].name for zi, _lo, _hi in d.resizable_zones() if zi < len(d.zones) and not d.zones[zi].led_count]
        if commander_xt.is_xt(d.name):  # porta vazia ali é normal: a pessoa escolhe "Nada ligado"
            empty = []
        if self.use_cards and led_count(d):  # o cartão da saída vazia já diz "Nada ligado"
            empty = []
        if empty:  # a cor não chega a lugar nenhum até a pessoa informar os LEDs
            warn = label(f"⚠ {len(empty)} saída(s) com 0 LEDs ({', '.join(empty[:4])}{'…' if len(empty) > 4 else ''}). "
                         "Este dispositivo não informa sozinho quantos LEDs há em cada saída: preencha o número de LEDs "
                         "em Saídas, logo abaixo, senão a luz não muda.", "error", wrap=True)
            lay.insertWidget(lay.indexOf(self.main), warn)
        if self.use_cards:
            zs = self._outputs_section()
            lay.insertWidget(lay.indexOf(self.main), zs)
            self._controlled.append(zs)
            self._controlled.remove(self.bar)  # a luz ao vivo já está nos cartões
            self.bar.hide()
        elif len(d.zones) > 1 or d.resizable_zones():
            zs, zl = section("Saídas", "Dê nome e tipo a cada saída (fan, bomba, fita…). Cada uma pode seguir o dispositivo ou ter efeito próprio.")
            for zi in range(len(d.zones)):
                if d.zones[zi].matrix and has_matrix and zi == 0:
                    continue
                r = ZoneRow(self, zi, first=not self.zone_rows)
                self.zone_rows.append(r)
                zl.addWidget(r)
            lay.addWidget(zs)
            self._controlled.append(zs)
        self.memory = None
        if memory_box.available(d):  # luz guardada no próprio aparelho (RAM, placa-mãe)
            self.memory = memory_box.MemoryBox(win, d)
            lay.addWidget(self.memory)
            self._controlled.append(self.memory)
        self.ucal = None
        if getattr(d, "kind", "") == "ucal":  # Redragon Ucal Pro direto por USB: calibração tecla -> LED
            from .ucal_page import UcalCalibration
            from .ucal_macros_page import UcalMacroPanel

            self.ucal = UcalCalibration(win, d, editable_sections=self._ucal_edit_sections,
                                         on_store=self._store_ucal_memory, on_read=self._read_ucal_memory)
            # Personalização, macros e calibração ficam no próprio painel do teclado.
            lay.insertWidget(lay.indexOf(self.main), self.ucal.memory_box)
            self.ucal_macros = UcalMacroPanel(win, d)
            lay.addWidget(self.ucal_macros.box)
            lay.addWidget(self.ucal.report_box)
            lay.addWidget(self.ucal.calibration_box)
            self._controlled.extend([
                self.ucal.memory_box, self.ucal_macros.box, self.ucal.calibration_box
            ])
        if getattr(d, "kind", "") == "icue":  # fans que não acendem: teste guiado com relatório
            dsec, dl = section("Diagnóstico", "As fans não acendem ou acendem errado? O teste acende de jeitos "
                                              "diferentes, pergunta o que você viu e cria um relatório para enviar.")
            diag = button("Testar as fans", "primary")

            def open_diag():
                from .icue_diag_dialog import IcueDiagDialog

                IcueDiagDialog(win, d).exec()
            diag.clicked.connect(open_diag)
            dl.addWidget(diag, 0, Qt.AlignLeft)
            lay.addWidget(dsec)
        if has_matrix:  # teclado: auto clique (o mesmo de todos os teclados; vale para o Windows inteiro)
            from .keyboard_boxes import AutoClickBox

            lay.addWidget(AutoClickBox(win))
        lay.addStretch()
        self._hw = mode_info(d, win.manager.settings(d).mode)["hw"]
        if self.ucal is not None:
            win.ucal_sync.attach(d)  # perfil/Todos podem ter mexido nas configurações: isso também é rascunho
            self.sync_changed(False)
        self.refresh()

    def output_name(self, zi: int) -> str:
        from .device_photos import board_name

        return outputs.output_name(self.device, zi, board_name())

    def _outputs_section(self) -> QFrame:
        d, win = self.device, self.win
        xt, ram = commander_xt.is_xt(d.name), d.type_name == "Memória RAM"
        every = None
        if xt:
            ports = list(range(1, len(d.zones)))
            counts = {d.zones[i].led_count for i in ports}
            every = QWidget()
            every.setObjectName("clear")
            line = QHBoxLayout(every)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(10)
            line.addWidget(label("Tipo em todas", "field"))
            box = fan_type_combo(counts.pop() if len(counts) == 1 else -1, "Tipo das fans em todas as portas",
                                 lambda n: win.resize_zones(d, {i: n for i in ports}))
            box.setPlaceholderText("Vários tipos")
            line.addWidget(box)
        title = "Pentes" if ram else "Fans" if xt else "Saídas"
        hint = ("Clique para ajustar só um. Arraste um sobre o outro para trocar os dois de lugar."
                if hasattr(d, "move_zone") else "Clique para ajustar só uma.")
        frame, lay = section(title, hint, every, icon="ram" if ram else "fan" if xt else "motherboard")
        order = [*range(1, len(d.zones)), 0] if xt else list(range(len(d.zones)))
        for k, zi in enumerate(order):
            card = outputs.OutputCard(d, zi, "" if xt and zi == 0 else str(k + 1))
            card.swapped.connect(lambda i, j: QTimer.singleShot(0, lambda: win.move_zone(d, i, j)))
            card.clicked.connect(lambda _=False, zi=zi: self.pick_output(zi))
            self.cards.append(card)
        lay.addWidget(outputs.OutputGrid(self.cards))
        panel = QFrame()
        panel.setObjectName("zoneEditor")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(16, 10, 16, 10)
        by_zone = {c.zi: c for c in self.cards}
        for zi in range(len(d.zones)):
            row = ZoneRow(self, zi, True, card=by_zone[zi])
            self.zone_rows.append(row)
            pl.addWidget(row)
        lay.addWidget(panel)
        self.pick_output(win.picked_output.get(d.id, order[0]))
        return frame

    def pick_output(self, zi: int) -> None:
        if not 0 <= zi < len(self.zone_rows):
            zi = self.cards[0].zi
        self.win.picked_output[self.device.id] = zi
        for row in self.zone_rows:
            row.setVisible(row.zi == zi)
        for card in self.cards:
            card.setChecked(card.zi == zi)

    def _mouse_layout(self, lay: QVBoxLayout) -> None:
        """Mouse: cartão com a foto (contorno nos botões, luz no logo) e abas Luz | Ponteiro e rolagem."""
        from .. import winmouse
        from . import mouse_card

        spec = mouse_card.spec_for(self.device)
        if spec is not None:
            self.mouse_card = mouse_card.MouseCard(spec)
            self.mouse_frame, mv = section("Seu mouse")
            mv.addWidget(self.mouse_card)
            self.mouse_frame.setFixedWidth(400)
            self.bar.hide()  # a luz já está no cartão
        right = QWidget()
        right.setObjectName("clear")
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(12)
        rv.addWidget(self.main)
        if self.calibration is not None:
            rv.addWidget(self.calibration)
        if winmouse.supported():
            box, bl = section("Ponteiro e rolagem", "Os mesmos ajustes do Painel de Controle do Windows; valem para "
                                                    "todos os mouses e o Windows guarda sozinho.")
            self.pointer_box = mouse_card.WinMouseBox()
            bl.addWidget(self.pointer_box)
            self.pointer_section = box
            rv.addWidget(box)
            rv.addStretch()
            self.mouse_tabs = SegmentedTabs([("light", "Luz", "sparkles"), ("mouse", "Ponteiro e rolagem", "mouse")], "light")
            self.mouse_tabs.changed.connect(self.show_mouse_tab)
            lay.addWidget(self.mouse_tabs, 0, Qt.AlignLeft)
            self.show_mouse_tab("light")
        body = QHBoxLayout()
        body.setSpacing(16)
        if self.mouse_card is not None:
            body.addWidget(self.mouse_frame, 0, Qt.AlignTop)
        body.addWidget(right, 1)
        lay.addLayout(body)

    def show_mouse_tab(self, key: str) -> None:
        if self.mouse_tabs is not None:
            self.mouse_tabs.set_value(key)
        light = key == "light" and not self.win.manager.settings(self.device).released
        self.main.setVisible(light)
        if self.calibration is not None:
            self.calibration.setVisible(light)
        self.pointer_section.setVisible(key != "light")

    def _arrange(self, narrow: bool) -> None:
        """Janela estreita: cores e controles descem para baixo dos efeitos."""
        if narrow == self._narrow:
            return
        self._narrow = narrow
        self.columns.removeWidget(self.side)
        self.columns.addWidget(self.side, 1 if narrow else 0, 0 if narrow else 1)
        self.columns.setColumnStretch(0, 1)
        self.side.setMinimumWidth(0 if narrow else 400)
        self.side.setMaximumWidth(16777215 if narrow else 440)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._arrange(self.width() < (1400 if self.mouse_card is not None else 1100))

    def _store_ucal_memory(self) -> None:
        """Grava o rascunho uma única vez (botão explícito); o controlador lê de volta e confere antes de dar sucesso."""
        self.win.ucal_sync.save(self.device)

    def _read_ucal_memory(self) -> None:
        """Lê a memória do teclado (só leitura). Com rascunho não gravado, pergunta antes de descartá-lo."""
        sync = self.win.ucal_sync
        rec = sync.record(self.device)
        discard = rec.edited
        if rec.edited and (rec.drafts or sync.differs(self.device)) and not confirm(
                self, "Ler do teclado",
                "Há alterações que ainda não foram gravadas. Ler o teclado descarta esse rascunho e mostra o que "
                "está gravado nele.", "Descartar e ler"):
            return
        sync.read(self.device, "botão Ler do teclado", discard=discard)

    def sync_changed(self, values: bool = False) -> None:
        """O estado de sincronização do teclado mudou. ``values``: as configurações foram trocadas pelo teclado
        ou por uma troca de efeito (o editor precisa redesenhar)."""
        if self.ucal is None:
            return
        sync = self.win.ucal_sync
        if values:
            self.editor.refresh()
            self._paint_state()
        self.ucal.set_sync(sync.info(self.device))
        self.editor.set_palette_note(sync.palette_note(self.device))

    def _set_icon(self, icon: str | None) -> None:
        self.win.prefs.set_device(self.device.id, icon=icon)
        self.win.save_prefs()
        self.badge.set_icon(self.win.device_icon(self.device))
        self.win.device_meta_changed()

    def _fit_title(self) -> None:
        """O campo do nome fica do tamanho do texto, com o estado logo ao lado."""
        self.title.ensurePolished()
        width = self.title.fontMetrics().horizontalAdvance(self.title.text() or self.device.name) + 26
        self.title.setFixedWidth(max(140, min(430, width)))

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._fit_title()

    def _paint_pill(self, released: bool) -> None:
        if released:
            text, tone = "Com o programa do fabricante", "warn"
        elif self.ucal is not None:
            text, tone = "Muda só ao gravar no teclado", "info"
        else:
            off = norm_mode(self.win.manager.settings(self.device).mode) == "fx:off"
            text, tone = ("Luz apagada", "") if off else ("Luz ligada", "ok")
        self.state.setText(f"{text} · {self.sub}")
        if self.state.property("tone") != tone:
            self.state.setProperty("tone", tone)
            repolish(self.state)

    def _rename(self) -> None:
        name = self.title.text().strip()
        if not name:
            self.title.setText(self.win.factory_name(self.device))
        self.title.setCursorPosition(0)
        self.win.prefs.set_device(self.device.id, name=None if name in ("", self.win.factory_name(self.device)) else name)
        self.win.save_prefs()
        self.win.device_meta_changed()

    def _changed(self, final: bool) -> None:
        if getattr(self.device, "kind", "") == "ucal" and self.device.static_only:
            self.win._save_timer.start()
            self.win.ucal_sync.edited(self.device)  # só rascunho: troca de efeito traz os valores dele do teclado
        else:
            self.win.request_apply([self.device], f"dev:{self.device.id}", final, quiet=True)
        hw = mode_info(self.device, self.win.manager.settings(self.device).mode)["hw"]
        if hw != self._hw:  # saídas com efeito próprio só valem com efeito do app
            self._hw = hw
            for r in self.zone_rows:
                r._build_editor()
        self._paint_state()

    def _paint_state(self) -> None:
        if self.keys is None:
            return
        s = self.win.manager.settings(self.device)
        on = mode_info(self.device, s.mode)["effect"] == "custom"
        self.keys.paint_enabled = on
        self.keys.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.fill.setVisible(on)
        self.clear_btn.setVisible(on)

    def _custom(self) -> list[str]:
        s = self.win.manager.settings(self.device)
        n = self.device.zones[0].led_count
        if len(s.custom) < n:
            s.custom = s.custom + ["#000000"] * (n - len(s.custom))
        return s.custom

    def _paint(self, led: int) -> None:
        s = self.win.manager.settings(self.device)
        custom = self._custom()
        if custom[led] != s.colors[0]:
            custom[led] = s.colors[0]
            if getattr(self.device, "kind", "") == "ucal" and self.device.static_only:
                self.win._save_timer.start()
                self.win.ucal_sync.edited(self.device)
            else:
                self.win.request_apply([self.device], f"paint:{self.device.id}", final=False, quiet=True)

    def _fill(self) -> None:
        s = self.win.manager.settings(self.device)
        s.custom = [s.colors[0]] * len(self._custom())
        if getattr(self.device, "kind", "") == "ucal" and self.device.static_only:
            self.win._save_timer.start()
            self.win.ucal_sync.edited(self.device)
        else:
            self.win.request_apply([self.device], f"paint:{self.device.id}", final=True, quiet=True)

    def _clear(self) -> None:
        self.win.manager.settings(self.device).custom = ["#000000"] * len(self._custom())
        if getattr(self.device, "kind", "") == "ucal" and self.device.static_only:
            self.win._save_timer.start()
            self.win.ucal_sync.edited(self.device)
        else:
            self.win.request_apply([self.device], f"paint:{self.device.id}", final=True, quiet=True)

    def _toggle_control(self, on: bool) -> None:
        self.win.manager.settings(self.device).released = not on
        self.win.request_apply([self.device], f"ctl:{self.device.id}", True,
                               "Syntra Studio controlando de novo" if on else "Dispositivo liberado para o software do fabricante")
        self.refresh()
        self.win.device_meta_changed()

    def refresh(self, source=None) -> None:
        released = self.win.manager.settings(self.device).released
        self.released_note.setVisible(released)
        self._paint_pill(released)
        for w in self._controlled:
            w.setVisible(not released)
        if self.mouse_tabs is not None:
            self.show_mouse_tab(self.mouse_tabs.value)   # na aba do ponteiro só a caixa do Windows aparece
        elif self.is_mouse and self.calibration is not None:
            self.calibration.setVisible(not released)
        err = self.win.device_errors.get(self.device.id)
        self.err.setText(f"Não foi possível aplicar: {err}" if err else "")
        self.err.setVisible(bool(err))
        if source is not self.editor:
            self.editor.refresh()
        self._paint_state()

    def tick(self) -> None:
        frame = self.win.frames.get(self.device.id)
        if not frame:
            return
        colors = [c for zi in sorted(frame) for c in frame[zi]]
        self.bar.set_colors(colors)
        if self.mouse_card is not None:
            self.mouse_card.set_colors(colors if len(colors) <= 4 else
                                       [colors[round(i * (len(colors) - 1) / 3)] for i in range(4)])
        if self.keys is not None:
            self.keys.colors = frame.get(0, [])
            self.keys.update()
        for r in self.zone_rows:
            (r.card or r.bar).set_colors(frame.get(r.zi, []))


# =================================================================== Perfis
class ProfilesPage(QWidget):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        save = self.save_btn = button("Salvar perfil atual", "primary")
        save.clicked.connect(win.create_profile)
        page, lay = page_base(label("Perfis", "h1"),
                              "Luzes guardadas para trocar com um clique.", [save])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.list, self.list_lay = section("Seus perfis", icon="profiles", tone="accent")
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        self.list_lay.addLayout(self.rows)
        lay.addWidget(self.list)
        first = button("Salvar perfil atual", "primary")
        first.clicked.connect(win.create_profile)
        adjust = button("Ajustar as luzes antes")
        adjust.clicked.connect(lambda: win.go("devices"))
        self.empty = empty_state(EmptyArt(), "Guarde as luzes de agora",
                                 "O perfil salva o efeito e as cores de cada aparelho. Depois é só trocar pelo menu do topo.",
                                 [first, adjust])
        lay.addWidget(self.empty)
        lay.addStretch()

    def rebuild(self) -> None:
        win = self.win
        clear_layout(self.rows)
        present = {d.id for d in win.devices}
        for i, p in enumerate(win.profiles.profiles):
            row = QFrame()
            row.setObjectName("row")
            row.setProperty("first", i == 0)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 12, 0, 12)
            rl.setSpacing(14)
            from ..color import RGB
            bar = LightBar(28)
            bar.setFixedWidth(64)
            bar.set_colors([RGB.from_hex(c) for c in (p.colors() or ["#000000"])])
            win.theme_widget(bar)
            rl.addWidget(bar)
            col = QVBoxLayout()
            col.setSpacing(2)
            name = ElidedLabel(p.name)
            name.setStyleSheet("font-weight: 600;")
            col.addWidget(name)
            missing = [sd.name for k, sd in p.devices.items() if k not in present] if not win.scanning else []
            when = time.strftime("%d/%m/%Y", time.localtime(p.updated or p.created))
            n = len(p.devices)
            info = f"{n} dispositivo{'s' if n != 1 else ''}, salvo em {when}"
            col.addWidget(label(info, "small"))
            if missing:
                w = label(f"Ausente agora: {', '.join(missing)} (será pulado)", "warn")
                w.setWordWrap(True)
                col.addWidget(w)
            rl.addLayout(col, 1)
            if win.current_profile == p.id:
                rl.addWidget(label("Em uso (modificado)" if win.profile_dirty else "Em uso", "value"))
                if win.profile_dirty:
                    upd = button("Atualizar", tip="Grava as luzes atuais dentro deste perfil")
                    upd.clicked.connect(win.update_current_profile)
                    rl.addWidget(upd)
            apply = button("Restaurar" if win.current_profile == p.id and win.profile_dirty else "Aplicar")
            apply.clicked.connect(lambda _=False, p=p: win.apply_profile(p))
            rl.addWidget(apply)
            more = button("", "icon", tip="Mais ações", icon=make_icon("more", win.palette.text))
            more.setAccessibleName(f"Mais ações do perfil {p.name}")
            more.setStyleSheet("QPushButton::menu-indicator { image: none; width: 0; }")
            m = QMenu(more)
            m.addAction("Renomear", lambda p=p: self._rename(p))
            m.addAction("Duplicar", lambda p=p: self._duplicate(p))
            m.addAction("Substituir pelo estado atual", lambda p=p: self._overwrite(p))
            m.addSeparator()
            m.addAction("Excluir", lambda p=p: self._delete(p))
            more.setMenu(m)
            rl.addWidget(more)
            self.rows.addWidget(row)
        has = bool(win.profiles.profiles)
        self.list.setVisible(has)
        self.empty.setVisible(not has)
        self.save_btn.setVisible(has)  # vazio, o botão já está no meio da tela

    def _rename(self, p: Profile) -> None:
        name = NameDialog.ask(self, "Renomear perfil", "Novo nome do perfil", p.name, "Renomear")
        if name:
            self.win.profiles.rename(p.id, name)
            self.win.profiles_changed(f"Perfil renomeado para {self.win.profiles.get(p.id).name}")

    def _duplicate(self, p: Profile) -> None:
        c = self.win.profiles.duplicate(p.id)
        if c:
            self.win.profiles_changed(f"Perfil duplicado: {c.name}")

    def _overwrite(self, p: Profile) -> None:
        if confirm(self, "Substituir perfil", f"Substituir {p.name} pelas luzes atuais?", "Substituir"):
            self.win.profiles.overwrite(p.id, self.win.manager)
            if self.win.current_profile == p.id:
                self.win.current_profile = p.id  # deixa de estar "modificado"
            self.win.profiles_changed(f"Perfil {p.name} substituído")

    def _delete(self, p: Profile) -> None:
        if confirm(self, "Excluir perfil", f"Excluir o perfil {p.name}? Não dá para desfazer.", "Excluir"):
            self.win.profiles.delete(p.id)
            if self.win.current_profile == p.id:
                self.win.current_profile = None
            self.win.profiles_changed(f"Perfil {p.name} excluído")

    def refresh(self, source=None) -> None:
        pass

    def tick(self) -> None:
        pass


# ================================================================== Ajustes
class _Bridge(QObject):
    """Leva o resultado de uma thread de volta para a interface."""

    done = Signal(object)


class _Emblem(QWidget):
    """O emblema do programa, no cartão Sobre."""

    def __init__(self, size: int = 52) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self.pix = QPixmap(str(Path(__file__).resolve().parent.parent / "assets" / "emblem.png"))

    def paintEvent(self, _ev) -> None:  # noqa: N802
        if self.pix.isNull():
            return
        g = QPainter(self)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        g.drawPixmap(self.rect(), self.pix)
        g.end()


class _AutostartSwitch(ToggleSwitch):
    """Chave "Iniciar com o Windows" com a mesma interface do grupo de opções (``set_value``)."""

    changed = Signal(str)

    def __init__(self, mode: str) -> None:
        super().__init__("", mode != "off")
        self.setAccessibleName("Iniciar com o Windows")
        self.toggled.connect(lambda on: self.changed.emit("admin" if on else "off"))

    def set_value(self, mode: str) -> None:
        self.blockSignals(True)
        self.setChecked(mode != "off")
        self.blockSignals(False)
        self.update()


def _card(title: str, icon: str) -> tuple[QFrame, QVBoxLayout]:
    """Painel dos Ajustes: ícone, título, risco e as linhas."""
    f, lay = section()
    lay.setContentsMargins(22, 12, 22, 14)
    lay.setSpacing(8)
    head = QHBoxLayout()
    head.setSpacing(12)
    head.addWidget(HeaderIcon(icon, 24, "accent"), 0, Qt.AlignVCenter)
    head.addWidget(label(title, "h2"), 1)
    lay.addLayout(head)
    lay.addWidget(hline())
    f.rows = 0
    return f, lay


def _setting(card: QFrame, lay: QVBoxLayout, title: str, hint: str = "", control: QWidget | None = None) -> None:
    """Uma linha: nome e explicação à esquerda, o controle à direita."""
    if card.rows:
        lay.addWidget(hline())
    card.rows += 1
    row = QHBoxLayout()
    row.setSpacing(16)
    col = QVBoxLayout()
    col.setSpacing(1)
    col.addWidget(label(title, "rowTitle"))
    if hint:
        col.addWidget(label(hint, "small", wrap=True))
    row.addLayout(col, 1)
    if control is not None:
        row.addWidget(control, 0, Qt.AlignVCenter)
    lay.addLayout(row)


def _buttons(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(10)
    for w in widgets:
        row.addWidget(w)
    row.addStretch()
    return row


class _Columns(QWidget):
    """Duas colunas de cartões; em tela estreita viram uma só."""

    def __init__(self, left: list[QWidget], right: list[QWidget] = ()) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(16)
        self.left, self.right = list(left), list(right)
        self.wide: bool | None = None
        self._place(True)

    def _place(self, wide: bool) -> None:
        if wide == self.wide:
            return
        self.wide = wide
        # removeWidget (e não takeAt) destrói o item antigo: senão o item novo nunca é avisado de que o cartão
        # mudou de altura e a grade continua usando a medida velha
        for card in self.left + self.right:
            self.grid.removeWidget(card)
        if wide and self.right:
            for row in range(max(len(self.left), len(self.right))):
                for col, cards in enumerate((self.left, self.right)):
                    if row < len(cards):
                        self.grid.addWidget(cards[row], row, col)
        else:
            order = [w for pair in zip(self.left, self.right) for w in pair]
            n = len(order) // 2
            for row, w in enumerate(order + self.left[n:] + self.right[n:]):
                self.grid.addWidget(w, row, 0)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1 if wide and self.right else 0)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        self._place(ev.size().width() >= 940)
        super().resizeEvent(ev)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(360, self.grid.minimumSize().height())


class SettingsPage(QWidget):
    TABS = (("general", "Geral", "gear"), ("look", "Aparência", "palette"), ("devices", "Dispositivos", "monitor"),
            ("integrations", "Integrações", "puzzle"), ("updates", "Atualizações", "cycle"))

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        cfg = win.manager.config
        page, lay = page_base(label("Ajustes", "h1"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.tabs = SegmentedTabs(list(self.TABS), "general")
        self.tabs.changed.connect(self.show_tab)
        lay.addWidget(self.tabs, 0, Qt.AlignLeft)
        self.panels: dict[str, QWidget] = {}

        def panel(key: str, left: list[QWidget], right: list[QWidget] = ()) -> None:
            self.panels[key] = _Columns(left, right)
            lay.addWidget(self.panels[key])

        # ------------------------------------------------------------ Geral
        start, sl = _card("Inicialização", "power")
        if autostart.supported():  # só no programa instalado, que sempre pede administrador
            self.autostart = _AutostartSwitch(autostart.mode())
            self.autostart.changed.connect(win.set_autostart_mode)
            _setting(start, sl, "Iniciar com o Windows",
                     "Abre sozinho na bandeja ao ligar o PC, como administrador (para RAM, placa-mãe e fans).",
                     self.autostart)
        sl.addStretch()

        power, pl = _card("Bateria", "bolt")
        pl.addWidget(label("Controles, mouse e fone sem fio: o nível aparece no Início e na bandeja. Avisar quando "
                           "chegar em:", "small", wrap=True))
        self.battery_low = ChipGroup([("0", "Não avisar"), ("10", "10%"), ("15", "15%"), ("20", "20%"), ("30", "30%")],
                                     str(win.prefs.battery_low))
        self.battery_low.changed.connect(win.set_battery_low)
        pl.addWidget(self.battery_low)
        pl.addStretch()

        keys, kl = _card("Atalhos e controle", "keyboard")
        self.overlay_key = label("", "keycap")
        _setting(keys, kl, "Alternar o Overlay", "Mostra ou oculta o overlay durante o jogo.", self.overlay_key)
        _setting(keys, kl, "Procurar dispositivos", "Busca de novo os aparelhos ligados ao PC.",
                 label("F5", "keycap"))
        _setting(keys, kl, "Voltar", "Fecha os detalhes de um jogo.", label("Esc", "keycap"))
        kl.addStretch()

        logs_card, gl = _card("Logs e diagnósticos", "doc")
        gl.addWidget(label("O registro do que o Syntra fez ajuda a descobrir por que um aparelho não respondeu.",
                           "small", wrap=True))
        logs = button("Abrir pasta de logs")
        logs.clicked.connect(win.open_log_folder)
        gl.addLayout(_buttons(logs))
        gl.addStretch()

        about, al = _card("Sobre", "info")
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(_Emblem())
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label("Syntra Studio", "h2"))
        col.addWidget(label(f"Versão {__version__}", "small"))
        top.addLayout(col, 1)
        al.addLayout(top)
        al.addWidget(hline())
        al.addWidget(label("Software livre, GPL-2.0 ou posterior. Usa o núcleo do OpenRGB e o LibreHardwareMonitor.",
                           "small", wrap=True))
        notes = button("Notas da versão", "quiet")
        notes.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(updater.RELEASES_PAGE)))
        site = button("Código no GitHub", "quiet")
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{updater.REPO}")))
        al.addLayout(_buttons(notes, site))
        al.addStretch()
        panel("general", [start, power, logs_card] if autostart.supported() else [power, logs_card], [keys, about])

        # ------------------------------------------------------------ Aparência
        theme_card, tl = _card("Tema", "palette")
        self.theme = ChipGroup([("syntra", "SYNTRA"), ("black", "DARK"), ("light", "LIGHT")], win.prefs.theme)
        self.theme.changed.connect(win.set_theme_choice)
        tl.addWidget(label("O sol/lua da barra de cima troca entre diurno e noturno.", "small", wrap=True))
        tl.addWidget(self.theme)
        tl.addStretch()
        motion_card, ml = _card("Animações", "sparkles")
        self.motion = ToggleSwitch("", win.reduce_motion)
        self.motion.setAccessibleName("Reduzir animações da interface")
        self.motion.toggled.connect(win.set_reduce_motion)
        _setting(motion_card, ml, "Reduzir animações", "Prévias atualizam menos vezes e sem transições.", self.motion)
        ml.addStretch()
        panel("look", [theme_card], [motion_card])

        # ------------------------------------------------------------ Dispositivos
        found, sl = _card("Dispositivos", "monitor")
        sl.addWidget(label("O Syntra Studio reconhece seus dispositivos sozinho: não é preciso instalar nenhum outro "
                           "programa.", "small", wrap=True))
        self.status = label("", None)
        sl.addWidget(self.status)
        self.round5_usb_status = label("", "small", wrap=True)
        sl.addWidget(self.round5_usb_status)
        self.rescan = button("Procurar dispositivos")
        self.rescan.clicked.connect(lambda: win.scan(rescan=True))
        actions = [self.rescan]
        if elevation.supported() and not elevation.is_admin():
            admin = button("Reabrir como administrador")
            admin.setToolTip("Memória RAM e alguns componentes da placa-mãe só aparecem como administrador (e com o driver PawnIO)")
            admin.clicked.connect(win.relaunch_as_admin)
            actions.append(admin)
        sl.addLayout(_buttons(*actions))
        sl.addStretch()

        usb, sl = _card("Algum aparelho não apareceu?", "search")
        sl.addWidget(label("Busque todos os aparelhos USB do computador para ver quais o Syntra Studio controla. Os sem "
                           "suporte vêm com o ID (VID:PID): copie a lista para pedir.", "small", wrap=True))
        self.usb_btn = button("Buscar todos os aparelhos USB")
        self.usb_btn.clicked.connect(self._scan_usb)
        self.usb_copy = button("Copiar lista", "quiet")
        self.usb_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._usb_text) or
                                      win.toast("Lista copiada"))
        self.usb_copy.setVisible(False)
        sl.addLayout(_buttons(self.usb_btn, self.usb_copy))
        self.usb_list = label("", "small", wrap=True)
        self.usb_list.setTextFormat(Qt.RichText)
        self.usb_list.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sl.addWidget(self.usb_list)
        sl.addStretch()
        self._usb_text = ""
        self._usb_bridge = _Bridge()
        self._usb_bridge.done.connect(self._usb_done)

        hw, hl = _card("Hardware do PC", "monitor")
        hl.addWidget(label("Mostra o que o Windows informa: SSD/HD, cada pente de memória (com o kit a que pertence), "
                           "mouse e fone. Só leitura: nada é gravado nos aparelhos.", "small", wrap=True))
        self.hw_btn = button("Identificar hardware")
        self.hw_btn.clicked.connect(self._scan_hardware)
        self.hw_copy = button("Copiar lista", "quiet")
        self.hw_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._hw_text) or win.toast("Lista copiada"))
        self.hw_copy.setVisible(False)
        hl.addLayout(_buttons(self.hw_btn, self.hw_copy))
        self.hw_list = label("", "small", wrap=True)
        self.hw_list.setTextFormat(Qt.RichText)
        self.hw_list.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hl.addWidget(self.hw_list)
        hl.addStretch()
        self._hw_text = ""
        self._hw_bridge = _Bridge()
        self._hw_bridge.done.connect(self._hw_done)
        panel("devices", [found], [usb, hw])

        # ------------------------------------------------------------ Integrações
        drv, sl = _card("Drivers e programas", "link")
        sl.addWidget(label("O que o Syntra usa por fora. Tudo gratuito, instalado pelo pacote oficial (winget).",
                           "small", wrap=True))
        self.drv_rows = {}
        for key, name, why in (("pawnio", "PawnIO", "RGB da memória RAM, partes da placa-mãe, fans e sensores"),
                               ("rtss", "RivaTuner", "overlay dentro de qualquer jogo, até em tela cheia exclusiva"),
                               ("vigembus", "ViGEmBus", "controle virtual da correção de drift (só com a correção "
                                                        "ligada)"),
                               ("hidhide", "HidHide", "esconde o controle real dos jogos quando a correção de "
                                                      "drift está ligada")):
            sl.addWidget(hline())
            row = QHBoxLayout()
            row.setSpacing(16)
            col = QVBoxLayout()
            col.setSpacing(1)
            st = label("", None)
            col.addWidget(st)
            col.addWidget(label(why[0].upper() + why[1:] + ".", "small", wrap=True))
            row.addLayout(col, 1)
            b = button(f"Instalar o {name}", "primary")
            b.clicked.connect(lambda _=False, k=key: self._install_driver(k))
            row.addWidget(b)
            sl.addLayout(row)
            self.drv_rows[key] = (name, st, b)
        sl.addStretch()

        corsair, sl = _card("Corsair pelo iCUE", "puzzle")
        sl.addWidget(label("Desligado, o Syntra controla a Corsair (ex.: Commander Core XT) sozinho, sem o iCUE. "
                           "Ligue só se quiser que as cores passem pelo iCUE: aí ele precisa ficar aberto, com "
                           "\"Habilitar SDK\" ligado, e sem ele os aparelhos Corsair não aparecem.",
                           "small", wrap=True))
        self.icue = ToggleSwitch("", cfg.icue_enabled)
        self.icue.setAccessibleName("Controlar aparelhos Corsair pelo iCUE")
        self.icue.toggled.connect(self._icue_toggled)
        _setting(corsair, sl, "Controlar aparelhos Corsair pelo iCUE", "", self.icue)
        self.icue_state = label("", "small", wrap=True)
        sl.addWidget(self.icue_state)
        sl.addStretch()
        self._icue_bridge = _Bridge()
        self._icue_bridge.done.connect(self._icue_downloaded)
        self._icue_note()

        phone, sl = _card("Syntra Mobile", "link")
        sl.addWidget(MobileBox(win))
        sl.addStretch()
        panel("integrations", [phone, drv], [corsair])

        # ------------------------------------------------------------ Atualizações
        news, sl = _card("Atualizações", "cycle")
        sl.addWidget(label(f"Versão instalada: {__version__}", "rowTitle"))
        self.upd_state = label("", "muted", wrap=True)
        sl.addWidget(self.upd_state)
        self.upd_notes = label("", "small", wrap=True)
        self.upd_notes.setTextFormat(Qt.PlainText)
        sl.addWidget(self.upd_notes)
        self.upd_install = button("Instalar e reabrir", "primary")
        self.upd_install.clicked.connect(lambda: win.updates.release and win.updates.install(win.updates.release))
        chk = button("Procurar atualizações agora")
        chk.clicked.connect(lambda: win.updates.check(silent=False))
        sl.addLayout(_buttons(self.upd_install, chk))
        sl.addWidget(hline())
        upd = ToggleSwitch("", cfg.check_updates)
        upd.setAccessibleName("Procurar atualizações sozinho ao abrir")
        upd.toggled.connect(win.set_check_updates)
        _setting(news, sl, "Procurar atualizações ao abrir", "Avisa no sino quando sair uma versão nova.", upd)
        sl.addStretch()
        panel("updates", [news])

        lay.addStretch()
        self.show_tab("general")

    def show_tab(self, key: str) -> None:
        self.tabs.set_value(key)
        for name, w in self.panels.items():
            w.setVisible(name == key)

    def _sync(self) -> None:
        """O atalho do overlay pode mudar na tela dele."""
        key = self.win.overlay.cfg.get("hotkey") or ""
        self.overlay_key.setText(key.replace("+", " + "))

    def _install_driver(self, key: str) -> None:
        from .. import drivers, rtss

        name, _st, b = self.drv_rows[key]
        b.setEnabled(False)
        b.setText("Instalando…")
        fn = {"pawnio": drivers.install_pawnio, "rtss": rtss.install_with_winget,
              "vigembus": drivers.install_vigembus, "hidhide": drivers.install_hidhide}[key]

        def done(res, exc):
            ok, msg = res if exc is None else (False, str(exc))
            self.win.toast(msg if ok else f"Não deu para instalar o {name}: {msg}", "info" if ok else "error")
            b.setEnabled(True)
            b.setText(f"Instalar o {name}")
            if ok and key == "pawnio":
                self.win.driver_bar.hide()
                self.win.restart_bar.need_restart(msg)
            self._drivers_state()
        self.win.worker.submit(fn, done)

    def _drivers_state(self) -> None:
        from .. import drivers, rtss

        for key, ok in (("pawnio", drivers.pawnio_installed()), ("rtss", rtss.installed()),
                        ("vigembus", drivers.vigembus_installed()), ("hidhide", drivers.hidhide_installed())):
            name, st, b = self.drv_rows[key]
            st.setText(f"<b>{name}</b>&nbsp;&nbsp;" + ("<span style='color:#3fd47a'>● instalado</span>" if ok
                                                       else "<span style='color:#ffb020'>● não instalado</span>"))
            b.setVisible(not ok)

    def refresh(self, source=None) -> None:
        import time

        self._drivers_state()
        self._sync()
        rel = self.win.updates.release
        self.upd_install.setVisible(rel is not None)
        if rel is not None:
            self.upd_state.setText(f"Versão {rel.version} disponível.")
            notes = (rel.notes or "").strip()
            self.upd_notes.setText(notes[:600] + ("…" if len(notes) > 600 else ""))
            self.upd_install.setText("Instalar e reabrir" if self.win.updates.can_install(rel)
                                     else "Abrir página de download")
        else:
            when = self.win.last_update_check
            self.upd_state.setText("Você está na versão mais recente."
                                   + (f" Última verificação às {time.strftime('%H:%M', time.localtime(when))}."
                                      if when else ""))
            self.upd_notes.setText("")
        self.upd_notes.setVisible(bool(self.upd_notes.text()))
        _kind, text = self.win.openrgb_state()
        self.status.setText(text)
        round5 = self.win.round5.status()
        if round5.detected:
            self.round5_usb_status.setText(
                f"ROUND5: identificado em {round5.port} · {round5.model} · "
                f"{round5.width}×{round5.height} · firmware {round5.firmware}"
            )
        else:
            detail = f" · {round5.error}" if round5.error else ""
            self.round5_usb_status.setText(f"ROUND5: {round5.state}{detail}")
        self.rescan.setEnabled(not self.win.scanning)
        self.rescan.setText("Procurando…" if self.win.scanning else "Procurar dispositivos")
        if not self.icue_state.text().startswith(("Baixando", "Não foi")):
            self._icue_note()

    def rebuild(self) -> None:
        self.refresh()

    def tick(self) -> None:
        self._sync()

    def _icue_note(self, text: str | None = None) -> None:
        from ..devices import icue

        if text is None:
            if not self.win.manager.config.icue_enabled:
                text = ""
            elif not icue.available():
                text = "Falta baixar o iCUE SDK."
            else:
                n = sum(1 for d in self.win.devices if getattr(d, "kind", "") == "icue")
                text = (f"{n} aparelho(s) pelo iCUE." if n else
                        "Nenhum aparelho pelo iCUE ainda: abra o iCUE, ligue \"Habilitar SDK\" nas configurações "
                        "dele e clique em Procurar dispositivos.")
        self.icue_state.setText(text)
        self.icue_state.setVisible(bool(text))

    def _icue_toggled(self, on: bool) -> None:
        import threading

        from ..devices import icue

        self.win.manager.config.icue_enabled = on
        self.win._save_timer.start()
        if on and not icue.available():
            self._icue_note("Baixando o iCUE SDK oficial da Corsair…")

            def job():
                try:
                    icue.download()
                    self._icue_bridge.done.emit(None)
                except Exception as exc:
                    self._icue_bridge.done.emit(exc)

            threading.Thread(target=job, name="icue-sdk", daemon=True).start()
            return
        self.win.scan(rescan=True)
        self._icue_note()
        if not on:
            self.win.restart_bar.need_restart("Reinicie o Syntra para o OpenRGB voltar a controlar os aparelhos Corsair.")

    def _icue_downloaded(self, err) -> None:
        if err is not None:
            self._icue_note(f"Não foi possível baixar o iCUE SDK: {err}")
            return
        self.win.scan(rescan=True)
        self._icue_note()

    def _scan_usb(self) -> None:
        import threading

        from .. import usbscan

        self.usb_btn.setEnabled(False)
        self.usb_btn.setText("Buscando…")
        locs = [getattr(getattr(d, "ctrl", None), "location", "") or "" for d in self.win.devices]

        def job():
            try:
                self._usb_bridge.done.emit(usbscan.scan(locs))
            except Exception as exc:
                self._usb_bridge.done.emit(exc)

        threading.Thread(target=job, name="busca-usb", daemon=True).start()

    def _scan_hardware(self) -> None:
        import threading

        from .. import inventory

        self.hw_btn.setEnabled(False)
        self.hw_btn.setText("Lendo…")

        def job():
            try:
                self._hw_bridge.done.emit(inventory.query())
            except Exception as exc:
                self._hw_bridge.done.emit(exc)

        threading.Thread(target=job, name="inventario", daemon=True).start()

    def _hw_done(self, result) -> None:
        from html import escape

        from .. import inventory

        self.hw_btn.setEnabled(True)
        self.hw_btn.setText("Identificar de novo")
        if isinstance(result, Exception):
            self.hw_list.setText(f"Não foi possível ler o hardware: {escape(str(result))}")
            return
        self.hw_list.setText(self._hw_html(result))
        self._hw_text = inventory.as_text(result)
        self.hw_copy.setVisible(True)

    def _hw_html(self, inv) -> str:
        from html import escape

        muted = self.win.palette.muted

        def head(t: str) -> str:
            return f"<b>{t}</b>"

        def dim(t: str) -> str:
            return f"<span style='color:{muted}'>{escape(t)}</span>"

        rows = [head("Armazenamento")]
        for d in inv.disks:
            info = f"{d.kind or 'tipo ?'} · {d.size_gb} GB" + (f" · {d.health}" if d.health else "")
            rows.append(f"{escape(d.name)} {dim(info)}")
        if not inv.disks:
            rows.append(dim("Nenhum disco encontrado."))
        rows.append(head("Memória RAM"))
        for kit, sticks in inv.kits().items():
            for s in sticks:
                rows.append(f"{escape(kit)} · {escape(s.slot)}: {escape(s.maker or '?')} {escape(s.part or '')} "
                            + dim(f"{s.gb} GB" + (f" · {s.mhz} MHz" if s.mhz else "")
                                  + (f" · final {s.serial_tail}" if s.serial_tail else "")))
        if not inv.sticks:
            rows.append(dim("Nenhum pente encontrado."))
        rows.append(head("Mouse e fone"))
        rows += [f"{escape(p.name)} " + dim((f"[{p.ids}] " if p.ids else "") + p.note) for p in inv.peripherals] or [
            dim("Mouse e fone não reconhecidos (ligue-os e tente de novo).")]
        return "<br>".join(rows)

    def _usb_done(self, result) -> None:
        from html import escape

        from .. import usbscan

        self.usb_btn.setEnabled(True)
        self.usb_btn.setText("Buscar de novo")
        if isinstance(result, Exception):
            self.usb_list.setText(f"Não foi possível listar os aparelhos: {escape(str(result))}")
            return
        p = self.win.palette
        lines = [f"<span style='color:{p.ok if d['supported'] else p.warn}'>{'●' if d['supported'] else '○'}</span> "
                 f"{escape(d['name'])} <span style='color:{p.muted}'>[{d['vid']}:{d['pid']}]"
                 f"{' — reconhecido' if d['supported'] else ' — sem suporte'}</span>" for d in result]
        self.usb_list.setText("<br>".join(lines) or "Nenhum aparelho USB encontrado.")
        self._usb_text = usbscan.as_text(result)
        self.usb_copy.setVisible(bool(result))

