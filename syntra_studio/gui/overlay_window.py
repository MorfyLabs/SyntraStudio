"""A janela do overlay (transparente, sempre por cima, sem receber clique) e o controle que a alimenta.

Quando o RivaTuner (RTSS) está aberto e a opção está ligada, o texto vai para ele e aparece dentro de qualquer jogo,
inclusive em tela cheia exclusiva; senão, a janela própria fica por cima do jogo.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import overlay, rtss
from ..fps import FpsMonitor, foreground_is_game, foreground_monitor, foreground_pid

def exclusive_fullscreen() -> bool:
    """Jogo em tela cheia exclusiva (D3D): nenhuma janela fica por cima, só o RivaTuner desenha dentro dele."""
    if sys.platform != "win32":
        return False
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (OSError, AttributeError):
        return False
    return state.value == 3  # QUNS_RUNNING_D3D_FULL_SCREEN


if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)


class OverlayWindow(QWidget):
    """Desenha as linhas no estilo do Afterburner/RTSS, com tudo vindo da configuração."""

    def __init__(self, preview: bool = False) -> None:
        flags = Qt.Widget if preview else (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                                           Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.preview = preview
        if not preview:
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.rows: list[tuple] = []
        self.times: list[float] = []
        self.cfg: dict = overlay.settings({})
        self._native_done = False

    # -- medidas -----------------------------------------------------------
    def _fonts(self):
        s = float(self.cfg.get("scale", 1.0))
        fam = self.cfg.get("font", "Consolas")

        def f(px: float) -> QFont:
            ft = QFont(fam)
            ft.setPixelSize(max(6, round(px * s)))
            ft.setBold(True)
            return ft
        return s, f(15), f(17), f(11)

    def _graph_on(self) -> bool:
        return "graph" in self.cfg.get("items", []) and bool(self.times)

    def _layout(self) -> tuple[float, float]:
        s, lf, vf, uf = self._fonts()
        fl, fv, fu = QFontMetricsF(lf), QFontMetricsF(vf), QFontMetricsF(uf)
        pad, gap = 10 * s, 12 * s
        units = self.cfg.get("units", True)
        widths = []
        for label, _c, vals in self.rows:
            w = fl.horizontalAdvance(label) + gap * 0.7
            for v, u, _a in vals:
                w += fv.horizontalAdvance(v) + (3 * s + fu.horizontalAdvance(u) if units and u else 0) + gap
            widths.append(w)
        line = fv.height() + 2 * s
        gh = float(self.cfg.get("graph_height", 34)) * s
        if self.cfg.get("layout") == "horizontal":
            width = sum(widths) + gap * max(0, len(widths) - 1)
            height = line if self.rows else 0
            if self._graph_on():
                width += 160 * s + gap
                height = max(height, gh)
        else:
            width = max(widths, default=0)
            height = len(self.rows) * line
            if self._graph_on():
                height += gh + 10 * s
                width = max(width, 220 * s)
        return width + 2 * pad, height + 2 * pad

    # -- conteúdo ----------------------------------------------------------
    def set_content(self, rows: list[tuple], times: list[float], cfg: dict) -> None:
        self.rows, self.times, self.cfg = rows, times, cfg
        w, h = self._layout()
        if self.preview:
            self.setFixedSize(int(w) + 2, int(h) + 2)
            self.update()
            return
        self.resize(int(w) + 2, int(h) + 2)
        scr = self._screen().geometry()
        ox, oy = int(cfg.get("offset_x", 12)), int(cfg.get("offset_y", 12))
        pos = cfg.get("position", "tl")
        x = scr.left() + ox if pos in ("tl", "bl") else scr.right() - self.width() - ox
        y = scr.top() + oy if pos in ("tl", "tr") else scr.bottom() - self.height() - oy
        if pos in ("tc", "bc"):
            x = scr.left() + (scr.width() - self.width()) // 2
            y = scr.top() + oy if pos == "tc" else scr.bottom() - self.height() - oy
        self.move(x, y)
        self.update()
        self._keep_on_top()

    def _screen(self):
        """Monitor escolhido; no automático, o monitor onde está o jogo da frente."""
        screens = QGuiApplication.screens()
        idx = int(self.cfg.get("monitor", -1))
        if 0 <= idx < len(screens):
            return screens[idx]
        at = foreground_monitor()
        if at is None or len(screens) < 2:
            return QGuiApplication.primaryScreen()
        lx, ty = at

        def dist(sc) -> float:  # o Qt mede em pixels lógicos; o Windows, em reais
            g, k = sc.geometry(), sc.devicePixelRatio()
            return min(abs(g.x() * k - lx) + abs(g.y() * k - ty), abs(g.x() - lx) + abs(g.y() - ty))
        return min(screens, key=dist)

    # -- Windows: clique atravessa e fica sempre por cima ------------------
    def _keep_on_top(self) -> None:
        if sys.platform != "win32" or not self.isVisible():
            return
        user32 = ctypes.windll.user32
        hwnd = int(self.winId())
        if not self._native_done:
            ex = user32.GetWindowLongW(hwnd, -20)
            # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
            user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000 | 0x8)
            self._native_done = True
        # o jogo pode subir por cima: reafirma o topo a cada atualização, sem roubar o foco
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)

    # -- desenho -----------------------------------------------------------
    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        self.paint(g)
        g.end()

    def paint(self, g: QPainter) -> None:
        cfg = self.cfg
        colors = cfg.get("colors", overlay.DEFAULT_COLORS)
        s, lf, vf, uf = self._fonts()
        pad, gap = 10 * s, 12 * s
        if cfg.get("background", True):
            bg = QColor(colors.get("bg", "#080a0e"))
            bg.setAlphaF(max(0.0, min(1.0, float(cfg.get("opacity", 0.85)))))
            g.setPen(Qt.NoPen)
            g.setBrush(bg)
            r = float(cfg.get("radius", 8)) * s
            g.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), r, r)
        fl, fv, fu = QFontMetricsF(lf), QFontMetricsF(vf), QFontMetricsF(uf)
        line = fv.height() + 2 * s
        units = cfg.get("units", True)
        horizontal = cfg.get("layout") == "horizontal"
        x, y = pad, pad + fv.ascent()
        label_w = max((fl.horizontalAdvance(lb) for lb, _c, _v in self.rows), default=0) + gap * 0.7
        for label, color, vals in self.rows:
            self._text(g, QPointF(x, y), label, lf, QColor(color))
            x += (fl.horizontalAdvance(label) + gap * 0.7) if horizontal else label_w
            for v, u, alarm in vals:
                self._text(g, QPointF(x, y), v, vf, QColor(alarm or colors.get("value", "#ffffff")))
                x += fv.horizontalAdvance(v)
                if units and u:
                    x += 3 * s
                    self._text(g, QPointF(x, y), u, uf, QColor(colors.get("unit", "#c8cdd7")))
                    x += fu.horizontalAdvance(u)
                x += gap
            if not horizontal:
                x, y = pad, y + line
        if self._graph_on():
            gh = float(cfg.get("graph_height", 34)) * s
            if horizontal:
                r = QRectF(x, pad + (fv.height() - gh) / 2 if gh < fv.height() else pad, 160 * s, gh)
            else:
                r = QRectF(pad, y - fv.ascent() + 6 * s, self.width() - 2 * pad, gh)
            g.setPen(Qt.NoPen)
            g.setBrush(QColor(255, 255, 255, 18))
            g.drawRect(r)
            hi = max(max(self.times), 1000 / 30)
            path = QPainterPath()
            n = len(self.times)
            for i, t in enumerate(self.times):
                p = QPointF(r.left() + r.width() * i / max(1, n - 1), r.bottom() - r.height() * min(1.0, t / hi))
                path.moveTo(p) if i == 0 else path.lineTo(p)
            g.setPen(QPen(QColor(colors.get("graph", "#ff9f1a")), 1.6 * s))
            g.setBrush(Qt.NoBrush)
            g.drawPath(path)

    def _text(self, g: QPainter, pos: QPointF, text: str, font: QFont, color: QColor) -> None:
        """Texto com contorno escuro opcional (lê bem sobre qualquer cena do jogo)."""
        path = QPainterPath()
        path.addText(pos, font, text)
        if self.cfg.get("outline", True):
            g.setPen(QPen(QColor(0, 0, 0, 220), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.setBrush(Qt.NoBrush)
            g.drawPath(path)
        g.setPen(Qt.NoPen)
        g.setBrush(color)
        g.drawPath(path)


class OverlayController:
    """Liga/desliga o overlay, mede o FPS só enquanto ele está ligado, escolhe RTSS ou janela e atende o atalho."""

    VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "meta": 0x5B}

    def __init__(self, win: "MainWindow") -> None:
        self.win = win
        self.cfg = overlay.settings(win.manager.config.overlay)
        self.cfg.setdefault("use_rtss", True)
        self.window = OverlayWindow()
        self.fps = FpsMonitor()
        self.rtss = rtss.RtssOsd()
        self.via_rtss = False
        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.keys = QTimer(interval=60)
        self.keys.timeout.connect(self._hotkey)
        self._was_down = False
        self._rtss_tick = 0
        self._rtss_up = False
        self._rtss_launch = -1e9
        self.keys.start()
        if self.cfg["enabled"]:
            self.start()

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled"))

    def set_enabled(self, on: bool) -> None:
        self.cfg["enabled"] = bool(on)
        self.win._save_timer.start()
        self.start() if on else self.stop()

    def start(self) -> None:
        if not self.fps.running and not self.fps.start():
            log.info("overlay sem FPS: %s", self.fps.error)
        # abre o RivaTuner já ao ligar (ou ao abrir o app): ele só entra nos jogos abertos depois dele
        if self.cfg.get("use_rtss", True) and rtss.installed() and not rtss.running():
            self._rtss_launch = time.monotonic()
            rtss.launch()
        self.timer.start(max(100, int(self.cfg.get("interval", 250))))
        self.refresh()

    def stop(self) -> None:
        self.timer.stop()
        self.window.hide()
        if self.rtss.active:
            self.rtss.release()
        self.via_rtss = False
        self.fps.stop()

    def data(self) -> tuple[list[tuple], list[float]]:
        snap = self.win.fans.snapshot()
        rd = overlay.readings(getattr(snap, "metrics", []), overlay.system_ram())
        _pid, st = self.fps.current() if self.fps.running else (0, None)
        return overlay.rows(self.cfg["items"], rd, st, cfg=self.cfg), (st or {}).get("times", [])

    def in_game(self) -> bool:
        """Jogo na frente: tela cheia/sem bordas ou um processo que desenha quadros (e não o próprio Syntra)."""
        pid = foreground_pid()
        if pid == os.getpid():
            return False
        if foreground_is_game():
            return True
        running = self.win.games.snapshot().running
        return bool(running) and self.fps.counter.stats(pid) is not None

    def _rtss_available(self) -> bool:
        if not self.cfg.get("use_rtss", True):
            return False
        self._rtss_tick = (self._rtss_tick + 1) % 8  # ver se o RTSS abriu/fechou a cada ~2 s
        if self._rtss_tick == 1:
            self._rtss_up = rtss.running()
            # instalado mas fechado: o Syntra abre (no máximo a cada 30 s) para ele sempre sobrepor os jogos
            if not self._rtss_up and time.monotonic() - self._rtss_launch > 30 and rtss.installed():
                self._rtss_launch = time.monotonic()
                rtss.launch()
        return self._rtss_up

    def refresh(self) -> None:
        if self.timer.interval() != max(100, int(self.cfg.get("interval", 250))):
            self.timer.setInterval(max(100, int(self.cfg.get("interval", 250))))
        rows, times = self.data()
        game = self.in_game()
        # a janela própria do Syntra é o padrão; o RivaTuner só entra quando ela não aparece: jogo em tela cheia
        # exclusiva (e o RivaTuner dentro dele)
        rtss_needed = game and exclusive_fullscreen() and foreground_pid() in self.rtss.hooked_pids()
        if self._rtss_available() and rtss_needed:
            self.window.hide()
            self.via_rtss = self.rtss.update(rtss.to_tags(rows, self.cfg))
            if self.via_rtss:
                return
        elif self.rtss.active:
            self.rtss.release()
        self.via_rtss = False
        show = not self.cfg.get("only_games", True) or game
        if show != self.window.isVisible():
            self.window.setVisible(show)
        if show:
            self.window.set_content(rows, times, self.cfg)

    def _hotkey(self) -> None:
        if sys.platform != "win32":
            return
        mods, key = overlay.parse_hotkey(self.cfg.get("hotkey", overlay.HOTKEY))
        get = ctypes.windll.user32.GetAsyncKeyState
        vk = int(self.cfg.get("hotkey_vk") or overlay.hotkey_vk(key))  # gravado na tela = código exato da tecla
        down = (all(get(self.VK[m]) & 0x8000 for m in mods if m in self.VK) and bool(get(vk) & 0x8000))
        if down and not self._was_down:
            self.set_enabled(not self.enabled)
            self.win.toast("Overlay " + ("ligado" if self.enabled else "desligado"))
            page = getattr(self.win, "overlay_page", None)
            if page is not None:
                page.refresh()
        self._was_down = down

    def shutdown(self) -> None:
        self.keys.stop()
        self.stop()
        self.window.close()
