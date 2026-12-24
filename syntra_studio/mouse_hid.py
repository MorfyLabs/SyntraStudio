"""HID do Redragon Vampire Elite M686 no Windows: listar as interfaces, **ler** a memória do mouse e gravar o DPI.

Nada aqui roda sozinho: a leitura e a gravação só começam quando a pessoa aperta o botão e confirma. A gravação só envia
blocos da lista branca de ``mouse_mem`` (``allowed``), um de cada vez, exige a confirmação do mouse em cada um e depois lê
tudo de novo para comparar. A lógica fica separada do transporte (``Transport``) para ser testada com um mouse falso.
"""
from __future__ import annotations

import functools
import logging
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from . import mouse_mem, mouse_proto as mp

log = logging.getLogger(__name__)

# Só o VID/PID do Cfg.ini do software oficial recebe comandos. O 3554 (FA09, o mesmo mouse segundo o usuário) só aparece na lista.
MOUSE_VID, MOUSE_PIDS = 0x25A7, (0xFA35, 0xFA34)
MOUSE_VIDS = (MOUSE_VID, 0x3554)
DRAIN_LIMIT = 64
_ID = re.compile(r"vid_([0-9a-f]{4})&pid_([0-9a-f]{4})", re.I)
# endereços que o software oficial lê ou grava (ver docs); a leitura varre de 0x00 a 0xAF em blocos de 10 bytes
DEFAULT_RANGES = tuple((a, min(mp.READ_CHUNK, 0xB0 - a)) for a in range(0x00, 0xB0, mp.READ_CHUNK))


@dataclass
class Collection:
    path: str
    vid: int
    pid: int
    usage_page: int
    usage: int
    in_len: int
    out_len: int
    feature_len: int

    def line(self) -> str:
        return (f"{self.vid:04X}:{self.pid:04X}  página 0x{self.usage_page:04X} uso 0x{self.usage:02X}  "
                f"entrada {self.in_len} / saída {self.out_len} / feature {self.feature_len} bytes")


_TALK = threading.RLock()    # uma conversa com o mouse por vez: as respostas chegam a todos os que estão ouvindo


_seen: dict[str, set[bytes]] = {}


def _log_change(what: str, payload: bytes) -> None:
    """Registra cada resposta diferente do mouse uma vez (para comparar, por exemplo, ON e ECO).

    A bateria alterna entre dois valores a cada leitura: registrar toda troca enchia o arquivo."""
    seen = _seen.setdefault(what, set())
    if payload not in seen and len(seen) < 60:
        seen.add(payload)
        log.info("mouse, %s: %s", what, payload.hex(" "))


def _log_event(payload: bytes) -> None:
    """Todo aviso que não é do DPI vai para o registro, mesmo repetido: é assim que se descobre o que a chave ECO/ON e o
    botão Mode mandam. Os do DPI continuam uma vez só."""
    global _events_left
    if len(payload) > 5 and payload[5] & 0x01:
        _log_change("aviso", payload)
    elif _events_left > 0:
        _events_left -= 1
        log.info("mouse, aviso: %s", payload.hex(" "))


_events_left = 300


