"""WASAPI por ctypes (sem dependências): lista saídas de som, toca PCM float e captura o som do PC (loopback).

Usado pelos hápticos e pelo alto-falante do DualSense: no USB o controle aparece no Windows como uma placa
de som de 4 canais (1-2 = fone/alto-falante, 3-4 = os dois atuadores hápticos).
"""
from __future__ import annotations

import ctypes
from array import array
from ctypes import POINTER, byref, c_int64, c_uint32, c_uint64, c_void_p, wintypes

HRESULT = ctypes.c_long
CLSCTX_ALL = 23
E_RENDER, E_CAPTURE = 0, 1
DEVICE_STATE_ACTIVE = 1
SHAREMODE_SHARED = 0
LOOPBACK = 0x00020000
AUTOCONVERT = 0x80000000 | 0x08000000  # AUTOCONVERTPCM | SRC_DEFAULT_QUALITY
BUFFER_FLAGS_SILENT = 0x2


class GUID(ctypes.Structure):
    _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        import uuid

        u = uuid.UUID(text)
        g = cls(u.time_low, u.time_mid, u.time_hi_version)
        g.d4[:] = list(u.bytes[8:])
        return g


CLSID_ENUM = GUID.of("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_ENUM = GUID.of("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_CLIENT = GUID.of("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_RENDER = GUID.of("F294ACFC-3146-4483-A7BF-ADDCA7C260E2")
IID_CAPTURE = GUID.of("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
FLOAT_SUB = GUID.of("00000003-0000-0010-8000-00AA00389B71")


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


PKEY_FRIENDLY = PROPERTYKEY(GUID.of("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", wintypes.WORD), ("r1", wintypes.WORD), ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                ("ptr", c_void_p), ("pad", c_void_p)]


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1  # mmreg.h: estruturas de formato sem preenchimento (18 bytes)
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD), ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD), ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("Format", WAVEFORMATEX), ("wValidBitsPerSample", wintypes.WORD), ("dwChannelMask", wintypes.DWORD),
                ("SubFormat", GUID)]


def _call(obj, index: int, *args, argtypes=()):
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vtbl[index])
    hr = fn(obj, *args)
    if hr < 0:
        raise OSError(f"WASAPI 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def _release(obj) -> None:
    if obj:
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        ctypes.WINFUNCTYPE(wintypes.ULONG, c_void_p)(vtbl[2])(obj)



def co_init() -> None:
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)  # multithreaded; S_FALSE se já iniciado
    except OSError:
        pass


def _enumerator():
    e = c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(byref(CLSID_ENUM), None, CLSCTX_ALL, byref(IID_ENUM), byref(e))
    if hr < 0:
        raise OSError(f"MMDeviceEnumerator 0x{hr & 0xFFFFFFFF:08X}")
    return e


def _device_id(dev) -> str:
    p = ctypes.c_wchar_p()
    _call(dev, 5, byref(p), argtypes=(POINTER(ctypes.c_wchar_p),))
    s = p.value or ""
    ctypes.windll.ole32.CoTaskMemFree(p)
    return s


def _device_name(dev) -> str:
    store = c_void_p()
    _call(dev, 4, 0, byref(store), argtypes=(wintypes.DWORD, POINTER(c_void_p)))
    pv = PROPVARIANT()
    try:
        _call(store, 5, byref(PKEY_FRIENDLY), byref(pv), argtypes=(POINTER(PROPERTYKEY), POINTER(PROPVARIANT)))
        name = ctypes.wstring_at(pv.ptr) if pv.vt == 31 and pv.ptr else ""
        ctypes.windll.ole32.PropVariantClear(byref(pv))
        return name
    finally:
        _release(store)


def outputs() -> list[tuple[str, str]]:
    """[(id, nome)] das saídas de som ativas."""
    e = _enumerator()
    col = c_void_p()
    out = []
    try:
        _call(e, 3, E_RENDER, DEVICE_STATE_ACTIVE, byref(col), argtypes=(ctypes.c_int, wintypes.DWORD, POINTER(c_void_p)))
        n = c_uint32()
        _call(col, 3, byref(n), argtypes=(POINTER(c_uint32),))
        for i in range(n.value):
            dev = c_void_p()
            _call(col, 4, i, byref(dev), argtypes=(c_uint32, POINTER(c_void_p)))
            try:
                out.append((_device_id(dev), _device_name(dev)))
            finally:
                _release(dev)
    finally:
        _release(col)
        _release(e)
    return out


