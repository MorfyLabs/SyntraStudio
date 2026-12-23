"""Acesso HID ao JBL Quantum 610 no Windows. A lógica fica em ``Headset`` sobre um transporte trocável (testes)."""
from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from . import jbl_proto as jp

log = logging.getLogger(__name__)
_lock = threading.Lock()     # a página e o reenvio ao reconectar não podem intercalar relatórios
_seen: dict[int, str] = {}   # última resposta registrada de cada ID: a página relê a cada 5 s
SEND_GAP = 0.005


class Transport(Protocol):
    def get(self, report_id: int) -> bytes | None: ...
    def set(self, report: bytes) -> bool: ...
    def close(self) -> None: ...


class _WinTransport:
    def __init__(self, handle, length: int) -> None:
        self.handle, self.length = handle, length

    def get(self, report_id: int) -> bytes | None:
        from .devices import hidwin
        return hidwin.get_feature(self.handle, report_id, self.length)

    def set(self, report: bytes) -> bool:
        from .devices import hidwin
        return hidwin.set_feature(self.handle, report.ljust(self.length, b"\x00"))

    def close(self) -> None:
        from .devices import hidwin
        hidwin.close(self.handle)


def open_transport() -> Transport | None:
    """A coleção de comandos do dongle (só abre; não envia nada)."""
    if sys.platform != "win32":
        return None
    from .devices import hidwin
    key = f"vid_{jp.VID:04x}&pid_{jp.PID:04x}"
    for path in hidwin._paths():
        if key not in path.lower():
            continue
        handle = hidwin.open_path(path)
        if handle is None:
            continue
        caps = hidwin.caps(handle)
        if caps is not None and caps.UsagePage == jp.USAGE_PAGE and caps.FeatureReportByteLength > 1:
            return _WinTransport(handle, caps.FeatureReportByteLength)
        hidwin.close(handle)
    return None


@dataclass
class State:
    connected: bool | None = None
    battery: int | None = None
    sidetone: int | None = None
    auto_off: int | None = None
    light_on: bool | None = None
    firmware: str = ""
    balance: int | None = None     # parte da voz, 0 a 100


class Headset:
    def __init__(self, transport: Transport) -> None:
        self.t = transport

    def _value(self, report_id: int, size: int = 1) -> bytes | None:
        reply = self.t.get(report_id)
        shown = reply[:16].hex(" ") if reply else "sem resposta"
        if _seen.get(report_id) != shown:
            _seen[report_id] = shown
            log.info("JBL 0x%02X -> %s", report_id, shown)
        return jp.value_of(reply, report_id, size)

    def _byte(self, report_id: int, top: int = 255) -> int | None:
        v = self._value(report_id)
        return v[0] if v is not None and v[0] <= top else None

    def connected(self) -> bool | None:
        """O fone está ligado e falando com o dongle. ``None``: o dongle não respondeu."""
        value = self._byte(jp.CONNECTED)
        return None if value is None else value != 0

    def balance(self) -> int | None:
        """Onde está a rodinha jogo/voz: a parte da voz, de 0 a 100."""
        return self._byte(jp.BALANCE, 100)

    def read(self) -> State:
        state = State(connected=self.connected())
        if state.connected:
            state.battery = self._byte(jp.BATTERY, 100)
            state.sidetone = self._byte(jp.SIDETONE_GET, 3)
            state.auto_off = self._byte(jp.AUTO_OFF)
            on = self._byte(jp.LIGHT_GET, 1)
            state.light_on = None if on is None else bool(on)
            state.balance = self.balance()
            fw = self._value(jp.FIRMWARE, 12)
            state.firmware = jp.firmware_text(fw) if fw else ""
        return state

    def _send(self, report: bytes) -> bool:
        if report[0] not in jp.WRITE_ALLOWED:
            raise ValueError(f"relatório 0x{report[0]:02X} não pode ser enviado")
        ok = self.t.set(report)
        log.info("JBL envia %s: %s", report.hex(" "), "ok" if ok else "recusado")
        time.sleep(SEND_GAP)
        return ok

    def set_light(self, light: jp.Light) -> bool:
        if not light.on:
            return self._send(bytes((jp.LIGHT_SET, 0)))
        if self._byte(jp.LIGHT_GET, 1) != 1 and not self._send(bytes((jp.LIGHT_SET, 1))):
            return False
        return all(self._send(r) for r in jp.light_reports(light)) and self._send(bytes((jp.LIGHT_SET, 1)))

    def set_sidetone(self, level: int) -> bool:
        if not 0 <= level <= 3:
            raise ValueError("retorno do microfone vai de 0 a 3")
        return self._send(bytes((jp.SIDETONE_SET, level)))

    def set_auto_off(self, value: int) -> bool:
        if str(value) not in dict(jp.AUTO_OFF_CHOICES):
            raise ValueError("tempo de desligamento inválido")
        return self._send(bytes((jp.AUTO_OFF, value)))


def run(action, opener=open_transport):
    """Abre o fone, chama ``action(Headset)`` e fecha. ``None`` se o dongle não foi achado."""
    with _lock:
        transport = opener()
        if transport is None:
            return None
        try:
            return action(Headset(transport))
        finally:
            transport.close()
