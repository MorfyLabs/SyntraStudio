"""Teclas que o próprio mouse (ou o controle GameSir) manda, pelo Raw Input do Windows.

Um botão assim não chega ao Qt como clique. Aqui só se escuta, com o Syntra em primeiro plano, e só vale o que vem do
aparelho pedido; nada é enviado a ele nem gravado."""
from __future__ import annotations

import ctypes
import logging
import struct
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

log = logging.getLogger(__name__)

WM_INPUT = 0x00FF
RID_INPUT, RIDI_DEVICENAME, RIDEV_REMOVE = 0x10000003, 0x20000007, 0x00000001
KEYBOARD, HID = 1, 2
USAGES = ((0x01, 0x06), (0x0C, 0x01))    # teclado e controles de multimídia
MOUSE_IDS = ("vid_25a7&pid_fa3", "vid_3554&pid_fa09")
GAMESIR_IDS = ("vid_3537",)
HEADER = 8 + 2 * ctypes.sizeof(ctypes.c_void_p)


def from_mouse(device_name: str, ids: tuple = MOUSE_IDS) -> bool:
    name = device_name.lower()
    return any(i in name for i in ids)


def key_down(data: bytes, header: int = HEADER) -> bool:
    """O pacote ``RAWINPUT`` é uma tecla sendo apertada (não solta)?"""
    if len(data) < header + 8:
        return False
    kind = struct.unpack_from("<I", data)[0]
    if kind == KEYBOARD:
        flags = struct.unpack_from("<H", data, header + 2)[0]
        return not flags & 1
    if kind == HID:   # [tamanho][quantos][dados]: o primeiro byte é o ID do relatório; o resto zerado é "soltou"
        size = struct.unpack_from("<I", data, header)[0]
        return any(data[header + 9:header + 8 + size])
    return False


def key_event(data: bytes, header: int = HEADER) -> tuple[str, bool] | None:
    """(código físico da tecla, apertada?) de um pacote de teclado."""
    if len(data) < header + 8 or struct.unpack_from("<I", data)[0] != KEYBOARD:
        return None
    make, flags, _reserved, vkey = struct.unpack_from("<HHHH", data, header)
    if vkey == 0xFF:                          # parte de uma sequência, não é uma tecla
        return None
    return f"{'e0' if flags & 2 else ''}{make or vkey:02x}", not flags & 1


class _Device(ctypes.Structure):
    _fields_ = [("page", ctypes.c_ushort), ("usage", ctypes.c_ushort), ("flags", ctypes.c_uint32),
                ("target", ctypes.c_void_p)]


class MouseKeys(QAbstractNativeEventFilter):
    _users: set = set()          # o registro é do programa inteiro: só sai quando ninguém mais escuta

    def __init__(self, on_key, ids: tuple = MOUSE_IDS, on_packet=None) -> None:
        super().__init__()
        self.on_key = on_key
        self.ids = ids
        self.on_packet = on_packet           # recebe o pacote cru no lugar do aviso de tecla
        self.active = False

    def start(self) -> None:
        if self.active or sys.platform != "win32":
            return
        if self._register(0):
            QCoreApplication.instance().installNativeEventFilter(self)
            self.active = True
            self._users.add(id(self))

    def stop(self) -> None:
        if not self.active:
            return
        self.active = False
        QCoreApplication.instance().removeNativeEventFilter(self)
        self._users.discard(id(self))
        if not self._users:
            self._register(RIDEV_REMOVE)

    @staticmethod
    def _register(flags: int) -> bool:
        devices = (_Device * len(USAGES))(*[_Device(p, u, flags, None) for p, u in USAGES])
        ok = ctypes.WinDLL("user32").RegisterRawInputDevices(devices, len(USAGES), ctypes.sizeof(_Device))
        if not ok:
            log.info("mouse: Raw Input não registrou")
        return bool(ok)

    def nativeEventFilter(self, kind, message):  # noqa: N802
        try:
            if bytes(kind) == b"windows_generic_MSG":
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_INPUT:
                    self._read(msg.lParam)
        except (OSError, ValueError) as exc:
            log.debug("mouse: Raw Input: %s", exc)
        return False, 0

    def _read(self, handle: int) -> None:
        user32 = ctypes.WinDLL("user32")
        size = ctypes.c_uint32()
        arg = ctypes.c_void_p(handle)
        user32.GetRawInputData(arg, RID_INPUT, None, ctypes.byref(size), HEADER)
        if not 0 < size.value <= 4096:
            return
        buf = ctypes.create_string_buffer(size.value)
        if user32.GetRawInputData(arg, RID_INPUT, buf, ctypes.byref(size), HEADER) != size.value:
            return
        data = buf.raw
        device = ctypes.c_void_p(int.from_bytes(data[8:8 + ctypes.sizeof(ctypes.c_void_p)], "little"))
        chars = ctypes.c_uint32(512)
        name = ctypes.create_unicode_buffer(chars.value)
        user32.GetRawInputDeviceInfoW(device, RIDI_DEVICENAME, name, ctypes.byref(chars))
        if not from_mouse(name.value, self.ids):
            return
        if self.on_packet is not None:
            self.on_packet(data)
        elif key_down(data):
            log.info("mouse: botão do mouse chegou como tecla")
            self.on_key()
