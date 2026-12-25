"""Syntra Studio — interface gráfica (PySide6), estilo futurista.

Camadas: ``Manager`` (OpenRGB embutido + efeitos) ← ``HardwareWorker`` (fila
fora da thread da interface) ← esta janela e as telas de ``pages.py``.
Preferências, personalização e perfis ficam em ``store.py``.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import faulthandler
import gc
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QDesktopServices, QFont, QIcon, QKeySequence, QLinearGradient,
                           QPainter, QPen, QPixmap, QShortcut)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QScrollArea, QHBoxLayout, QMainWindow, QMenu, QPushButton, QSizePolicy, QStackedWidget,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)

from . import dialogs
from .. import __version__, autostart, hotplug, perf
from ..config import config_dir
from ..devices.base import Device
from ..effects import EffectState
from ..manager import Manager
from . import glass, outputs
from . import theme as themes
from .editor import norm_mode, preview_frame, preview_time
from ..fans import FanService
from ..games import GameService
from ..isengard import IsengardService
from ..keyboard_service import KeyboardService
from ..keyboard_win import Keyboard
from ..round5 import Round5Service
from .canvas_page import CanvasFeed, CanvasPage
from .device_photos import DevicePhotos
from .fans_page import FansPage
from .isengard_page import IsengardPage
from .round5_page import Round5Page
from .games_page import GamesPage
from .pages import AllPage, DevicePage, NameDialog, ProfilesPage, SettingsPage
from .battery_watch import BatteryWatch
from .jbl_panel import JblKeeper
from .periph_page import KIND_ICON, PeriphPage
from .store import ProfileStore, UiPrefs
from .ucal_sync import UcalSync
from .update_ui import UpdateController
from .widgets import (
    DeviceTile, HudBackdrop,
    ThemedWidget, Throttle, TitleBar, Toast, button, default_icon, icon_pixmap, label,
    make_icon,
)
from .worker import HardwareWorker

log = logging.getLogger("syntra_studio")

ICON_PATH = Path(__file__).resolve().parent.parent / "assets" / "icon.png"
INSTANCE_KEY = "syntra-studio-single-instance"
QUIT_REQUEST = "quit.request"   # o instalador cria este arquivo em config_dir() (ver packaging/windows/installer.iss)


def take_quit_request() -> bool:
    """Há um pedido de saída? Consome o pedido. Vale entre níveis de privilégio, ao contrário de janela ou pipe."""
    try:
        (config_dir() / QUIT_REQUEST).unlink()
    except OSError:
        return False
    return True
SIDE_WIDE, SIDE_ICONS = 272, 68  # lateral normal e só com ícones
NARROW = 1000  # abaixo desta largura a lateral vira ícones
EDGE = 5  # borda para redimensionar a janela sem moldura


def app_icon() -> QIcon:
    if ICON_PATH.exists():
        return QIcon(str(ICON_PATH))
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    for i, hue in enumerate((0.0, 0.33, 0.66)):
        p.setBrush(QColor.fromHsvF(hue, 0.8, 1.0, 0.85))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(8 + i * 12, 14 + (i % 2) * 8, 28, 28))
    p.end()
    return QIcon(pm)


PREVIEW_MS = 40  # animação na tela com o Syntra em foco
PREVIEW_BACKGROUND_MS = 125  # com outra janela em foco ela segue, mais devagar


def trim_working_set() -> None:
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
    kernel.SetProcessWorkingSetSize(kernel.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)


class NavItem(QPushButton, ThemedWidget):
    """Item da lateral, todo pintado aqui (o stylesheet do Qt serrilha cantos com degradê).

    A tela aberta fica roxa e acesa; o RGB ON GAME é o item em destaque, com borda em degradê mesmo parado.
    """

    def __init__(self, key: str, text: str, icon: str) -> None:
        super().__init__()
        self.key = key
        self.icon_name = icon
        self.hero = key == "games"
        self.label_ = text
        self.setObjectName("navHero" if self.hero else "nav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(text)
        self.setFixedHeight(72 if self.hero else 62)
        self.compact = False  # janela estreita: só o ícone, com o nome na dica

    def set_compact(self, on: bool) -> None:
        self.compact = on
        self.setToolTip(self.label_ if on else "")
        self.update()

    def set_text(self, text: str) -> None:
        self.label_ = text
        self.setAccessibleName(text)
        self.update()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(*((2, 2, -2, -2) if self.compact else (6, 5, -6, -5)))
        on, hover = self.isChecked(), self.underMouse()
        if on:
            g.setBrush(glass.violet_fill(r))
            g.setPen(QPen(QColor(p.accent if p.flat else "#BE7BFF"), 1.6))
            g.drawRoundedRect(r, 14, 14)
        elif self.hero:
            fill = QLinearGradient(r.topLeft(), r.topRight())
            fill.setColorAt(0, glass.alpha(p.accent, .34 if hover else .22))
            fill.setColorAt(1, glass.alpha(p.amber, .52 if hover else .36))
            edge = QLinearGradient(r.topLeft(), r.topRight())
            edge.setColorAt(0, QColor(p.accent))
            edge.setColorAt(1, QColor(p.amber))
            g.setBrush(fill)
            g.setPen(QPen(QBrush(edge), 1.6))
            g.drawRoundedRect(r, 14, 14)
        elif hover:
            g.setBrush(QColor(p.raised) if p.flat else glass.alpha("#7A5CFF", .18))
            g.setPen(Qt.NoPen)
            g.drawRoundedRect(r, 14, 14)
        color = "#FFFFFF" if on else p.text
        size = 26 if self.hero else 24
        left = r.center().x() - size / 2 if self.compact else r.left() + 18
        g.drawPixmap(QPointF(left, r.center().y() - size / 2), icon_pixmap(self.icon_name, color, size, 1.7))
        if not self.compact:
            self._paint_label(g, r, color, on)
        if self.hasFocus() and not on:
            g.setBrush(Qt.NoBrush)
            g.setPen(QPen(QColor(p.accent), 1.5, Qt.DashLine))
            g.drawRoundedRect(r.adjusted(3, 3, -3, -3), 11, 11)
        g.end()

    def _paint_label(self, g: QPainter, r: QRectF, color: str, on: bool) -> None:
        f = QFont(self.font())
        f.setPixelSize(15 if self.hero else 16)
        f.setWeight(QFont.Bold if self.hero or on else QFont.DemiBold)
        if self.hero:
            f.setLetterSpacing(QFont.AbsoluteSpacing, .8)
        g.setFont(f)
        g.setPen(QColor(color))
        x = r.left() + 62
        g.drawText(QRectF(x, r.top(), r.right() - x - 6, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   g.fontMetrics().elidedText(self.label_, Qt.ElideRight, int(r.right() - x - 6)))


class SidebarPanel(QFrame, ThemedWidget):
    """A coluna da lateral: reta, separada do conteúdo por uma linha igual à do cabeçalho."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("sidebar")

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.fillRect(self.rect(), QColor(p.surface) if p.flat else QColor(30, 32, 88, 80))
        line = QColor(p.line) if p.flat else QColor(130, 140, 220, 90)
        g.fillRect(self.width() - 1, 0, 1, self.height(), line)
        g.end()


class WheelStrip(QScrollArea):
    """Faixa horizontal de aparelhos: a roda do mouse anda para os lados."""

    def wheelEvent(self, ev) -> None:  # noqa: N802
        bar = self.horizontalScrollBar()
        delta = ev.angleDelta().y() or ev.angleDelta().x()
        bar.setValue(bar.value() - delta)
        ev.accept()


# telas que pertencem a "Dispositivos" (aparelhos + iluminação num lugar só)
def device_family(key: str) -> bool:
    return key in ("all", "canvas", "isengard", "round5") or key.startswith(("dev:", "pad:", "periph:"))


class _PeriphBridge(QObject):
    """Leva o resultado da leitura do inventário (thread) de volta para a interface."""

    done = Signal(object)


class _KeyboardBridge(QObject):
    """Leva os avisos do ``KeyboardService`` (vêm de threads: atalho, auto clique) para a interface."""

    event = Signal(str, object)


class ConflictBar(QFrame):
    """Faixa no topo quando iCUE, Synapse e afins estão abertos (eles brigam pelo controle do RGB)."""

    _closed = Signal(str, bool, str)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self._closing = False
        self._closed.connect(self._closed_done)
        self.setObjectName("conflict")
        self.setFixedHeight(48)  # mora no cabeçalho: baixa e sem quebra de linha
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(16, 0, 8, 0)
        self.lay.setSpacing(10)
        self.text = label("", None)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # em janela estreita o texto é cortado
        self.lay.addWidget(self.text, 1)
        self.buttons: list[QPushButton] = []
        self.found: list = []
        self.hide()

    def _add(self, b: QPushButton) -> None:
        b.setFixedHeight(36)
        self.lay.addWidget(b)

    def need_restart(self, text: str) -> None:
        """Aviso com botão para reabrir o app (ex.: o OpenRGB precisa soltar os aparelhos Corsair)."""
        if self.found == "restart":
            return
        for b in self.buttons:
            b.deleteLater()
        self.buttons = []
        self.found = "restart"
        self.text.setText(f"⚠ {text}")
        b = button("Reiniciar o Syntra", "primary")
        b.clicked.connect(self.win.restart_app)
        self._add(b)
        self.buttons.append(b)
        self.show()

    def show_action(self, text: str, label: str, callback) -> None:
        """Aviso geral com um botão (ex.: instalar o driver PawnIO)."""
        for b in self.buttons:
            b.deleteLater()
        self.buttons = []
        self.found = "action"
        self.text.setText(f"⚠ {text}")
        b = button(label, "primary")
        b.clicked.connect(callback)
        self._add(b)
        self.buttons.append(b)
        later = button("Agora não", "quiet")
        later.clicked.connect(self.hide)
        self._add(later)
        self.buttons.append(later)
        self.show()

    def update_found(self, found: list) -> None:
        if [n for n, _ in found] == [n for n, _ in self.found]:
            return
        self.found = found
        for b in self.buttons:
            b.deleteLater()
        self.buttons = []
        if not found:
            self.hide()
            return
        names = ", ".join(n for n, _ in found)
        self.text.setText(f"⚠ {names} está aberto e pode estar controlando a luz dos seus dispositivos "
                          "no lugar do Syntra Studio.")
        self.text.setToolTip(self.text.text())
        for name, exes in found:
            b = button(f"Fechar {name}", "primary")
            b.clicked.connect(lambda _=False, n=name, e=exes: self._close(n, e))
            self._add(b)
            self.buttons.append(b)
        self.show()

    def _close(self, name: str, exes: list[str]) -> None:
        from .. import conflicts

        if self._closing:
            return
        self._closing = True
        self.win.toast(f"Fechando {name}…")
        # o botão NÃO é desabilitado: botão desabilitado repassa o clique à barra de título, que arrasta a janela
        for b in self.buttons:
            if b.text().startswith("Fechar"):
                b.setText("Fechando…")

        def work() -> None:  # thread própria: a fila do hardware pode estar ocupada e o fechamento confere por vários segundos
            try:
                res = conflicts.close(exes, name)
            except Exception as exc:  # noqa: BLE001
                res = (False, str(exc))
            self._closed.emit(name, bool(res[0]), res[1])

        threading.Thread(target=work, daemon=True, name="fechar-conflito").start()

    def _closed_done(self, name: str, ok: bool, msg: str) -> None:
        self._closing = False
        self.found = []  # força refazer os botões com o texto "Fechar X"
        self.win.toast(f"{name} fechado. Procurando os dispositivos de novo…" if ok else msg, "info" if ok else "error")
        if ok:
            self.win.scan(rescan=True)
        self.win._watch_conflicts(force=True)


