"""Teclas que o próprio mouse manda (botão configurado como tecla ou multimídia), pelo Raw Input do Windows.

Um botão assim não chega ao Qt como clique. Aqui só se escuta, com o Syntra em primeiro plano, e só vale o que vem do
VID do M686; nada é enviado ao mouse nem gravado."""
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
HEADER = 8 + 2 * ctypes.sizeof(ctypes.c_void_p)


def from_mouse(device_name: str) -> bool:
    name = device_name.lower()
    return any(i in name for i in MOUSE_IDS)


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


class _Device(ctypes.Structure):
    _fields_ = [("page", ctypes.c_ushort), ("usage", ctypes.c_ushort), ("flags", ctypes.c_uint32),
                ("target", ctypes.c_void_p)]


class MouseKeys(QAbstractNativeEventFilter):
    def __init__(self, on_key) -> None:
        super().__init__()
        self.on_key = on_key
        self.active = False

    def start(self) -> None:
        if self.active or sys.platform != "win32":
            return
        if self._register(0):
            QCoreApplication.instance().installNativeEventFilter(self)
            self.active = True

    def stop(self) -> None:
        if not self.active:
            return
        self.active = False
        QCoreApplication.instance().removeNativeEventFilter(self)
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
        if from_mouse(name.value) and key_down(data):
            log.info("mouse: botão do mouse chegou como tecla")
            self.on_key()
