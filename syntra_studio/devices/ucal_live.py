"""Cores ao vivo no Ucal Pro / K673: o canal do "modo música" do programa do fabricante. Não grava na memória.

Visto no ``OemDrv.exe`` do K673WB-RGB-PRO (``SendMusicData``): coleção ``FF00:0001`` com Feature de 382 bytes, quadro
``08 0A 7A 01`` e depois 126 slots em R,G,B (``KB.ini``: ``RGBIndex=0,1,2``; o slot é o mesmo da imagem por tecla).
Só o quadro de cores é enviado aqui; nenhum comando de gravação passa por este canal.
"""
from __future__ import annotations

import threading

from ..color import RGB

VID, PID, INTERFACE = 0x258A, 0x010C, "mi_01"
LENGTH = 382
HEADER = bytes((0x08, 0x0A, 0x7A, 0x01))
SLOTS = 126


def build_frame(slots: dict[int, RGB]) -> bytes:
    frame = bytearray(LENGTH)
    frame[:len(HEADER)] = HEADER
    for n, c in slots.items():
        if 0 <= n < SLOTS:
            at = len(HEADER) + 3 * n
            frame[at:at + 3] = bytes((c.r, c.g, c.b))
    return bytes(frame)


class LiveChannel:
    """A coleção das cores ao vivo. Só aceita o quadro de cores.

    O caminho é procurado de novo a cada abertura (o teclado pode voltar em outra porta). ``send`` e ``close`` podem
    vir de threads diferentes: depois de ``close`` nada reabre.
    """

    def __init__(self, hid=None) -> None:
        if hid is None:
            from . import hidwin as hid
        self.hid = hid
        self.handle = None
        self.closed = False
        self.lock = threading.Lock()
        self._open()                          # falhar já aqui: sem canal, o modo não liga

    def _open(self) -> None:
        info = self.hid.find(VID, PID, INTERFACE, LENGTH, usage_page=0xFF00, usage=0x0001)
        if info is None:
            raise OSError("o Windows não mostrou o canal de cores ao vivo deste teclado (precisa estar no cabo)")
        self.handle = self.hid.open_path(info.path)
        if self.handle is None:
            raise OSError("não foi possível abrir o canal de cores ao vivo (outro programa pode estar usando)")

    def _drop(self) -> None:
        if self.handle is not None:
            self.hid.close(self.handle)
            self.handle = None

    def send(self, frame: bytes) -> bool:
        if len(frame) != LENGTH or frame[:len(HEADER)] != HEADER:
            raise ValueError("quadro ao vivo fora do formato")
        with self.lock:
            if self.closed:
                return False
            if self.handle is None:
                self._open()
            if self.hid.set_feature(self.handle, frame):
                return True
            self._drop()          # reabre no próximo quadro
            return False

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self._drop()


def open_channel() -> LiveChannel:
    """A coleção do canal ao vivo deste teclado, ou ``OSError`` com o motivo."""
    return LiveChannel()