class NotificationsPanel(QFrame):
    """Painel do sino: atualização disponível ou "tudo em dia"."""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win, Qt.Popup)
        self.setObjectName("popup")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(label("Notificações", "h2"))
        rel = win.updates.release
        if rel is None:
            lay.addWidget(label(f"Nenhuma novidade. Você está na versão {__version__}.", "muted", wrap=True))
            if win.last_update_check:
                lay.addWidget(label("Última verificação às " + time.strftime("%H:%M", time.localtime(win.last_update_check)), "small"))
            b = button("Procurar atualizações")
            b.clicked.connect(lambda: (self.close(), win.updates.check(silent=False)))
            lay.addWidget(b, 0, Qt.AlignLeft)
            return
        lay.addWidget(label(f"Versão {rel.version} disponível", None))
        lay.addWidget(label(f"Você tem a {__version__}.", "small"))
        notes = (rel.notes or "").strip()
        if notes:
            n = label(notes[:500] + ("…" if len(notes) > 500 else ""), "muted", wrap=True)
            n.setTextFormat(Qt.PlainText)
            lay.addWidget(n)
        row = QHBoxLayout()
        inst = button("Instalar e reabrir" if win.updates.can_install(rel) else "Abrir página de download", "primary")
        inst.clicked.connect(lambda: (self.close(), win.updates.install(rel)))
        skip = button("Pular esta versão", "quiet")
        skip.clicked.connect(lambda: (self.close(), win.updates.skip(rel)))
        row.addWidget(inst)
        row.addWidget(skip)
        row.addStretch()
        lay.addLayout(row)


