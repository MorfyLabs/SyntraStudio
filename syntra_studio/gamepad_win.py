"""Controles no Windows: HID (PlayStation e genéricos) e XInput (Xbox e compatíveis), por ctypes.

Nada aqui segura o controle com exclusividade: o HID é aberto compartilhado (jogos, Steam e o próprio
Windows continuam lendo) e o XInput só é consultado.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from dataclasses import dataclass

from .devices import hidwin

log = logging.getLogger(__name__)

GENERIC_RW = 0xC0000000
SHARE_RW = 3
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
ERROR_IO_PENDING = 997
WAIT_TIMEOUT = 0x102
HIDP_INPUT = 0
BT_HID_GUID = "00001124-0000-1000-8000-00805f9b34fb"


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD), ("hEvent", ctypes.c_void_p)]


class HIDD_ATTRIBUTES(ctypes.Structure):  # noqa: N801
    _fields_ = [("Size", wintypes.ULONG), ("VendorID", wintypes.USHORT), ("ProductID", wintypes.USHORT),
                ("VersionNumber", wintypes.USHORT)]


class HIDP_VALUE_CAPS(ctypes.Structure):  # noqa: N801
    _fields_ = [("UsagePage", wintypes.USHORT), ("ReportID", ctypes.c_ubyte), ("IsAlias", ctypes.c_ubyte),
                ("BitField", wintypes.USHORT), ("LinkCollection", wintypes.USHORT), ("LinkUsage", wintypes.USHORT),
                ("LinkUsagePage", wintypes.USHORT), ("IsRange", ctypes.c_ubyte), ("IsStringRange", ctypes.c_ubyte),
                ("IsDesignatorRange", ctypes.c_ubyte), ("IsAbsolute", ctypes.c_ubyte), ("HasNull", ctypes.c_ubyte),
                ("Reserved", ctypes.c_ubyte), ("BitSize", wintypes.USHORT), ("ReportCount", wintypes.USHORT),
                ("Reserved2", wintypes.USHORT * 5), ("UnitsExp", wintypes.ULONG), ("Units", wintypes.ULONG),
                ("LogicalMin", ctypes.c_long), ("LogicalMax", ctypes.c_long), ("PhysicalMin", ctypes.c_long),
                ("PhysicalMax", ctypes.c_long), ("Usage", wintypes.USHORT), ("UsageMax", wintypes.USHORT),
                ("Rest", wintypes.USHORT * 6)]


_LIBS = None


def _libs():
    global _LIBS
    if _LIBS is None:
        hid, setup, k32 = hidwin.load_libs()
        k32.CreateEventW.restype = ctypes.c_void_p
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                 ctypes.POINTER(OVERLAPPED)]
        k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                  ctypes.POINTER(OVERLAPPED)]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.GetOverlappedResult.argtypes = [ctypes.c_void_p, ctypes.POINTER(OVERLAPPED),
                                            ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
        k32.CancelIo.argtypes = [ctypes.c_void_p]
        hid.HidD_GetAttributes.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDD_ATTRIBUTES)]
        hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
        for fn in ("HidD_GetProductString", "HidD_GetSerialNumberString"):
            getattr(hid, fn).argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
            getattr(hid, fn).restype = wintypes.BOOLEAN
        hid.HidD_SetOutputReport.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
        hid.HidD_SetOutputReport.restype = wintypes.BOOLEAN
        hid.HidP_GetUsages.argtypes = [ctypes.c_int, wintypes.USHORT, wintypes.USHORT, ctypes.c_void_p,
                                       ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
        hid.HidP_GetUsages.restype = ctypes.c_long
        hid.HidP_GetUsageValue.argtypes = [ctypes.c_int, wintypes.USHORT, wintypes.USHORT, wintypes.USHORT,
                                           ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p, ctypes.c_void_p,
                                           wintypes.ULONG]
        hid.HidP_GetUsageValue.restype = ctypes.c_long
        hid.HidP_GetSpecificValueCaps.argtypes = [ctypes.c_int, wintypes.USHORT, wintypes.USHORT, wintypes.USHORT,
                                                  ctypes.c_void_p, ctypes.POINTER(wintypes.USHORT), ctypes.c_void_p]
        hid.HidP_GetSpecificValueCaps.restype = ctypes.c_long
        hid.HidP_MaxUsageListLength.argtypes = [ctypes.c_int, wintypes.USHORT, ctypes.c_void_p]
        hid.HidP_MaxUsageListLength.restype = wintypes.ULONG
        _LIBS = (hid, setup, k32)
    return _LIBS


@dataclass
class HidPad:
    path: str
    vid: int
    pid: int
    product: str
    serial: str
    usage: int
    input_len: int
    output_len: int
    feature_len: int

    @property
    def bluetooth(self) -> bool:
        return BT_HID_GUID in self.path.lower() or "bth" in self.path.lower()

    @property
    def xinput(self) -> bool:
        return "&ig_" in self.path.lower()


def _string(fn, handle) -> str:
    buf = ctypes.create_unicode_buffer(128)
    try:
        if fn(handle, buf, ctypes.sizeof(buf)):
            return buf.value.strip()
    except OSError:
        pass
    return ""


def list_pads() -> list[HidPad]:
    """Coleções HID de joystick (0x04) e gamepad (0x05) conectadas."""
    if sys.platform != "win32":
        return []
    hid, _setup, _k32 = _libs()
    out = []
    for path in hidwin._paths():
        h = hidwin.open_path(path)
        if h is None:
            continue
        try:
            c = hidwin.caps(h)
            if c is None or c.UsagePage != 0x01 or c.Usage not in (0x04, 0x05):
                continue
            a = HIDD_ATTRIBUTES()
            a.Size = ctypes.sizeof(a)
            if not hid.HidD_GetAttributes(h, ctypes.byref(a)):
                continue
            out.append(HidPad(path, a.VendorID, a.ProductID, _string(hid.HidD_GetProductString, h),
                              _string(hid.HidD_GetSerialNumberString, h), c.Usage, c.InputReportByteLength,
                              c.OutputReportByteLength, c.FeatureReportByteLength))
        finally:
            hidwin.close(h)
    return out


class HidHandle:
    """Aberto em modo assíncrono: a leitura espera no máximo ``timeout_ms`` e dá para fechar a qualquer hora."""

    def __init__(self, pad: HidPad) -> None:
        _hid, _setup, k32 = _libs()
        self.pad = pad
        h = k32.CreateFileW(pad.path, GENERIC_RW, SHARE_RW, None, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h in (None, ctypes.c_void_p(-1).value):
            raise OSError(f"não abriu {pad.path}")
        self.h = h
        self._rev = k32.CreateEventW(None, True, False, None)
        self._wev = k32.CreateEventW(None, True, False, None)
        self._buf = ctypes.create_string_buffer(max(pad.input_len, 1))
        self._pending = False
        self._ov = OVERLAPPED()
        self._preparsed = None

    def read(self, timeout_ms: int = 100) -> bytes | None:
        _hid, _setup, k32 = _libs()
        if not self._pending:
            self._ov = OVERLAPPED()
            self._ov.hEvent = self._rev
            ok = k32.ReadFile(self.h, self._buf, len(self._buf), None, ctypes.byref(self._ov))
            if not ok and ctypes.get_last_error() not in (0, ERROR_IO_PENDING):
                raise OSError(f"leitura falhou ({ctypes.get_last_error()})")
            self._pending = True
        if k32.WaitForSingleObject(self._rev, timeout_ms) == WAIT_TIMEOUT:
            return None
        n = wintypes.DWORD(0)
        self._pending = False
        if not k32.GetOverlappedResult(self.h, ctypes.byref(self._ov), ctypes.byref(n), False):
            raise OSError(f"controle desconectado ({ctypes.get_last_error()})")
        return self._buf.raw[: n.value]

    def write(self, data: bytes) -> bool:
        """Relatório de saída: WriteFile no tamanho exato, depois no tamanho da coleção, depois SetOutputReport."""
        hid, _setup, k32 = _libs()
        sizes = [len(data)]
        if self.pad.output_len and self.pad.output_len != len(data):
            sizes.append(self.pad.output_len)
        for size in sizes:
            buf = ctypes.create_string_buffer(bytes(data).ljust(size, b"\0")[:size], size)
            ov = OVERLAPPED()
            ov.hEvent = self._wev
            ok = k32.WriteFile(self.h, buf, size, None, ctypes.byref(ov))
            if not ok and ctypes.get_last_error() == ERROR_IO_PENDING:
                if k32.WaitForSingleObject(self._wev, 500) == WAIT_TIMEOUT:
                    k32.CancelIo(self.h)
                    continue
                n = wintypes.DWORD(0)
                ok = k32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), False)
            if ok:
                return True
        size = max(len(data), self.pad.output_len)
        buf = ctypes.create_string_buffer(bytes(data).ljust(size, b"\0"), size)
        return bool(hid.HidD_SetOutputReport(self.h, buf, size))

    def get_feature(self, report_id: int) -> bytes | None:
        if not self.pad.feature_len:
            return None
        return hidwin.get_feature(self.h, report_id, self.pad.feature_len)

    # -- controles genéricos: leitura pelo descritor HID ---------------------------------
    def preparsed(self):
        if self._preparsed is None:
            hid = _libs()[0]
            pp = ctypes.c_void_p()
            if hid.HidD_GetPreparsedData(self.h, ctypes.byref(pp)):
                self._preparsed = pp
        return self._preparsed

    def generic_state(self, report: bytes) -> tuple[list[int], dict[str, float]]:
        """Botões apertados (1..N) e eixos normalizados (-1 a 1; hat em 0-7 ou -1) de um relatório genérico."""
        hid = _libs()[0]
        pp = self.preparsed()
        if pp is None:
            return [], {}
        rbuf = ctypes.create_string_buffer(bytes(report), len(report))
        n = hid.HidP_MaxUsageListLength(HIDP_INPUT, 0x09, pp) or 1
        usages = (wintypes.USHORT * n)()
        count = wintypes.ULONG(n)
        pressed = []
        if hid.HidP_GetUsages(HIDP_INPUT, 0x09, 0, usages, ctypes.byref(count), pp, rbuf,
                              len(report)) == hidwin.HIDP_STATUS_SUCCESS:
            pressed = sorted(usages[i] for i in range(count.value))
        axes: dict[str, float] = {}
        for usage, name in ((0x30, "x"), (0x31, "y"), (0x32, "z"), (0x33, "rx"), (0x34, "ry"), (0x35, "rz"),
                            (0x36, "slider"), (0x39, "hat")):
            v = wintypes.ULONG(0)
            if hid.HidP_GetUsageValue(HIDP_INPUT, 0x01, 0, usage, ctypes.byref(v), pp, rbuf,
                                      len(report)) != hidwin.HIDP_STATUS_SUCCESS:
                continue
            caps = HIDP_VALUE_CAPS()
            ln = wintypes.USHORT(1)
            lo, hi = 0, 255
            if hid.HidP_GetSpecificValueCaps(HIDP_INPUT, 0x01, 0, usage, ctypes.byref(caps), ctypes.byref(ln),
                                             pp) == hidwin.HIDP_STATUS_SUCCESS and ln.value:
                lo, hi = caps.LogicalMin, caps.LogicalMax
            raw = v.value
            if name == "hat":
                axes[name] = float(raw - lo) if lo <= raw <= hi else -1.0
            else:
                if lo < 0 and raw & (1 << (caps.BitSize - 1 if caps.BitSize else 15)):
                    raw -= 1 << (caps.BitSize or 16)
                span = (hi - lo) or 1
                axes[name] = max(-1.0, min(1.0, (raw - lo) / span * 2 - 1))
        return pressed, axes

    def close(self) -> None:
        hid, _setup, k32 = _libs()
        try:
            k32.CancelIo(self.h)
        except OSError:
            pass
        if self._preparsed is not None:
            hid.HidD_FreePreparsedData(self._preparsed)
            self._preparsed = None
        for h in (self.h, self._rev, self._wev):
            if h:
                k32.CloseHandle(h)
        self.h = self._rev = self._wev = None


# ------------------------------------------------------------------------------------------------ XInput
class XINPUT_GAMEPAD(ctypes.Structure):  # noqa: N801
    _fields_ = [("wButtons", wintypes.WORD), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short),
                ("sThumbRY", ctypes.c_short)]


class XINPUT_STATE(ctypes.Structure):  # noqa: N801
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class XINPUT_VIBRATION(ctypes.Structure):  # noqa: N801
    _fields_ = [("wLeftMotorSpeed", wintypes.WORD), ("wRightMotorSpeed", wintypes.WORD)]


class XINPUT_BATTERY_INFORMATION(ctypes.Structure):  # noqa: N801
    _fields_ = [("BatteryType", ctypes.c_ubyte), ("BatteryLevel", ctypes.c_ubyte)]


class XInput:
    """xinput1_4 (Windows 8+). O estado "Ex" (ordinal 100) inclui o botão Xbox/Guide."""

    def __init__(self) -> None:
        self.dll = None
        self.get_state = None
        if sys.platform != "win32":
            return
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                self.dll = ctypes.WinDLL(name)
                break
            except OSError:
                continue
        if self.dll is None:
            return
        try:
            self.get_state = self.dll[100]
        except (AttributeError, OSError):
            self.get_state = self.dll.XInputGetState
        self.get_state.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_STATE)]
        self.get_state.restype = wintypes.DWORD
        self.dll.XInputSetState.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_VIBRATION)]
        self.dll.XInputSetState.restype = wintypes.DWORD
        try:
            self.dll.XInputGetBatteryInformation.argtypes = [wintypes.DWORD, ctypes.c_ubyte,
                                                             ctypes.POINTER(XINPUT_BATTERY_INFORMATION)]
            self.dll.XInputGetBatteryInformation.restype = wintypes.DWORD
        except AttributeError:
            pass

    @property
    def available(self) -> bool:
        return self.get_state is not None

    def state(self, slot: int) -> XINPUT_GAMEPAD | None:
        if not self.available:
            return None
        st = XINPUT_STATE()
        return st.Gamepad if self.get_state(slot, ctypes.byref(st)) == 0 else None

    def battery(self, slot: int) -> tuple[int, int] | None:
        """(tipo, nível 0-3). Tipo 1 = com fio."""
        if not self.available or not hasattr(self.dll, "XInputGetBatteryInformation"):
            return None
        info = XINPUT_BATTERY_INFORMATION()
        if self.dll.XInputGetBatteryInformation(slot, 0, ctypes.byref(info)) != 0:
            return None
        return info.BatteryType, info.BatteryLevel

    def vibrate(self, slot: int, left: float, right: float) -> None:
        if self.available:
            v = XINPUT_VIBRATION(int(max(0, min(1, left)) * 65535), int(max(0, min(1, right)) * 65535))
            self.dll.XInputSetState(slot, ctypes.byref(v))


def key_event(vk: int, down: bool) -> None:
    """Aperta/solta uma tecla (botões extras do DualSense Edge mapeados para o teclado)."""
    user32 = ctypes.windll.user32
    scan = user32.MapVirtualKeyW(vk, 0)
    ext = 0x0001 if vk in (0x25, 0x26, 0x27, 0x28) else 0  # setas: tecla estendida
    user32.keybd_event(vk, scan, ext | (0 if down else 0x0002), 0)


# ------------------------------------------------------------------ desligar o controle
class _BtSearch(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("fReturnAuthenticated", wintypes.BOOL),
                ("fReturnRemembered", wintypes.BOOL), ("fReturnUnknown", wintypes.BOOL),
                ("fReturnConnected", wintypes.BOOL), ("fIssueInquiry", wintypes.BOOL),
                ("cTimeoutMultiplier", ctypes.c_ubyte), ("hRadio", wintypes.HANDLE)]


class _SystemTime(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in ("y", "m", "dow", "d", "h", "mi", "s", "ms")]


class _BtDevice(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("Address", ctypes.c_ulonglong), ("ulClassofDevice", wintypes.ULONG),
                ("fConnected", wintypes.BOOL), ("fRemembered", wintypes.BOOL), ("fAuthenticated", wintypes.BOOL),
                ("stLastSeen", _SystemTime), ("stLastUsed", _SystemTime), ("szName", ctypes.c_wchar * 248)]


class _BtRadioParams(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD)]


IOCTL_BTH_DISCONNECT_DEVICE = 0x41000C


def is_gamepad_class(cod: int) -> bool:
    """Classe do aparelho Bluetooth: periférico (0x05) do tipo joystick (1) ou gamepad (2)."""
    return ((cod >> 8) & 0x1F) == 0x05 and ((cod >> 2) & 0x0F) in (1, 2)


def bluetooth_gamepads() -> list[tuple[int, str]]:
    """Controles Bluetooth ligados agora: [(endereço, nome)]. Vazio fora do Windows ou sem Bluetooth."""
    if sys.platform != "win32":
        return []
    try:
        bt = ctypes.WinDLL("bthprops.cpl")
    except OSError:
        return []
    bt.BluetoothFindFirstDevice.restype = wintypes.HANDLE
    bt.BluetoothFindFirstDevice.argtypes = [ctypes.POINTER(_BtSearch), ctypes.POINTER(_BtDevice)]
    bt.BluetoothFindNextDevice.argtypes = [wintypes.HANDLE, ctypes.POINTER(_BtDevice)]
    bt.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]
    params = _BtSearch(dwSize=ctypes.sizeof(_BtSearch), fReturnAuthenticated=True, fReturnRemembered=True,
                       fReturnConnected=True)
    info = _BtDevice(dwSize=ctypes.sizeof(_BtDevice))
    out: list[tuple[int, str]] = []
    handle = bt.BluetoothFindFirstDevice(ctypes.byref(params), ctypes.byref(info))
    if not handle:
        return out
    try:
        while True:
            if info.fConnected and is_gamepad_class(info.ulClassofDevice):
                out.append((int(info.Address), info.szName))
            if not bt.BluetoothFindNextDevice(handle, ctypes.byref(info)):
                break
    finally:
        bt.BluetoothFindDeviceClose(handle)
    return out


def bluetooth_disconnect(address: int) -> bool:
    """Desliga a conexão Bluetooth do aparelho (o controle desliga; o pareamento continua)."""
    if sys.platform != "win32":
        return False
    bt = ctypes.WinDLL("bthprops.cpl")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    bt.BluetoothFindFirstRadio.restype = wintypes.HANDLE
    bt.BluetoothFindFirstRadio.argtypes = [ctypes.POINTER(_BtRadioParams), ctypes.POINTER(wintypes.HANDLE)]
    bt.BluetoothFindNextRadio.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE)]
    bt.BluetoothFindRadioClose.argtypes = [wintypes.HANDLE]
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    params = _BtRadioParams(dwSize=ctypes.sizeof(_BtRadioParams))
    radio = wintypes.HANDLE()
    find = bt.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(radio))
    if not find:
        return False
    done = False
    try:
        while True:
            addr = ctypes.c_ulonglong(address)
            ret = wintypes.DWORD()
            if k.DeviceIoControl(radio, IOCTL_BTH_DISCONNECT_DEVICE, ctypes.byref(addr), 8, None, 0,
                                 ctypes.byref(ret), None):
                done = True
            k.CloseHandle(radio)
            if done or not bt.BluetoothFindNextRadio(find, ctypes.byref(radio)):
                break
    finally:
        bt.BluetoothFindRadioClose(find)
    return done


def xinput_power_off(slot: int) -> bool:
    """Desliga um controle Xbox sem fio pelo XInput (função não documentada, ordinal 103 do xinput1_4)."""
    if sys.platform != "win32":
        return False
    try:
        fn = ctypes.WinDLL("xinput1_4")[103]
    except (OSError, AttributeError):
        return False
    fn.argtypes = [wintypes.DWORD]
    fn.restype = wintypes.DWORD
    return fn(slot) == 0
