"""Cores ao vivo no Ucal Pro / K673: o "modo música" do programa do fabricante. Não grava na memória.

O ``OemDrv.exe`` do K673WB-RGB-PRO tem a mesma função (``SendMusicData``) em dois formatos, conforme a coleção que o
teclado mostra; os dois levam 126 slots em R,G,B (``KB.ini``: ``RGBIndex=0,1,2``; o slot é o da imagem por tecla):

- Feature de 382 bytes: ``08 0A 7A 01`` (classe ``CDev916KB``);
- Feature de 520 bytes: ``06 08 00 00 01 00 7A 01`` (classe ``CDevG5KB``, comando 8). É o do teclado do dono, e o mesmo
  quadro do modo direto do OpenRGB para o PID 010C.

O canal de 520 bytes também serve à memória, com outros comandos: por aqui só passa o quadro de cores.
"""
from __future__ import annotations

import logging
import threading

from ..color import RGB

VID, PID = 0x258A, 0x010C
log = logging.getLogger(__name__)
HEADERS = {382: bytes((0x08, 0x0A, 0x7A, 0x01)),                             # tamanho do relatório -> cabeçalho
           520: bytes((0x06, 0x08, 0x00, 0x00, 0x01, 0x00, 0x7A, 0x01))}
SLOTS = 126


def build_frame(slots: dict[int, RGB], length: int) -> bytes:
    head = HEADERS[length]
    frame = bytearray(length)
    frame[:len(head)] = head
    for n, c in slots.items():
        if 0 <= n < SLOTS:
            at = len(head) + 3 * n
            frame[at:at + 3] = bytes((c.r, c.g, c.b))
    return bytes(frame)


class LiveChannel:
    """A coleção das cores ao vivo. Só monta e envia o quadro de cores.

    O caminho é procurado de novo a cada abertura (o teclado pode voltar em outra porta). ``send`` e ``close`` podem
    vir de threads diferentes: depois de ``close`` nada reabre.
    """

    def __init__(self, hid=None) -> None:
        if hid is None:
            from . import hidwin as hid
        self.hid = hid
        self.handle = None
        self.closed = False
        self.length = 0                       # tamanho do quadro deste teclado
        self.lock = threading.Lock()
        self._open()                          # falhar já aqui: sem canal, o modo não liga

    def _open(self) -> None:
        found = self.hid.collections(VID, PID)
        # o programa do fabricante escolhe o canal só pelo tamanho do relatório; o próprio das cores vem primeiro
        match = next((m for size in HEADERS
                      if (m := [i for _path, i, _rw in found if i is not None and i.feature_len == size])), [])
        if not match:
            listing = describe(found)
            log.warning("Ucal Pro: canal ao vivo não encontrado. Coleções:\n%s", listing)
            error = OSError("não achei no teclado o canal de cores ao vivo")
            error.listing = listing
            raise error
        info = next((i for i in match if i.usage_page == 0xFF00), match[0])
        self.length = info.feature_len
        self.handle = self.hid.open_path(info.path)
        if self.handle is None:
            raise OSError("não foi possível abrir o canal de cores ao vivo (outro programa pode estar usando)")

    def _drop(self) -> None:
        if self.handle is not None:
            self.hid.close(self.handle)
            self.handle = None

    def send(self, slots: dict[int, RGB]) -> bool:
        with self.lock:
            if self.closed:
                return False
            if self.handle is None:
                self._open()
            if self.hid.set_feature(self.handle, build_frame(slots, self.length)):
                return True
            self._drop()          # reabre no próximo quadro
            return False

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self._drop()


def describe(found) -> str:
    """Uma linha por coleção, sem o caminho inteiro (ele só identifica a porta USB)."""
    lines = []
    for path, info, writable in found:
        name = path.lower().split("#")[1] if "#" in path else path
        what = f"{info.usage_page:04X}:{info.usage:04X} feature {info.feature_len}" if info else "sem descrição"
        lines.append(f"{name} {what}{'' if writable else ' (fechada para escrita)'}")
    return "\n".join(lines) or "nenhuma coleção 258A:010C"


def open_channel() -> LiveChannel:
    """A coleção do canal ao vivo deste teclado, ou ``OSError`` com o motivo."""
    return LiveChannel()
