"""Liga a ponte do Syntra Mobile à janela: threads do servidor -> thread da interface, imagens e firewall."""

from __future__ import annotations

import base64
import logging
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout  # no Python 3.10 não é o TimeoutError comum
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath

from ..color import RGB
from ..config import config_dir
from ..mobile_server import ActionError, MobileServer, Pairing
from . import art, effect_thumbs, glass, mobile_api, theme, widgets
from .mobile_screen import RemoteScreen

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)

RULE = "Syntra Studio Mobile"
THEME_KEYS = ("bg", "surface", "raised", "line", "text", "muted", "faint", "accent", "on_accent", "ok", "warn",
              "error", "amber", "fill", "fill2")


def _encode(img: QImage, fmt: str = "PNG", quality: int = -1) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, fmt, quality)
    return bytes(data.data())


def _svg_path(name: str) -> str:
    """O desenho do ícone do PC como caminho SVG (grade 24x24)."""
    path = QPainterPath()
    widgets._ICONS[name](path)
    f = lambda v: f"{v:.2f}".rstrip("0").rstrip(".")  # noqa: E731
    out, i = [], 0
    while i < path.elementCount():
        e = path.elementAt(i)
        if e.type == QPainterPath.MoveToElement:
            out.append(f"M{f(e.x)} {f(e.y)}")
            i += 1
        elif e.type == QPainterPath.LineToElement:
            out.append(f"L{f(e.x)} {f(e.y)}")
            i += 1
        else:
            a, b = path.elementAt(i + 1), path.elementAt(i + 2)
            out.append(f"C{f(e.x)} {f(e.y)} {f(a.x)} {f(a.y)} {f(b.x)} {f(b.y)}")
            i += 3
    return "".join(out)


