"""Canal próprio do GameSir G7 Pro: L4, R4, L5, R5, M, Share e a porcentagem da bateria, que o XInput não traz.

Dois caminhos, conforme o modo do controle:

- **Xbox (GIP)**: a interface ``\\\\.\\XboxGIP`` do driver da Microsoft (cabeçalho de 20 bytes; IOCTL de reenumeração,
  documentado por TheNathannator e usado pelo xbledctl). Os quadros de entrada só chegam com a janela em foco.
- **PC (HID)**: a coleção do fabricante ``FFF0``, relatório 0x12.

Nos dois o controle só fala depois de um "estou aqui" repetido (``0F F2 00``). Nada de configuração é escrito.
Os formatos vêm de ``broroeror/gamesir-linux-tools`` (MIT) e ``battery-hub/battery-hub`` (MIT).
Enquanto roda, anota no registro o que encontrou, para conferir no controle de verdade.
"""
from __future__ import annotations

import ctypes
import logging
import struct
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)

GAMESIR = 0x3537
BEAT = .5                       # intervalo do "estou aqui"
FRESH = 1.0                     # botões mais velhos que isso não valem
MAX_LINES = 600                 # linhas de registro por sessão
PER_KEY = 150                   # por origem
MIN_GAP = .25

GIP_PATH = "\\\\.\\XboxGIP"
GIP_REENUMERATE = 0x40001CD0
GIP_HEADER = struct.Struct("<QBBBBII")   # aparelho, comando, opções, sequência, 0, tamanho, 0
GIP_ARRIVAL, GIP_VENDOR_OUT, GIP_VENDOR_IN = 0x02, 0x0F, 0x10


@dataclass(frozen=True)
class Reading:
    buttons: frozenset
    battery: int | None
    charging: bool
    at: float


def _extras(first: int, second: int) -> frozenset:
    names = [name for bit, name in ((0x02, "share"), (0x08, "l4"), (0x10, "r4"), (0x20, "m")) if first & bit]
    names += [name for bit, name in ((0x01, "l5"), (0x02, "r5")) if second & bit]
    return frozenset(names)


def _level(value: int) -> int | None:
    return value if 1 <= value <= 100 else None


def parse_vendor(payload: bytes, now: float = 0.0) -> Reading | None:
    """Dados do comando GIP 0x10 (sem o cabeçalho): quadro ``E0`` de 60 bytes."""
    if len(payload) < 55 or payload[0] != 0xE0:
        return None
    return Reading(_extras(payload[53], payload[54]), _level(payload[29]), payload[28] == 1, now)


def parse_hid(report: bytes, now: float = 0.0) -> Reading | None:
    """Relatório HID 0x12 (modo PC)."""
    if len(report) < 61 or report[0] != 0x12:
        return None
    second = report[63] if len(report) > 63 else 0
    return Reading(_extras(report[60], second), _level(report[36]), bool(report[35] & 1), now)


def gip_message(device: int, command: int, sequence: int, payload: bytes) -> bytes:
    return GIP_HEADER.pack(device, command, 0, sequence, 0, len(payload), 0) + payload


def parse_gip(data: bytes) -> tuple[int, int, bytes] | None:
    """(aparelho, comando, dados) de uma mensagem lida do XboxGIP."""
    if len(data) < GIP_HEADER.size:
        return None
    device, command, _options, _sequence, _zero, length, _more = GIP_HEADER.unpack_from(data)
    return device, command, data[GIP_HEADER.size:GIP_HEADER.size + length]


class Journal:
    """Decide o que vale anotar: só o que mudou, sem encher o registro."""

    def __init__(self, limit: int = MAX_LINES) -> None:
        self.left = limit
        self._last: dict[str, tuple[bytes, float]] = {}
        self._count: dict[str, int] = {}

    def note(self, key: str, report: bytes, now: float, cap: int = PER_KEY) -> bool:
        data, when = self._last.get(key, (None, -MIN_GAP))
        if self.left <= 0 or self._count.get(key, 0) >= cap or report == data or now - when < MIN_GAP:
            return False
        self._last[key] = (bytes(report), now)
        self._count[key] = self._count.get(key, 0) + 1
        self.left -= 1
        return True