class MainWindow(QMainWindow):
    def __init__(self, manager: Manager) -> None:
        super().__init__()
        self.manager = manager
        self.prefs = UiPrefs.load()
        self.photos = DevicePhotos(self.prefs)
        self._suspended = False
        self.profiles = ProfileStore()
        self.palette = themes.resolve(self.prefs.theme)
        self.devices: list[Device] = []
        self.frames: dict[str, dict] = {}
        self._states: dict[str, EffectState] = {}
        self.device_errors: dict[str, str] = {}
        active = self.prefs.active_profile
        self._current_profile: str | None = active if active and self.profiles.get(active) else None
        self.profile_dirty = bool(self._current_profile and self.prefs.profile_dirty)
        self.current = "home"
        self._last_device = "all"
        self.scanning = False
        self.last_update_check = 0.0
        self._rescan_again: bool | None = None
        self._quitting = False
        self._t0 = time.monotonic()
        self.worker = HardwareWorker(self)
        # estado de sincronização do Ucal Pro com a memória do teclado (a página do aparelho é recriada a cada visita)
        self.ucal_sync = UcalSync(self, notify=self._ucal_changed, rebuild=self._ucal_rebuild)
        self.throttle = Throttle(self, 70)

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setWindowTitle("Syntra Studio")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(900, 600)
        self.resize(1240, 820)

        self.root = HudBackdrop()
        self.root.setObjectName("root")
        self.root.setMouseTracking(True)
        self.root.installEventFilter(self)
        # a seta de redimensionar é herdada pelos filhos: enquanto ela aparece, confere se o mouse já saiu da borda
        self._edge_timer = QTimer(self, interval=60)
        self._edge_timer.timeout.connect(lambda: self._edge_cursor(QCursor.pos()))
        self.setCentralWidget(self.root)
        rl = QVBoxLayout(self.root)
        rl.setSpacing(0)
        self._apply_edges()
        self.titlebar = TitleBar(self)
        self.titlebar.profile_btn.clicked.connect(self._profile_menu)
        self.titlebar.theme_btn.clicked.connect(
            lambda: self.set_theme_choice({"syntra": "black", "black": "light"}.get(self.palette.name, "syntra")))
        self.titlebar.bell.clicked.connect(self._open_notifications)
        rl.addWidget(self.titlebar)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self._build_sidebar())
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.conflict_bar = ConflictBar(self)
        self.restart_bar = ConflictBar(self)
        self.driver_bar = ConflictBar(self)  # aviso geral: driver PawnIO faltando
        for bar in (self.conflict_bar, self.restart_bar, self.driver_bar):
            self.titlebar.notices.addWidget(bar)  # os avisos sobem para o cabeçalho
        self.device_header = self._build_device_header()
        right.addWidget(self.device_header)
        self.strip = self._build_strip()
        right.addWidget(self.strip)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        body.addLayout(right, 1)
        rl.addLayout(body, 1)
        self.toast_box = Toast(self.root)

        self.fans = FanService(manager.config)
        self.stall: perf.StallWatch | None = None  # vigia de travadas (ligado em main)
        self._page_stale = False  # a tela ficou sem atualizar com a janela escondida
        self.isengard = IsengardService(self.fans, manager.config)
        self.round5 = Round5Service(manager.config)
        self.kb_bridge = _KeyboardBridge(self)
        self.kb_tools = Keyboard()  # Tecla de Aderência e Num/Scroll/Caps Lock
        self.keyboard_service = KeyboardService(manager.config, on_event=self.kb_bridge.event.emit)  # macros e auto clique
        self.keyboard_service.start()
        from ..gamepads import GamepadService

        self.gamepads = GamepadService(lambda pid: self.prefs.devices.get(pid, {}).get("pad", {}))
        manager.gamepads = self.gamepads
        self._pad_version = -1
        self._pad_lights: frozenset[str] = frozenset()
        self.pad_page = None
        self.periph_page = None
        self.peripherals: list = []  # mouse e fone que o Windows lista (``inventory``)
        self._periph_busy = False
        self._periph_raw: list = []  # o que o Windows listou, antes de tirar os teclados que o Syntra já controla
        self._periph_at = 0.0
        self._periph_bridge = _PeriphBridge(self)
        self._periph_bridge.done.connect(self._periph_done)
        self.games = GameService(manager.config.games)
        manager.engine.game = self.games
        self.games.pad_input = lambda: {b for pad in self.gamepads.pads() for b in pad.state.buttons}
        self.games.start()
        self.gamepads.running_games = lambda: self.games.snapshot().running  # perfis do controle por jogo
        self._games_seen: set[str] = set()
        self._corsair_offer = False
        self.canvas_feed = CanvasFeed(self)
        self.all_page = AllPage(self)
        self.canvas_page = CanvasPage(self)
        self.games_page = GamesPage(self)
        self.fans_page = FansPage(self)
        self.isengard_page = IsengardPage(self)
        self.round5_page = Round5Page(self)
        from .boost_notice import BoostController
        from .optimize_page import OptimizePage
        from .overlay_page import OverlayPage
        from .overlay_window import OverlayController

        self.boost = BoostController(self)

        self.overlay = OverlayController(self)
        self.overlay_page = OverlayPage(self)
        self.optimize_page = OptimizePage(self)
        self.profiles_page = ProfilesPage(self)
        from .mobile import MobileController

        self.mobile = MobileController(self)  # celular na rede local (desligado até a pessoa ligar)
        self.settings_page = SettingsPage(self)
        from .home_page import HomePage

        self.home_page = HomePage(self)
        self.photos.loaded.connect(self.home_page.photo_loaded)
        self.photos.loaded.connect(self._photo_loaded)
        self.photos.register("round5", "ROUND5 Zephyro", "")  # o WC e o Isengard aparecem fora da lista de OpenRGB
        self.photos.register("isengard", "SuperFrame Isengard", "")
        self.device_page: DevicePage | None = None
        self.picked_output: dict[str, int] = {}   # saída escolhida na página de cada aparelho
        for p in (self.home_page, self.all_page, self.canvas_page, self.games_page, self.fans_page, self.isengard_page,
                  self.round5_page, self.overlay_page, self.optimize_page,
                  self.profiles_page, self.settings_page):
            self.stack.addWidget(p)

        self.updates = UpdateController(self, manager.config, manager.save, self.quit)
        self.updates.available.connect(self._update_found)
        self.updates.failure.connect(lambda title, msg: self.toast(f"{title}. {msg}"[:160], "error"))
        self.apply_theme()

        self._preview = QTimer(self, interval=PREVIEW_MS)
        self._preview.timeout.connect(self._tick)
        self._preview.start()
        self._watch = QTimer(self, interval=1000)
        self._watch.timeout.connect(self._watch_state)
        self._watch.timeout.connect(self._watch_pads)
        self._watch.start()
        self._save_timer = QTimer(self, singleShot=True, interval=800)
        self._save_timer.timeout.connect(self._save_config)
        self._release_timer = QTimer(self, singleShot=True, interval=5000)
        self._release_timer.timeout.connect(self.release_memory)
        # depois da abertura (detecção, fotos, páginas) o Windows ainda guarda páginas que não voltam a ser usadas
        QTimer.singleShot(25000, self._trim_after_start)
        # o Windows manda WM_DEVICECHANGE em rajadas: espera assentar antes de conferir o teclado
        self._hotplug_timer = QTimer(self, singleShot=True, interval=1500)
        self._hotplug_timer.timeout.connect(self.ucal_sync.recheck)
        self._hotplug_timer.timeout.connect(self.refresh_peripherals)
        QShortcut(QKeySequence("F5"), self, activated=lambda: self.scan(rescan=True))
        self.jbl_keeper = JblKeeper(self)
        self.battery_watch = BatteryWatch(self)
        self._setup_tray()
        self.go("home")
        self.mobile.start()
        self.root.setFocusPolicy(Qt.ClickFocus)  # ao abrir, nenhum botão aparece marcado pelo foco
        self.root.setFocus()
        self._check_pawnio()
        from .. import autostart

        if autostart.always_admin():  # chave Run do instalador/versões antigas -> tarefa elevada
            self.worker.submit(autostart.migrate, lambda *_: None)

    # ============================================================ estrutura
    def _build_sidebar(self) -> QFrame:
        """RGB ON GAME em destaque no topo; Início, Dispositivos, Fans, Overlay, Perfis e Ajustes; o estado embaixo."""
        side = self.side = SidebarPanel()
        side.setFixedWidth(SIDE_WIDE)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(14, 14, 14, 18)
        lay.setSpacing(2)
        self.nav_group = QButtonGroup(self)
        self.nav_items: dict = {}
        lay.addWidget(self._nav_side("games", "RGB ON GAME", "pad"))
        lay.addSpacing(8)
        for key, text, icon in (("home", "Início", "home"), ("devices", "Dispositivos", "monitor"),
                                ("fans", "Fans", "fan"), ("overlay", "Overlay", "gauge"),
                                ("optimize", "Otimização", "bolt"),
                                ("profiles", "Perfis", "profiles"),
                                ("settings", "Ajustes", "settings")):
            lay.addWidget(self._nav_side(key, text, icon))
        lay.addStretch()
        from .side_cards import SideCard

        self.status = SideCard()
        self.version_card = SideCard()
        self.version_card.clicked.connect(self._version_card_clicked)
        lay.addWidget(self.status)
        lay.addSpacing(6)
        lay.addWidget(self.version_card)
        return side

    def _build_device_header(self) -> QWidget:
        """Cabeçalho de Dispositivos (aparelhos e iluminação)."""
        head = QWidget()
        head.setObjectName("clear")
        row = QHBoxLayout(head)
        row.setContentsMargins(28, 8, 28, 2)
        row.setSpacing(14)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.addWidget(label("Dispositivos", "h1"))
        row.addLayout(texts, 1)
        self.power_btn = button("Apagar luzes")
        self.power_btn.clicked.connect(self.toggle_lights)
        self.more_btn = button("⋯", "square", tip="Mais ações")
        self.more_btn.setFixedSize(44, 40)
        self.more_btn.clicked.connect(self._device_menu)
        self.scan_btn = button("", "square", tip="Procurar dispositivos de novo (F5)")
        self.scan_btn.setFixedSize(44, 40)
        self.scan_btn.clicked.connect(lambda: self.scan(rescan=True))
        for w in (self.power_btn, self.scan_btn, self.more_btn):
            row.addWidget(w, 0, Qt.AlignVCenter)
        return head

    def _device_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Aplicar o efeito de Todos em cada dispositivo", lambda: self.apply_to_all(True))
        b = self.more_btn
        menu.exec(b.mapToGlobal(QPoint(b.width() - menu.sizeHint().width(), b.height() + 4)))

    def _build_strip(self) -> QFrame:
        """Faixa de aparelhos no topo de Dispositivos: Todos, cada aparelho, Canvas e procurar de novo."""
        strip = QFrame()
        strip.setObjectName("strip")
        row = QHBoxLayout(strip)
        row.setContentsMargins(28, 4, 22, 2)
        row.setSpacing(10)
        self.tile_group = QButtonGroup(self)
        self.track = WheelStrip()
        self.track.setFrameShape(QFrame.NoFrame)
        self.track.setWidgetResizable(True)
        self.track.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.track.setFixedHeight(DeviceTile.HEIGHT)
        inner = QWidget()
        inner.setObjectName("clear")
        self.dev_list = QHBoxLayout(inner)
        self.dev_list.setContentsMargins(0, 0, 0, 0)
        self.dev_list.setSpacing(8)
        self.all_item = self._nav("all", "Todos", "all")
        self.dev_list.addWidget(self.all_item)
        self.dev_empty = label("", "small")
        self.dev_list.addWidget(self.dev_empty)
        self.isengard_item = self._nav("isengard", "SuperFrame Isengard", "fan")
        self.isengard_item.setVisible(False)
        self.dev_list.addWidget(self.isengard_item)
        self.round5_item = self._nav("round5", "ROUND5 Zephyro", "fan")
        self.round5_item.setVisible(False)
        self.dev_list.addWidget(self.round5_item)
        self.dev_list.addWidget(self._nav("canvas", "Canvas", "light"))
        self.dev_list.addStretch()
        self.track.setWidget(inner)
        row.addWidget(self.track, 1)
        return strip

    def _nav_side(self, key: str, text: str, icon: str) -> NavItem:
        it = NavItem(key, text, icon)
        it.clicked.connect(lambda: self.go(key))
        self.nav_group.addButton(it)
        self.nav_items[key] = it
        return it

    def _nav(self, key: str, text: str, icon: str) -> DeviceTile:
        it = DeviceTile(key, text, icon)
        kind, _, dev_id = key.partition(":")
        if kind in ("dev", "pad", "periph"):
            it.photo = lambda: self.photos.image(dev_id)
        elif key in ("round5", "isengard"):
            it.photo = lambda: self.photos.image(key)
        it.clicked.connect(lambda: self.go(key))
        self.tile_group.addButton(it)
        self.nav_items[key] = it
        return it

    def _photo_loaded(self, dev_id: str) -> None:
        for key in (f"dev:{dev_id}", f"pad:{dev_id}", dev_id):
            if key in self.nav_items:
                self.nav_items[key].update()
        page = self.stack.currentWidget()
        if isinstance(page, PeriphPage) and page.dev_id == dev_id:
            page.photo_changed()

    def _rebuild_device_nav(self) -> None:
        for key in [k for k in self.nav_items if k.startswith("dev:")]:
            it = self.nav_items.pop(key)
            self.tile_group.removeButton(it)
            it.hide()
            it.deleteLater()
        for d in self.devices:
            if getattr(d, "kind", "") == "dualsense":
                continue  # aparece como controle (pad:), com a página própria
            it = self._nav(f"dev:{d.id}", self.device_name(d), self.device_icon(d))
            it.set_theme(self.palette)
            self.dev_list.insertWidget(self.dev_list.indexOf(self.isengard_item), it)
        detected = bool(getattr(self, "isengard", None) and self.isengard.status().detected)
        self.isengard_item.setVisible(detected)
        self.dev_empty.setText("Procurando…" if self.scanning else "Nenhum dispositivo encontrado.")
        self.dev_empty.setVisible(not self.devices and not detected and not self.gamepads.pads())
        self._rebuild_pad_nav()
        self._rebuild_periph_nav()
        self._mark_nav()

    def _rebuild_periph_nav(self) -> None:
        for key in [k for k in self.nav_items if k.startswith("periph:")]:
            it = self.nav_items.pop(key)
            self.tile_group.removeButton(it)
            it.hide()
            it.deleteLater()
        for p in self.peripherals:
            self.photos.register(p.key, p.name, p.location)
            it = self._nav(f"periph:{p.key}", self.prefs.device_name(p.key, p.name), KIND_ICON.get(p.kind, "generic"))
            it.set_theme(self.palette)
            it.setToolTip(f"{p.name}" + (f" [{p.ids}]" if p.ids else ""))
            self.dev_list.insertWidget(self.dev_list.indexOf(self.isengard_item), it)
        self.dev_empty.setVisible(not self.devices and not self.peripherals and not self.gamepads.pads()
                                  and not self.isengard.status().detected)

    def refresh_peripherals(self, force: bool = False, gap: float = 5.0) -> None:  # noqa: FBT001, FBT002
        """Lê em segundo plano o que o Windows diz do mouse e do fone (PowerShell: leva alguns segundos)."""
        now = time.monotonic()
        if self._periph_busy or (not force and now - self._periph_at < gap):
            return
        self._periph_busy = True
        self._periph_at = now

        def job() -> None:
            from .. import inventory

            try:
                result = inventory.query().peripherals
            except Exception as exc:  # sem PowerShell, bloqueado, tempo esgotado…
                log.info("inventário de mouse/fone falhou: %s", exc)
                result = None
            try:
                self._periph_bridge.done.emit(result)
            except RuntimeError:
                pass  # a janela já foi destruída

        threading.Thread(target=job, name="inventario", daemon=True).start()

    def _owned_usb_ids(self) -> set[str]:
        """VID:PID dos aparelhos que o Syntra já controla (teclados com luz): não viram "Teclado Genérico"."""
        ids: set[str] = set()
        for d in self.devices:
            if getattr(d, "usb_ids", None):
                ids.add("{:04X}:{:04X}".format(*d.usb_ids))
            where = " ".join([str(getattr(d, "id", "")), str(getattr(d, "location", "") or ""),
                              str(getattr(getattr(d, "ctrl", None), "location", "") or "")])
            ids.update(f"{a.upper()}:{b.upper()}" for a, b in re.findall(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", where, re.I))
            ids.update(f"{a.upper()}:{b.upper()}" for a, b in re.findall(r"\b([0-9a-f]{4}):([0-9a-f]{4})\b", where, re.I))
        return ids

    def _controls_keyboard(self) -> bool:
        """True quando o Syntra já controla um teclado com luz (OpenRGB, Ucal...): o aparelho aparece pelo caminho dele."""
        return any(getattr(d, "kind", "") == "ucal" or
                   (getattr(d, "kind", "") == "openrgb" and getattr(d, "type_name", "") == "Teclado")
                   for d in self.devices)

    def _controlled_mice(self) -> list:
        """Mouses que o Syntra já controla por outro caminho (OpenRGB tipo Mouse): ele aparece como aparelho com luz."""
        return [d for d in self.devices if getattr(d, "kind", "") == "openrgb" and getattr(d, "type_name", "") == "Mouse"]

    def _visible_peripherals(self, found) -> list:
        """Tira dos teclados do Windows os IDs que já são de um aparelho controlado (um teclado só some se todos forem).

        O mouse que o Syntra já controla (OpenRGB) também não aparece de novo pelo Windows, nem os mouses de nome genérico
        ("2.4G Mouse") enquanto houver um assim.

        O card "Teclado Genérico" também some quando o Syntra já controla um teclado com luz por outro caminho (OpenRGB,
        Ucal) ou quando há na lista um teclado com nome próprio (ex.: K619): o mesmo teclado costuma aparecer no Windows
        com outros IDs (interface extra de teclado/mídia, receptor) e não deve virar um segundo card. Os teclados com nome
        próprio continuam aparecendo.
        """
        from .. import inventory

        owned = self._owned_usb_ids()
        has_keyboard = self._controls_keyboard() or any(
            p.kind == "keyboard" and p.name != inventory.GENERIC_KEYBOARD for p in found)
        mice = self._controlled_mice()
        mouse_keys = {inventory.same_device_key(inventory.Peripheral("mouse", d.name, "")) for d in mice}
        out = []
        for p in found:
            if p.kind == "keyboard" and p.name == inventory.GENERIC_KEYBOARD and has_keyboard:
                continue
            if p.kind == "mouse" and not p.controllable:
                # o mouse com luz já é um aparelho (OpenRGB): o mesmo mouse listado pelo Windows (mesmo ID ou mesmo nome) não
                # vira segundo card, e um mouse de nome genérico ("2.4G Mouse") é interface/receptor dele
                ids = [i for i in p.ids.split(", ") if i]
                if (ids and all(i in owned for i in ids)) or inventory.same_device_key(p) in mouse_keys \
                        or (mice and inventory.is_generic_mouse(p)):
                    continue
            if p.kind == "keyboard":
                mine = [i for i in p.ids.split(", ") if i and i not in owned]
                if not mine:
                    continue
                p = replace(p, ids=", ".join(mine))
            out.append(p)
        return out

    def _periph_done(self, result) -> None:
        self._periph_busy = False
        if result is not None:
            self._periph_apply(result)

    def _periph_apply(self, result) -> None:
        self._periph_raw = list(result)
        result = self._visible_peripherals(result)
        if [(p.key, p.ids) for p in result] == [(p.key, p.ids) for p in self.peripherals]:
            return
        self.peripherals = list(result)
        log.info("mouse/fone: %s", [f"{p.name} [{p.ids}]" for p in self.peripherals] or "nenhum")
        self._rebuild_periph_nav()
        self.home_page.rebuild()
        self.battery_watch.peripherals_changed()
        if self.current.startswith("periph:") and not any(f"periph:{p.key}" == self.current for p in self.peripherals):
            self.go("all")
        self._mark_nav()
        self._update_status()

    def _rebuild_pad_nav(self) -> None:
        for key in [k for k in self.nav_items if k.startswith("pad:")]:
            it = self.nav_items.pop(key)
            self.tile_group.removeButton(it)
            it.hide()
            it.deleteLater()
        for pad in self.gamepads.pads():
            self.photos.register(pad.id, pad.name, "")  # a foto não pode esperar o Início ser aberto
            it = self._nav(f"pad:{pad.id}", self.prefs.device_name(pad.id, pad.name), "game")
            it.set_theme(self.palette)
            it.setToolTip(f"{pad.name} · {pad.connection}")
            self.dev_list.insertWidget(self.dev_list.indexOf(self.isengard_item), it)

    def _watch_pads(self) -> None:
        """Controles entram e saem da lateral; DualSense novo/removido refaz a lista (barra de luz)."""
        v = self.gamepads.version
        if v == self._pad_version:
            return
        self._pad_version = v
        lights = self.gamepads.light_ids()
        if lights != self._pad_lights:
            self._pad_lights = lights
            if not self.scanning:
                self.scan()
        self._rebuild_pad_nav()
        if getattr(self, "battery_watch", None) is not None:
            self.battery_watch.apply()
        self._update_status()
        self.dev_empty.setVisible(not self.devices and not self.gamepads.pads()
                                  and not (self.isengard.status().detected))
        if self.current.startswith("pad:") and self.gamepads.pad(self.current[4:]) is None:
            self.go("all")
        else:
            self._mark_nav()

    # ======================================================== personalização
    def device_name(self, d: Device) -> str:
        return self.prefs.device_name(d.id, self.factory_name(d))

    @staticmethod
    def factory_name(d: Device) -> str:
        from .device_photos import board_name

        return outputs.device_title(d, board_name())

    def device_icon(self, d: Device) -> str:
        return self.prefs.device_icon(d.id, default_icon(d.type_name))

    def device_meta_changed(self) -> None:
        for d in self.devices:
            it = self.nav_items.get(f"dev:{d.id}")
            if it:
                it.set_text(self.device_name(d))
                it.icon_name = self.device_icon(d)
                it.set_theme(self.palette)
        self.all_page.rebuild()
        self.canvas_page.refresh()

    def remember_color(self, color: str) -> None:
        self.prefs.add_recent(color)
        self.save_prefs()

    # ============================================================ navegação
    def go(self, key: str) -> None:
        if key == "devices":  # volta ao aparelho que estava aberto
            key = self._last_device
        if key.startswith("dev:"):
            dev = next((d for d in self.devices if f"dev:{d.id}" == key), None)
            if dev is None:
                key = "all"
            else:
                if self.device_page is not None:
                    if getattr(self.device_page, "ucal", None) is not None:
                        self.device_page.ucal.finish()
                    self.stack.removeWidget(self.device_page)
                    self.device_page.hide()
                    self.device_page.deleteLater()
                self.device_page = DevicePage(self, dev)
                self.theme_widget(self.device_page)
                self.stack.addWidget(self.device_page)
                self.stack.setCurrentWidget(self.device_page)
        if key.startswith("pad:"):
            if self.gamepads.pad(key[4:]) is None:
                key = "all"
            else:
                if self.pad_page is not None:
                    self.stack.removeWidget(self.pad_page)
                    self.pad_page.hide()
                    self.pad_page.deleteLater()
                from .gamepad_page import GamepadPage

                self.pad_page = GamepadPage(self, key[4:])
                self.theme_widget(self.pad_page)
                self.stack.addWidget(self.pad_page)
                self.stack.setCurrentWidget(self.pad_page)
        if key.startswith("periph:"):
            periph = next((p for p in self.peripherals if p.key == key[7:]), None)
            if periph is None:
                key = "all"
            else:
                if self.periph_page is not None:
                    self.periph_page.flush()
                    self.stack.removeWidget(self.periph_page)
                    self.periph_page.hide()
                    self.periph_page.deleteLater()
                self.periph_page = PeriphPage(self, periph)
                self.theme_widget(self.periph_page)
                self.stack.addWidget(self.periph_page)
                self.stack.setCurrentWidget(self.periph_page)
        if key == "isengard" and not self.isengard.status().detected:
            key = "all"
        if key == "round5" and not self.round5.status().detected:
            key = "all"
        if not key.startswith(("dev:", "pad:", "periph:")):
            self.stack.setCurrentWidget({"home": self.home_page, "all": self.all_page, "canvas": self.canvas_page, "games": self.games_page,
                                         "fans": self.fans_page, "isengard": self.isengard_page,
                                         "round5": self.round5_page, "overlay": self.overlay_page,
                                         "optimize": self.optimize_page,
                                         "profiles": self.profiles_page, "settings": self.settings_page}[key])
        self.current = key
        if not key.startswith("dev:"):
            self.manager.set_test_color(None)  # a cor de teste só vale na calibração
        if device_family(key):
            self._last_device = key
        self.strip.setVisible(device_family(key))
        self.device_header.setVisible(device_family(key))
        self._mark_nav()
        self.stack.currentWidget().refresh()

    def _mark_nav(self) -> None:
        side = "devices" if device_family(self.current) else self.current
        for k, it in self.nav_items.items():
            if isinstance(it, NavItem):
                it.setChecked(k == side)
            else:
                it.setChecked(k == self.current)
            it.set_theme(self.palette)
        self._show_tile()
        QTimer.singleShot(0, self, self._show_tile)  # de novo com a faixa já arrumada (aparelho recém-criado)

    def _show_tile(self) -> None:
        """Rola a faixa até o aparelho aberto ficar no meio."""
        current = self.nav_items.get(self.current)
        if isinstance(current, DeviceTile):
            bar = self.track.horizontalScrollBar()
            bar.setValue(current.x() + (current.width() - self.track.viewport().width()) // 2)

    def pages_changed(self, source=None) -> None:
        w = self.stack.currentWidget()
        if w is not None:
            w.refresh(source)
        self._update_status()
        self._save_timer.start()

    # ========================================================= janela sem moldura
    def _apply_edges(self) -> None:
        m = 0 if self.isMaximized() else EDGE
        self.root.layout().setContentsMargins(m, m, m, m) if self.root.layout() else None

    def changeEvent(self, ev) -> None:
        super().changeEvent(ev)
        if ev.type() == QEvent.ActivationChange and hasattr(self, "_preview") and self.isActiveWindow():
            self._preview.setInterval(PREVIEW_MS)  # voltou ao foco: animação cheia na hora
            self.ucal_sync.on_activate()  # o Ucal pode ter mudado com Fn + teclas: relê (só leitura)
            self.refresh_peripherals()  # mouse/fone ligados ou desligados enquanto a janela estava em segundo plano
        if ev.type() == QEvent.WindowStateChange:
            self._catch_up_page()
            self._schedule_release()
            self._apply_edges()
            if hasattr(self, "titlebar"):
                self.titlebar.update_max()

    # -- memória enquanto ninguém olha ----------------------------------------
    def _schedule_release(self) -> None:
        timer = getattr(self, "_release_timer", None)
        if timer is None:
            return
        if self.isMinimized() or not self.isVisible():
            timer.start()
        else:
            timer.stop()

    def hideEvent(self, ev) -> None:  # noqa: N802
        super().hideEvent(ev)
        self.manager.set_test_color(None)
        self._schedule_release()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self._catch_up_page()
        self._schedule_release()

    def _trim_after_start(self) -> None:
        gc.collect()
        trim_working_set()

    def release_memory(self) -> None:
        """Minimizado ou na bandeja: solta as capas (voltam do disco) e devolve ao Windows a memória parada."""
        if self.isVisible() and not self.isMinimized():
            return
        self.games_page.covers.release()
        self.games_page.art.release()
        gc.collect()
        trim_working_set()

    def _edges_at(self, pos: QPoint):
        if self.isMaximized():
            return Qt.Edges()
        r = self.root.rect()
        e = Qt.Edges()
        if pos.x() <= EDGE:
            e |= Qt.LeftEdge
        if pos.x() >= r.width() - EDGE:
            e |= Qt.RightEdge
        if pos.y() <= EDGE:
            e |= Qt.TopEdge
        if pos.y() >= r.height() - EDGE:
            e |= Qt.BottomEdge
        return e

    _EDGE_CURSORS = {Qt.LeftEdge | Qt.TopEdge: Qt.SizeFDiagCursor, Qt.RightEdge | Qt.BottomEdge: Qt.SizeFDiagCursor,
                     Qt.RightEdge | Qt.TopEdge: Qt.SizeBDiagCursor, Qt.LeftEdge | Qt.BottomEdge: Qt.SizeBDiagCursor,
                     Qt.LeftEdge: Qt.SizeHorCursor, Qt.RightEdge: Qt.SizeHorCursor,
                     Qt.TopEdge: Qt.SizeVerCursor, Qt.BottomEdge: Qt.SizeVerCursor}

    def _edge_cursor(self, global_pos: QPoint) -> None:
        """Cursor de redimensionar só na borda. Os filhos herdam o cursor da raiz, então ele precisa ser tirado
        assim que o mouse sai da borda, mesmo que o movimento seja entregue a um filho (antes a seta ↕ ficava
        presa por cima do cabeçalho)."""
        pos = self.root.mapFromGlobal(global_pos)
        inside = self.isVisible() and self.root.rect().contains(pos)  # fora da janela não há borda para puxar
        shape = self._EDGE_CURSORS.get(self._edges_at(pos)) if inside else None
        if shape is None:
            if self.root.testAttribute(Qt.WA_SetCursor):
                self.root.unsetCursor()
            self._edge_timer.stop()
        else:
            self.root.setCursor(shape)
            self._edge_timer.start()

    def eventFilter(self, obj, ev) -> bool:
        if obj is self.root:
            if ev.type() == QEvent.MouseMove and not ev.buttons():
                self._edge_cursor(ev.globalPosition().toPoint())
            elif ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                e = self._edges_at(ev.position().toPoint())
                if e and self.windowHandle():
                    self.windowHandle().startSystemResize(e)
                    return True
        return super().eventFilter(obj, ev)

    def _fit_sidebar(self) -> None:
        """Janela baixa: itens e cartões da lateral encolhem. Janela estreita: a lateral vira uma coluna de ícones."""
        low = self.height() < 780
        compact = self.width() < NARROW
        if compact != getattr(self, "_side_compact", False):
            self._side_compact = compact
            self.side.setFixedWidth(SIDE_ICONS if compact else SIDE_WIDE)
            self.side.layout().setContentsMargins(*((9, 12, 10, 12) if compact else (14, 14, 14, 18)))
            for item in self.nav_items.values():
                if isinstance(item, NavItem):
                    item.set_compact(compact)
            for card in (self.status, self.version_card):
                card.set_compact(compact)
        for key in ("games", "home", "devices", "fans", "overlay", "optimize", "profiles", "settings"):
            item = self.nav_items.get(key)
            if item is not None:
                item.setFixedHeight((52 if item.hero else 44) if low else (72 if item.hero else 62))
        for card in (getattr(self, "status", None), getattr(self, "version_card", None)):
            if card is not None:
                card.setFixedHeight(52 if low else 64)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._fit_sidebar()
        if self.toast_box.isVisible():
            self.toast_box.place()

    # ================================================================ tema
    def theme_widget(self, root: QWidget) -> None:
        for w in [root] + root.findChildren(QWidget):
            if isinstance(w, ThemedWidget):
                w.set_theme(self.palette)

    def apply_theme(self) -> None:
        old = self.palette
        self.palette = p = themes.resolve(self.prefs.theme)
        glass.current = p
        app = QApplication.instance()
        self.setUpdatesEnabled(False)
        # Trocar uma folha por outra faz o Qt reestilizar cada componente uma vez por nível acima dele
        # (a janela congelava 2 s). Limpando antes, é uma vez só.
        app.setStyleSheet("")
        app.setPalette(themes.qpalette(p))
        app.setStyleSheet(themes.stylesheet(p))
        self.setUpdatesEnabled(True)
        self.scan_btn.setIcon(make_icon("refresh", p.text, 18))
        self.power_btn.setIcon(make_icon("power", p.text, 16))
        self.theme_widget(self.root)
        for it in self.nav_items.values():
            it.set_theme(p)
        self.toast_box.animate = not self.reduce_motion
        if old.name != p.name:  # menus e páginas usam ícones pintados com as cores do tema
            self.profiles_page.rebuild()
            self.all_page.rebuild()
            self.home_page.rebuild()
            if self.current.startswith("dev:"):
                self.go(self.current)
        self._update_status()

    @property
    def current_profile(self) -> str | None:
        return self._current_profile

    @current_profile.setter
    def current_profile(self, pid: str | None) -> None:
        """Escolher (ou tirar) o perfil em uso: fica salvo para a próxima vez que o app abrir."""
        self._current_profile = pid
        self.profile_dirty = False
        self._remember_profile()

    def mark_profile_dirty(self) -> None:
        """As luzes foram mexidas depois de aplicar o perfil: continua sendo "o perfil", só que modificado."""
        if self._current_profile and not self.profile_dirty:
            self.profile_dirty = True
            self._remember_profile()
            if hasattr(self, "profiles_page"):
                self.profiles_page.rebuild()

    def _remember_profile(self) -> None:
        self.prefs.active_profile = self._current_profile or ""
        self.prefs.profile_dirty = self.profile_dirty
        self.save_prefs()

    def update_current_profile(self) -> None:
        """Grava o estado atual das luzes dentro do perfil em uso."""
        p = self.profiles.overwrite(self._current_profile, self.manager) if self._current_profile else None
        if p:
            self.current_profile = p.id
            self.profiles_changed(f"Perfil {p.name} atualizado")

    def _profile_menu(self) -> None:
        """Menu do perfil na barra de título."""
        menu = QMenu(self)
        for prof in self.profiles.profiles:
            act = menu.addAction(prof.name, lambda p=prof: self.apply_profile(p))
            act.setCheckable(True)
            act.setChecked(prof.id == self.current_profile)
        if self.profiles.profiles:
            menu.addSeparator()
        cur = self.profiles.get(self.current_profile) if self.current_profile else None
        if cur is not None and self.profile_dirty:
            menu.addAction(f"Atualizar \u201c{cur.name}\u201d com as luzes atuais", self.update_current_profile)
            menu.addAction(f"Voltar ao perfil \u201c{cur.name}\u201d", lambda p=cur: self.apply_profile(p))
        menu.addAction("Salvar o estado atual como perfil…", self.create_profile)
        menu.addAction("Gerenciar perfis", lambda: self.go("profiles"))
        b = self.titlebar.profile_btn
        menu.exec(b.mapToGlobal(QPoint(0, b.height() + 4)))

    def set_theme_choice(self, choice: str) -> None:
        self.prefs.theme = choice
        self.save_prefs()
        self.apply_theme()
        self.settings_page.theme.set_value(choice)

    @property
    def reduce_motion(self) -> bool:
        rm = self.prefs.reduce_motion
        return themes.system_reduce_motion() if rm is None else rm

    def set_reduce_motion(self, on: bool) -> None:
        self.prefs.reduce_motion = on
        self.save_prefs()
        self.toast_box.animate = not on

    def save_prefs(self) -> None:
        try:
            self.prefs.save()
        except OSError as exc:
            self.toast(f"Não foi possível salvar as preferências: {exc}", "error")

    def _save_config(self) -> None:
        try:
            self.manager.save()
        except OSError as exc:
            self.toast(f"Não foi possível salvar a configuração: {exc}", "error")

    # ======================================================= notificações
    def set_battery_low(self, value: str) -> None:
        self.prefs.battery_low = int(value)
        self.prefs.save()

    def toast(self, text: str, kind: str = "info") -> None:
        self.toast_box.show_message(text, kind)

    def _update_found(self, release, asked: bool) -> None:
        self.last_update_check = time.time()
        self.titlebar.bell.set_news(release is not None)
        QTimer.singleShot(0, self._update_status)
        if asked:
            if release is None:
                self.toast(f"Você já está na versão mais recente ({__version__})")
            else:
                self._open_notifications()

    def _version_card_clicked(self) -> None:
        if self.updates.release is not None:
            self._open_notifications()
        else:
            self.updates.check(False)

    def _open_notifications(self) -> None:
        panel = NotificationsPanel(self)
        panel.adjustSize()
        b = self.titlebar.bell
        panel.move(b.mapToGlobal(QPoint(b.width() - panel.width(), b.height() + 4)))
        panel.show()

    def openrgb_state(self) -> tuple[str, str]:
        status = self.manager.openrgb_status
        if status.startswith("procurando"):
            return "busy", status[0].upper() + status[1:]
        if status in ("indisponível", "desativado"):
            err = self.manager.openrgb_error
            return "error", "Detecção indisponível" + (f": {err}" if err else "")
        total, lit = self.device_counts()
        if not total:
            return "ok", "Nenhum aparelho, nada conectado ainda"
        return "ok", f"{total} aparelho{'s' if total != 1 else ''}, {lit} com luz pelo Syntra"

    def device_counts(self) -> tuple[int, int]:
        """(aparelhos no total, quantos têm luz controlada pelo Syntra): a mesma conta em todas as telas."""
        home = getattr(self, "home_page", None)
        return len(home._entries()) if home is not None else len(self.devices), len(self.devices)

    def _update_status(self) -> None:
        cur = self.profiles.get(self.current_profile) if self.current_profile else None
        news = self.updates.release.version if getattr(self, "updates", None) and self.updates.release else None
        key = (cur.name if cur else None, self.profile_dirty, self.lights_on, self.palette, self.openrgb_state(),
               tuple((d.id, self.device_errors.get(d.id)) for d in self.devices), news, bool(self.last_update_check))
        if key == getattr(self, "_status_key", None):
            return  # nada mudou: evita refazer o estilo (caro) a cada segundo
        self._status_key = key
        prof = self.profiles.get(self.current_profile) if self.current_profile else None
        dirty = bool(prof and self.profile_dirty)
        name = (prof.name + (" \u2022" if dirty else "")) if prof else "nenhum"
        self.titlebar.profile_btn.setText(f"Perfil: {name}")
        self.titlebar.profile_btn.setToolTip("As luzes foram alteradas depois de aplicar este perfil" if dirty else "")
        self.power_btn.setText("Apagar luzes" if self.lights_on else "Acender luzes")
        kind, text = self.openrgb_state()
        p = self.palette
        color = {"ok": p.ok, "busy": p.warn, "error": p.error}[kind]
        title, _, detail = text.partition(", ")
        errors = sum(1 for d in self.devices if self.device_errors.get(d.id))
        icon = "pulse"
        if kind == "ok" and errors:
            color, icon = p.warn, "bell"
            detail += f", {errors} com erro"
        elif kind == "error":
            icon = "bell"
        self.status.show_state(p, color, icon, title, detail, text)
        if news:
            self.version_card.show_state(p, p.accent, "refresh", f"Versão {__version__}", f"Disponível: {news}",
                                         "Clique para ver a atualização", True, tag="NOVA", dot=False)
        elif self.last_update_check:
            self.version_card.show_state(p, p.ok, "check", f"Versão {__version__}", "Você está atualizado",
                                         "Clique para verificar de novo", True)
        else:
            self.version_card.show_state(p, p.muted, "refresh", f"Versão {__version__}", "Atualizações não verificadas",
                                         "Clique para verificar agora", True, dot=False)
        for d in self.devices:
            it = self.nav_items.get(f"dev:{d.id}")
            if it:
                err = self.device_errors.get(d.id)
                it.err.setText("▲" if err else "")
                it.err.setToolTip(err or "")

    # ========================================================= dispositivos
    def scan(self, rescan: bool = False) -> None:
        if self.scanning:
            self._rescan_again = bool(self._rescan_again) or rescan
            return
        self.scanning = True
        self.scan_btn.setEnabled(False)
        self._update_status()
        manager = self.manager

        def job():
            devices = manager.scan(rescan=rescan)
            manager.apply_all()
            return list(devices)

        self.worker.submit(job, self._scan_done)

    def _scan_done(self, devices, exc) -> None:
        self.scanning = False
        self.scan_btn.setEnabled(True)
        if exc is not None:
            self.toast(f"Falha ao procurar dispositivos: {exc}", "error")
            devices = list(self.manager.devices)
        self.devices = devices or []
        self._devices_updated()
        self._offer_native_corsair()
        if getattr(self.manager, "corsair_conflict", False):
            self.restart_bar.need_restart("Os aparelhos Corsair ainda estão abertos pelo núcleo do OpenRGB e ele briga "
                                          "com o iCUE (as fans não acendem). Reinicie o Syntra para o iCUE assumir.")
        if self._rescan_again is not None:
            again, self._rescan_again = self._rescan_again, None
            self.scan(rescan=again)

    def device_list_changed(self, devices) -> None:
        """A lista mudou sem uma busca completa (ex.: o Ucal Pro foi ligado com o app aberto)."""
        self.devices = list(devices)
        self._devices_updated()

    def _devices_updated(self) -> None:
        log.info("dispositivos: %s", [d.name for d in self.devices] or "nenhum")
        ids = {d.id for d in self.devices}
        self.device_errors = {k: v for k, v in self.device_errors.items() if k in ids}
        self.frames = {k: v for k, v in self.frames.items() if k in ids}
        for d in self.devices:
            self.photos.register(d.id, d.name, getattr(getattr(d, "ctrl", None), "location", "") or "")
        self.photos.refresh()  # foto nova no GitHub entra a cada busca
        self._rebuild_device_nav()
        self.all_page.rebuild()
        self.canvas_page.rebuild()
        self.profiles_page.rebuild()
        self.home_page.rebuild()
        self.ucal_sync.on_scan(self.devices)  # lê a memória do teclado (só leitura) antes de a página abrir
        if self._periph_raw:
            self._periph_apply(self._periph_raw)  # teclado que acabou de virar aparelho controlado sai de "Teclado Genérico"
        self.refresh_peripherals()
        if self.current.startswith("dev:"):
            self.go(self.current)  # recria com o objeto novo (ou volta para Todos se sumiu)
        self._update_status()

    def _ucal_rebuild(self, device_id: str) -> None:
        """O teclado acabou de ser identificado: a página (macros, calibração) precisa nascer de novo."""
        if self.current == f"dev:{device_id}":
            self.go(self.current)

    def _ucal_changed(self, device_id: str, values: bool = False) -> None:
        """O estado de sincronização do Ucal mudou: atualiza a página dele, se for a que está aberta."""
        page = self.device_page
        if page is None or getattr(page, "ucal", None) is None or page.device.id != device_id:
            return
        if not any(d is page.device for d in self.devices):
            return  # página de um objeto de teclado que já foi substituído por uma nova busca
        page.sync_changed(values)

    def included_devices(self) -> list[Device]:
        """Os que seguem "Todos": marcados e não liberados para o software do fabricante.

        Aparelho que guarda a luz na memória (Ucal Pro) não entra: ele só muda pelo botão Gravar da página dele, e
        seguir "Todos" só mudaria a prévia na tela, sem o teclado acompanhar."""
        return [d for d in self.devices if d.id not in self.prefs.all_excluded
                and not self.manager.settings(d).released and not getattr(d, "static_only", False)]

    def set_ucal_live(self, device: Device, on: bool) -> bool:
        """Liga ou desliga o modo ao vivo do Ucal Pro; falso (com aviso) se o teclado não abriu o canal."""
        if on:
            s = self.manager.settings(device)
            mode = s.mode
            if mode.startswith("hw:"):          # modo do próprio teclado: ao vivo vale o efeito equivalente do app
                mode = f"sw:{device.app_effect_for_native(mode[3:]) or 'rainbow'}"
            if not device.start_live():
                extra = ""
                if device.live_listing:         # para a pessoa colar na conversa de suporte
                    QApplication.clipboard().setText("Ucal Pro, canal ao vivo não encontrado\n" + device.live_listing)
                    extra = " (copiei a lista de canais: cole para quem for ajustar)"
                self.toast(f"Modo ao vivo: {device.live_error}{extra}", "error")
                return False
            s.mode = mode
        self.manager.config.ucal_live = on
        self.request_apply([device], f"live:{device.id}", final=True, quiet=True)
        if not on:
            device.stop_live()
            self.ucal_sync.edited(device)       # o que ficou na tela vira rascunho: dá para gravar na memória
        return True

    def ucal_live_for_games(self) -> None:
        """RGB ON GAME foi ligado: sem o modo ao vivo o teclado Ucal não recebe as cores do jogo."""
        for d in self.devices:
            if getattr(d, "kind", "") == "ucal" and d.static_only:
                self.set_ucal_live(d, True)

    def follow_all(self, device: Device) -> None:
        """Copia o efeito de "Todos" para um aparelho que acabou de ser incluído."""
        g, s = self.manager.config.global_settings, self.manager.settings(device)
        s.mode, s.colors, s.speed, s.brightness = g.mode, list(g.colors), g.speed, g.brightness
        self.request_apply([device], f"follow:{device.id}", True, quiet=True)

    def set_included(self, dev_id: str, on: bool) -> None:
        ex = set(self.prefs.all_excluded)
        ex.discard(dev_id) if on else ex.add(dev_id)
        self.prefs.all_excluded = sorted(ex)
        self.save_prefs()

    def apply_to_all(self, final: bool) -> None:
        """Copia o efeito de "Todos" para cada dispositivo incluído (as saídas próprias ficam)."""
        g = self.manager.config.global_settings
        targets = self.included_devices()
        for d in targets:
            s = self.manager.settings(d)
            if norm_mode(g.mode) != "sw:off":
                self.prefs.light_up(d.id, s)  # as saídas com efeito próprio voltam junto
            s.mode, s.colors, s.speed, s.brightness = g.mode, list(g.colors), g.speed, g.brightness
        if norm_mode(g.mode) != "sw:off":
            self.lights_on = True
        if final:
            self.save_prefs()
        self.request_apply(targets, "all", final, quiet=True)

    def request_apply(self, devices: list[Device], key: str, final: bool, what: str = "", quiet: bool = False) -> None:
        """Aplica com frequência limitada durante arrastes; o valor final sempre é enviado."""
        ids = [d.id for d in devices]
        for d in devices:  # escolheu um efeito com o aparelho apagado: as saídas dele voltam junto
            if d.id in self.prefs.lights_before and norm_mode(self.manager.settings(d).mode) != "sw:off":
                self.prefs.light_up(d.id, self.manager.settings(d))
                self.save_prefs()
        if final:  # no registro, para saber se o clique virou envio
            for d in devices:
                s = self.manager.settings(d)
                log.info("luz: %s -> %s %s", d.name, s.mode, " ".join(s.colors))
        fn = lambda: self._submit_apply(ids, "" if quiet or not final else what)
        if final:
            self.throttle.flush(key, fn)
        else:
            self.throttle.call(key, fn)
        self.mark_profile_dirty()
        self._save_timer.start()

    def _submit_apply(self, ids: list[str], what: str) -> None:
        manager = self.manager

        def job():
            by_id = {d.id: d for d in manager.devices}
            ok, failed = [], []
            for dev_id in ids:
                d = by_id.get(dev_id)
                if d is None:
                    continue
                try:
                    manager.apply(d)
                    ok.append(d)
                except Exception as e:  # falha parcial: segue com os outros
                    failed.append((d, str(e) or e.__class__.__name__))
            return ok, failed

        def done(result, exc) -> None:
            if exc is not None:
                self.toast(f"Falha ao aplicar: {exc}", "error")
                return
            ok, failed = result
            changed = any(d.id in self.device_errors for d in ok) or bool(failed)
            for d in ok:
                self.device_errors.pop(d.id, None)
            for d, err in failed:
                self.device_errors[d.id] = err
            if failed:
                names = "; ".join(f"{self.device_name(d)}: {e}" for d, e in failed)
                self.toast((f"Aplicado em {len(ok)} de {len(ok) + len(failed)}. " if ok else "Não foi possível aplicar. ") + names,
                           "error")
            elif what:
                self.toast(what)
            if changed:
                self.pages_changed()

        self.worker.submit(job, done)

    def resize_zones(self, device: Device, sizes: dict[int, int]) -> None:
        manager, dev_id = self.manager, device.id

        def job():
            d = next((x for x in manager.devices if x.id == dev_id), None)
            if d is None:
                raise RuntimeError("o dispositivo foi desconectado")
            manager.resize_zones(d, sizes)
            manager.save()
            return d

        def done(d, exc) -> None:
            if exc is not None:
                self.toast(f"Não foi possível mudar a quantidade de LEDs: {exc}", "error")
                return
            self.toast(f"LEDs atualizados em {self.device_name(d)}")

        self.worker.submit(job, done)

    def toggle_device_power(self, device: Device) -> None:
        """Apaga só este dispositivo (sai do "Todos" para não religar sozinho); de novo, volta como estava."""
        if getattr(device, "static_only", False):
            self.toast(f"{self.device_name(device)} guarda a luz na memória do teclado: use a página dele e o botão "
                       "Gravar na memória.")
            return
        s = self.manager.settings(device)
        if norm_mode(s.mode) == "sw:off":
            self.prefs.light_up(device.id, s)
            self.set_included(device.id, True)
            self.toast(f"{self.device_name(device)} ligado")
        else:
            self.prefs.put_out(device.id, s)
            self.set_included(device.id, False)
            self.toast(f"{self.device_name(device)} desligado")
        self.request_apply([device], f"power:{device.id}", final=True, quiet=True)
        self._save_timer.start()
        self.all_page.rebuild()

    def move_zone(self, device: Device, i: int, j: int) -> None:
        """Troca a ordem de duas saídas; pisca a que mudou de lugar para conferir na hora."""
        if not outputs.can_move(device, i, j):
            return
        self.manager.move_zone(device, i, j)
        # nome e ícone são da peça e vão com ela; efeito próprio e lugar no Canvas ficam na posição
        self.prefs.swap_zones(device.id, i, j)
        pump = self.manager.config.isengard
        spots = {f"{device.id}|{i}": f"{device.id}|{j}", f"{device.id}|{j}": f"{device.id}|{i}"}
        if pump.get("rgb_output") in spots:
            pump["rgb_output"] = spots[pump["rgb_output"]]
        self.save_prefs()
        self.picked_output[device.id] = j
        self._save_timer.start()
        self.canvas_page.rebuild()
        self.go(f"dev:{device.id}")
        self.identify(device, j)

    def identify(self, device: Device, zone: int | None = None) -> None:
        """Pisca o dispositivo (ou uma saída) para identificar; depois volta ao efeito de antes."""
        self.manager.identify(device, zone)
        if zone is None:
            self.toast(f"Piscando: {self.device_name(device)}")
        else:
            name = self.prefs.zone_meta(device.id, zone).get("name") or device.zones[zone].name
            self.toast(f"Piscando a saída {zone + 1}: {name}")

    # -- suspensão do PC --------------------------------------------------------
    def watch_power(self) -> None:
        """Pede ao Windows o aviso de suspender/voltar (cobre também o "modo de espera moderno")."""
        if sys.platform != "win32":
            return
        try:
            register = ctypes.windll.user32.RegisterSuspendResumeNotification
            register.argtypes, register.restype = [ctypes.c_void_p, ctypes.c_uint], ctypes.c_void_p
            register(int(self.winId()), 0)
            hotplug.enabled = True  # a janela já recebe o WM_DEVICECHANGE: as buscas param de repetir a cada 2 s
        except OSError as exc:
            log.warning("sem aviso de suspensão do Windows: %s", exc)

    def nativeEvent(self, kind, message):  # noqa: N802
        if sys.platform == "win32" and bytes(kind) == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0218:  # WM_POWERBROADCAST
                self.power_event(int(msg.wParam))
            elif msg.message == 0x0219:  # WM_DEVICECHANGE
                self.device_change_event(int(msg.wParam))
        return super().nativeEvent(kind, message)

    def device_change_event(self, event: int) -> None:
        """O Windows avisou que algum aparelho USB entrou ou saiu: depois de um instante, confere o Ucal Pro.

        Só o aviso passa por aqui; quem diz se o teclado saiu, voltou ou apareceu é a lista de dispositivos HID."""
        if event in (0x0007, 0x8000, 0x8004):  # DBT_DEVNODES_CHANGED, DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE
            hotplug.changed()
            self._hotplug_timer.start()  # reinicia a espera a cada aviso da rajada

    def power_event(self, event: int) -> None:
        if event == 0x0004 and not self._suspended:  # vai suspender
            self._suspended = True
            log.info("PC suspendendo: apagando os LEDs")
            if self.stall is not None:
                self.stall.suspend()

            def off() -> None:
                self.manager.suspend()
                time.sleep(.5)  # o núcleo do OpenRGB envia em segundo plano

            self.worker.run_now(off, 1.8)
        elif event in (0x0007, 0x0012) and self._suspended:  # voltou
            self._suspended = False
            log.info("PC voltou da suspensão: acendendo os LEDs")
            if self.stall is not None:
                self.stall.resume()
            self.fans.on_resume()
            if self.isengard.screen_on():
                self.isengard.request("on")   # a tela da bomba pode ter apagado com o PC suspenso
            self.worker.submit(self.manager.resume)
            # USB e SMBus podem demorar a responder depois de acordar
            # com a janela como dona, os avisos atrasados somem junto com ela
            QTimer.singleShot(6000, self, lambda: self._suspended or self._quitting or self.fans.on_resume())
            QTimer.singleShot(6000, self, lambda: self._suspended or self._quitting
                              or self.worker.submit(self.manager.reapply))
            # o teclado pode ter ficado sem energia: lê de novo
            QTimer.singleShot(6000, self, lambda: self._quitting or self.ucal_sync.recheck())

    @property
    def lights_on(self) -> bool:
        return not self.prefs.lights_off

    @lights_on.setter
    def lights_on(self, on: bool) -> None:
        if on != self.lights_on:
            self.prefs.lights_off = not on
            self.save_prefs()

    def toggle_lights(self) -> None:
        """Apaga ou acende tudo, lembrando o efeito de cada dispositivo."""
        turning_off = self.lights_on
        kept = [d for d in self.devices if getattr(d, "static_only", False)]  # a luz deles fica na memória
        for d in self.devices:
            if d in kept:
                continue
            s = self.manager.settings(d)
            if turning_off:
                self.prefs.put_out(d.id, s)
            else:
                self.prefs.light_up(d.id, s)
        self.lights_on = not turning_off
        self.save_prefs()
        what = "Luzes apagadas" if turning_off else "Luzes acesas"
        if kept:
            what += f". {', '.join(self.device_name(d) for d in kept)} guarda a luz na memória e não foi alterado."
        self.request_apply(list(self.devices), "lights", True, what)
        self.pages_changed()

    # ================================================================ perfis
    def create_profile(self) -> None:
        if not self.devices:
            self.toast("Conecte um dispositivo antes de salvar um perfil.", "error")
            return
        name = NameDialog.ask(self, "Salvar perfil", "Nome do perfil", self.profiles.unique_name("Meu perfil"), "Salvar perfil")
        if name:
            p = self.profiles.create(name, self.manager)
            self.current_profile = p.id
            self.profiles_changed(f"Perfil {p.name} salvo")

    def apply_profile(self, profile) -> None:
        manager = self.manager

        def job():
            report = ProfileStore.apply(profile, manager)
            manager.save()
            return report

        def done(report, exc) -> None:
            if exc is not None:
                self.toast(f"Falha ao aplicar o perfil: {exc}", "error")
                return
            n = len(report.applied)
            parts = [f"Perfil {profile.name} aplicado em {n} dispositivo{'s' if n != 1 else ''}"]
            if report.missing:
                parts.append("ausentes: " + ", ".join(report.missing))
            for name, err in report.failed:
                d = next((x for x in self.devices if x.name == name), None)
                if d:
                    self.device_errors[d.id] = err
            if report.failed:
                parts.append("falhou em " + "; ".join(f"{n}: {e}" for n, e in report.failed))
            for dev_id in {d.id for d in self.devices} & set(profile.devices):
                self.prefs.lights_before.pop(dev_id, None)  # o perfil já disse como este aparelho fica
            self.current_profile = profile.id
            self.lights_on = True
            self.toast(". ".join(parts), "error" if report.failed or not report.applied else "info")
            self.profiles_page.rebuild()
            self.all_page.refresh()
            if self.current.startswith("dev:"):
                self.go(self.current)

        self.worker.submit(job, done)

    def profiles_changed(self, message: str) -> None:
        self.profiles_page.rebuild()
        self.home_page.rebuild()
        self._update_status()
        self.toast(message)

    # =================================================================== app
    def relaunch_as_admin(self) -> None:
        from .. import elevation

        server = getattr(self, "instance_server", None)
        if server:
            server.close()
        if elevation.relaunch_as_admin(["--minimized"] if not self.isVisible() else []):
            self.quit()
        else:
            if server:
                server.listen(INSTANCE_KEY)
            self.toast("A permissão de administrador não foi concedida.", "error")

    def open_log_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(config_dir())))

    def set_autostart_mode(self, mode: str) -> None:
        """Muda o jeito de abrir com o Windows (pode pedir o UAC; roda fora da interface)."""

        def done(_r, exc) -> None:
            if exc is not None:
                self.toast(f"Não foi possível mudar a inicialização: {exc}", "error")
            else:
                self.toast({"off": "O Syntra Studio não vai mais abrir com o Windows",
                            "normal": "O Syntra Studio vai abrir com o Windows, na bandeja",
                            "admin": "O Syntra Studio vai abrir com o Windows como administrador"}[mode])
            box = getattr(self.settings_page, "autostart", None)
            if box is not None:
                box.set_value(autostart.mode())

        self.worker.submit(lambda: autostart.set_mode(mode), done)

    def set_autostart(self, on: bool) -> None:
        try:
            autostart.set_enabled(on)
            self.toast("O Syntra Studio vai abrir com o Windows" if on else "O Syntra Studio não vai mais abrir com o Windows")
        except OSError as exc:
            self.toast(f"Não foi possível mudar a inicialização: {exc}", "error")

    def set_check_updates(self, on: bool) -> None:
        self.manager.config.check_updates = on
        self._save_config()

    # ================================================================ timers
    def _tick(self) -> None:
        if not self.isVisible() or self.isMinimized():
            return
        interval = PREVIEW_MS if self.isActiveWindow() else PREVIEW_BACKGROUND_MS
        if self._preview.interval() != interval:
            self._preview.setInterval(interval)
        if self.reduce_motion:
            self._slow = (getattr(self, "_slow", 0) + 1) % 12
            if self._slow:
                return
            t = 0.0
        else:
            t = time.monotonic() - self._t0
        for d in self.devices:
            st = self._states.setdefault(d.id, EffectState())
            # aparelho que grava a luz na memória mostra a mesma "foto" parada que recebe
            # (exceto o efeito nativo do Ucal, que roda no firmware e anima na prévia)
            settings = self.manager.settings(d)
            tt = preview_time(settings, d, t)
            self.frames[d.id] = preview_frame(settings, d, tt, st, self.manager.canvas)
        all_cols = []
        for d in self.included_devices():
            fr = self.frames.get(d.id, {})
            all_cols += [c for zi in sorted(fr) for c in fr[zi]][:40]
        for d in self.devices:
            it = self.nav_items.get(f"dev:{d.id}")
            if it is None:
                continue
            fr = self.frames.get(d.id)
            released = self.manager.settings(d).released
            if released:
                it.setToolTip(f"{self.device_name(d)}: com o software do fabricante")
            it.set_colors([] if released or not fr else [c for zi in sorted(fr) for c in fr[zi]][:48])
        inc = self.included_devices()
        g = self.manager.config.global_settings
        synced = bool(inc) and all(norm_mode(self.manager.settings(d).mode) == norm_mode(g.mode)
                                   and list(self.manager.settings(d).colors) == list(g.colors) for d in inc)
        self.all_item.set_subtitle("Sincronizado" if synced else "")
        self.all_item.set_colors(all_cols[:96])
        w = self.stack.currentWidget()
        if w is not None:
            w.tick()

    def _update_isengard_nav(self) -> None:
        status = self.isengard.status()
        self.isengard_item.setVisible(status.detected)
        self.isengard_item.setToolTip(
            f"{status.port} · CH340 (VID 1A86, PID 7523)" if status.detected else ""
        )
        round5 = self.round5.status()
        self.round5_item.setVisible(round5.detected)
        self.round5_item.setToolTip(
            f"{round5.port} · {round5.model} · {round5.width} × {round5.height}"
            if round5.detected else ""
        )
        self.dev_empty.setVisible(not self.devices and not status.detected and not round5.detected)
        if self.current == "isengard" and not status.detected:
            self.go("all")
        if self.current == "round5" and not round5.detected:
            self.go("all")

    def _watch_state(self) -> None:
        if take_quit_request():   # o instalador pediu para fechar (atualização com o app aberto)
            log.info("o instalador pediu para o Syntra fechar")
            self.quit()
            return
        if self.isVisible() and not self.isMinimized():  # janela aberta: acompanha mouse/fone que ligam e desligam
            self.refresh_peripherals(gap=20.0)
        hidden = not self.isVisible() or self.isMinimized()
        phone = self.mobile.watching()  # celular olhando os sensores conta como tela aberta
        self.fans.background = hidden and not self.overlay.enabled and not phone
        # sensores só precisam ser frescos para quem os mostra: overlay, display do Isengard, LCD do WC ou a
        # janela aberta numa tela com leituras (as curvas das fans continuam a cada segundo de qualquer jeito)
        live = (phone or self.overlay.enabled or self.isengard.status().detected or self.round5.status().detected
                or (not hidden and self.current in ("home", "fans", "isengard", "round5", "overlay")))
        self.fans.relaxed = not live
        self._update_isengard_nav()
        if self.manager.errors:
            msg = self.manager.errors.pop(0)
            name, _, err = msg.partition(": ")
            d = next((x for x in self.devices if x.name == name), None)
            if d:
                self.device_errors[d.id] = err
                msg = f"{self.device_name(d)}: {err}"
            self.toast(msg, "error")
            self.pages_changed()
        if not self.scanning and self.manager.openrgb_list_changed():
            log.info("OpenRGB terminou a detecção; atualizando a lista")
            self.scan()
        self._update_status()
        self._watch_games()
        self.boost.tick()
        self._watch_conflicts()
        self._watch_icue()
        if hidden:
            self._page_stale = True
        else:
            self._refresh_current_page()

    def _refresh_current_page(self) -> None:
        self._page_stale = False
        if self.stack.currentWidget() is self.settings_page:
            self.settings_page.refresh()
        elif self.stack.currentWidget() in (self.games_page, self.home_page):
            self.stack.currentWidget().refresh()

    def _catch_up_page(self) -> None:
        if getattr(self, "_page_stale", False) and self.isVisible() and not self.isMinimized():
            self._refresh_current_page()

    def _watch_icue(self) -> None:
        """A cada 5 s: se o iCUE abriu (ou reabriu) e os aparelhos dele não estão na lista, procura de novo."""
        if not getattr(self.manager.config, "icue_enabled", False) or self.scanning:
            return
        self._icue_tick = (getattr(self, "_icue_tick", 0) + 1) % 5
        if self._icue_tick:
            return
        from ..games import running_processes

        up = "icue.exe" in running_processes()
        was, self._icue_up = getattr(self, "_icue_up", up), up
        if up and not was and not any(getattr(d, "kind", "") == "icue" for d in self.devices):
            log.info("iCUE abriu: procurando os aparelhos Corsair")
            QTimer.singleShot(4000, self.scan)  # dá tempo do iCUE ligar o SDK

    def _watch_conflicts(self, force: bool = False) -> None:
        """A cada 3 s, vê se iCUE, Synapse e afins estão abertos."""
        self._conflict_tick = getattr(self, "_conflict_tick", 0) + 1
        if not force and self._conflict_tick % 3:
            return
        from .. import conflicts
        from ..games import running_processes

        try:
            found = conflicts.running(running_processes())
            if self.manager.config.icue_enabled:  # com o iCUE SDK ligado, o iCUE precisa ficar aberto
                found = [f for f in found if f[0] != "iCUE"]
            self.conflict_bar.update_found(found)
        except Exception as exc:
            log.debug("verificação de programas em conflito falhou: %s", exc)

    def _watch_games(self) -> None:
        """Só acompanha quais jogos estão abertos. RGB ON GAME é um modo: a luz do jogo vale enquanto ele está aberto
        (``GameService`` + motor) e some ao fechar; ele não aplica nem troca perfis."""
        self._games_seen = self.games.snapshot().running

    # =============================================================== bandeja
    def _setup_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Syntra Studio")
        menu = QMenu()
        menu.addAction("Abrir", self._show)
        menu.addAction("Apagar ou acender tudo", self.toggle_lights)
        menu.addSeparator()
        menu.addAction("Sair", self.quit)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self._show() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def _show(self) -> None:
        self.showMaximized()
        self.activateWindow()
        self.raise_()

    def _check_pawnio(self) -> None:
        from .. import drivers

        if drivers.pawnio_installed():
            self.driver_bar.hide()
            return
        self.driver_bar.show_action(
            "O driver PawnIO não está instalado: sem ele, a memória RAM e partes da placa-mãe não acendem e alguns "
            "sensores e fans não aparecem.", "Instalar o PawnIO", self._install_pawnio)

    def _offer_native_corsair(self) -> None:
        """O núcleo abriu sem procurar a Corsair (opção do iCUE) e nada veio do iCUE: um clique resolve."""
        off = bool(getattr(self.manager, "corsair_off", False))
        if off and not self.manager.config.icue_enabled:
            self._corsair_offer = False     # já desligou a opção; o núcleo só relê isso ao reabrir
            self.restart_bar.need_restart("Reinicie o Syntra para ele achar os aparelhos Corsair (só fechar no X "
                                          "não reinicia).")
            return
        blocked = off and not any(getattr(d, "kind", "") == "icue" for d in self.devices)
        if blocked and not self._corsair_offer:     # quem clicou em "Agora não" não vê de novo a cada busca
            self.restart_bar.show_action("Corsair (Commander, RAM) só pelo iCUE, e ele não respondeu.",
                                         "Usar sem o iCUE", self.use_native_corsair)
        elif self._corsair_offer and not blocked and self.restart_bar.found == "action":
            self.restart_bar.hide()     # o iCUE abriu
        self._corsair_offer = blocked

    def use_native_corsair(self) -> None:
        self.manager.config.icue_enabled = False
        self._save_config()     # antes de reabrir: o temporizador de salvar pode não chegar a disparar
        self.restart_app()

    def _install_pawnio(self) -> None:
        from .. import drivers

        self.driver_bar.text.setText("⚠ Instalando o PawnIO (pacote oficial pelo winget)…")
        for b in self.driver_bar.buttons:
            b.setEnabled(False)

        def done(res, exc):
            ok, msg = res if exc is None else (False, str(exc))
            if ok:
                self.driver_bar.hide()
                self.restart_bar.need_restart(msg)
            else:
                self.toast(f"Não deu para instalar o PawnIO: {msg}", "error")
                self._check_pawnio()
        self.worker.submit(drivers.install_pawnio, done)

    def restart_app(self) -> None:
        """Fecha e abre de novo (com a mesma elevação), esperando esta instância sair."""
        import subprocess
        import sys

        exe = sys.executable.replace("'", "''")
        extra = "" if getattr(sys, "frozen", False) else " -ArgumentList '-m','syntra_studio'"
        cmd = f"Start-Sleep -Seconds 3; Start-Process -FilePath '{exe}'{extra}"
        try:
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                             creationflags=0x08000000)
        except OSError as exc:
            self.toast(f"Não foi possível reiniciar: {exc}", "error")
            return
        self.quit()

    def quit(self) -> None:
        self._quitting = True
        if self.stall is not None:
            self.stall.stop()  # fechar demora um pouco: não é travada
        self.boost.shutdown()
        self.close()

    def closeEvent(self, ev) -> None:
        if self.tray and not self._quitting:
            ev.ignore()
            self.hide()
            self.tray.showMessage("Syntra Studio", "Continua na bandeja para manter os efeitos. Para sair, use o ícone da bandeja.",
                                  QSystemTrayIcon.Information, 3000)
            return
        self.mobile.shutdown()
        self._save_config()
        self.canvas_feed.stop()
        self.games.stop()
        self.isengard.stop()
        self.keyboard_service.stop()
        self.gamepads.stop()
        self.round5_page.shutdown()   # para o vídeo (FFmpeg) antes de o Qt destruir a janela
        self.round5.stop()
        self.overlay.shutdown()
        self.photos.stop()
        self.fans.stop()  # devolve as fans para a placa-mãe/GPU antes de sair
        guard = _exit_guard()  # depois de devolver as fans e salvar: daqui em diante só o hardware de luz
        self.worker.shutdown()
        self.manager.shutdown()
        guard.cancel()
        ev.accept()
        QApplication.quit()


