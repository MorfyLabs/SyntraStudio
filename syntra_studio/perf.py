"""Diagnóstico de consumo: quanto de CPU cada thread do app gasta (só Windows).

Fica desligado. Aberto com ``--medir``, o app anota no registro, depois de um minuto, o que cada parte
gastou. Threads do Python aparecem pelo nome; as nativas, pela DLL onde começaram.
"""
from __future__ import annotations

import ctypes
import faulthandler
import logging
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes

log = logging.getLogger(__name__)


class _ThreadEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG),
                ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]


def _api():
    k = ctypes.WinDLL("kernel32")
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Thread32First.argtypes = k.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.OpenThread.restype = wintypes.HANDLE
    k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetThreadTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE)]
    k.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    return k


def _thread_ids(k) -> list[int]:
    snap = k.CreateToolhelp32Snapshot(0x4, 0)
    entry = _ThreadEntry(dwSize=ctypes.sizeof(_ThreadEntry))
    out = []
    try:
        ok = k.Thread32First(snap, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == os.getpid():
                out.append(entry.th32ThreadID)
            ok = k.Thread32Next(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return out


def _start_module(k, handle) -> str:
    """Nome da DLL onde a thread começou."""
    try:
        query = ctypes.WinDLL("ntdll").NtQueryInformationThread
        query.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p]
        address = ctypes.c_void_p()
        if query(handle, 9, ctypes.byref(address), ctypes.sizeof(address), None):  # endereço inicial
            return "?"
        module = wintypes.HMODULE()
        if not k.GetModuleHandleExW(0x4 | 0x2, address, ctypes.byref(module)):  # pelo endereço, sem segurar
            return "?"
        name = ctypes.create_unicode_buffer(520)
        k.GetModuleFileNameW(module, name, len(name))
        return os.path.basename(name.value) or "?"
    except OSError:
        return "?"


def snapshot() -> dict[int, tuple[float, str]]:
    """{id da thread: (segundos de CPU usados até agora, nome)}."""
    if sys.platform != "win32":
        return {}
    k = _api()
    names = {t.native_id: t.name for t in threading.enumerate()}
    out = {}
    for tid in _thread_ids(k):
        handle = k.OpenThread(0x40, False, tid)  # THREAD_QUERY_INFORMATION
        if not handle:
            continue
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if k.GetThreadTimes(handle, *[ctypes.byref(t) for t in times]):
                used = sum((t.dwHighDateTime << 32 | t.dwLowDateTime) for t in times[2:]) / 1e7
                out[tid] = (used, names.get(tid) or f"nativa: {_start_module(k, handle)}")
        finally:
            k.CloseHandle(handle)
    return out


def report(before: dict, after: dict, seconds: float, top: int = 10) -> str:
    """Texto com as que mais gastaram no intervalo, em % de um núcleo."""
    used = {tid: cpu - before.get(tid, (0.0, ""))[0] for tid, (cpu, _name) in after.items()}
    ranked = sorted(used, key=used.get, reverse=True)[:top]
    lines = [f"consumo em {seconds:.0f} s: {sum(used.values()) / seconds * 100:.1f}% de um núcleo, {len(after)} threads"]
    lines += [f"  {used[t] / seconds * 100:5.1f}%  {after[t][1]}" for t in ranked]
    return "\n".join(lines)


def awake_seconds() -> float:
    """Relógio que não anda com o PC suspenso (``time.monotonic`` conta a suspensão como parada)."""
    if sys.platform == "win32":
        value = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(value)):
            return value.value / 1e7
    return time.monotonic()


class StallWatch:
    """Anota no registro quando a thread da interface fica parada, e em que linha.

    A interface chama ``beat()`` a cada 100 ms (um QTimer). Se o sinal some por mais de ``limit`` s, a
    thread de vigia registra onde a thread principal está presa, uma vez por parada. Se a própria vigia
    acordar tarde, a parada foi do processo inteiro (GIL ou Windows) e a linha não é culpada. Com
    ``dump_file``, o ``faulthandler`` (que não precisa do GIL) grava todas as pilhas se a interface passar
    ``DUMP_AFTER`` s sem bater.
    """

    DUMP_AFTER = 2.0
    DUMP_MAX = 2_000_000  # o registro de falhas não cresce além disto com os despejos

    def __init__(self, limit: float = 0.6, dump_file=None, clock=awake_seconds) -> None:
        self.limit = limit
        self.main = threading.get_ident()
        self._clock = clock
        self._file = dump_file
        self._beat = clock()
        self._armed_at: float | None = None
        self._suspended = False
        self._reported = False
        self._stop = threading.Event()

    def beat(self) -> None:
        now = self._clock()
        if self._reported:
            log.warning("interface voltou depois de %.1f s", now - self._beat)
            self._reported = False
        self._beat = now
        if self._armed_at is None or now - self._armed_at >= 1.0:
            self._arm(now)

    def _arm(self, now: float) -> None:
        if self._file is None or self._suspended or self._stop.is_set():
            return
        self._armed_at = now
        try:
            if os.fstat(self._file.fileno()).st_size >= self.DUMP_MAX:
                faulthandler.cancel_dump_traceback_later()
                return
            faulthandler.dump_traceback_later(self.DUMP_AFTER, file=self._file)
        except (OSError, ValueError, RuntimeError):
            self._file = None

    def _cancel(self) -> None:
        if self._file is not None:
            faulthandler.cancel_dump_traceback_later()

    def suspend(self) -> None:
        self._suspended = True
        self._cancel()

    def resume(self) -> None:
        self._suspended = False
        self._beat = self._clock()
        self._arm(self._beat)

    def start(self) -> None:
        threading.Thread(target=self._run, name="vigia", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._cancel()

    def check(self, late: float) -> None:
        """Uma olhada da vigia; ``late`` é quanto ela acordou depois do combinado."""
        age = self._clock() - self._beat
        if self._suspended:
            return
        if late >= max(self.limit, 0.5):
            log.warning("vigia atrasado %.1f s: parada do processo inteiro, não de uma linha da interface", late)
            self._reported = age >= self.limit
            return
        if age < self.limit or self._reported:
            return
        self._reported = True
        frame = sys._current_frames().get(self.main)
        where = " <- ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}"
                            for f in reversed(traceback.extract_stack(frame)[-7:])) if frame else "?"
        log.warning("interface parada há %.1f s em: %s", age, where)

    def _run(self) -> None:
        then = self._clock()
        while not self._stop.wait(0.25):
            now = self._clock()
            self.check(now - then - 0.25)
            then = now


def watch(seconds: float = 40.0, after: float = 60.0, rounds: int = 3) -> None:
    """Anota o consumo no registro algumas vezes depois de o app assentar."""
    wait = threading.Event().wait

    def run() -> None:
        wait(after)
        for _ in range(rounds):
            before = snapshot()
            wait(seconds)
            log.info(report(before, snapshot(), seconds))

    threading.Thread(target=run, name="medidor", daemon=True).start()