class _Gip:
    """``\\\\.\\XboxGIP`` em modo assíncrono (uma leitura sempre pendente)."""

    def __init__(self) -> None:
        from . import gamepad_win as gw

        self.gw = gw
        _hid, _setup, k32 = gw._libs()
        self.k32 = k32
        h = k32.CreateFileW(GIP_PATH, gw.GENERIC_RW, gw.SHARE_RW, None, gw.OPEN_EXISTING, gw.FILE_FLAG_OVERLAPPED, None)
        if h in (None, ctypes.c_void_p(-1).value):
            raise OSError(f"não abriu ({ctypes.get_last_error()})")
        self.h = h
        self._rev = k32.CreateEventW(None, True, False, None)
        self._wev = k32.CreateEventW(None, True, False, None)
        self._buf = ctypes.create_string_buffer(4096)
        self._pending = False
        self.read(0)                                     # a leitura precisa estar pendente antes do pedido
        self._ioctl(GIP_REENUMERATE)

    def _finish(self, ok, ov, event) -> int | None:
        if not ok:
            if ctypes.get_last_error() != self.gw.ERROR_IO_PENDING:
                return None
            if self.k32.WaitForSingleObject(event, 500) == self.gw.WAIT_TIMEOUT:
                self.k32.CancelIo(self.h)
                return None
        done = wintypes.DWORD(0)
        if not self.k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(done), False):
            return None
        return done.value

    def _ioctl(self, code: int) -> None:
        fn = self.k32.DeviceIoControl
        fn.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                       ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        ov = self.gw.OVERLAPPED()
        ov.hEvent = self._wev
        done = wintypes.DWORD(0)
        ok = fn(self.h, code, None, 0, None, 0, ctypes.byref(done), ctypes.byref(ov))
        if not ok and ctypes.get_last_error() == self.gw.ERROR_IO_PENDING:
            self.k32.WaitForSingleObject(self._wev, 500)
        elif not ok:
            log.info("GameSir GIP: reenumeração falhou (%d)", ctypes.get_last_error())

    def read(self, timeout_ms: int) -> bytes | None:
        if not self._pending:
            self._ov = self.gw.OVERLAPPED()
            self._ov.hEvent = self._rev
            ok = self.k32.ReadFile(self.h, self._buf, len(self._buf), None, ctypes.byref(self._ov))
            if not ok and ctypes.get_last_error() not in (0, self.gw.ERROR_IO_PENDING):
                raise OSError(f"leitura falhou ({ctypes.get_last_error()})")
            self._pending = True
        if self.k32.WaitForSingleObject(self._rev, timeout_ms) == self.gw.WAIT_TIMEOUT:
            return None
        done = wintypes.DWORD(0)
        self._pending = False
        if not self.k32.GetOverlappedResult(self.h, ctypes.byref(self._ov), ctypes.byref(done), False):
            raise OSError(f"leitura falhou ({ctypes.get_last_error()})")
        return self._buf.raw[: done.value]

    def write(self, data: bytes) -> bool:
        ov = self.gw.OVERLAPPED()
        ov.hEvent = self._wev
        buf = ctypes.create_string_buffer(data, len(data))
        ok = self.k32.WriteFile(self.h, buf, len(data), None, ctypes.byref(ov))
        return self._finish(ok, ov, self._wev) == len(data)

    def close(self) -> None:
        self.k32.CancelIo(self.h)
        for handle in (self.h, self._rev, self._wev):
            self.k32.CloseHandle(handle)


