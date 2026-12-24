"""Otimização do PC (estilo Razer Cortex): limpeza de arquivos, memória RAM, teclas de aderência e modo jogo.

Sem Qt. As funções que mexem no Windows (RAM, atalhos de acessibilidade, lixeira) usam ctypes; a limpeza de
pastas recebe as pastas por parâmetro para poder ser testada fora do PC real.
"""
from __future__ import annotations

import ctypes
import logging
import os
import stat
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from .config import read_json, write_json

log = logging.getLogger(__name__)

# ------------------------------------------------------------------------------ limpeza de arquivos
TEMP_AGE = 24 * 3600.0  # só apaga temporários parados há mais de um dia (programas abertos usam arquivos novos)


@dataclass(frozen=True)
class Category:
    id: str
    title: str
    hint: str
    default: bool          # marcada de saída na tela de limpeza
    min_age: float = 0.0   # idade mínima (s) do arquivo para ser apagado
    pattern: str = "*"     # nome dos arquivos (só os que casam)


CATEGORIES: tuple[Category, ...] = (
    Category("temp", "Arquivos temporários", "Pasta Temp do seu usuário e do Windows.", True, TEMP_AGE),
    Category("crash", "Relatórios de erro e despejos de memória", "Travamentos antigos do Windows e dos programas.", True),
    Category("thumbs", "Miniaturas do Explorer", "O Windows recria sozinho conforme você abre as pastas.", True, 0.0,
             "*.db"),
    Category("updates", "Downloads do Windows Update", "Pacotes já instalados (SoftwareDistribution\\Download).", False),
    Category("shaders", "Cache de shaders", "Os jogos recriam no próximo início (pode dar engasgos uma vez).", False),
    Category("browsers", "Cache dos navegadores", "Chrome, Edge, Brave e Firefox: as páginas voltam a carregar do zero.",
             False),
    Category("recycle", "Lixeira", "Esvazia a lixeira do Windows de uma vez.", False),
)
CATEGORY_IDS = tuple(c.id for c in CATEGORIES)
GAME_CATEGORIES = ("temp", "crash")  # o que o modo jogo limpa ao abrir um jogo (seguro e sem custo no jogo)


