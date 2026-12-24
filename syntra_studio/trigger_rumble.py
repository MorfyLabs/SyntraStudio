"""Motores dos gatilhos (e os dois dos lados) pelo Windows.Gaming.Input. O XInput só alcança os dos lados.

Chamada direta à interface COM do Windows (vtables de ``windows.gaming.input.idl``), sem pacote extra. A lista de
controles do Windows enche alguns instantes depois do primeiro pedido.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import uuid

log = logging.getLogger(__name__)

STATICS_IID = "8bbce529-d49c-39e9-9560-e47dde96b7c8"     # IGamepadStatics
CLASS = "Windows.Gaming.Input.Gamepad"


class Vibration(ctypes.Structure):
    _fields_ = [("left", ctypes.c_double), ("right", ctypes.c_double),
                ("left_trigger", ctypes.c_double), ("right_trigger", ctypes.c_double)]


def _method(obj: ctypes.c_void_p, index: int, *argtypes):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])


class TriggerRumble:
    def __init__(self) -> None:
        self._statics: ctypes.c_void_p | None = None
        self._failed = False

    def _open(self) -> ctypes.c_void_p | None:
        if self._statics is not None or self._failed or sys.platform != "win32":
            return self._statics
        try:
            core = ctypes.WinDLL("combase")
            core.RoInitialize(1)                          # MTA; "já iniciado" também serve
            name = ctypes.c_void_p()
            core.WindowsCreateString(CLASS, len(CLASS), ctypes.byref(name))
            iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(STATICS_IID).bytes_le)
            out = ctypes.c_void_p()
            hr = core.RoGetActivationFactory(name, ctypes.byref(iid), ctypes.byref(out))
            core.WindowsDeleteString(name)
            if hr or not out:
                raise OSError(f"RoGetActivationFactory 0x{hr & 0xFFFFFFFF:08X}")
            self._statics = out
        except OSError as exc:
            self._failed = True
            log.info("vibração dos gatilhos indisponível: %s", exc)
        return self._statics

    def set(self, left: float, right: float, left_trigger: float, right_trigger: float) -> int:
        """Aplica nos controles que o Windows lista; devolve quantos aceitaram."""
        statics = self._open()
        if statics is None:
            return 0
        done = 0
        view = ctypes.c_void_p()
        if _method(statics, 10, ctypes.POINTER(ctypes.c_void_p))(statics, ctypes.byref(view)) or not view:
            return 0
        try:
            size = ctypes.c_uint32()
            _method(view, 7, ctypes.POINTER(ctypes.c_uint32))(view, ctypes.byref(size))
            value = Vibration(left, right, left_trigger, right_trigger)
            for i in range(size.value):
                pad = ctypes.c_void_p()
                if _method(view, 6, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(view, i, ctypes.byref(pad)):
                    continue
                if not _method(pad, 7, Vibration)(pad, value):
                    done += 1
                _method(pad, 2)(pad)                      # Release
        finally:
            _method(view, 2)(view)
        return done
