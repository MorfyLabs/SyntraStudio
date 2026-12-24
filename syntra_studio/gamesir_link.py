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

from .pad_learn import media_codes

log = logging.getLogger(__name__)

GAMESIR = 0x3537
SEARCH = 4.0                    # sem controle no canal, procura de novo a cada tanto
BEAT = .5                       # intervalo do "estou aqui"
FRESH = 1.0                     # botões mais velhos que isso não valem
BATTERY_FRESH = 600.0           # bateria mais velha que isso não é mais "agora"
PIDS_8K = {0x10B8, 0x10C8}      # só neles o L5/R5 do HID está no byte 63
HEARTBEAT = b"\x0f\xf2\x00"
EXTRA_BEATS = {0x6701: b"\x0f\x0b\x00"}   # o receptor do G7 Pro comum pede os dois, um por vez
LATCH = .15                     # um toque rápido ainda vale por este tempo depois de solto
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


def parse_hid(report: bytes, now: float = 0.0, pid: int = 0) -> Reading | None:
    """Relatório HID 0x12 (modo PC) ou 0x10 (modo 3537:1022: o mesmo quadro ``E0`` do modo Xbox, sem precisar pedir)."""
    if len(report) >= 59 and report[0] == 0x10 and report[3:5] == b"\x3c\xe0":
        return parse_vendor(report[4:], now)
    if len(report) < 62 or report[0] != 0x12 or not any(report[1:5]):
        return None
    at = 63 if pid in PIDS_8K else 61      # fora dos 8K, 62 e 63 são os gatilhos
    second = report[at] if len(report) > at else 0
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

    def note(self, key: str, report: bytes, now: float, cap: int = PER_KEY, mask: tuple = ()) -> bool:
        """``mask``: os bytes que contam como mudança (o giroscópio mexe sempre e gastaria o registro)."""
        data, when = self._last.get(key, (None, -MIN_GAP))
        if mask:
            report = bytes(report[i] for i in mask if i < len(report))
        if self.left <= 0 or self._count.get(key, 0) >= cap or report == data or now - when < MIN_GAP:
            return False
        self._last[key] = (bytes(report), now)
        self._count[key] = self._count.get(key, 0) + 1
        self.left -= 1
        return True