def firewall(allow: bool, port: int, run=subprocess.run) -> bool:
    """Abre (ou fecha) a porta no Firewall do Windows só para a rede local em redes privadas. ``True`` se deu certo.

    Precisa de administrador (o programa instalado sempre roda assim)."""
    if sys.platform != "win32":
        return True
    base = ["netsh", "advfirewall", "firewall"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def call(args) -> bool:
        try:
            return run(base + args, capture_output=True, timeout=15, creationflags=flags).returncode == 0
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("firewall: %s", exc)
            return False

    call(["delete", "rule", f"name={RULE}"])  # nunca acumula regras repetidas
    if not allow:
        return True
    return call(["add", "rule", f"name={RULE}", "dir=in", "action=allow", "protocol=TCP", f"localport={port}",
                 "remoteip=localsubnet", "profile=private,domain"])


class MobileController(QObject):
    """Dono do servidor. Tudo que mexe no app volta para a thread da interface antes de rodar."""

    _task = Signal(object)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self._task.connect(self._run, Qt.QueuedConnection)
        self.pairing = Pairing(config_dir() / "mobile.json")
        self.server = MobileServer(self.pairing, self._state, self._action, assets=self._assets, image=self._image,
                                   screen=self._screen)
        self.screen = RemoteScreen(win)
        self.error = ""
        self.view = ""
        self._assets_cache: dict | None = None
        self._images: dict[str, bytes] = {}
        self.firewall = firewall  # trocado nos testes

    # -- liga/desliga -------------------------------------------------------------------------------------------
    def start(self) -> None:
        """Chamado ao abrir o app e pelo interruptor: só sobe se a pessoa ligou."""
        if not self.win.prefs.mobile or self.server.running:
            return
        try:
            self.server.start()
            self.error = ""
        except OSError as exc:
            self.error = f"Não foi possível abrir a porta {self.server.port}: {exc}"
            log.warning("Syntra Mobile: %s", self.error)
            return
        self._in_background(lambda: self.firewall(True, self.server.port))

    def set_enabled(self, on: bool) -> None:
        self.win.prefs.mobile = bool(on)
        self.win.save_prefs()
        if on:
            self.start()
        else:
            self.screen.release()
            self.server.stop()
            self.error = ""
            self._in_background(lambda: self.firewall(False, self.server.port))

    def set_screen_enabled(self, on: bool) -> None:
        self.win.prefs.mobile_screen = bool(on)
        self.win.save_prefs()
        if not on:
            self.screen.release()

    def shutdown(self) -> None:
        self.screen.release()
        self.server.stop()

    @staticmethod
    def _in_background(job: Callable[[], object]) -> None:
        threading.Thread(target=job, name="firewall", daemon=True).start()

    def watching(self) -> bool:
        """Há um celular olhando uma tela com leituras de sensores agora?"""
        return (self.server.running and time.monotonic() - self.server.last_seen < 8
                and self.view.partition(":")[0] in ("home", "fans", "overlay", "extras"))

    # -- ponte entre threads ------------------------------------------------------------------------------------
    def _run(self, task) -> None:
        fn, future = task
        if not future.set_running_or_notify_cancel():
            return  # o celular já desistiu de esperar: não executa atrasado
        try:
            future.set_result(fn())
        except Exception as exc:  # noqa: BLE001 - volta para a thread do pedido
            future.set_exception(exc)

    def _invoke(self, fn: Callable[[], object], timeout: float = 8.0):
        future: Future = Future()
        self._task.emit((fn, future))
        try:
            return future.result(timeout)
        except FutureTimeout:
            future.cancel()
            raise TimeoutError from None

    def _state(self, view: str) -> dict:
        self.view = view
        return self._invoke(lambda: mobile_api.state(self.win, view))

    def _require_screen(self) -> None:
        if not self.win.prefs.mobile_screen:
            raise ActionError("Ligue o Controle total no PC, em Ajustes > Integrações > Syntra Mobile.")

    def _screen(self, since: int):
        def grab():
            self._require_screen()
            return self.screen.frame(since)

        return self._invoke(grab)

    def _input(self, args: dict) -> str:
        self._require_screen()
        self.screen.input(args)
        return ""

    def _action(self, name: str, args: dict) -> str:
        if name == "input":
            return self._invoke(lambda: self._input(args))
        if name != "level":
            log.info("Syntra Mobile: %s", name)
        return self._invoke(lambda: mobile_api.action(self.win, name, args))

    def _assets(self) -> dict:
        return self._invoke(self._build_assets)

    def _image(self, key: str) -> bytes | None:
        return self._invoke(lambda: self._build_image(key))

    # -- visual: o mesmo do PC ----------------------------------------------------------------------------------
    def _build_assets(self) -> dict:
        if self._assets_cache is None:
            backdrop = _encode(glass.backdrop(430, 932, theme.SYNTRA, 1.0).toImage(), "JPG", 85)
            self._assets_cache = {
                "icons": {name: _svg_path(name) for name in widgets._ICONS},
                "themes": {n: {k: getattr(p, k) for k in THEME_KEYS}
                           for n, p in (("syntra", theme.SYNTRA), ("black", theme.DARK), ("light", theme.LIGHT))},
                "backdrop": "data:image/jpeg;base64," + base64.b64encode(backdrop).decode(),
            }
        return self._assets_cache

    def _build_image(self, key: str) -> bytes | None:
        kind, _, rest = key.partition(":")
        if kind == "thumb":  # miniatura de um bloco de efeito (fica guardada)
            if key not in self._images:
                if not effect_thumbs.has_thumb(rest):
                    return None
                img = effect_thumbs.render(rest)
                if img is None:
                    return None
                self._images[key] = _encode(img)
            return self._images[key]
        if kind != "photo":
            return None
        dev_id = rest.rpartition(":")[0]  # o fim é só a versão da foto
        d = next((x for x in self.win.devices if x.id == dev_id), None)
        if d is None:
            return None
        photo = self.win.photos.image(d.id)
        if photo is not None:
            return _encode(photo.scaledToHeight(150, Qt.SmoothTransformation))
        light = mobile_api._light(self.win, d) or "#3a3d55"
        img = QImage(240, 160, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        g = QPainter(img)
        g.setRenderHint(QPainter.Antialiasing)
        art.draw_device(g, QRectF(4, 4, 232, 152), self.win.device_icon(d), [RGB.from_hex(light)] * 24)
        g.end()
        return _encode(img)