def default_output_id() -> str:
    e = _enumerator()
    dev = c_void_p()
    try:
        _call(e, 4, E_RENDER, 0, byref(dev), argtypes=(ctypes.c_int, ctypes.c_int, POINTER(c_void_p)))
        return _device_id(dev)
    except OSError:
        return ""
    finally:
        _release(dev)
        _release(e)


def _get_device(dev_id: str):
    e = _enumerator()
    dev = c_void_p()
    try:
        if dev_id:
            _call(e, 5, ctypes.c_wchar_p(dev_id), byref(dev), argtypes=(ctypes.c_wchar_p, POINTER(c_void_p)))
        else:
            _call(e, 4, E_RENDER, 0, byref(dev), argtypes=(ctypes.c_int, ctypes.c_int, POINTER(c_void_p)))
    finally:
        _release(e)
    return dev


def _float_format(channels: int, rate: int, mask: int) -> WAVEFORMATEXTENSIBLE:
    f = WAVEFORMATEXTENSIBLE()
    f.Format.wFormatTag = 0xFFFE
    f.Format.nChannels = channels
    f.Format.nSamplesPerSec = rate
    f.Format.wBitsPerSample = 32
    f.Format.nBlockAlign = 4 * channels
    f.Format.nAvgBytesPerSec = rate * 4 * channels
    f.Format.cbSize = 22
    f.wValidBitsPerSample = 32
    f.dwChannelMask = mask
    f.SubFormat = FLOAT_SUB
    return f


class _Stream:
    """Um IAudioClient em modo compartilhado, sempre em float32 (o Windows converte o resto)."""

    def __init__(self, dev_id: str, capture: bool, rate: int | None = None, channels: int | None = None) -> None:
        self.client = c_void_p()
        self.service = c_void_p()
        dev = _get_device(dev_id)
        try:
            _call(dev, 3, byref(IID_CLIENT), CLSCTX_ALL, None, byref(self.client),
                  argtypes=(POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p)))
        finally:
            _release(dev)
        mix = ctypes.POINTER(WAVEFORMATEXTENSIBLE)()
        _call(self.client, 8, byref(mix), argtypes=(POINTER(POINTER(WAVEFORMATEXTENSIBLE)),))
        m = mix.contents
        mix_ch, mix_rate = m.Format.nChannels, m.Format.nSamplesPerSec
        mask = m.dwChannelMask if m.Format.wFormatTag == 0xFFFE else 0
        ctypes.windll.ole32.CoTaskMemFree(mix)
        self.channels = channels or mix_ch
        self.rate = rate or mix_rate
        if self.channels != mix_ch:
            mask = 0
        fmt = _float_format(self.channels, self.rate, mask)
        flags = AUTOCONVERT | (LOOPBACK if capture else 0)
        _call(self.client, 3, SHAREMODE_SHARED, flags, c_int64(1_000_000), c_int64(0), byref(fmt), None,
              argtypes=(ctypes.c_int, wintypes.DWORD, c_int64, c_int64, c_void_p, c_void_p))
        n = c_uint32()
        _call(self.client, 4, byref(n), argtypes=(POINTER(c_uint32),))
        self.frames = n.value
        _call(self.client, 14, byref(IID_CAPTURE if capture else IID_RENDER), byref(self.service),
              argtypes=(POINTER(GUID), POINTER(c_void_p)))
        _call(self.client, 10)

    def close(self) -> None:
        try:
            if self.client:
                _call(self.client, 11)
        except OSError:
            pass
        _release(self.service)
        _release(self.client)
        self.service = self.client = c_void_p()