def beat_for(pid: int, turn: int, size: int = 0) -> bytes:
    """O aviso, completado até o tamanho do relatório de saída: o controle ignora o curto, mesmo que o Windows aceite."""
    other = EXTRA_BEATS.get(pid)
    beat = other if other is not None and turn % 2 else HEARTBEAT
    return beat.ljust(size, b"\0")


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
        self.collections: dict[int, set] = {}      # PID -> usage pages HID vistas
        self.gip: set[int] = set()                 # PIDs que chegaram pelo XboxGIP
        self.gip_open: bool | None = None
        self.frames = {"HID": 0, "GIP": 0}         # quadros com o formato esperado
        self.state = "parado"
        self.opened = 0
        self.out_len = 0
        self.sent = {True: 0, False: 0}
        self.raw: dict[int, int] = {}
        self.empty = 0
        self.last = ""
        self.by: dict[tuple[str, int], tuple[int, list[str]]] = {}   # (coleção, id) -> quantos e últimos conteúdos
        self._listed: set[str] = set()
        self._stop: threading.Event | None = None
        self._signals: dict[str, float] = {}       # sinal -> até quando vale (inf = ainda apertado)

    def hold(self, signal: str, down: bool, now: float) -> None:
        """Tecla que o próprio controle mandou (mídia pelo HID, teclado pelo Raw Input da página)."""
        if down:
            self._signals[signal] = float("inf")
        elif signal in self._signals:
            self._signals[signal] = now + LATCH

    def signals(self, now: float) -> frozenset[str]:
        return frozenset(s for s, until in dict(self._signals).items() if now < until)

    def _media(self, report: bytes, now: float) -> None:
        codes = media_codes(report)
        for signal, until in dict(self._signals).items():        # cópia: a página mexe nela de outra thread
            if signal.startswith("midia:") and signal not in codes and until == float("inf"):
                self.hold(signal, False, now)
        for signal in codes:
            self.hold(signal, True, now)

    @property
    def silent(self) -> bool:
        """O receptor está no modo PC e o canal próprio não respondeu a nenhum aviso."""
        return 0x6701 in self.collections and self.sent[True] >= 8 and not any(self.frames.values())

    def start(self) -> None:
        if self._stop is not None or sys.platform != "win32":
            return
        self._stop = threading.Event()
        threading.Thread(target=self._run, args=(self._stop,), name="gamesir", daemon=True).start()

    def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
            self._stop = None
        self._signals = {}

    @property
    def running(self) -> bool:
        return self._stop is not None

    def battery(self, now: float) -> tuple[int, bool] | None:
        """(nível, carregando) só se foi lido há pouco."""
        found = self.reading
        if found is None or found.battery is None or now - found.at > BATTERY_FRESH:
            return None
        return found.battery, found.charging

    def poll_battery(self, seconds: float = 2.5) -> None:
        """Com a página fechada: abre o HID do fabricante, pede o estado e fecha. Bloqueia; chamar numa thread."""
        if self.running or sys.platform != "win32":
            return
        handles = [h for h in self._open_hid() if h[2]]
        try:
            end, beat, turn = time.monotonic() + seconds, 0.0, 0
            while handles and time.monotonic() < end and not self.running:
                now = time.monotonic()
                if now - beat >= BEAT:
                    beat, turn = now, turn + 1
                    for _tag, handle, _vendor, pid in handles:
                        self._beat(handle, pid, turn)
                for _tag, handle, _vendor, pid in handles:
                    found = parse_hid(handle.read(50) or b"", now, pid)
                    if found is not None and found.battery is not None:
                        self._take(found)
                        return
        except OSError as exc:
            log.info("GameSir: bateria: %s", exc)
        finally:
            for _tag, handle, _vendor, _pid in handles:
                handle.close()

    def _beat(self, handle, pid: int, turn: int) -> bool:
        size = handle.pad.output_len
        ok = bool(handle.write(beat_for(pid, turn, size)))
        self.sent[ok] += 1
        self.out_len = size
        return ok

    def _count(self, report: bytes, page: str = "?") -> None:
        """Tudo o que chega pelo HID, válido ou não (sem isto "0 quadros" não diz nada)."""
        rid = report[0]
        self.raw[rid] = self.raw.get(rid, 0) + 1
        if rid == 0x12 and len(report) > 4 and not any(report[1:5]):
            self.empty += 1
        self.last = (report[:8] + (report[34:38] if len(report) > 37 else b"") + report[58:64]).hex(" ")
        total, seen = self.by.get((page, rid), (0, []))
        # o relatório do gamepad (FFF0 não) muda o tempo todo com os analógicos: dele basta o último
        keep = 1 if page == "0001" else 4
        text = report[:32].rstrip(b"\0").hex(" ") or "00"
        seen = [v for v in seen if v != text][-(keep - 1):] if keep > 1 else []
        self.by[(page, rid)] = (total + 1, seen + [text])

    def status(self) -> str:
        """Para a página do controle e o botão Copiar: é o que falta para saber por que não lê."""
        hid = "; ".join(f"{pid:04X} ({', '.join(f'{u:04X}' for u in sorted(pages))})"
                        for pid, pages in sorted(self.collections.items())) or "nada"
        got = ", ".join(f"{rid:02X}×{n}" for rid, n in sorted(self.raw.items())) or "nada"
        detail = "".join(f"\n{page} id {rid:02X} ×{total}: " + " | ".join(seen)
                         for (page, rid), (total, seen) in sorted(dict(self.by).items()))
        return (f"Diagnóstico GameSir · USB: {hid}\n"
                f"canal {self.state} · abertos: {self.opened} · saída: {self.out_len} bytes · "
                f"avisos ok/falha: {self.sent[True]}/{self.sent[False]}\n"
                f"recebidos: {got} · vazios: {self.empty} · válidos: {self.frames['HID']}/{self.frames['GIP']}\n"
                f"último: {self.last or '-'}{detail}")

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

    def _raw(self, key: str, data: bytes, cap: int = PER_KEY, mask: tuple = ()) -> None:
        if self.journal.note(key, data, time.monotonic(), cap, mask):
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
                self.last = "uma coleção não abriu" 
                continue
            try:
                caps = hidwin.caps(h)
            finally:
                hidwin.close(h)
            if caps is None:
                continue
            low = path.lower()
            at = low.find("pid_")
            try:
                pid = int(low[at + 4:at + 8], 16) if at >= 0 else 0
            except ValueError:
                pid = 0
            tag = f"{pid:04X} {caps.UsagePage:04X}:{caps.Usage:04X} #{len(found)}"
            self.collections.setdefault(pid, set()).add(caps.UsagePage)
            if path not in self._listed:
                self._listed.add(path)
                log.info("GameSir: coleção %s, entrada %d, saída %d, %s", tag, caps.InputReportByteLength,
                         caps.OutputReportByteLength, path)
            if caps.InputReportByteLength:
                pad = gw.HidPad(path, GAMESIR, 0, "", "", caps.Usage, caps.InputReportByteLength,
                                caps.OutputReportByteLength, 0)
                try:
                    found.append((tag, gw.HidHandle(pad), caps.UsagePage == 0xFFF0, pid))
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
            self.opened = len(handles)
            self.state = "lendo"
            try:
                gip = _Gip()
                self.gip_open = True
                log.info("GameSir: XboxGIP aberto")
            except OSError as exc:
                self.gip_open = False
                log.info("GameSir: XboxGIP %s", exc)
            windows = TriggerRumble()                 # o Windows.Gaming.Input tem bits próprios para as pás
            pads: set[int] = set()                    # aparelhos GIP da GameSir
            sequence, beat, turn = 0, 0.0, 0
            again = time.monotonic() + SEARCH
            while not stop.is_set():
                now = time.monotonic()
                if now >= again:                          # trocar de modo (Xbox + Share) faz o controle voltar como outro USB
                    again = now + SEARCH
                    if not handles:
                        handles = self._open_hid()
                        self.opened = len(handles)
                    if gip is not None and not pads:
                        gip._ioctl(GIP_REENUMERATE)
                if now - beat >= BEAT:
                    beat = now
                    sequence = sequence % 255 + 1
                    for device in list(pads):
                        if not gip.write(gip_message(device, GIP_VENDOR_OUT, sequence, b"\xf2\x00")):
                            self._raw("GIP não aceitou o aviso", bytes([sequence]), 3)
                    turn += 1
                    for tag, handle, vendor, pid in handles:
                        if vendor and not self._beat(handle, pid, turn):
                            self._raw(f"{tag} não aceitou o aviso", bytes([sequence]), 3)
                    for i, value in enumerate(windows.buttons()):
                        self._raw(f"Windows controle {i} botões", value.to_bytes(4, "big"))
                for turn_gip in range(32):                  # esvazia a fila
                    if gip is None:
                        break
                    try:
                        message = parse_gip(gip.read(8 if turn_gip == 0 else 0) or b"")
                    except OSError as exc:
                        log.info("GameSir: XboxGIP %s", exc)
                        gip.close()
                        gip, message, pads = None, None, set()
                    if message is None:
                        break
                    else:
                        device, command, payload = message
                        if command == GIP_ARRIVAL and len(payload) >= 12:
                            vid, pid = struct.unpack_from("<HH", payload, 8)
                            log.info("GameSir: XboxGIP aparelho %04X:%04X", vid, pid)
                            if vid == GAMESIR:
                                pads.add(device)
                                self.gip.add(pid)
                        elif device in pads:
                            if command == GIP_VENDOR_IN:
                                found = parse_vendor(payload, now)
                                self.frames["GIP"] += found is not None
                                self._take(found)
                            self._raw(f"GIP comando {command:02X}", payload, 60,
                                      (51, 52, 53, 54) if command == GIP_VENDOR_IN else ())
                for entry in list(handles):
                    tag, handle, vendor, pid = entry
                    try:
                        report = handle.read(4)
                    except OSError as exc:
                        log.info("GameSir %s: %s", tag, exc)
                        handles.remove(entry)
                        handle.close()
                        continue
                    if report:
                        page = tag.split()[1].split(":")[0]
                        self._count(report, page)
                        if page == "000C":
                            self._media(report, now)
                        if vendor:
                            found = parse_hid(report, now, pid)
                            self.frames["HID"] += found is not None
                            self._take(found)
                        mask = (5, 6, 58, 59, 60, 61, 63) if pid in PIDS_8K else (5, 6, 58, 59, 60, 61)
                        # a máscara é do relatório longo; nos curtos (teclas de mídia) ela escondia toda mudança
                        self._raw(tag, report, 60, mask if len(report) > 40 else ())
                stop.wait(.002)
        except Exception as exc:  # noqa: BLE001 - leitura extra nunca derruba o app
            self.state = f"parou com erro: {type(exc).__name__}: {exc}"
            log.exception("GameSir: canal próprio")
        finally:
            for _tag, handle, _vendor, _pid in handles:
                handle.close()
            if gip is not None:
                gip.close()
