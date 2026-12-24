"""Cores ao vivo no Ucal Pro / K673: o canal do "modo música" do programa do fabricante. Não grava na memória.

Visto no ``OemDrv.exe`` do K673WB-RGB-PRO (``SendMusicData``): coleção ``FF00:0001`` com Feature de 382 bytes, quadro
``08 0A 7A 01`` e depois 126 slots em R,G,B (``KB.ini``: ``RGBIndex=0,1,2``; o slot é o mesmo da imagem por tecla).
Só o quadro de cores é enviado aqui; nenhum comando de gravação passa por este canal.
"""
from __future__ import annotations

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
    """A coleção das cores ao vivo. Só aceita o quadro de cores."""

    def __init__(self, path: str) -> None:
        from . import hidwin

        self.hid = hidwin
        self.path = path
        self.handle = None

    def send(self, frame: bytes) -> bool:
        if len(frame) != LENGTH or frame[:len(HEADER)] != HEADER:
            raise ValueError("quadro ao vivo fora do formato")
        if self.handle is None:
            self.handle = self.hid.open_path(self.path)
            if self.handle is None:
                return False
        if self.hid.set_feature(self.handle, frame):
            return True
        self.close()          # reabre no próximo quadro
        return False

    def close(self) -> None:
        if self.handle is not None:
            self.hid.close(self.handle)
            self.handle = None


def open_channel() -> LiveChannel:
    """A coleção do canal ao vivo deste teclado, ou ``OSError`` com o motivo."""
    from . import hidwin

    info = hidwin.find(VID, PID, INTERFACE, LENGTH, usage_page=0xFF00, usage=0x0001)
    if info is None:
        raise OSError("o Windows não mostrou o canal de cores ao vivo deste teclado (precisa estar no cabo)")
    return LiveChannel(info.path)
