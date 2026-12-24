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

TICK_MS = 30_000
USB_EVERY = 300.0       # mouse e fone: uma pergunta a cada 5 min (só leitura)


class BatteryWatch(QObject):
    read = Signal(str, str, object, bool)        # chave, nome, nível, carregando

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self.book = BatteryBook(config_dir() / "battery.json")
        self.read.connect(self.take)
        self._next_usb = 0.0
        self._busy = False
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
        self._tray()

    def _ask_usb(self) -> None:
        gamesir = any(self.win.gamepads.is_gamesir(p) for p in self.win.gamepads.pads())
        mouse = next((p for p in self.win.peripherals if p.controllable), None)
        phone = next((p for p in self.win.peripherals if jbl_proto.USB_ID in p.ids), None)
        now = time.monotonic()
        if self._busy or now < self._next_usb or not (mouse or phone or gamesir):
            return
        self._busy, self._next_usb = True, now + USB_EVERY
        wanted = [(p.key, self.win.prefs.device_name(p.key, p.name), p is mouse) for p in (mouse, phone) if p]

        def job() -> None:
            try:
                if gamesir:
                    try:
                        self.win.gamepads.gamesir.poll_battery()
                    except Exception as exc:       # noqa: BLE001
                        log.info("bateria do GameSir: %s", exc)
                for key, name, is_mouse in wanted:
                    try:
                        if is_mouse:
                            level, charging, _stage = mouse_hid.read_status()
                        else:
                            state = jbl_hid.run(lambda head: head.read())
                            level, charging = (state.battery, False) if state and state.connected else (None, False)
                        self.read.emit(key, name, level, bool(charging))
                    except Exception as exc:       # noqa: BLE001 - aparelho que caiu não derruba nada
                        log.info("bateria de %s: %s", name, exc)
            except RuntimeError:
                pass                               # o app fechou no meio
            finally:
                self._busy = False

        threading.Thread(target=job, name="bateria", daemon=True).start()

    def take(self, key: str, name: str, level, charging: bool = False, coarse: bool = False) -> None:
        if self.book.update(key, name, level, charging, low=self.win.prefs.battery_low, coarse=coarse):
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