def _env(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def category_roots(cat_id: str) -> list[Path]:
    """Pastas de cada categoria neste PC (as que não existem são ignoradas depois)."""
    local, windir = _env("LOCALAPPDATA"), _env("SystemRoot") or Path("C:/Windows")
    roots: list[Path | None] = []
    if cat_id == "temp":
        roots = [_env("TEMP"), windir / "Temp"]
    elif cat_id == "crash":
        roots = [local / "CrashDumps" if local else None, windir / "Minidump",
                 local / "Microsoft" / "Windows" / "WER" if local else None,
                 _env("ProgramData") / "Microsoft" / "Windows" / "WER" if _env("ProgramData") else None]
    elif cat_id == "thumbs":
        roots = [local / "Microsoft" / "Windows" / "Explorer" if local else None]
    elif cat_id == "updates":
        roots = [windir / "SoftwareDistribution" / "Download"]
    elif cat_id == "shaders":
        roots = [local / "D3DSCache" if local else None, local / "NVIDIA" / "DXCache" if local else None,
                 local / "NVIDIA" / "GLCache" if local else None, local / "AMD" / "DxCache" if local else None,
                 local / "AMD" / "GLCache" if local else None]
    elif cat_id == "browsers":
        if local:
            for base in ("Google/Chrome", "Microsoft/Edge", "BraveSoftware/Brave-Browser"):
                data = local / base / "User Data"
                if data.is_dir():
                    for profile in data.iterdir():
                        for sub in ("Cache", "Code Cache", "GPUCache"):
                            roots.append(profile / sub)
        if local and (local / "Mozilla" / "Firefox" / "Profiles").is_dir():
            roots += [p / "cache2" for p in (local / "Mozilla" / "Firefox" / "Profiles").iterdir()]
    return [r for r in roots if r is not None]


@dataclass
class CleanItem:
    cat: str
    files: int = 0
    bytes: int = 0
    errors: int = 0


@dataclass
class CleanReport:
    items: dict[str, CleanItem] = field(default_factory=dict)

    @property
    def bytes(self) -> int:
        return sum(i.bytes for i in self.items.values())

    @property
    def files(self) -> int:
        return sum(i.files for i in self.items.values())


def _is_link(path) -> bool:
    """Link simbólico ou junção NTFS: aponta para fora da pasta, nunca é percorrido (na dúvida, também não)."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT


def _walk_files(root: Path, pattern: str, dirs: list[str] | None = None):
    """Arquivos de ``root`` (sem seguir links nem junções). Rende (caminho, tamanho, idade a partir de).

    A data é a mais nova entre alteração e criação (no Windows): o que um instalador acabou de extrair guarda a
    data de alteração original. ``dirs`` recebe as subpastas visitadas (pai sempre antes do filho).
    """
    if _is_link(root):
        return
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if _is_link(e.path):
                        continue
                    if dirs is not None:
                        dirs.append(e.path)
                    stack.append(Path(e.path))
                elif pattern == "*" or Path(e.name).match(pattern):
                    st = e.stat(follow_symlinks=False)
                    yield Path(e.path), st.st_size, max(st.st_mtime, st.st_ctime)
            except OSError:
                continue


def _held(path: str) -> bool:
    """Algum programa está com o arquivo aberto? (pede o arquivo só para si e solta na hora; não muda nada)."""
    if sys.platform != "win32":
        return False
    kernel = _win()[0]
    handle = kernel.CreateFileW(path, 0x10000, 0, None, 3, 0x02200000, None)  # DELETE, sem compartilhar
    if handle in (None, ctypes.c_void_p(-1).value):
        return ctypes.get_last_error() not in (2, 3)  # sumiu nesse meio-tempo: não está em uso
    kernel.CloseHandle(handle)
    return False


def _old_files(root: Path, cat: Category, now: float, dirs: list[str] | None = None):
    """Arquivos que podem ser apagados. Rende (caminho, tamanho).

    Categoria com idade mínima (temporários): cada subpasta da raiz vale como um todo. Se um arquivo dela é novo ou
    está aberto, um programa ainda trabalha ali e a pasta inteira fica (ex.: ``_MEI…`` dos programas em Python).
    """
    def old(at: float) -> bool:
        return max(0.0, now - at) >= cat.min_age  # data um pouco à frente do relógio = idade 0

    if not cat.min_age:
        yield from ((p, size) for p, size, at in _walk_files(root, cat.pattern, dirs) if old(at))
        return
    if _is_link(root):
        return
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                if _is_link(e.path):
                    continue
                inner: list[str] = []
                files = list(_walk_files(Path(e.path), cat.pattern, inner))
                st = e.stat(follow_symlinks=False)
                if not files and not old(max(st.st_mtime, st.st_ctime)):
                    continue  # pasta vazia recém-criada
                if not all(old(at) for _p, _s, at in files):
                    continue
                if any(_held(str(p)) for p, _s, _at in files):
                    continue
                if dirs is not None:
                    dirs += [e.path, *inner]
                yield from ((p, size) for p, size, _at in files)
            elif not e.is_symlink() and (cat.pattern == "*" or Path(e.name).match(cat.pattern)):
                st = e.stat(follow_symlinks=False)
                if old(max(st.st_mtime, st.st_ctime)):
                    yield Path(e.path), st.st_size
        except OSError:
            continue


def recycle_bin_info() -> tuple[int, int]:
    """(bytes, itens) da lixeira."""
    if sys.platform != "win32":
        return 0, 0

    class _Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]

    info = _Info()
    info.cbSize = ctypes.sizeof(info)
    try:
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except (OSError, AttributeError):
        pass
    return 0, 0


def empty_recycle_bin() -> bool:
    if sys.platform != "win32":
        return False
    try:  # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4) == 0
    except (OSError, AttributeError):
        return False


def scan(cat_ids=CATEGORY_IDS, roots_of: Callable[[str], list[Path]] = category_roots, now: float | None = None) -> CleanReport:
    """Quanto cada categoria ocupa agora (não apaga nada)."""
    now = time.time() if now is None else now
    rep = CleanReport()
    by_id = {c.id: c for c in CATEGORIES}
    for cid in cat_ids:
        cat = by_id.get(cid)
        if cat is None:
            continue
        item = rep.items.setdefault(cid, CleanItem(cid))
        if cid == "recycle":
            item.bytes, item.files = recycle_bin_info()
            continue
        for root in roots_of(cid):
            for _path, size in _old_files(root, cat, now):
                item.files += 1
                item.bytes += size
    return rep


def clean(cat_ids, roots_of: Callable[[str], list[Path]] = category_roots, now: float | None = None) -> CleanReport:
    """Apaga o que dá (arquivo em uso é ignorado) e devolve quanto foi liberado."""
    now = time.time() if now is None else now
    rep = CleanReport()
    by_id = {c.id: c for c in CATEGORIES}
    for cid in cat_ids:
        cat = by_id.get(cid)
        if cat is None:
            continue
        item = rep.items.setdefault(cid, CleanItem(cid))
        if cid == "recycle":
            size, count = recycle_bin_info()
            if count and empty_recycle_bin():
                item.bytes, item.files = size, count
            continue
        for root in roots_of(cid):
            if not root.is_dir():
                continue
            folders: list[str] = []
            for path, size in _old_files(root, cat, now, folders):
                try:
                    path.unlink()
                    item.files += 1
                    item.bytes += size
                except OSError:
                    item.errors += 1
            for folder in reversed(folders):  # pastas que ficaram vazias (as de dentro primeiro)
                try:
                    os.rmdir(folder)
                except OSError:
                    pass
    return rep


# ------------------------------------------------------------------------------------ memória RAM
class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memory_status() -> tuple[int, int]:
    """(total, disponível) da memória física, em bytes."""
    if sys.platform != "win32":
        return 0, 0
    st = _MemStatus()
    st.dwLength = ctypes.sizeof(st)
    try:
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
    except (OSError, AttributeError):
        return 0, 0
    return int(st.ullTotalPhys), int(st.ullAvailPhys)


class _Luid(ctypes.Structure):
    _fields_ = [("Low", wintypes.DWORD), ("High", wintypes.LONG)]


class _LuidAttr(ctypes.Structure):
    _fields_ = [("Luid", _Luid), ("Attributes", wintypes.DWORD)]


class _Privileges(ctypes.Structure):
    _fields_ = [("Count", wintypes.DWORD), ("Privileges", _LuidAttr * 1)]


_dlls: dict = {}


def _win():
    """kernel32/psapi/advapi32 próprios (com tipos dos argumentos: sem isso o handle de 64 bits estoura)."""
    if not _dlls:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        a = ctypes.WinDLL("advapi32", use_last_error=True)
        H, D, B = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        k.GetCurrentProcess.restype = H
        k.OpenProcess.argtypes, k.OpenProcess.restype = [D, B, D], H
        k.CloseHandle.argtypes = [H]
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, D, D, ctypes.c_void_p, D, D, H]
        k.CreateFileW.restype = H
        k.QueryFullProcessImageNameW.argtypes = [H, D, wintypes.LPWSTR, ctypes.POINTER(D)]
        k.K32EmptyWorkingSet.argtypes = [H]
        k.K32EnumProcesses.argtypes = [ctypes.POINTER(D), D, ctypes.POINTER(D)]
        a.OpenProcessToken.argtypes = [H, D, ctypes.POINTER(H)]
        a.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_Luid)]
        a.AdjustTokenPrivileges.argtypes = [H, B, ctypes.POINTER(_Privileges), D, ctypes.c_void_p, ctypes.c_void_p]
        _dlls.update(k=k, a=a)
    return _dlls["k"], _dlls["a"]


def _enable_privilege(name: str) -> bool:
    kernel, adv = _win()
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 0x20 | 0x8, ctypes.byref(token)):  # ADJUST | QUERY
        return False
    try:
        luid = _Luid()
        if not adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = _Privileges(1, (_LuidAttr(luid, 0x2),))  # SE_PRIVILEGE_ENABLED
        adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
        return ctypes.get_last_error() == 0
    finally:
        kernel.CloseHandle(token)


def _process_ids() -> list[int]:
    arr = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not _win()[0].K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    return [int(arr[i]) for i in range(needed.value // ctypes.sizeof(wintypes.DWORD))]


@dataclass
class RamReport:
    freed: int = 0          # bytes que voltaram a ficar disponíveis
    processes: int = 0      # processos que devolveram memória
    purged_cache: bool = False


KEEP_PROCESSES = {"dwm.exe", "csrss.exe", "winlogon.exe", "audiodg.exe", "explorer.exe", "system", "registry"}


def _image_name(handle) -> str:
    buf = ctypes.create_unicode_buffer(520)
    size = wintypes.DWORD(len(buf))
    if _win()[0].QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
        return os.path.basename(buf.value).lower()
    return ""


def free_ram(exclude_names: set[str] | None = None) -> RamReport:
    """Devolve ao Windows a memória parada dos outros programas e esvazia a lista de espera (cache de arquivos).

    Não mexe no jogo (``exclude_names``, executáveis em minúsculas) nem no desktop do Windows: tirar a memória
    deles só os faria travar ao recarregar.
    """
    rep = RamReport()
    if sys.platform != "win32":
        return rep
    skip_names = {n.lower() for n in (exclude_names or ())} | KEEP_PROCESSES
    skip = {os.getpid(), 0, 4}
    _total, before = memory_status()
    kernel = _win()[0]
    for pid in _process_ids():
        if pid in skip:
            continue
        h = kernel.OpenProcess(0x0100 | 0x0400, False, pid)  # SET_QUOTA | QUERY_INFORMATION
        if not h:
            continue
        try:
            if _image_name(h) in skip_names:
                continue
            if kernel.K32EmptyWorkingSet(h):
                rep.processes += 1
        finally:
            kernel.CloseHandle(h)
    try:
        if _enable_privilege("SeProfileSingleProcessPrivilege"):
            command = ctypes.c_int(4)  # MemoryPurgeStandbyList
            rep.purged_cache = ctypes.windll.ntdll.NtSetSystemInformation(80, ctypes.byref(command), 4) == 0
    except Exception:  # noqa: BLE001
        log.debug("não esvaziou a lista de espera", exc_info=True)
    time.sleep(0.3)
    _total, after = memory_status()
    rep.freed = max(0, after - before)
    return rep


# -------------------------------------------------------------------- teclas de aderência e afins
HOTKEY_ACTIVE = 0x4  # SKF/FKF/TKF_HOTKEYACTIVE: o atalho (Shift 5x, Shift direito 8 s, Num Lock 5 s) abre o aviso
ACCESS_KINDS = {
    "sticky": ("Teclas de Aderência", "Shift apertado 5 vezes seguidas abre o aviso do Windows.", 0x3A, 0x3B),
    "filter": ("Teclas de Filtro", "Shift direito segurado por 8 segundos.", 0x32, 0x33),
    "toggle": ("Teclas de Alternância", "Num Lock segurado por 5 segundos.", 0x34, 0x35),
}


def with_hotkey(flags: int, enabled: bool) -> int:
    return (flags | HOTKEY_ACTIVE) if enabled else (flags & ~HOTKEY_ACTIVE)


class _Access(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD)]


class _Filter(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwFlags", wintypes.DWORD), ("iWaitMSec", wintypes.DWORD),
                ("iDelayMSec", wintypes.DWORD), ("iRepeatMSec", wintypes.DWORD), ("iBounceMSec", wintypes.DWORD)]


def _access_struct(kind: str):
    return _Filter() if kind == "filter" else _Access()


def hotkey_enabled(kind: str) -> bool | None:
    """O atalho do Windows está ligado? ``None`` fora do Windows ou se a leitura falhar."""
    if sys.platform != "win32" or kind not in ACCESS_KINDS:
        return None
    st = _access_struct(kind)
    st.cbSize = ctypes.sizeof(st)
    try:
        if not ctypes.windll.user32.SystemParametersInfoW(ACCESS_KINDS[kind][2], st.cbSize, ctypes.byref(st), 0):
            return None
    except (OSError, AttributeError):
        return None
    return bool(st.dwFlags & HOTKEY_ACTIVE)


def set_hotkey(kind: str, enabled: bool) -> bool:
    """Liga ou desliga só o atalho (o recurso em si continua como estava) e grava no perfil do usuário."""
    if sys.platform != "win32" or kind not in ACCESS_KINDS:
        return False
    st = _access_struct(kind)
    st.cbSize = ctypes.sizeof(st)
    user32 = ctypes.windll.user32
    try:
        if not user32.SystemParametersInfoW(ACCESS_KINDS[kind][2], st.cbSize, ctypes.byref(st), 0):
            return False
        st.dwFlags = with_hotkey(st.dwFlags, enabled)
        return bool(user32.SystemParametersInfoW(ACCESS_KINDS[kind][3], st.cbSize, ctypes.byref(st), 0x1 | 0x2))
    except (OSError, AttributeError):
        return False


# ---------------------------------------------------------------------------------------- modo jogo
@dataclass
class BoostReport:
    game: str = ""
    ram: RamReport | None = None
    files: CleanReport | None = None
    hotkeys_off: bool = False
    seconds: float = 0.0


DEFAULTS = {"game_mode": False, "game_ram": True, "game_files": True, "game_hotkeys": False, "game_overlay": True,
            "clean": [c.id for c in CATEGORIES if c.default]}


def settings(raw: dict | None) -> dict:
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (raw or {}).items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
    out["clean"] = [c for c in out["clean"] if c in CATEGORY_IDS]
    return out


def format_bytes(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else (f"{value:.1f}".replace(".", ",") + f" {unit}")
        value /= 1024
    return f"{n} B"


class GameBooster:
    """Quando um jogo abre: limpa a RAM e os temporários (e desliga as teclas de aderência até o jogo fechar).

    ``tick`` é chamado a cada segundo com os ids dos jogos abertos. O trabalho roda numa thread; ``on_start`` e
    ``on_done`` são chamados dela (quem recebe repassa para a interface).
    """

    def __init__(self, get_cfg: Callable[[], dict], on_start: Callable[[str], None], on_done: Callable[[BoostReport], None],
                 name_of: Callable[[str], str] = lambda gid: gid,
                 exclude: Callable[[], set[str]] = lambda: set(), state_path: Path | None = None) -> None:
        self._get_cfg = get_cfg
        self._on_start = on_start
        self._on_done = on_done
        self._name_of = name_of
        self._exclude = exclude
        self._seen: set[str] | None = None
        self._busy = False
        self._restore: dict[str, bool] = {}
        self._state_path = state_path  # o que ligar de volta, para o caso de o app cair com o jogo aberto
        self.last: BoostReport | None = None

    def tick(self, running: set[str]) -> None:
        if self._seen is None:  # o app abriu com um jogo já rodando: não limpa no meio da partida
            self._seen = set(running)
            return
        new = running - self._seen
        self._seen = set(running)
        cfg = settings(self._get_cfg())
        if not running and self._restore:
            self.restore_hotkeys()
        if new and cfg["game_mode"]:
            self.start(self._name_of(sorted(new)[0]), cfg)

    def start(self, name: str = "", cfg: dict | None = None) -> bool:
        """Roda a otimização numa thread (também usada pelo botão "Otimizar agora"). Falso se já há uma rodando."""
        if self._busy:
            return False
        self._busy = True
        threading.Thread(target=self._run, args=(name, cfg or settings(self._get_cfg())), name="modo-jogo",
                         daemon=True).start()
        return True

    def recover(self) -> None:
        """Na abertura do app: liga de volta os atalhos que ficaram desligados numa sessão que caiu."""
        if self._state_path is None:
            return
        saved = (read_json(self._state_path) or {}).get("restore")
        if isinstance(saved, dict):
            self._restore.update({k: bool(v) for k, v in saved.items() if k in ACCESS_KINDS})
        self.restore_hotkeys()

    def restore_hotkeys(self) -> None:
        if not self._restore:
            return
        for kind, was in list(self._restore.items()):
            if set_hotkey(kind, was):
                del self._restore[kind]
        self._persist()

    def _persist(self) -> None:
        if self._state_path is None:
            return
        try:
            if self._restore:
                write_json(self._state_path, {"restore": self._restore})
            else:
                self._state_path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("não salvou o estado das teclas: %s", exc)

    def _run(self, name: str, cfg: dict) -> None:
        t0 = time.monotonic()
        rep = BoostReport(game=name)
        try:
            try:
                self._on_start(rep.game)
            except RuntimeError:
                pass
            if cfg["game_files"]:
                rep.files = clean(GAME_CATEGORIES)
            if cfg["game_ram"]:
                rep.ram = free_ram(self._exclude())
            if cfg["game_hotkeys"]:
                for kind in ACCESS_KINDS:
                    now = hotkey_enabled(kind)
                    if now:
                        self._restore.setdefault(kind, True)
                        self._persist()  # anota antes de desligar
                        rep.hotkeys_off = set_hotkey(kind, False) or rep.hotkeys_off
            time.sleep(max(0.0, 1.2 - (time.monotonic() - t0)))  # dá tempo de ler o "Otimizando…"
        except Exception:  # noqa: BLE001
            log.exception("modo jogo")
        finally:
            rep.seconds = time.monotonic() - t0
            self.last = rep
            self._busy = False
            try:
                self._on_done(rep)
            except RuntimeError:  # a janela já foi fechada
                pass