class GamesirLink:
    def __init__(self) -> None:
        self.reading: Reading | None = None
        self.journal = Journal()
        self._stop: threading.Event | None = None

    def start(self) -> None:
        if self._stop is not None or sys.platform != "win32":
            return
        self._stop = threading.Event()
        threading.Thread(target=self._run, args=(self._stop,), name="gamesir", daemon=True).start()

    def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
            self._stop = None

    def forget(self) -> None:
        self.reading = None

    def current(self, now: float) -> Reading | None:
        """A última leitura; botões velhos caem, a bateria continua valendo."""
        found = self.reading
        if found is not None and now - found.at > FRESH and found.buttons:
            return Reading(frozenset(), found.battery, found.charging, found.at)
        return found

    def _take(self, found: Reading | None) -> None:
        if found is None:
            return
        old = self.reading
        if old is None or (old.buttons, old.battery) != (found.buttons, found.battery):
            if self.journal.note("leitura", repr((sorted(found.buttons), found.battery)).encode(), found.at):
                log.info("GameSir: botões %s, bateria %s%s", sorted(found.buttons) or "-", found.battery,
                         " (carregando)" if found.charging else "")
        self.reading = found

    def _raw(self, key: str, data: bytes, cap: int = PER_KEY) -> None:
        if self.journal.note(key, data, time.monotonic(), cap):
            log.info("GameSir %s: %s", key, data.hex(" "))

    def _open_hid(self) -> list:
        from . import gamepad_win as gw
        from .devices import hidwin

        found = []
        for path in hidwin._paths():
            if f"vid_{GAMESIR:04x}" not in path.lower():
                continue
            h = hidwin.open_path(path)
            if h is None:
                log.info("GameSir: coleção que não abre: %s", path)
                continue
            try:
                caps = hidwin.caps(h)
            finally:
                hidwin.close(h)
            if caps is None:
                continue
            tag = f"{caps.UsagePage:04X}:{caps.Usage:04X} #{len(found)}"
            log.info("GameSir: coleção %s, entrada %d, saída %d, %s", tag, caps.InputReportByteLength,
                     caps.OutputReportByteLength, path)
            if caps.InputReportByteLength:
                pad = gw.HidPad(path, GAMESIR, 0, "", "", caps.Usage, caps.InputReportByteLength,
                                caps.OutputReportByteLength, 0)
                try:
                    found.append((tag, gw.HidHandle(pad), caps.UsagePage == 0xFFF0))
                except OSError as exc:
                    log.info("GameSir: %s", exc)
        if not found:
            log.info("GameSir: nenhuma coleção HID do fabricante")
        return found

    def _run(self, stop: threading.Event) -> None:
        handles: list = []
        gip = None
        try:
            from .trigger_rumble import TriggerRumble

            handles = self._open_hid()
            try:
                gip = _Gip()
                log.info("GameSir: XboxGIP aberto")
            except OSError as exc:
                log.info("GameSir: XboxGIP %s", exc)
            windows = TriggerRumble()                 # o Windows.Gaming.Input tem bits próprios para as pás
            pads: set[int] = set()                    # aparelhos GIP da GameSir
            sequence, beat = 0, 0.0
            while not stop.is_set():
                now = time.monotonic()
                if now - beat >= BEAT:
                    beat = now
                    sequence = sequence % 255 + 1
                    for device in list(pads):
                        if not gip.write(gip_message(device, GIP_VENDOR_OUT, sequence, b"\xf2\x00")):
                            self._raw("GIP não aceitou o aviso", bytes([sequence]), 3)
                    for _tag, handle, vendor in handles:
                        if vendor:
                            handle.write(b"\x0f\xf2\x00")
                    for i, value in enumerate(windows.buttons()):
                        self._raw(f"Windows controle {i} botões", value.to_bytes(4, "big"))
                if gip is not None:
                    try:
                        message = parse_gip(gip.read(8) or b"")
                    except OSError as exc:
                        log.info("GameSir: XboxGIP %s", exc)
                        gip.close()
                        gip, message, pads = None, None, set()
                    if message is not None:
                        device, command, payload = message
                        if command == GIP_ARRIVAL and len(payload) >= 12:
                            vid, pid = struct.unpack_from("<HH", payload, 8)
                            log.info("GameSir: XboxGIP aparelho %04X:%04X", vid, pid)
                            if vid == GAMESIR:
                                pads.add(device)
                        elif device in pads:
                            if command == GIP_VENDOR_IN:
                                self._take(parse_vendor(payload, now))
                            self._raw(f"GIP comando {command:02X}", payload, 20)
                for entry in list(handles):
                    tag, handle, vendor = entry
                    try:
                        report = handle.read(4)
                    except OSError as exc:
                        log.info("GameSir %s: %s", tag, exc)
                        handles.remove(entry)
                        handle.close()
                        continue
                    if report:
                        if vendor:
                            self._take(parse_hid(report, now))
                        self._raw(tag, report, 20)
                stop.wait(.002)
        except Exception:  # noqa: BLE001 - leitura extra nunca derruba o app
            log.exception("GameSir: canal próprio")
        finally:
            for _tag, handle, _vendor in handles:
                handle.close()
            if gip is not None:
                gip.close()