# Com a detecção do OpenRGB travada, desligar o núcleo demora (ele só desiste após 60 s).
EXIT_LIMIT = 10.0


def _exit_guard(seconds: float | None = None) -> threading.Timer:
    """Encerra o processo à força se sair demorar demais. ``cancel()`` quando tudo desligou direito."""
    def force() -> None:
        log.warning("o desligamento travou: encerrando o processo")
        logging.shutdown()
        os._exit(0)

    guard = threading.Timer(EXIT_LIMIT if seconds is None else seconds, force)
    guard.daemon = True
    guard.start()
    return guard


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    try:
        config_dir().mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            config_dir() / "syntra-studio.log", maxBytes=512_000, backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=handlers)
    _enable_crash_log()


_crash_log = None  # mantém o arquivo aberto: o faulthandler escreve nele no crash


def _enable_crash_log() -> None:
    """Grava a pilha Python de crashes nativos (access violation em Qt/FFmpeg/driver).

    O app empacotado não tem console, então sem isso um crash fechava o Syntra
    sem deixar nada no log.
    """
    global _crash_log
    try:
        path = config_dir() / "syntra-studio-crash.log"
        mode = "w" if path.exists() and path.stat().st_size > 1_000_000 else "a"
        _crash_log = open(path, mode, encoding="utf-8")
        _crash_log.write(f"\n--- Syntra Studio {__version__} iniciado em {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        _crash_log.flush()
        faulthandler.enable(_crash_log, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        log.debug("Não foi possível ativar o registro de crashes.", exc_info=True)


def configure_video_decoding() -> None:
    """Decodifica vídeo (ROUND5/Canvas) na CPU.

    Os quadros sempre viram QImage na CPU (``QVideoFrame.toImage``) para o LCD
    de 480x480 ou para amostrar cores. Com decodificação por hardware (D3D11),
    cada quadro exige cópia GPU→CPU síncrona na thread da interface, um caminho
    que depende do driver de vídeo e pode travar a janela. Respeita um valor
    já definido pelo usuário. Precisa rodar antes do primeiro QMediaPlayer.
    """
    # "," = lista vazia de backends de hardware (documentação do Qt Multimedia).
    os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", ",")


def _notify_running_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        sock.disconnectFromServer()
        return True
    return False


def _listen_for_instances(win: "MainWindow") -> QLocalServer | None:
    server = QLocalServer(win)
    QLocalServer.removeServer(INSTANCE_KEY)
    if not server.listen(INSTANCE_KEY):
        return None

    def on_connection() -> None:
        conn = server.nextPendingConnection()
        if conn:
            conn.readyRead.connect(lambda: (conn.readAll(), win._show()))
            conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_connection)
    return server


def ui_scale_for(logical_height: int) -> float:
    """Fator de tamanho da interface para telas grandes sem ampliação do Windows (QHD, 4K...).

    A interface foi desenhada para 1080p: numa tela de 1440 linhas lógicas ela ficava com 75% do tamanho.
    Telas até 1200 linhas ficam como estão; acima disso cresce na proporção (no máximo 1,5x).
    """
    if logical_height <= 1200:
        return 1.0
    return round(min(1.5, logical_height / 1080) * 20) / 20


def auto_ui_scale() -> float:
    if sys.platform != "win32":
        return 1.0
    try:
        import ctypes

        user32 = ctypes.windll.user32
        dpi = int(user32.GetDpiForSystem()) if hasattr(user32, "GetDpiForSystem") else 96
        return ui_scale_for(int(user32.GetSystemMetrics(1) * 96 / max(96, dpi)))  # SM_CYSCREEN, em pixels lógicos
    except Exception:  # noqa: BLE001
        return 1.0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="syntra-studio")
    p.add_argument("--minimized", action="store_true", help="inicia escondido na bandeja")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--after-restart", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--medir", action="store_true", help=argparse.SUPPRESS)  # anota o consumo no registro
    args = p.parse_args(argv)
    take_quit_request()   # pedido velho, de uma instalação que já acabou
    if args.after_restart:
        time.sleep(2)
    _setup_logging(args.verbose)
    # no app empacotado, o erro que derruba uma thread sumia sem deixar rastro
    threading.excepthook = lambda a: log.error("a thread %s parou", getattr(a.thread, "name", "?"),
                                              exc_info=(a.exc_type, a.exc_value, a.exc_traceback))

    log.info("Syntra Studio %s iniciando", __version__)
    configure_video_decoding()
    if not os.environ.get("QT_SCALE_FACTOR"):
        scale = auto_ui_scale()
        if scale > 1.0:
            os.environ["QT_SCALE_FACTOR"] = str(scale)  # tem de valer antes de criar o QApplication
            log.info("tela grande: interface ampliada para %d%%", round(scale * 100))
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Syntra Studio")
    app.setApplicationDisplayName("Syntra Studio")
    app.setStyle("Fusion")
    from .gc_guard import install as install_gc

    install_gc(app)  # objetos do Qt só podem ser destruídos na thread da interface
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())

    if _notify_running_instance():
        return 0

    from ..games import running_processes

    running_processes()  # começa já a ler a lista de processos em segundo plano (no PC lento leva segundos)
    sys.setswitchinterval(0.001)  # a interface recupera o GIL em 1 ms (padrão 5 ms) quando as threads de luz/sensores rodam
    manager = Manager()
    win = MainWindow(manager)
    win.boost.booster.recover()  # só depois de saber que não há outra cópia aberta
    stall = win.stall = perf.StallWatch(dump_file=_crash_log)
    win.stall_beat = QTimer(win, interval=100)
    win.stall_beat.timeout.connect(stall.beat)
    win.stall_beat.start()
    stall.start()
    if args.medir:
        perf.watch()
    win.photos.online = True
    win.watch_power()
    from .wheel_guard import install as install_wheel_guard

    install_wheel_guard(win.windowHandle())  # a roda do mouse só rola a página
    manager.start()
    win.fans.start()
    win.isengard.start()
    win.gamepads.start()
    win.round5.start()
    win.canvas_feed.apply()
    if not (args.minimized and win.tray):
        win.showMaximized()  # abre expandido, como o botão de maximizar
    win.scan()
    server = _listen_for_instances(win)
    win.instance_server = server
    if manager.config.check_updates:
        QTimer.singleShot(4000, lambda: win.updates.check(silent=True))
    try:
        rc = app.exec()
        _exit_guard()  # threads presas no hardware também não podem segurar o processo (morre junto se sair antes)
        stall.stop()
        if server:
            server.close()
        return rc
    except Exception as exc:  # pragma: no cover
        dialogs.critical(None, "Syntra Studio", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
