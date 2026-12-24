"""HID do Windows por ctypes (hid.dll + setupapi): listar coleções e enviar Feature Reports.

Só o necessário para o Redragon Ucal Pro: achar a coleção pelo VID/PID/interface e pelo tamanho do
Feature Report, e escrever com HidD_SetFeature. Nada de escrita em outros aparelhos.
"""

from __future__ import annotations

import ctypes
import functools
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)

HIDP_STATUS_SUCCESS = 0x00110000


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):  # noqa: N801
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", GUID), ("Flags", wintypes.DWORD),
                ("Reserved", ctypes.c_void_p)]


class HIDP_CAPS(ctypes.Structure):  # noqa: N801
    _fields_ = [("Usage", wintypes.USHORT), ("UsagePage", wintypes.USHORT),
                ("InputReportByteLength", wintypes.USHORT), ("OutputReportByteLength", wintypes.USHORT),
                ("FeatureReportByteLength", wintypes.USHORT), ("Reserved", wintypes.USHORT * 17),
                ("Rest", wintypes.USHORT * 10)]


@dataclass
class HidInfo:
    path: str
    usage_page: int
    usage: int
    feature_len: int


@functools.lru_cache(maxsize=1)
def _libs():
    """As DLLs já preparadas (uma vez só: antes eram recarregadas dezenas de vezes por busca)."""
    return load_libs()


def load_libs():
    """Uma cópia própria, para quem precisa declarar outras funções nelas (``gamepad_win``)."""
    hid = ctypes.WinDLL("hid", use_last_error=True)
    setup = ctypes.WinDLL("setupapi")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setup.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    setup.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                  wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                       ctypes.c_void_p, wintypes.DWORD,
                                                       ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    setup.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.DWORD, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
    hid.HidD_SetFeature.restype = wintypes.BOOLEAN
    hid.HidD_GetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
    hid.HidD_GetFeature.restype = wintypes.BOOLEAN
    hid.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    hid.HidP_GetCaps.restype = ctypes.c_long
    return hid, setup, k32


def _paths() -> list[str]:
    hid, setup, _k32 = _libs()
    guid = GUID()
    hid.HidD_GetHidGuid(ctypes.byref(guid))
    info = setup.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x12)  # PRESENT | DEVICEINTERFACE
    out = []
    try:
        i = 0
        while True:
            data = SP_DEVICE_INTERFACE_DATA()
            data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setup.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(guid), i, ctypes.byref(data)):
                break
            i += 1
            need = wintypes.DWORD(0)
            setup.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if setup.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(data), buf, need, None, None):
                out.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    finally:
        setup.SetupDiDestroyDeviceInfoList(info)
    return out


def open_path(path: str) -> int | None:
    _hid, _setup, k32 = _libs()
    h = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)  # leitura+escrita, compartilhado
    return None if h in (None, ctypes.c_void_p(-1).value) else h


def collections(vid: int, pid: int) -> list[tuple[str, HidInfo | None, bool]]:
    """Todas as coleções HID do aparelho: (caminho, dados ou ``None``, abre para escrita). Só consulta."""
    if sys.platform != "win32":
        return []
    k32 = _libs()[2]
    key = f"vid_{vid:04x}&pid_{pid:04x}"
    out = []
    for path in _paths():
        if key not in path.lower():
            continue
        h = open_path(path)
        writable = h is not None
        if not writable:                                   # sem acesso de leitura/escrita: dá ao menos para descrever
            h = k32.CreateFileW(path, 0, 3, None, 3, 0, None)
            h = None if h in (None, ctypes.c_void_p(-1).value) else h
        c = None
        if h is not None:
            try:
                c = caps(h)
            finally:
                close(h)
        info = c and HidInfo(path, c.UsagePage, c.Usage, c.FeatureReportByteLength)
        out.append((path, info, writable))
    return out


def close(handle) -> None:
    if handle:
        _libs()[2].CloseHandle(handle)


def caps(handle) -> HIDP_CAPS | None:
    hid = _libs()[0]
    pp = ctypes.c_void_p()
    if not hid.HidD_GetPreparsedData(handle, ctypes.byref(pp)):
        return None
    try:
        c = HIDP_CAPS()
        return c if hid.HidP_GetCaps(pp, ctypes.byref(c)) == HIDP_STATUS_SUCCESS else None
    finally:
        hid.HidD_FreePreparsedData(pp)


def find(vid: int, pid: int, interface: str, feature_len: int,
         usage_page: int | None = None, usage: int | None = None) -> HidInfo | None:
    """Coleção HID do aparelho na interface pedida cujo Feature Report tem o tamanho esperado."""
    if sys.platform != "win32":
        return None
    key = f"vid_{vid:04x}&pid_{pid:04x}"
    for path in _paths():
        low = path.lower()
        if key not in low or interface not in low:
            continue
        h = open_path(path)
        if h is None:
            continue
        try:
            c = caps(h)
        finally:
            close(h)
        if c is None:
            continue
        log.info("HID %s: usage page 0x%04X usage 0x%04X feature %d bytes", path, c.UsagePage, c.Usage,
                 c.FeatureReportByteLength)
        if usage_page is not None and c.UsagePage != usage_page:
            continue
        if usage is not None and c.Usage != usage:
            continue
        if c.FeatureReportByteLength == feature_len:
            return HidInfo(path, c.UsagePage, c.Usage, c.FeatureReportByteLength)
    return None


def last_error() -> int:
    """Código de erro do Windows da última chamada HidD_* desta thread (0 quando não houve)."""
    return ctypes.get_last_error() if sys.platform == "win32" else 0


def set_feature(handle, data: bytes) -> bool:
    buf = ctypes.create_string_buffer(bytes(data), len(data))
    return bool(_libs()[0].HidD_SetFeature(handle, buf, len(data)))


def get_feature(handle, report_id: int, length: int) -> bytes | None:
    """Lê um Feature Report pelo ID. Só usado após uma solicitação explícita."""
    if length < 1 or not 0 <= report_id <= 0xFF:
        raise ValueError("Feature Report inválido")
    buf = ctypes.create_string_buffer(length)
    buf[0] = bytes([report_id])
    if not _libs()[0].HidD_GetFeature(handle, buf, length):
        return None
    return bytes(buf.raw[:length])