class Player(_Stream):
    def __init__(self, dev_id: str, rate: int = 48000) -> None:
        super().__init__(dev_id, capture=False, rate=rate)

    def free(self) -> int:
        pad = c_uint32()
        _call(self.client, 6, byref(pad), argtypes=(POINTER(c_uint32),))
        return self.frames - pad.value

    def write(self, samples: array) -> int:
        """Escreve float32 intercalado; devolve quantos quadros couberam."""
        frames = min(len(samples) // self.channels, self.free())
        if frames <= 0:
            return 0
        buf = c_void_p()
        _call(self.service, 3, frames, byref(buf), argtypes=(c_uint32, POINTER(c_void_p)))
        data = samples[:frames * self.channels].tobytes()
        ctypes.memmove(buf, data, len(data))
        _call(self.service, 4, frames, 0, argtypes=(c_uint32, wintypes.DWORD))
        return frames


class Loopback(_Stream):
    """O que está tocando numa saída (a padrão, com ``dev_id`` vazio), em float32 estéreo."""

    def __init__(self, dev_id: str = "", rate: int = 48000) -> None:
        super().__init__(dev_id, capture=True, rate=rate, channels=2)

    def read(self) -> array:
        out = array("f")
        size = c_uint32()
        while True:
            _call(self.service, 5, byref(size), argtypes=(POINTER(c_uint32),))
            if not size.value:
                return out
            buf, frames, flags = c_void_p(), c_uint32(), wintypes.DWORD()
            _call(self.service, 3, byref(buf), byref(frames), byref(flags), None, None,
                  argtypes=(POINTER(c_void_p), POINTER(c_uint32), POINTER(wintypes.DWORD), POINTER(c_uint64),
                            POINTER(c_uint64)))
            n = frames.value * self.channels
            if flags.value & BUFFER_FLAGS_SILENT or not buf:
                out.extend(array("f", bytes(4 * n)))
            else:
                out.frombytes(ctypes.string_at(buf, 4 * n))
            _call(self.service, 4, frames, argtypes=(c_uint32,))


IID_VOLUME = GUID.of("5CDF2C82-841E-4546-9722-0CF74078229A")


def capture_volume(words: tuple[str, ...], value: int | None = None) -> int | None:
    """Volume (0 a 100) do microfone cujo nome tem todas as ``words``; com ``value``, ajusta antes de ler.

    ``None``: nenhum microfone ativo com esse nome. É o mesmo controle das Configurações de som do Windows."""
    co_init()
    e = _enumerator()
    col = c_void_p()
    try:
        _call(e, 3, E_CAPTURE, DEVICE_STATE_ACTIVE, byref(col), argtypes=(ctypes.c_int, wintypes.DWORD, POINTER(c_void_p)))
        n = c_uint32()
        _call(col, 3, byref(n), argtypes=(POINTER(c_uint32),))
        for i in range(n.value):
            dev, volume = c_void_p(), c_void_p()
            _call(col, 4, i, byref(dev), argtypes=(c_uint32, POINTER(c_void_p)))
            try:
                name = _device_name(dev).lower()
                if not all(w in name for w in words):
                    continue
                _call(dev, 3, byref(IID_VOLUME), CLSCTX_ALL, None, byref(volume),
                      argtypes=(POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p)))
                if value is not None:
                    _call(volume, 7, ctypes.c_float(max(0, min(100, value)) / 100), None,
                          argtypes=(ctypes.c_float, c_void_p))
                level = ctypes.c_float()
                _call(volume, 9, byref(level), argtypes=(POINTER(ctypes.c_float),))
                return round(level.value * 100)
            finally:
                _release(volume)
                _release(dev)
    finally:
        _release(col)
        _release(e)
    return None


IID_METER = GUID.of("C02216F6-8C67-4B5B-9D00-D008E73E0064")


class OutputMeter:
    """Pico (0 a 1) das saídas de som cujo nome tem todas as ``words`` (o medidor do Windows; não grava nada)."""

    def __init__(self, words: tuple[str, ...]) -> None:
        co_init()
        self._meters: list = []
        e = _enumerator()
        col = c_void_p()
        try:
            _call(e, 3, E_RENDER, DEVICE_STATE_ACTIVE, byref(col),
                  argtypes=(ctypes.c_int, wintypes.DWORD, POINTER(c_void_p)))
            n = c_uint32()
            _call(col, 3, byref(n), argtypes=(POINTER(c_uint32),))
            for i in range(n.value):
                dev, meter = c_void_p(), c_void_p()
                _call(col, 4, i, byref(dev), argtypes=(c_uint32, POINTER(c_void_p)))
                try:
                    name = _device_name(dev).lower()
                    if all(w in name for w in words):
                        _call(dev, 3, byref(IID_METER), CLSCTX_ALL, None, byref(meter),
                              argtypes=(POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p)))
                        self._meters.append(meter)
                finally:
                    _release(dev)
        finally:
            _release(col)
            _release(e)

    @property
    def found(self) -> bool:
        return bool(self._meters)

    def peak(self) -> float:
        best = 0.0
        for meter in self._meters:
            value = ctypes.c_float()
            _call(meter, 3, byref(value), argtypes=(POINTER(ctypes.c_float),))
            best = max(best, value.value)
        return best

    def close(self) -> None:
        for meter in self._meters:
            _release(meter)
        self._meters = []