def _exclusive(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        with _TALK:
            return fn(*args, **kwargs)
    return run


def list_collections(vids: tuple[int, ...] = MOUSE_VIDS) -> list[Collection]:
    """Interfaces HID do mouse (só abre para ler as capacidades; não envia nada)."""
    if sys.platform != "win32":
        return []
    from .devices import hidwin
    out = []
    for path in hidwin._paths():
        m = _ID.search(path)
        if not m or int(m.group(1), 16) not in vids:
            continue
        h = hidwin.open_path(path)
        if h is None:
            out.append(Collection(path, int(m.group(1), 16), int(m.group(2), 16), 0, 0, 0, 0, 0))
            continue
        try:
            c = hidwin.caps(h)
        finally:
            hidwin.close(h)
        if c is not None:
            out.append(Collection(path, int(m.group(1), 16), int(m.group(2), 16), c.UsagePage, c.Usage,
                                  c.InputReportByteLength, c.OutputReportByteLength, c.FeatureReportByteLength))
    return out


def pick(cols: list[Collection]) -> tuple[Collection | None, Collection | None]:
    """(envio, resposta) do MESMO VID:PID do software oficial: página 0xFF02/uso 2 com Feature de 17 bytes e página 0xFF01 com
    Input de 17 bytes. Nada de alternativa por tamanho nem de misturar PIDs: sem o par exato, não se envia nada."""
    for pid in MOUSE_PIDS:
        mine = [c for c in cols if c.vid == MOUSE_VID and c.pid == pid]
        send = next((c for c in mine if c.usage_page == mp.USAGE_PAGE_FEATURE and c.usage == mp.USAGE_FEATURE
                     and c.feature_len == mp.REPORT_LEN), None)
        recv = next((c for c in mine if c.usage_page == mp.USAGE_PAGE_INPUT and c.in_len == mp.REPORT_LEN), None)
        if send and recv:
            return send, recv
    return None, None


class Transport(Protocol):
    def send(self, report: bytes) -> bool: ...
    def recv(self, timeout_ms: int) -> bytes | None: ...
    def close(self) -> None: ...


@dataclass
class Dump:
    battery: int | None = None                                       # % lido pelo comando 4 (None = sem resposta válida)
    blocks: dict[int, bytes | None] = field(default_factory=dict)   # endereço -> dados (None = sem resposta ou status != 0)
    raw: dict[int, bytes] = field(default_factory=dict)             # endereço -> os 16 bytes de dados da resposta, como vieram
    events: list[bytes] = field(default_factory=list)
    battery_raw: bytes | None = None    # resposta inteira do comando 4: serve para comparar o mouse em ON e em ECO
    errors: list[str] = field(default_factory=list)

    def text(self) -> str:
        rows = []
        for a, d in sorted(self.blocks.items()):
            raw = self.raw.get(a)
            shown = " ".join(f"{b:02x}" for b in d) if d is not None else ("status diferente de 0" if raw else "sem resposta")
            rows.append(f"{a:04x}: {shown}" + (f"   [bruto: {' '.join(f'{b:02x}' for b in raw)}]" if raw else ""))
        if self.battery_raw:
            rows.append("bateria (bruto): " + " ".join(f"{b:02x}" for b in self.battery_raw))
        if self.events:
            rows.append(f"{len(self.events)} evento(s) do mouse durante a leitura")
        return "\n".join(rows + self.errors)


def dump(t: Transport, ranges=DEFAULT_RANGES, timeout_ms: int = 300, progress: Callable[[str], None] | None = None) -> Dump:
    """Lê os blocos pedidos. Para na primeira falha de envio e depois de 3 blocos seguidos sem resposta."""
    out, silent = Dump(), 0
    for addr, length in ranges:
        for _ in range(DRAIN_LIMIT):   # esvazia respostas antigas (limitado: a coleção pode mandar eventos sem parar)
            if t.recv(1) is None:
                break
        if not t.send(mp.build_read(addr, length)):
            out.errors.append(f"o Windows recusou o envio em {addr:04x}; leitura interrompida")
            break
        data = None
        deadline = time.monotonic() + timeout_ms / 1000
        while data is None and time.monotonic() < deadline:
            raw = t.recv(max(1, int((deadline - time.monotonic()) * 1000)))
            if raw is None:
                continue
            rep = mp.parse_reply(raw)
            if rep is None:
                continue
            if rep.is_event:
                out.events.append(raw)
                continue
            if rep.cmd != mp.CMD_READ:
                continue
            p = rep.payload
            # descarta só o que tem cara de eco de OUTRO bloco (tamanho de leitura válido e endereço baixo)
            if len(p) > 4 and 1 <= p[4] <= mp.READ_CHUNK and p[2] == 0 and (p[3], p[4]) != (addr, length):
                continue
            out.raw[addr] = rep.payload
            data = mp.parse_read_reply(rep, length)
            break   # resposta de leitura recebida (com status 0 ou não): não espera outra
        out.blocks[addr] = data
        silent = 0 if data is not None else silent + 1
        if progress:
            progress(f"{addr:04x}")
        if silent >= 3:
            out.errors.append("sem resposta em 3 blocos seguidos; leitura interrompida")
            break
    return out


class WinTransport:
    """Envia por Feature Report na coleção de envio e lê o Input Report na coleção de resposta (Windows)."""

    def __init__(self, send: Collection, recv: Collection) -> None:
        from .devices import hidwin
        from .gamepad_win import HidHandle, HidPad
        self._hidwin = hidwin
        self.dead = False
        self._fh = hidwin.open_path(send.path)
        if self._fh is None:
            raise OSError("não abriu a interface de envio do mouse (outro programa pode estar usando)")
        try:
            self._ih = HidHandle(HidPad(recv.path, recv.vid, recv.pid, "", "", recv.usage, recv.in_len, recv.out_len,
                                        recv.feature_len))
        except OSError:
            hidwin.close(self._fh)
            raise

    def send(self, report: bytes) -> bool:
        return self._hidwin.set_feature(self._fh, report)

    def recv(self, timeout_ms: int) -> bytes | None:
        if self.dead:
            return None
        try:
            return self._ih.read(timeout_ms)
        except OSError as e:
            self.dead = True    # desconectado (erro 1167): continuar lendo só repete o erro
            log.info("leitura do mouse: %s", e)
            return None

    def close(self) -> None:
        self._ih.close()
        self._hidwin.close(self._fh)


def query_battery(t: Transport, timeout_ms: int = 500, raw_out: list | None = None) -> int | None:
    """Pergunta a bateria ao mouse (comando 4, só leitura). ``None`` se não houver resposta válida."""
    for _ in range(DRAIN_LIMIT):
        if t.recv(1) is None:
            break
    if not t.send(mp.build_battery()):
        return None
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        raw = t.recv(max(1, int((deadline - time.monotonic()) * 1000)))
        rep = mp.parse_reply(raw) if raw else None
        if rep is None or rep.is_event or rep.cmd != mp.CMD_BATTERY:
            continue
        if raw_out is not None:
            raw_out.append(rep.payload)
        return mp.parse_battery(rep)
    return None


@_exclusive
def read_battery(open_transport: Callable[[Collection, Collection], Transport] = WinTransport,
                 collections: Callable[[], list[Collection]] = list_collections) -> tuple[int | None, str]:
    """Abre o mouse só para perguntar a bateria. Devolve (percentual, mensagem)."""
    send, recv = pick(collections())
    if send is None or recv is None:
        return None, "Não achei as interfaces do mouse; nada foi enviado."
    try:
        t = open_transport(send, recv)
    except OSError as e:
        return None, str(e)
    try:
        level = query_battery(t)
    finally:
        t.close()
    return level, "ok" if level is not None else "O mouse não respondeu à consulta de bateria (desligado ou fora de alcance?)."


@_exclusive
def read_status(open_transport: Callable[[Collection, Collection], Transport] = WinTransport,
                collections: Callable[[], list[Collection]] = list_collections) -> tuple[int | None, bool | None, int | None]:
    """(bateria %, carregando, estágio de DPI em uso) sem gravar nada; ``None`` no que o mouse não respondeu."""
    send, recv = pick(collections())
    if send is None or recv is None:
        return None, None, None
    try:
        t = open_transport(send, recv)
    except OSError as e:
        log.info("estado do mouse: %s", e)
        return None, None, None
    try:
        level, charging = None, None
        for _ in range(DRAIN_LIMIT):
            if t.recv(1) is None:
                break
        if t.send(mp.build_battery()):
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                raw = t.recv(max(1, int((deadline - time.monotonic()) * 1000)))
                rep = mp.parse_reply(raw) if raw else None
                if rep is None or rep.is_event or rep.cmd != mp.CMD_BATTERY:
                    continue
                _log_change("bateria", rep.payload)
                level, charging = mp.parse_battery(rep), mp.parse_charging(rep)
                break
        data = dump(t, ((mouse_mem.ACTIVE_ADDR, 2),)).blocks.get(mouse_mem.ACTIVE_ADDR)
        return level, charging, mouse_mem.active_stage(data) if data else None
    finally:
        t.close()


def read_dpi_look(open_transport: Callable[[Collection, Collection], Transport] = WinTransport,
                  collections: Callable[[], list[Collection]] = list_collections):
    """Cores dos estágios e efeito da luz do DPI guardados no mouse (só leitura); ``None`` se ele não respondeu."""
    send, recv = pick(collections())
    if send is None or recv is None:
        return None
    try:
        t = open_transport(send, recv)
    except OSError as e:
        log.info("luz do DPI do mouse: %s", e)
        return None
    try:
        blocks = dump(t, ((0x2C, 20), (mouse_mem.LED_DPI_ADDR, 2))).blocks
    finally:
        t.close()
    colors = b"".join(blocks.get(a) or b"" for a in (0x2C, 0x36))
    return mouse_mem.dpi_look(colors, blocks.get(mouse_mem.LED_DPI_ADDR) or b"") if len(colors) == 20 else None


def listen(stop, on_event: Callable[[bytes], None]) -> None:
    """Fica ouvindo os avisos que o mouse manda sozinho (botão de DPI etc.) até ``stop``.

    Se o mouse for desconectado, fecha e tenta abrir de novo, cada vez com mais intervalo."""
    delay = 1.0
    while not stop.is_set():
        delay = 1.0 if _listen_once(stop, on_event) else min(delay * 2, 30.0)
        stop.wait(delay)


def _listen_once(stop, on_event: Callable[[bytes], None]) -> bool:
    """Uma abertura. ``True`` se as interfaces abriram (o mouse estava lá)."""
    send, recv = pick(list_collections())
    if send is None or recv is None:
        return False
    try:
        t = WinTransport(send, recv)
    except OSError as e:
        _log_change("avisos", str(e).encode())
        return False
    try:
        with _TALK:
            _go_online(t)    # sem isto o mouse pode não mandar os avisos
        while not stop.is_set() and not getattr(t, "dead", False):
            raw = t.recv(200)
            if raw is None:
                stop.wait(0.02)
                continue
            rep = mp.parse_reply(raw)
            if rep is not None and rep.is_event:
                _log_event(rep.payload)
                on_event(rep.payload)
    finally:
        t.close()
    return True


@_exclusive
def read_memory(open_transport: Callable[[Collection, Collection], Transport] = WinTransport,
                collections: Callable[[], list[Collection]] = list_collections, progress=None) -> tuple[Dump | None, str]:
    """Achou as interfaces, abriu, leu. Devolve (dump, mensagem); ``dump`` é ``None`` se nem abriu."""
    cols = collections()
    send, recv = pick(cols)
    if send is None or recv is None:
        faltam = []
        if send is None:
            faltam.append(f"envio (página 0x{mp.USAGE_PAGE_FEATURE:04X}, Feature de {mp.REPORT_LEN} bytes)")
        if recv is None:
            faltam.append(f"resposta (página 0x{mp.USAGE_PAGE_INPUT:04X}, Input de {mp.REPORT_LEN} bytes)")
        return None, "Não achei a interface de " + " e de ".join(faltam) + ". Confira a lista de interfaces."
    try:
        t = open_transport(send, recv)
    except OSError as e:
        return None, str(e)
    try:
        d = dump(t, progress=progress)
        _dump_combos(t, d, progress)
        raw: list = []
        d.battery = query_battery(t, raw_out=raw)
        d.battery_raw = raw[0] if raw else None
        return d, "ok"
    finally:
        t.close()


def _dump_combos(t: Transport, d: Dump, progress=None) -> None:
    """Botão com combinação de teclas/multimídia: lê (só leitura) o que ele envia."""
    img = mouse_mem.image_from_blocks(d.blocks)
    if img is None:
        return
    for slot in mouse_mem.BUTTON_SLOTS:
        if img[mouse_mem.BUTTON_ADDR + 4 * slot] != 5:
            continue
        base = mouse_mem.combo_address(slot)
        extra = dump(t, ranges=tuple((base + i, mp.READ_CHUNK) for i in (0, 10, 20)), progress=progress)
        d.blocks.update(extra.blocks)
        d.raw.update(extra.raw)


# --- gravação ---------------------------------------------------------------------------------------------------
@dataclass
class WriteResult:
    ok: bool
    message: str
    done: list = field(default_factory=list)     # Ops confirmadas pelo mouse
    before: bytes | None = None                  # imagem 0x00..0xAF lida antes de gravar
    after: bytes | None = None                   # imagem lida depois


WRITE_ACK_MS = 1000      # o software oficial espera até ~1 s (50 x 20 ms) pela confirmação
WRITE_TRIES = 3          # e reenvia o mesmo bloco até 3 vezes; regravar os mesmos bytes no mesmo endereço não muda nada


def _write_one(t: Transport, op, timeout_ms: int = WRITE_ACK_MS, tries: int = WRITE_TRIES) -> str | None:
    """Envia um bloco e espera a confirmação do mouse. Devolve o motivo da falha, ou ``None`` se confirmou.

    Sem resposta a tempo reenvia o mesmo bloco (até ``tries`` vezes); resposta com status diferente de 0 é recusa e para na hora."""
    if not mouse_mem.allowed(op.addr, op.data):
        return f"bloco {op.addr:04x} fora da lista permitida; nada foi enviado"
    busy = False
    for _ in range(tries):
        for _ in range(DRAIN_LIMIT):
            if t.recv(1) is None:
                break
        if not t.send(mp.build_write(op.addr, op.data)):
            return f"o Windows recusou o envio em {op.addr:04x}"
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            raw = t.recv(max(1, int((deadline - time.monotonic()) * 1000)))
            rep = mp.parse_reply(raw) if raw else None
            if rep is None or rep.is_event or rep.cmd != mp.CMD_WRITE:
                continue
            if mp.write_acked(rep):
                return None
            if len(rep.payload) > 1 and rep.payload[1] == 1:     # 1 = ocupado: espera um pouco e reenvia
                busy = True
                break
            return f"o mouse recusou o bloco {op.addr:04x} (status diferente de 0)"
        if busy:
            busy = False
            time.sleep(0.02)
    return f"o mouse não confirmou o bloco {op.addr:04x} (tentei {tries} vezes)"


def _go_online(t: Transport) -> None:
    """Avisa o mouse que o programa está conectado antes de gravar, como o software do fabricante (comando 2 visto no
    OemDrv.exe; o aperto de mão do comando 1 vem do projeto OpenMouse, mesma família). Sem resposta não é erro."""
    for cmd, args in ((0x01, bytes([0, 0, 0, 4, 0x17, 0x2A, 0x3D, 0x50])), (0x02, bytes([0, 0, 0, 1, 1]))):
        t.send(mp.build_command(cmd, args))
        for _ in range(DRAIN_LIMIT):
            if t.recv(60) is None:
                break


def _read_image(t: Transport) -> tuple[bytes | None, str]:
    d = dump(t)
    img = mouse_mem.image_from_blocks(d.blocks)
    if img is None:
        return None, "leitura incompleta do mouse"
    if not all(b.ok for b in mouse_mem.decode(img)):
        return None, "a memória lida tem blocos com checksum errado; nada foi gravado"
    return img, "ok"


@_exclusive
def write_and_verify(plan: Callable[[bytes], tuple[list, str | None]],
                     open_transport: Callable[[Collection, Collection], Transport] = WinTransport,
                     collections: Callable[[], list[Collection]] = list_collections, timeout_ms: int = 300,
                     ack_ms: int = WRITE_ACK_MS) -> WriteResult:
    """Lê o mouse, deixa ``plan`` dizer o que gravar, grava bloco a bloco e confere relendo.

    ``plan(imagem) -> (ops, problema)``. Para no primeiro bloco que o mouse não confirma e mesmo assim relê, para dizer o que
    de fato ficou na memória."""
    send, recv = pick(collections())
    if send is None or recv is None:
        return WriteResult(False, "Não achei as interfaces do mouse; nada foi enviado.")
    try:
        t = open_transport(send, recv)
    except OSError as e:
        return WriteResult(False, str(e))
    try:
        before, why = _read_image(t)
        if before is None:
            return WriteResult(False, why)
        ops, problem = plan(before)
        if problem:
            return WriteResult(False, problem, before=before)
        if not ops:
            return WriteResult(True, "O mouse já está com esses valores; nada a gravar.", before=before, after=before)
        done, failure = [], None
        _go_online(t)
        for op in ops:
            failure = _write_one(t, op, ack_ms)
            if failure:
                break
            done.append(op)
        after, why = _read_image(t)
        if after is None:
            return WriteResult(False, (failure or "") + " Não consegui reler para conferir: " + why, done, before)
        wrong = [o for o in ops if bytes(after[o.addr:o.addr + len(o.data)]) != o.data]
        if failure:
            return WriteResult(False, f"Gravação interrompida: {failure}. {len(done)} de {len(ops)} bloco(s) confirmados.",
                               done, before, after)
        if wrong:
            return WriteResult(False, f"O mouse confirmou, mas a releitura difere em {len(wrong)} bloco(s) "
                               f"(primeiro: {wrong[0].addr:04x}).", done, before, after)
        return WriteResult(True, f"{len(done)} bloco(s) gravados e conferidos relendo o mouse.", done, before, after)
    finally:
        t.close()
