"""Junta a bateria dos aparelhos (controles, mouse M686, fone JBL), avisa quando está fraca e atualiza a bandeja."""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import jbl_hid, jbl_proto, mouse_hid
from ..battery_hub import STALE, BatteryBook
from ..config import config_dir

log = logging.getLogger(__name__)

TICK_MS = 5_000
USB_EVERY = 60.0        # mouse e fone: uma pergunta por minuto (só leitura)
USB_RETRY = 20.0        # não respondeu (dormindo): tenta de novo logo
GAMESIR_EVERY = 300.0


class BatteryWatch(QObject):
    read = Signal(str, str, object, bool)        # chave, nome, nível, carregando

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self.book = BatteryBook(config_dir() / "battery.json")
        self.read.connect(self.take)
        self._next_usb = 0.0
        self._busy = False
        self._next_gamesir = 0.0
        self._seen: frozenset = frozenset()
        self.timer = QTimer(self, interval=TICK_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self) -> None:
        for pad in self.win.gamepads.pads():
            state = pad.state
            if state is None:
                continue
            name = self.win.prefs.device_name(pad.id, pad.name)
            if self.win.gamepads.is_gamesir(pad):          # o XInput mente; vale só o que o canal da GameSir leu
                found = self.win.gamepads.gamesir.battery(time.monotonic())
                if found is not None:
                    self.take(pad.id, name, *found)
            elif state.battery is not None:                # o XInput só sabe quatro degraus: sem previsão
                self.take(pad.id, name, state.battery, state.charging, coarse=pad.kind != "dualsense")
        self._ask_usb()
        self.book.save()
        self.apply()
        self._tray()

    def _device(self, kind: str):
        if kind == "mouse":
            return next((p for p in self.win.peripherals if p.controllable), None)
        return next((p for p in self.win.peripherals if jbl_proto.USB_ID in p.ids), None)

    def peripherals_changed(self) -> None:
        """Mouse ou fone apareceu: pergunta já, sem esperar o relógio."""
        seen = frozenset(p.key for p in self.win.peripherals)
        if seen - self._seen:
            self._next_usb = 0.0
            self._ask_usb()
        self._seen = seen
        self.apply()

    def feed(self, kind: str, level, charging: bool = False) -> None:
        """Leitura que uma página fez: vale também para os cartões."""
        p = self._device(kind)
        if p is not None and level is not None:
            self.take(p.key, self.win.prefs.device_name(p.key, p.name), level, charging, coarse=kind == "mouse")

    def level(self, kind: str) -> tuple[int, bool] | None:
        p = self._device(kind)
        item = self.book.items.get(p.key) if p is not None else None
        return (item["level"], item.get("charging", False)) if item else None

    def apply(self) -> None:
        """Põe o selo em cada cartão: faixa de Dispositivos e Início."""
        now = time.time()
        cards = [(key.split(":", 1)[1], it) for key, it in self.win.nav_items.items()
                 if key.startswith(("dev:", "pad:", "periph:"))]
        home = getattr(self.win, "home_page", None)
        cards += list(home.bars.items()) if home is not None else []
        for dev_id, card in cards:
            item = self.book.items.get(dev_id)
            found = None if item is None else (item["level"], item.get("charging", False),
                                               now - item.get("at", 0) > STALE)
            if found != card.battery:
                card.battery = found
                card.updateGeometry()     # na faixa de Dispositivos o selo faz parte da largura
                card.update()

    def _ask_usb(self) -> None:
        now = time.monotonic()
        gamesir = (any(self.win.gamepads.is_gamesir(p) for p in self.win.gamepads.pads())
                   and now >= self._next_gamesir)
        mouse, phone = self._device("mouse"), self._device("headset")
        if self._busy or not ((mouse or phone) and now >= self._next_usb or gamesir):
            return
        wanted = []
        if now >= self._next_usb:
            wanted = [(p.key, self.win.prefs.device_name(p.key, p.name), p is mouse) for p in (mouse, phone) if p]
        self._busy = True
        if wanted:
            self._next_usb = now + USB_EVERY
        if gamesir:
            self._next_gamesir = now + GAMESIR_EVERY

        def job() -> None:
            try:
                for key, name, is_mouse in wanted:       # antes do GameSir, que demora mais
                    level, charging = None, False
                    try:
                        if is_mouse:
                            level, charging, _stage = mouse_hid.read_status()
                        else:
                            state = jbl_hid.run(lambda head: head.read())
                            level = state.battery if state and state.connected else None
                    except Exception as exc:       # noqa: BLE001 - aparelho que caiu não derruba nada
                        log.info("bateria de %s: %s", name, exc)
                    if level is None:
                        self._next_usb = min(self._next_usb, time.monotonic() + USB_RETRY)
                    else:
                        self.read.emit(key, name, level, bool(charging))
                if gamesir:
                    try:
                        self.win.gamepads.gamesir.poll_battery()
                    except Exception as exc:       # noqa: BLE001
                        log.info("bateria do GameSir: %s", exc)
            except RuntimeError:
                pass                               # o app fechou no meio
            finally:
                self._busy = False

        threading.Thread(target=job, name="bateria", daemon=True).start()

    def take(self, key: str, name: str, level, charging: bool = False, coarse: bool = False) -> None:
        coarse = coarse or key.startswith("mouse-")
        warn = self.book.update(key, name, level, charging, low=self.win.prefs.battery_low, coarse=coarse)
        self.apply()
        if warn:
            text = f"{name}: bateria em {level}%"
            self.win.toast(text, "warning")
            if self.win.tray:
                from PySide6.QtWidgets import QSystemTrayIcon

                self.win.tray.showMessage("Bateria fraca", text, QSystemTrayIcon.Warning, 8000)

    def _tray(self) -> None:
        if not self.win.tray:
            return
        now = time.time()
        lines = [f"{i['name']}: {i['level']}%" for i in self.book.items.values() if now - i.get("at", 0) <= STALE]
        self.win.tray.setToolTip("\n".join(["Syntra Studio", *lines])[:127])   # limite do Windows
