"""Controle virtual da correção de drift: ViGEmBus (controle de Xbox 360 virtual) + HidHide.

Só existe enquanto a correção de drift de um controle está ligada. O Syntra lê o controle real,
aplica a correção (``gamepad.apply_drift``) e manda o resultado para um controle Xbox 360 virtual.
O HidHide esconde o controle real dos jogos (o Syntra fica na lista de apps liberados), para o jogo
não ver dois controles. A vibração que o jogo manda para o virtual é repassada para o controle real.

Segurança: os aparelhos escondidos ficam anotados em ``hidhide.json``. Ao abrir, ao desligar a correção
e ao fechar, o Syntra mostra de novo tudo o que escondeu; se o app cair, a próxima abertura desfaz.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import gamepad as gp
from .config import write_json

log = logging.getLogger(__name__)

HIDHIDE_CLI = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / \
    "Nefarius Software Solutions" / "HidHide" / "x64" / "HidHideCLI.exe"


class XUSB_REPORT(ctypes.Structure):  # noqa: N801
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short),
                ("sThumbRY", ctypes.c_short)]


NOTIFY = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte,
                            ctypes.c_void_p)


def _dll_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for p in (base / "syntra_studio" / "assets" / "vigem" / "ViGEmClient.dll",
              Path(__file__).resolve().parent / "assets" / "vigem" / "ViGEmClient.dll"):
        if p.exists():
            return p
    return Path(__file__).resolve().parent / "assets" / "vigem" / "ViGEmClient.dll"


# ---------------------------------------------------------------------------------------------- HidHide
def hidhide_cli(*args: str) -> tuple[bool, str]:
    if not HIDHIDE_CLI.exists():
        return False, "HidHide não instalado"
    try:
        r = subprocess.run([str(HIDHIDE_CLI), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=0x08000000, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return r.returncode == 0, (r.stdout or r.stderr or "").strip()


def _state_file() -> Path:
    from .config import config_dir

    return config_dir() / "hidhide.json"


def _unhide(items: list[str]) -> list[str]:
    """Mostra os aparelhos de novo; devolve os que o HidHide não conseguiu mostrar."""
    left = []
    for inst in items:
        ok, msg = hidhide_cli("--dev-unhide", inst)
        if not ok:
            left.append(inst)
            log.warning("HidHide não mostrou %s de novo: %s", inst, msg)
    return left


def _load_hidden() -> list[str]:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        return [str(x) for x in data.get("hidden", [])]
    except (OSError, ValueError):
        return []


def _save_hidden(items: list[str]) -> None:
    try:
        write_json(_state_file(), {"hidden": sorted(set(items))})
    except OSError as exc:
        log.warning("não salvou a lista do HidHide: %s", exc)


def restore_hidden() -> None:
    """Mostra de novo tudo o que o Syntra escondeu (abertura, correção desligada, saída)."""
    items = _load_hidden()
    left = _unhide(items)
    if len(items) > len(left):
        log.info("HidHide: %d aparelho(s) mostrados de novo", len(items) - len(left))
    _save_hidden(left)  # o que falhou fica anotado para a próxima vez


# ---------------------------------------------------------------------------------------------- ViGEm
class _Target:
    def __init__(self, handle, pad_id: str, hidden: list[str]) -> None:
        self.handle = handle
        self.pad_id = pad_id
        self.hidden = hidden
        self.slot: int | None = None      # slot do XInput, confirmado pelo serviço (o que apareceu de novo)
        self.reported: int | None = None  # o que o driver disse logo ao criar (pode vir errado: 0)
        self.created = time.monotonic()
        self.callback = None
        self.last: tuple | None = None


class VirtualPads:
    def __init__(self, on_rumble=None) -> None:
        self.on_rumble = on_rumble or (lambda pad_id, large, small: None)
        self.dll = None
        self.client = None
        self.error = ""
        self._targets: dict[str, _Target] = {}
        self._lock = threading.RLock()
        self._failed: set[str] = set()

    # -- conexão com o driver -------------------------------------------------------------------
    def _connect(self) -> bool:
        if self.client is not None:
            return True
        from . import drivers

        if not drivers.vigembus_installed():
            self.error = "ViGEmBus não instalado (Ajustes > Drivers e programas)"
            return False
        try:
            dll = ctypes.WinDLL(str(_dll_path()))
        except OSError as exc:
            self.error = f"ViGEmClient.dll: {exc}"
            return False
        dll.vigem_alloc.restype = ctypes.c_void_p
        dll.vigem_free.argtypes = [ctypes.c_void_p]
        dll.vigem_connect.argtypes = [ctypes.c_void_p]
        dll.vigem_connect.restype = ctypes.c_uint
        dll.vigem_disconnect.argtypes = [ctypes.c_void_p]
        dll.vigem_target_x360_alloc.restype = ctypes.c_void_p
        dll.vigem_target_free.argtypes = [ctypes.c_void_p]
        dll.vigem_target_add.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        dll.vigem_target_add.restype = ctypes.c_uint
        dll.vigem_target_remove.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        dll.vigem_target_remove.restype = ctypes.c_uint
        dll.vigem_target_x360_update.argtypes = [ctypes.c_void_p, ctypes.c_void_p, XUSB_REPORT]
        dll.vigem_target_x360_update.restype = ctypes.c_uint
        dll.vigem_target_x360_get_user_index.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                         ctypes.POINTER(wintypes.ULONG)]
        dll.vigem_target_x360_get_user_index.restype = ctypes.c_uint
        dll.vigem_target_x360_register_notification.argtypes = [ctypes.c_void_p, ctypes.c_void_p, NOTIFY,
                                                                ctypes.c_void_p]
        dll.vigem_target_x360_register_notification.restype = ctypes.c_uint
        dll.vigem_target_x360_unregister_notification.argtypes = [ctypes.c_void_p]
        client = dll.vigem_alloc()
        if not client:
            self.error = "ViGEmClient sem memória"
            return False
        err = dll.vigem_connect(client)
        if err != 0x20000000:  # VIGEM_ERROR_NONE
            dll.vigem_free(client)
            self.error = f"não conectou ao ViGEmBus (0x{err:08X})"
            return False
        self.dll, self.client = dll, client
        self.error = ""
        return True

    def active(self, pad_id: str) -> bool:
        return pad_id in self._targets

    def slots(self) -> set[int]:
        """Slots do XInput ocupados pelos controles virtuais (o serviço não lê eles como controle real)."""
        with self._lock:
            return {t.slot for t in self._targets.values() if t.slot is not None}

    def pending(self) -> list[_Target]:
        """Virtuais criados há pouco cujo slot ainda não apareceu no XInput."""
        with self._lock:
            return [t for t in self._targets.values() if t.slot is None and time.monotonic() - t.created < 5.0]

    def assign(self, t: _Target, slot: int) -> None:
        with self._lock:
            t.slot = slot
        log.info("controle virtual de %s está no slot %d do XInput", t.pad_id, slot)

    def created_at(self, pad_id: str) -> float | None:
        t = self._targets.get(pad_id)
        return t.created if t is not None else None

    def count(self) -> int:
        return len(self._targets)

    def _add(self, pad_id: str, hide: list[str]) -> _Target | None:
        if pad_id in self._failed or not self._connect():
            return None
        dll = self.dll
        handle = dll.vigem_target_x360_alloc()
        err = dll.vigem_target_add(self.client, handle)
        if err != 0x20000000:
            dll.vigem_target_free(handle)
            self.error = f"não criou o controle virtual (0x{err:08X})"
            self._failed.add(pad_id)
            log.warning("controle virtual de %s: %s", pad_id, self.error)
            return None
        t = _Target(handle, pad_id, [])

        def notify(_client, _target, large, small, _led, _user):
            try:
                self.on_rumble(pad_id, large, small)
            except Exception:  # noqa: BLE001
                log.exception("repasse de vibração")

        t.callback = NOTIFY(notify)
        dll.vigem_target_x360_register_notification(self.client, handle, t.callback, None)
        idx = wintypes.ULONG(0)
        if dll.vigem_target_x360_get_user_index(self.client, handle, ctypes.byref(idx)) == 0x20000000:
            t.reported = int(idx.value)  # só uma pista: logo após criar o driver chega a responder o slot do real
        # esconde o controle real dos jogos (o Syntra continua vendo: está na lista de apps liberados)
        if hide and HIDHIDE_CLI.exists():
            hidhide_cli("--app-reg", sys.executable)
            hidden = _load_hidden()
            for inst in hide:
                ok, msg = hidhide_cli("--dev-hide", inst)
                if ok:
                    t.hidden.append(inst)
                    hidden.append(inst)
                else:
                    log.info("HidHide não escondeu %s: %s", inst, msg)
            _save_hidden(hidden)
            hidhide_cli("--cloak-on")
        log.info("controle virtual ligado para %s (slot %s, escondidos: %s)", pad_id, t.slot, t.hidden)
        return t

    def update(self, pad_id: str, state: gp.PadState, hide: list[str]) -> None:
        with self._lock:
            t = self._targets.get(pad_id)
            if t is None:
                t = self._add(pad_id, hide)
                if t is None:
                    return
                self._targets[pad_id] = t
            rep = gp.to_xusb(state)
            if rep == t.last:
                return
            t.last = rep
            r = XUSB_REPORT(*rep)
            self.dll.vigem_target_x360_update(self.client, t.handle, r)

    def remove(self, pad_id: str) -> None:
        with self._lock:
            self._failed.discard(pad_id)
            t = self._targets.pop(pad_id, None)
            if t is None or self.dll is None:
                return
            try:
                self.dll.vigem_target_x360_unregister_notification(t.handle)
                self.dll.vigem_target_remove(self.client, t.handle)
                self.dll.vigem_target_free(t.handle)
            except OSError as exc:
                log.warning("removendo controle virtual: %s", exc)
            if t.hidden:
                failed = _unhide(t.hidden)
                _save_hidden([x for x in _load_hidden() if x not in t.hidden or x in failed])
            log.info("controle virtual de %s removido", pad_id)

    def close(self) -> None:
        for pad_id in list(self._targets):
            self.remove(pad_id)
        restore_hidden()
        if self.dll is not None and self.client is not None:
            self.dll.vigem_disconnect(self.client)
            self.dll.vigem_free(self.client)
            self.client = None
