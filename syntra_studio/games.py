"""Integração com jogos: a luz reage ao que acontece na partida.

Quatro caminhos, todos usando only APIs oficiais ou dados que o próprio jogo
publica. Nada de ler memória nem injetar DLL (é o que faz anti-cheat banir).

Além disso, cada jogo tem as suas ações (``game_actions``): as teclas marcadas por cor e um efeito ao apertar.

* ``gsi``    — Game State Integration da Valve (CS2, Dota 2). O jogo manda
               JSON por HTTP para a gente depois que um ``.cfg`` é instalado
               na pasta dele.
* ``riot``   — Live Client Data API do League of Legends, em 127.0.0.1:2999.
* ``chroma`` — emulação do servidor REST do Razer Chroma. Centenas de jogos
               já mandam a iluminação para lá; aqui ela é redirecionada para
               todos os dispositivos, não só os Razer.
* ``forza``  — telemetria "Data Out" do Forza Horizon (UDP): giros, marcha e freio.
* ``rlstats``— Stats API oficial do Rocket League (TCP local): time, turbo, gols.
* ``process``— só reconhece o jogo aberto e troca o perfil.
"""

from __future__ import annotations

import ctypes
import dataclasses
import functools
import json
import re
import logging
import math
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import game_actions, game_fx, screen_fx
from .color import BLACK, RGB

log = logging.getLogger(__name__)

GSI_PORT = 3301
CHROMA_PORT = 54235
RIOT_URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"
FORZA_PORT = 5607
RL_PORT = 49123
STALE_AFTER = 15.0  # sem notícia do jogo por tanto tempo: estado descartado


@dataclass(frozen=True)
class GameInfo:
    id: str
    name: str
    kind: str                     # gsi | riot | forza | rlstats | chroma | process
    processes: tuple[str, ...]
    note: str
    install_hint: str = ""


GAMES: list[GameInfo] = [
    GameInfo("cs2", "Counter-Strike 2", "gsi", ("cs2.exe",),
             "Bomba, flash, fogo, vida, abates, headshot, tiros e recarga mudam a luz.",
             "Instala um arquivo de configuração na pasta do CS2. O jogo precisa ser reiniciado."),
    GameInfo("dota2", "Dota 2", "gsi", ("dota2.exe",),
             "Vida, mana, abates e quais habilidades e a ultimate estão prontas.",
             "Instala um arquivo de configuração na pasta do Dota 2. O jogo precisa ser reiniciado."),
    GameInfo("lol", "League of Legends", "riot", ("League of Legends.exe",),
             "Vida, mana, abates, dragão, barão, ace e o tempo para voltar, pela API oficial da Riot.",
             "Não instala nada: o jogo já publica esses dados enquanto a partida roda."),
]

CHROMA_NOTE = "Usa a iluminação que o jogo manda para o Razer Chroma, quando ele manda pela rede local."
CHROMA_HINT = ("Não instala nada. Mesmo sem receber luz do jogo, as teclas destacadas funcionam "
               "quando o jogo abre.")
for _id, _name, _procs in (
    ("overwatch", "Overwatch 2", ("overwatch.exe",)),
    ("diablo4", "Diablo IV", ("diablo iv.exe",)),
    ("apex", "Apex Legends", ("r5apex.exe", "r5apex_dx12.exe")),
    ("fortnite", "Fortnite", ("fortniteclient-win64-shipping.exe",)),
    ("cod", "Call of Duty", ("cod.exe", "cod24-cod.exe")),
    ("r6", "Rainbow Six Siege", ("rainbowsix.exe", "rainbowsix_vulkan.exe")),
    ("cyberpunk", "Cyberpunk 2077", ("cyberpunk2077.exe",)),
):
    GAMES.append(GameInfo(_id, _name, "chroma", _procs, CHROMA_NOTE, CHROMA_HINT))
# Jogos sem dados de partida nem Chroma: o app só reconhece que estão abertos
PROCESS_NOTE = "As teclas do jogo ficam coloridas e cada ação sua tem um efeito."
PROCESS_HINT = "Não instala nada. O jogo não publica dados da partida, então a luz não reage ao que acontece nele."
GAMES.append(GameInfo("tlou1", "The Last of Us Part I", "process", ("tlou-i.exe", "tlou-i-l.exe"),
                      PROCESS_NOTE, PROCESS_HINT))
GAMES.append(GameInfo("tlou2", "The Last of Us Part II", "process", ("tlou-ii.exe", "tlou-ii-l.exe"),
                      PROCESS_NOTE, PROCESS_HINT))
# Mais jogos populares: reconhecidos pelo processo, cada um com a sua luz animada (game_fx.THEMES)
THEME_NOTE = "Tema do jogo, teclas coloridas por ação e um efeito para cada uma que você apertar."
for _id, _name, _procs in (
    ("valorant", "VALORANT", ("valorant-win64-shipping.exe",)),
    ("gta5", "GTA V", ("gta5.exe", "gta5_enhanced.exe")),
    ("minecraft", "Minecraft", ("minecraft.windows.exe",)),
    ("eldenring", "Elden Ring", ("eldenring.exe",)),
    ("pubg", "PUBG: Battlegrounds", ("tslgame.exe",)),
    ("bg3", "Baldur's Gate 3", ("bg3.exe", "bg3_dx11.exe")),
    ("rdr2", "Red Dead Redemption 2", ("rdr2.exe",)),
    ("marvelrivals", "Marvel Rivals", ("marvel-win64-shipping.exe",)),
    ("eafc", "EA SPORTS FC", ("fc25.exe", "fc26.exe")),
    ("helldivers2", "HELLDIVERS 2", ("helldivers2.exe",)),
    ("witcher3", "The Witcher 3", ("witcher3.exe",)),
    ("roblox", "Roblox", ("robloxplayerbeta.exe",)),
    ("genshin", "Genshin Impact", ("genshinimpact.exe",)),
    ("poe2", "Path of Exile 2", ("pathofexile_x64steam.exe", "pathofexile_x64.exe", "pathofexilesteam.exe")),
    ("dbd", "Dead by Daylight", ("deadbydaylight-win64-shipping.exe",)),
    ("rust", "Rust", ("rustclient.exe",)),
):
    GAMES.append(GameInfo(_id, _name, "process", _procs, THEME_NOTE, PROCESS_HINT))
GAMES.append(GameInfo("rocketleague", "Rocket League", "rlstats", ("rocketleague.exe",),
                      "Gols, defesas, demolições, contagem e o turbo, pela Stats API oficial.",
                      "Ativa a Stats API no arquivo do jogo. O jogo precisa ser reiniciado."))
GAMES.append(GameInfo("forza5", "Forza Horizon 5", "forza", ("forzahorizon5.exe",),
                      "Conta-giros, troca de marcha, freio e freio de mão do seu carro.",
                      f"No jogo: Configurações > HUD e jogabilidade > Data Out: Ligado, IP 127.0.0.1, porta {FORZA_PORT}."))
GAMES.append(GameInfo("chroma", "Outros jogos com Razer Chroma", "chroma", (),
                      "Qualquer outro jogo que mande luz para o Chroma pela rede local.",
                      "Não instala nada. O Razer Synapse precisa estar fechado (ele usa a mesma porta)."))
GAMES_BY_ID = {g.id: g for g in GAMES}


# ------------------------------------------------------------------ processos
class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260)]


@functools.lru_cache(maxsize=1)
def _kernel():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32First.argtypes = k.Process32Next.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.K32EnumProcesses.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k.K32EnumProcesses.restype = wintypes.BOOL
    return k


FULL_SCAN_S = 30.0  # releitura completa mesmo sem mudança (número de processo reaproveitado)
_last_scan: tuple[bytes, float, set[str]] = (b"", 0.0, set())


def _process_ids() -> bytes:
    """Os números dos processos abertos: 0,03 ms, contra 5 ms da lista com os nomes."""
    ids, used = (wintypes.DWORD * 8192)(), wintypes.DWORD()
    if not _kernel().K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(used)):
        return b""
    return ctypes.string_at(ids, used.value)


def scan_processes() -> set[str]:
    """Nomes dos processos abertos agora. Pode levar vários segundos com o sistema ocupado: só em thread de fundo.

    A lista completa só é lida quando algum programa abriu ou fechou desde a última vez.
    """
    global _last_scan
    if sys.platform != "win32":
        return set()
    ids, now = _process_ids(), time.monotonic()
    before, at, names = _last_scan
    if ids and ids == before and names and now - at < FULL_SCAN_S:
        return set(names)
    names = _scan_names()
    _last_scan = (ids, now, names)
    return set(names)


def _scan_names() -> set[str]:
    k = _kernel()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return set()
    out: set[str] = set()
    try:
        e = _ProcessEntry()
        e.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = k.Process32First(snap, ctypes.byref(e))
        while ok:
            out.add(e.szExeFile.decode("latin-1", "ignore").lower())
            ok = k.Process32Next(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def process_name(pid: int) -> str:
    """Nome do executável pelo número, na lista do sistema (vale quando o jogo não deixa abrir o processo)."""
    if sys.platform != "win32":
        return ""
    k = _kernel()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return ""
    try:
        e = _ProcessEntry()
        e.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = k.Process32First(snap, ctypes.byref(e))
        while ok:
            if e.th32ProcessID == pid:
                return e.szExeFile.decode("latin-1", "ignore").lower()
            ok = k.Process32Next(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return ""


_proc_lock = threading.Lock()
_proc_cache: dict = {"procs": set(), "at": 0.0, "busy": False}
_proc_first = threading.Event()


_proc_wake = threading.Event()
_proc_thread: threading.Thread | None = None


def _process_loop() -> None:
    while True:
        _proc_wake.wait()
        _proc_wake.clear()
        _refresh_processes()


def _refresh_processes() -> None:
    try:
        procs = scan_processes()
    except Exception as exc:  # pragma: no cover - API do Windows
        log.debug("não foi possível listar processos: %s", exc)
        procs = None
    with _proc_lock:
        if procs is not None:
            _proc_cache["procs"] = procs
            _proc_cache["at"] = time.monotonic()
        _proc_cache["busy"] = False
    _proc_first.set()


def running_processes(max_age: float = 2.0) -> set[str]:
    """Nomes dos executáveis rodando agora, em minúsculas, **sem nunca travar quem chama**.

    A lista do Windows chega a levar segundos com o PC ocupado, e isso na thread da interface congelava a
    janela. Aqui devolve-se a última lida (no máximo ``max_age`` s atrás) e uma leitura nova corre em segundo plano.
    """
    if sys.platform != "win32":
        return set()
    global _proc_thread
    with _proc_lock:
        stale = time.monotonic() - _proc_cache["at"] > max_age
        start = stale and not _proc_cache["busy"]
        if start:
            _proc_cache["busy"] = True
        procs = set(_proc_cache["procs"])
    if start:
        if _proc_thread is None or not _proc_thread.is_alive():
            _proc_thread = threading.Thread(target=_process_loop, name="processos", daemon=True)
            _proc_thread.start()
        _proc_wake.set()
    if not _proc_first.is_set() and not _proc_cache.get("waited"):
        _proc_cache["waited"] = True  # só a primeira chamada espera (um instante); depois, nunca
        _proc_first.wait(0.25)
        with _proc_lock:
            procs = set(_proc_cache["procs"])
    return procs


# ----------------------------------------------------------- pastas da Steam
def steam_libraries() -> list[Path]:
    """Pastas ``steamapps`` de todas as bibliotecas da Steam."""
    if sys.platform != "win32":
        return []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            root = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return []
    libs = [root / "steamapps"]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        try:
            for line in vdf.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split('"')
                if len(parts) >= 4 and parts[1] == "path":
                    p = Path(parts[3].replace("\\\\", "\\")) / "steamapps"
                    if p not in libs:
                        libs.append(p)
        except OSError:
            pass
    return [p for p in libs if p.is_dir()]


# id do jogo -> app da Steam (capa e detecção de instalação)
STEAM_APPS = {"cs2": 730, "dota2": 570, "apex": 1172470, "r6": 359550, "cyberpunk": 1091500,
              "diablo4": 2344520, "overwatch": 2357570, "cod": 1938090, "tlou1": 1888930, "tlou2": 2531310,
              "gta5": 271590, "eldenring": 1245620, "rocketleague": 252950, "pubg": 578080, "bg3": 1086940,
              "rdr2": 1174180, "marvelrivals": 2767030, "eafc": 2669320, "helldivers2": 553850, "witcher3": 292030,
              "forza5": 1551360, "poe2": 2694490, "dbd": 381210, "rust": 252490}


# Nome com que cada jogo aparece no "Adicionar ou remover programas" / Epic, quando difere do nome do card
INSTALL_PATTERNS = {
    "cs2": r"counter-strike 2", "cod": r"call of duty", "tlou1": r"the last of us part i\b(?! ?i)",
    "tlou2": r"the last of us part ii", "gta5": r"grand theft auto v|gta v", "pubg": r"pubg",
    "eafc": r"ea sports fc|fc 2[4-9]", "roblox": r"roblox", "minecraft": r"minecraft",
    "witcher3": r"witcher 3", "forza5": r"forza horizon 5", "poe2": r"path of exile 2", "dbd": r"dead by daylight",
    "overwatch": r"overwatch", "fortnite": r"fortnite", "valorant": r"valorant", "lol": r"league of legends",
    "diablo4": r"diablo iv", "bg3": r"baldur'?s gate 3", "rdr2": r"red dead redemption 2", "r6": r"rainbow six",
}
# Apps da Microsoft Store (pasta em %LOCALAPPDATA%\Packages) e outras pastas que só existem com o jogo instalado
INSTALL_DIRS = {
    "minecraft": ("%LOCALAPPDATA%/Packages/Microsoft.MinecraftUWP_8wekyb3d8bbwe",),
    "roblox": ("%LOCALAPPDATA%/Roblox/Versions",),
    "lol": ("C:/ProgramData/Riot Games/Metadata/league_of_legends.live",),
    "valorant": ("C:/ProgramData/Riot Games/Metadata/valorant.live",),
}


def _norm(text: str) -> str:
    text = re.sub(r"[™®©:]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _installed_names() -> list[str]:
    """Nomes dos programas instalados (registro do Windows) e dos jogos da Epic."""
    names: list[str] = []
    if sys.platform != "win32":
        return names
    import winreg

    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                       (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            with winreg.OpenKey(hive, path) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            names.append(str(winreg.QueryValueEx(k, "DisplayName")[0]))
                    except OSError:
                        continue
        except OSError:
            continue
    epic = Path("C:/ProgramData/Epic/EpicGamesLauncher/Data/Manifests")
    for item in epic.glob("*.item") if epic.is_dir() else []:
        try:
            names.append(str(json.loads(item.read_text(encoding="utf-8", errors="ignore")).get("DisplayName", "")))
        except (OSError, ValueError):
            continue
    return names


def installed_games() -> set[str]:
    """Jogos da lista instalados neste PC: Steam (manifesto do app), programas instalados, Epic e pastas."""
    import os

    found: set[str] = set()
    manifests = {f.name for lib in steam_libraries() for f in lib.glob("appmanifest_*.acf")}
    for gid, app in STEAM_APPS.items():
        if f"appmanifest_{app}.acf" in manifests:
            found.add(gid)
    names = [_norm(n) for n in _installed_names() if n]
    for g in GAMES:
        if g.id in found or g.id == "chroma":
            continue
        pat = re.compile(INSTALL_PATTERNS.get(g.id) or re.escape(_norm(g.name)))
        if any(pat.search(n) for n in names):
            found.add(g.id)
            continue
        if any(Path(os.path.expandvars(d)).is_dir() for d in INSTALL_DIRS.get(g.id, ())):
            found.add(g.id)
    return found


GSI_DIRS = {"cs2": ("Counter-Strike Global Offensive", "game/csgo/cfg"),
            "dota2": ("dota 2 beta", "game/dota/cfg")}


def gsi_cfg_path(game_id: str) -> Path | None:
    """Onde o ``.cfg`` do jogo deve ficar, se o jogo estiver instalado."""
    entry = GSI_DIRS.get(game_id)
    if entry is None:
        return None
    folder, rel = entry
    for lib in steam_libraries():
        base = lib / "common" / folder
        if base.is_dir():
            cfg = base.joinpath(*rel.split("/"))
            if cfg.is_dir():
                return cfg / "gamestate_integration_syntra.cfg"
    return None


def gsi_cfg_text(game_id: str = "cs2") -> str:
    extra = '    "abilities"          "1"\n    "items"              "1"\n' if game_id == "dota2" else ""
    return (
        '"Syntra Studio"\n'
        "{\n"
        f'  "uri"       "http://127.0.0.1:{GSI_PORT}"\n'
        '  "timeout"   "5.0"\n'
        '  "buffer"    "0.0"\n'
        '  "throttle"  "0.05"\n'
        '  "heartbeat" "5.0"\n'
        '  "data"\n'
        "  {\n"
        '    "provider"           "1"\n'
        '    "map"                "1"\n'
        '    "round"              "1"\n'
        '    "player_id"          "1"\n'
        '    "player_state"       "1"\n'
        '    "player_weapons"     "1"\n'
        '    "hero"               "1"\n'
        + extra +
        "  }\n"
        "}\n"
    )


def gsi_installed(game_id: str) -> bool:
    p = gsi_cfg_path(game_id)
    return p is not None and p.exists()


def install_gsi(game_id: str) -> tuple[bool, str]:
    """Escreve o ``.cfg`` na pasta do jogo. Devolve (deu certo, mensagem)."""
    p = gsi_cfg_path(game_id)
    if p is None:
        return False, "Jogo não encontrado na Steam. Instale o jogo primeiro."
    try:
        p.write_text(gsi_cfg_text(game_id), encoding="utf-8")
    except OSError as exc:
        return False, f"Não foi possível escrever em {p.parent}: {exc}"
    return True, "Pronto. Reinicie o jogo para ele começar a enviar os dados."


def refresh_gsi_cfgs() -> None:
    """Reescreve os .cfg já instalados quando o conteúdo muda numa versão nova do app."""
    for gid in GSI_DIRS:
        p = gsi_cfg_path(gid)
        try:
            if p is not None and p.exists() and p.read_text(encoding="utf-8") != gsi_cfg_text(gid):
                p.write_text(gsi_cfg_text(gid), encoding="utf-8")
                log.info("%s: configuração da integração atualizada", gid)
        except OSError as exc:
            log.warning("não foi possível atualizar o cfg de %s: %s", gid, exc)


def uninstall_gsi(game_id: str) -> tuple[bool, str]:
    p = gsi_cfg_path(game_id)
    if p is None or not p.exists():
        return True, "Nada instalado."
    try:
        p.unlink()
    except OSError as exc:
        return False, str(exc)
    return True, "Removido."


# ------------------------------------------------------------- Rocket League
def rl_config_dir() -> Path | None:
    """Pasta ``TAGame/Config`` do Rocket League (Steam ou Epic)."""
    for lib in steam_libraries():
        cfg = lib / "common" / "rocketleague" / "TAGame" / "Config"
        if cfg.is_dir():
            return cfg
    epic = Path("C:/ProgramData/Epic/EpicGamesLauncher/Data/Manifests")
    for item in epic.glob("*.item") if epic.is_dir() else []:
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        if "rocket league" in str(data.get("DisplayName", "")).lower():
            cfg = Path(str(data.get("InstallLocation", ""))) / "TAGame" / "Config"
            if cfg.is_dir():
                return cfg
    return None


def rl_ini_text(old: str) -> str:
    """O mesmo arquivo com a Stats API ligada (porta e 10 envios por segundo); o resto fica como estava."""
    section, want = "[TAGame.MatchStatsExporter_TA]", {"port": f"Port={RL_PORT}", "packetsendrate": "PacketSendRate=10"}
    out: list[str] = []
    inside = found = False

    def flush() -> None:
        out.extend(want.values())
        want.clear()

    for line in old.splitlines():
        s = line.strip()
        if s.startswith("["):
            if inside:
                flush()
            inside = s.lower() == section.lower()
            found = found or inside
        elif inside:
            name = s.split("=", 1)[0].strip().lower()
            if name in want:
                out.append(want.pop(name))
                continue
        out.append(line)
    if not found:
        out.append(section)
    if not found or inside:
        flush()
    return "\n".join(out) + "\n"


def install_rl() -> tuple[bool, str]:
    """Liga a Stats API no arquivo do jogo, guardando uma cópia do original."""
    cfg = rl_config_dir()
    if cfg is None:
        return False, "Rocket League não encontrado. Instale o jogo primeiro."
    path = cfg / "TAStatsAPI.ini"
    if not path.exists():
        path = cfg / "DefaultStatsAPI.ini"
    try:
        old = path.read_text(encoding="utf-8", errors="ignore") if path.exists() else ""
        new = rl_ini_text(old)
        if new != old:
            backup = path.with_suffix(".ini.syntra-backup")
            if old and not backup.exists():
                backup.write_text(old, encoding="utf-8")
            path.write_text(new, encoding="utf-8")
    except OSError as exc:
        return False, f"Não foi possível escrever em {cfg}: {exc}"
    return True, "Pronto. Reinicie o Rocket League para ele começar a enviar os dados."


class RocketLeague:
    """Lê as mensagens da Stats API: JSONs colados um no outro, que podem chegar partidos."""

    def __init__(self, player: str = "") -> None:
        self.player = player.strip().lower()
        self.buf = ""
        self.team = ""        # blue | orange, quando dá para saber qual é você
        self.boost: float | None = None
        self.alive = True
        self._decoder = json.JSONDecoder()

    def feed(self, chunk: str) -> list[tuple[str, dict]]:
        self.buf += chunk
        out = []
        while True:
            self.buf = self.buf.lstrip()
            if not self.buf:
                break
            try:
                msg, end = self._decoder.raw_decode(self.buf)
            except ValueError:
                if len(self.buf) > 1_000_000:  # lixo: descarta
                    self.buf = ""
                break
            self.buf = self.buf[end:]
            data = msg.get("Data") if isinstance(msg, dict) else None
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    continue
            if isinstance(data, dict):
                out.append((str(msg.get("Event") or ""), data))
        return out

    def _me(self, data: dict) -> dict | None:
        """Qual jogador é você: o alvo da câmera, o nome digitado ou o único que mostra o turbo."""
        players = [p for p in data.get("Players") or [] if isinstance(p, dict)]
        game = data.get("Game") or {}
        target = str((game.get("Target") or {}).get("Name") or "").lower()
        for name in (self.player, target):
            if name:
                for p in players:
                    if str(p.get("Name", "")).lower() == name:
                        return p
        with_boost = [p for p in players if "Boost" in p]
        return with_boost[0] if len(with_boost) == 1 else None

    def handle(self, event: str, data: dict) -> list[str]:
        """Atualiza o seu time e turbo; devolve os eventos de luz."""
        team = lambda v: {0: "blue", 1: "orange"}.get(v, "")  # noqa: E731
        if event == "UpdateState":
            me = self._me(data)
            if me is not None:
                self.team = team(me.get("TeamNum"))
                boost = me.get("Boost")
                self.boost = max(0.0, min(1.0, boost / 100)) if isinstance(boost, (int, float)) else None
                self.alive = not me.get("bDemolished")
            return []
        if event == "GoalScored":
            scored = team((data.get("Scorer") or {}).get("TeamNum"))
            return [f"goal_{scored}"] if scored else []
        if event == "StatfeedEvent":
            kind = str(data.get("EventName") or "").lower()
            return ["demo"] if "demolish" in kind else ["save"] if "save" in kind else []
        if event == "CountdownBegin":
            return ["countdown"]
        if event == "MatchEnded" and self.team:
            return ["win" if team(data.get("WinnerTeamNum")) == self.team else "lose"]
        if event in ("MatchCreated", "MatchDestroyed"):
            self.team, self.boost, self.alive = "", None, True
        return []

    def state(self) -> "GameState":
        return GameState(game="rocketleague", at=time.monotonic(), team=self.team, mana=self.boost, alive=self.alive)


def parse_forza(packet: bytes) -> "GameState | None":
    """Pacote "Data Out" do Forza Horizon (324 bytes, little-endian). ``None`` fora de uma corrida/direção."""
    if len(packet) != 324 or not struct.unpack_from("<i", packet, 0)[0]:
        return None
    top, idle, rpm = struct.unpack_from("<fff", packet, 8)
    if top <= idle:
        return None
    return GameState(game="forza5", at=time.monotonic(), rpm=max(0.0, min(1.0, (rpm - idle) / (top - idle))),
                     speed=struct.unpack_from("<f", packet, 256)[0] * 3.6, brake=packet[316] / 255,
                     handbrake=packet[318] > 0, gear=None if packet[319] == 11 else int(packet[319]))  # 11 = neutro


# ----------------------------------------------------------------- estado
@dataclass
class GameState:
    """O que sabemos do jogo agora. ``None`` em tudo = sem partida."""

    game: str = ""
    at: float = 0.0
    health: float | None = None       # 0..1
    armor: float | None = None        # 0..1
    mana: float | None = None         # 0..1
    team: str = ""                    # CT | T | radiant | dire | ""
    flashed: float = 0.0              # 0..1
    burning: float = 0.0              # 0..1
    smoked: float = 0.0               # 0..1
    bomb: str = ""                    # planted | defused | exploded | ""
    round_phase: str = ""             # freezetime | live | over
    win_team: str = ""                # CT | T quando o round acaba
    alive: bool = True
    grid: list[list[RGB]] | None = None  # quadro pronto (Chroma)
    kills: int | None = None
    level: int | None = None
    status: tuple[str, ...] = ()      # Dota 2: stunned, silenced, hexed...
    ready: dict[str, bool] = field(default_factory=dict)  # ação -> pronta (Dota/LoL)
    ammo: float | None = None         # CS2: pente, 0..1
    bangs: int = 0                    # CS2: flashbangs no inventário
    bang_in_hand: bool = False
    reloading: bool = False
    weapon: str = ""
    headshots: int | None = None
    rpm: float | None = None          # Forza: giros, 0..1
    gear: int | None = None           # 0 = ré
    speed: float = 0.0
    brake: float = 0.0
    handbrake: bool = False

    def stale(self, now: float) -> bool:
        return now - self.at > STALE_AFTER


def _f(v, hi: float) -> float | None:
    try:
        return max(0.0, min(1.0, float(v) / hi)) if v is not None else None
    except (TypeError, ValueError):
        return None


def _int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def parse_gsi(data: dict) -> GameState | None:
    """Converte o JSON do CS2/Dota 2 no nosso estado."""
    provider = (data.get("provider") or {}).get("name", "")
    player = data.get("player") or {}
    hero = data.get("hero") or {}
    if hero:  # Dota 2
        st = GameState(game="dota2", at=time.monotonic())
        st.health = _f(hero.get("health_percent"), 100)
        st.mana = _f(hero.get("mana_percent"), 100)
        st.alive = bool(hero.get("alive", True))
        pl = data.get("player") or {}
        st.team = str(pl.get("team_name", ""))
        st.kills = _int(pl.get("kills"))
        st.level = _int(hero.get("level"))
        st.status = tuple(k for k in ("stunned", "silenced", "hexed", "magicimmune", "disarmed", "smoked")
                          if hero.get(k))
        st.ready = dota_ready(data.get("abilities") or {})
        return st
    state = player.get("state") or {}
    if not state:
        return None
    mine, shown = (data.get("provider") or {}).get("steamid"), player.get("steamid")
    if mine and shown and mine != shown:  # morto, assistindo outro jogador: os dados dele não são seus
        rnd = data.get("round") or {}
        return GameState(game="cs2", at=time.monotonic(), health=0.0, alive=False,
                         bomb=str(rnd.get("bomb") or ""), round_phase=str(rnd.get("phase") or ""),
                         win_team=str(rnd.get("win_team") or ""))
    st = GameState(game="cs2", at=time.monotonic())
    st.health = _f(state.get("health"), 100)
    st.armor = _f(state.get("armor"), 100)
    st.flashed = (_f(state.get("flashed"), 255) or 0.0)
    st.burning = (_f(state.get("burning"), 255) or 0.0)
    st.smoked = (_f(state.get("smoked"), 255) or 0.0)
    st.alive = (st.health or 0) > 0
    st.team = str(player.get("team") or "")
    st.kills = _int(state.get("round_kills"))
    st.headshots = _int(state.get("round_killhs"))
    for w in (player.get("weapons") or {}).values():
        if isinstance(w, dict) and w.get("name") == "weapon_flashbang":
            st.bangs += _int(w.get("ammo_reserve")) or 1
            st.bang_in_hand = st.bang_in_hand or w.get("state") == "active"
        if not isinstance(w, dict) or w.get("state") not in ("active", "reloading"):
            continue
        st.weapon = str(w.get("name") or "")
        st.reloading = w.get("state") == "reloading"
        clip, full = _int(w.get("ammo_clip")), _int(w.get("ammo_clip_max"))
        if clip is not None and full:
            st.ammo = max(0.0, min(1.0, clip / full))
    rnd = data.get("round") or {}
    st.bomb = str(rnd.get("bomb") or "")
    st.round_phase = str(rnd.get("phase") or "")
    st.win_team = str(rnd.get("win_team") or "")
    if "Dota" in provider:
        st.game = "dota2"
    return st


def dota_ready(abilities: dict) -> dict[str, bool]:
    """Habilidades do GSI do Dota -> ação (Q W E D F e a ultimate em R) -> pronta para usar."""
    out: dict[str, bool] = {}
    slots = iter(("q", "w", "e", "d", "f"))
    for i in range(12):
        ab = abilities.get(f"ability{i}")
        if not isinstance(ab, dict) or ab.get("passive"):
            continue
        name = str(ab.get("name") or "")
        if name.startswith(("generic_", "plus_", "seasonal_")) or name.endswith("_empty"):
            continue
        ready = bool(ab.get("can_cast")) and not ab.get("cooldown") and bool(ab.get("level"))
        if ab.get("ultimate"):
            out["ult"] = ready
        else:
            slot = next(slots, None)
            if slot:
                out[slot] = ready
    return out


def riot_events(data: dict, last_id: int | None, team: str) -> tuple[list[str], int]:
    """Eventos novos da partida de LoL que acendem a luz. ``last_id`` ``None`` = primeira leitura (nada repete)."""
    events = [e for e in ((data.get("events") or {}).get("Events") or []) if isinstance(e, dict)]
    top = max((int(e.get("EventID", 0)) for e in events), default=-1)
    if last_id is None or top < last_id:  # entrou no meio ou começou outra partida
        return [], top
    active = data.get("activePlayer") or {}
    names = {str(n).split("#")[0].lower() for n in (active.get("riotId"), active.get("riotIdGameName"),
                                                     active.get("summonerName")) if n}
    mine = lambda v: str(v or "").split("#")[0].lower() in names  # noqa: E731
    out = []
    for e in events:
        if int(e.get("EventID", 0)) <= last_id:
            continue
        name = e.get("EventName")
        if name == "Multikill" and mine(e.get("KillerName")):
            out.append("multikill")
        elif name == "Ace":
            out.append("ace" if e.get("AcingTeam") == team else "lose")
        elif name == "DragonKill":
            out.append("dragon")
        elif name == "BaronKill":
            out.append("baron")
        elif name == "GameEnd":
            out.append("win" if e.get("Result") == "Win" else "lose")
    return out, top


def parse_riot(data: dict) -> GameState | None:
    active = (data.get("activePlayer") or {})
    stats = active.get("championStats") or {}
    if not stats:
        return None
    st = GameState(game="lol", at=time.monotonic())
    hp, hp_max = stats.get("currentHealth"), stats.get("maxHealth")
    mp, mp_max = stats.get("resourceValue"), stats.get("resourceMax")
    if hp_max:
        st.health = max(0.0, min(1.0, float(hp or 0) / float(hp_max)))
    if mp_max:
        st.mana = max(0.0, min(1.0, float(mp or 0) / float(mp_max)))
    st.alive = (st.health or 0) > 0
    st.level = _int(active.get("level"))
    abilities = active.get("abilities") or {}
    for key, action in (("Q", "q"), ("W", "w"), ("E", "e"), ("R", "ult")):
        ab = abilities.get(key)
        if isinstance(ab, dict) and "abilityLevel" in ab and not ab.get("abilityLevel"):
            st.ready[action] = False  # ainda não aprendida (o jogo não informa a recarga)
    me = {active.get("riotId"), active.get("summonerName")} - {None, ""}
    for pl in data.get("allPlayers") or []:
        if me & {pl.get("riotId"), pl.get("summonerName")}:
            st.team = str(pl.get("team") or "")  # ORDER (azul) | CHAOS (vermelho)
            st.kills = _int((pl.get("scores") or {}).get("kills"))
            if pl.get("isDead"):
                st.alive = False
            break
    return st


# ------------------------------------------------------------------ desenho
# Cores bem saturadas: os LEDs desbotam qualquer coisa que não seja cor pura.
TEAM_COLORS = {"CT": RGB(0, 110, 255), "T": RGB(255, 140, 0),
               "radiant": RGB(0, 255, 70), "dire": RGB(255, 20, 20)}
NEUTRAL = RGB(150, 0, 255)  # time desconhecido

BOMB_TIME = 40.0          # segundos do C4 no CS2
FLASH_FUSE = 1.6          # segundos entre jogar a flashbang e ela estourar (aproximado)
FLASH_HOLD, FLASH_FADE = 0.5, 0.9
BOMB_LATENCY = 0.05       # o aviso de "plantada" chega um pouco depois do plant
# bomba: vermelho o tempo todo; a partir de 10 s alterna com rosa, nos últimos 5 s com amarelo
BOMB_RED = RGB(255, 0, 0)
BOMB_PINK = RGB(255, 40, 150)
BOMB_YELLOW = RGB(255, 210, 0)
EXPLODED = RGB(255, 130, 0)

WIN_GREEN, WIN_LIGHT = RGB(0, 255, 60), RGB(150, 255, 170)
LOSE_RED, LOSE_LIGHT = RGB(255, 0, 0), RGB(255, 140, 140)
RESULT_PERIOD = 1.2  # onda suave entre a cor forte e a clara, até o próximo round começar

HEALTH_LOW = RGB(255, 0, 0)
WHITE = RGB(255, 255, 255)
KEY_ALIASES = {"espaco": "space", "espaço": "space", "cima": "↑", "baixo": "↓", "esquerda": "←", "direita": "→",
               "up": "↑", "down": "↓", "left": "←", "right": "→", "esc": "esc", "shift": "shift", "ctrl": "ctrl"}


def _bomb_beeps() -> list[float]:
    """Instantes dos bipes do C4 (s após o plant): o intervalo encurta de ~1 s até 0,15 s, como no jogo."""
    out, t = [], 0.0
    while t < BOMB_TIME:
        out.append(t)
        t += max(0.15, 0.1 + 0.9 * (BOMB_TIME - t) / BOMB_TIME)
    return out


BOMB_BEEPS = _bomb_beeps()


def bomb_color(elapsed: float) -> RGB:
    """Vermelho que acende a cada bipe; dos 10 aos 5 s alterna com rosa, nos últimos 5 s com amarelo."""
    import bisect

    i = max(0, bisect.bisect_right(BOMB_BEEPS, elapsed) - 1)
    k = math.exp(-max(0.0, elapsed - BOMB_BEEPS[i]) * 10)  # 1 no bipe, cai rápido
    left = BOMB_TIME - elapsed
    if left <= 5:
        color = BOMB_YELLOW if i % 2 else BOMB_RED
    elif left <= 10:
        color = BOMB_PINK if i % 2 else BOMB_RED
    else:
        color = BOMB_RED
    return color.scaled(0.35 + 0.65 * k)


def result_color(pair: tuple[RGB, RGB], since: float) -> RGB:
    """Fim de round: vai e volta suave entre a cor forte e a clara, sem apagar."""
    strong, light = pair
    return strong.lerp(light, (1 - math.cos(2 * math.pi * since / RESULT_PERIOD)) / 2)


def key_id(zone, i: int) -> str:
    """Identidade única da tecla: o nome completo (Ctrl esquerdo ≠ direito); sem ele, o rótulo."""
    if i < len(zone.keys) and zone.keys[i]:
        return zone.keys[i]
    return zone.labels[i] if i < len(zone.labels) else ""


def key_selected(zone, i: int, keys: set[str]) -> bool:
    full = zone.keys[i] if i < len(zone.keys) else ""
    short = zone.labels[i] if i < len(zone.labels) else ""
    # nome completo (escolha nova) ou rótulo curto (configuração antiga, que não separava os lados)
    return bool((full and full.lower() in keys) or (short and short.lower() in keys))


def key_set(raw) -> set[str]:
    """Teclas salvas: lista de nomes (clicadas no teclado) ou texto antigo ("W A S D")."""
    if isinstance(raw, list):
        return {str(k).lower() for k in raw if k}
    return parse_keys(raw or "")


def parse_keys(text: str) -> set[str]:
    """ "W A S D, espaço" -> {"w", "a", "s", "d", "space"} (comparado com o nome de cada tecla)."""
    out = set()
    for part in text.replace(",", " ").replace(";", " ").split():
        k = part.strip().lower()
        out.add(KEY_ALIASES.get(k, k))
    return out


@dataclass
class Scene:
    """O que o jogo quer mostrar agora; aplicado por cima do quadro normal de cada dispositivo."""

    state: GameState | None = None
    t: float = 0.0
    bomb: float | None = None                      # segundos desde o plant
    result: tuple[tuple[RGB, RGB], float] | None = None
    keys: set[str] = field(default_factory=set)
    key_color: RGB = RGB(255, 255, 255)
    theme: game_fx.Theme | None = None              # luz do jogo aberto sem dados (todos menos o CS2)
    events: list[tuple[str, float, float]] = field(default_factory=list)  # (tipo, idade, força)
    actions: tuple = ()                             # ações do jogo (game_actions)
    presses: list = field(default_factory=list)     # efeitos em andamento
    held: dict = field(default_factory=dict)        # ação -> teclas apertadas
    scan: dict = field(default_factory=dict)        # layout do teclado (pontuação)
    screen: screen_fx.Look | None = None            # o que a tela mostra (jogos sem dados, e o clarão no CS2)
    flash: float = 0.0                              # CS2: clarão da flashbang, 0..1
    screen_colors: bool = True

    def result_now(self) -> RGB | None:
        return result_color(*self.result) if self.result is not None else None

    def background(self) -> RGB | None:
        """Cor de fundo de todos os dispositivos, ou ``None`` para manter o efeito normal."""
        st = self.state
        if st is None or st.grid is not None or st.game != "cs2":
            return None
        res = self.result_now()
        if res is not None:
            return self._flash(res)
        planted = st.bomb == "planted" and self.bomb is not None
        if planted:
            c = bomb_color(self.bomb)
        elif st.bomb == "exploded":
            c = EXPLODED
        else:
            c = TEAM_COLORS.get(st.team, NEUTRAL)
            if not st.alive:
                c = c.scaled(0.25)
            elif st.health is not None and st.health < 0.3:  # vida baixa: o fundo pulsa em vermelho
                c = c.lerp(HEALTH_LOW, 0.5 + 0.5 * math.sin(self.t * 8))
        if st.burning > 0:
            c = c.lerp(RGB(255, 80, 0), st.burning * (0.7 + 0.3 * math.sin(self.t * 20)))
        if st.smoked > 0:
            if planted:  # na fumaça a bomba continua piscando: o cinza só tinge, sem tirar o brilho do bipe
                k = st.smoked * 0.4
                c = RGB(round(c.r * (1 - k) + 170 * k * c.r / 255), round(c.g * (1 - k) + 170 * k * c.r / 255),
                        round(c.b * (1 - k) + 170 * k * c.r / 255))
            else:
                c = c.lerp(RGB(170, 170, 170), st.smoked * 0.7)
        return self._flash(c)

    def _flash(self, c: RGB) -> RGB:
        """Flashbang: branco por cima de tudo, até da animação de fim de round; some junto com a cegueira no jogo."""
        f = self.state.flashed if self.state is not None else 0.0
        return c.lerp(WHITE, min(1.0, f * 1.4)) if f > 0 else c

    def _chroma(self, zone) -> list[RGB]:
        grid = self.state.grid
        gr, gc = len(grid), len(grid[0])
        if zone.matrix:
            rows, cols = zone.matrix
            return [grid[min(gr - 1, (i // cols) * gr // rows)][min(gc - 1, (i % cols) * gc // cols)]
                    for i in range(zone.led_count)]
        mid = grid[gr // 2]
        n = max(1, zone.led_count)
        return [mid[min(gc - 1, i * gc // n)] for i in range(zone.led_count)]

    def apply(self, device, frame: dict[int, list[RGB]]) -> dict[int, list[RGB]]:
        st = self.state
        bg = self.background()
        white = self.flash
        if st is not None and st.game == "cs2":
            white = max(white, st.flashed, self.screen.white if self.screen is not None else 0.0)
            if st.bomb != "planted":  # dentro da smoke fica branco (com a bomba plantada o bipe continua aparecendo)
                white = max(white, min(1.0, st.smoked * 1.4))
        blinded = white > 0.3  # cegado: nem as teclas destacadas escapam do branco
        # CS2 com a bomba plantada, fim de round ou flash: nada passa por cima
        urgent = st is not None and st.game == "cs2" and (st.bomb in ("planted", "exploded") or blinded
                                                         or self.result is not None)
        out: dict[int, list[RGB]] = {}
        for zi, z in enumerate(device.zones):
            dim = 0.22
            if st is not None and st.grid is not None:
                leds = [game_fx.vivid(c) for c in self._chroma(z)]
            elif st is not None and st.game == "forza5":
                leds = game_fx.apply_events(game_fx.render_drive(z, st, self.t), game_fx.positions(z), self.events)
                dim = 1.0
            elif st is not None and st.game == "rocketleague":
                leds = game_fx.render_boost(z, st, self.t, self.events)
                dim = 1.0
            elif st is not None and st.game != "cs2":
                leds = game_fx.render_live(z, st, self.t, self.events, self.theme)
                dim = 1.0
            elif bg is not None:
                leds = [bg] * z.led_count
                dim = 1.0
                if not urgent:
                    if st.reloading:
                        leds = game_fx.render_reload(z, leds, self.t)
                    leds = game_fx.apply_events(leds, game_fx.positions(z), self.events)
            elif st is None and self.screen is not None and self.screen_colors:
                leds = game_fx.render_screen(z, self.screen, self.t, self.theme)
                dim = 0.45
            elif st is None and self.theme is not None:
                leds = game_fx.render_theme(z, self.theme, self.t)
            else:
                leds = list(frame.get(zi) or [BLACK] * z.led_count)
            if not urgent:
                chroma = st is not None and st.grid is not None
                if z.matrix and self.actions and not chroma:
                    leds = self._paint_keys(z, leds, st, dim)
                if st is not None and st.game == "cs2" and st.ammo is not None and st.ammo <= 0.25 \
                        and z.matrix and int(self.t * 5) % 2:  # pente no fim: a tecla de recarregar pisca
                    for idx in game_actions.key_leds(z, self.actions, self.scan).get("reload", {}).values():
                        for i in idx:
                            leds[i] = RGB(255, 0, 0)
                leds = game_actions.paint_presses(z, leds, self.presses)
                # vida, perigo e dano lidos da tela entram depois das teclas, para não saírem apagados
                if self.screen is not None and self.screen_colors and (st is None or st.grid is not None):
                    leds = game_fx.render_vitals(z, leds, self.screen.health, self.screen.danger, self.t)
                    leds = game_fx.apply_events(leds, game_fx.positions(z), self.events)
            if white > 0:  # o clarão passa por cima de tudo
                leds = [c.lerp(WHITE, min(1.0, white)) for c in leds]
            if z.matrix and not blinded:
                if self.keys and (z.keys or z.labels):
                    for i in range(len(leds)):
                        if key_selected(z, i, self.keys):
                            leds[i] = self.key_color
            out[zi] = leds
        return out

    def _paint_keys(self, zone, leds: list[RGB], st: GameState | None, dim: float) -> list[RGB]:
        ready = st.ready if st is not None else {}
        painted = game_actions.paint_keys(zone, leds, self.actions, self.held, ready, self.scan, self.t, dim)
        if st is not None and st.health is not None and st.game in ("dota2", "lol"):
            rows = game_fx.rows(zone)  # as barras de vida e mana ficam como estão
            if rows:
                painted = [leds[i] if rows[i] in (0, 1) else c for i, c in enumerate(painted)]
        return painted


# ------------------------------------------------------------- servidor GSI
class _GsiHandler(BaseHTTPRequestHandler):
    service: "GameService" = None  # type: ignore[assignment]

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()
        try:
            data = json.loads(raw.decode("utf-8", "ignore"))
        except ValueError:
            return
        st = parse_gsi(data)
        if st is not None and self.service is not None:
            self.service.push(st)

    def log_message(self, *_args) -> None:
        pass


# ---------------------------------------------------------- servidor Chroma
CHROMA_DEVICES = {"keyboard": (6, 22), "mouse": (9, 7), "mousepad": (1, 15),
                  "headset": (1, 5), "keypad": (4, 5), "chromalink": (1, 5)}


def _bgr(value: int) -> RGB:
    """COLORREF do Chroma: 0x00BBGGRR."""
    v = int(value) & 0xFFFFFF
    return RGB(v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)


def chroma_frame(device: str, body: dict) -> list[list[RGB]] | None:
    """Converte um efeito do Chroma numa grade de cores."""
    rows, cols = CHROMA_DEVICES.get(device, (6, 22))
    effect = str(body.get("effect") or "")
    param = body.get("param")
    if effect.endswith("CUSTOM_KEY") and isinstance(param, dict):  # cores de fundo + teclas por cima
        base, keys = param.get("color"), param.get("key")
        if not isinstance(base, list) or not base:
            return None
        grid = chroma_frame(device, {"effect": "CHROMA_CUSTOM", "param": base})
        for r, row in enumerate(keys if isinstance(keys, list) else []):
            for c, v in enumerate(row if isinstance(row, list) else []):
                if grid is not None and r < len(grid) and c < len(grid[r]) and int(v) & 0x01000000:
                    grid[r][c] = _bgr(v)
        return grid
    if effect.endswith("CUSTOM") or effect.endswith("CUSTOM2"):
        if not isinstance(param, list) or not param:
            return None
        grid = []
        for r in range(rows):
            src = param[r] if r < len(param) and isinstance(param[r], list) else []
            grid.append([_bgr(src[c]) if c < len(src) else BLACK for c in range(cols)])
        return grid
    if effect.endswith("STATIC"):
        color = _bgr((param or {}).get("color", 0)) if isinstance(param, dict) else BLACK
        return [[color] * cols for _ in range(rows)]
    if effect.endswith("NONE"):
        return [[BLACK] * cols for _ in range(rows)]
    return None


class _ChromaHandler(BaseHTTPRequestHandler):
    service: "GameService" = None  # type: ignore[assignment]

    def _json(self, payload: dict) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", "ignore"))
        except ValueError:
            return {}

    def do_POST(self) -> None:  # noqa: N802
        body = self._body()
        if self.path.rstrip("/").endswith("/razer/chromasdk"):
            sid = self.service.chroma_session(str(body.get("title") or "Jogo"))
            self._json({"sessionid": sid, "uri": f"http://localhost:{CHROMA_PORT}/razer/chromasdk/{sid}",
                        "result": 0})
            return
        tail = self.path.rstrip("/").rsplit("/", 1)[-1]
        if tail in CHROMA_DEVICES:  # cria o efeito agora, aplica depois pelo id
            self._json({"result": 0, "id": self.service.chroma_create(tail, body)})
            return
        self._json({"result": 0})

    def do_PUT(self) -> None:  # noqa: N802
        body = self._body()
        tail = self.path.rstrip("/").rsplit("/", 1)[-1]
        if tail == "heartbeat":
            self.service.chroma_touch()
        elif tail == "effect":
            self.service.chroma_apply([str(i) for i in body.get("ids") or [body.get("id")] if i])
        elif tail in CHROMA_DEVICES:
            grid = chroma_frame(tail, body)
            if grid is not None and self.service is not None:
                self.service.push_chroma(tail, grid)
        self._json({"result": 0})

    def do_DELETE(self) -> None:  # noqa: N802
        if self.service is not None:
            self.service.chroma_closed()
        self._json({"result": 0})

    def do_GET(self) -> None:  # noqa: N802
        self._json({"result": 0})

    def log_message(self, *_args) -> None:
        pass


class _Server(ThreadingHTTPServer):
    # No Windows, SO_REUSEADDR deixa dois processos na mesma porta e os dados vão para o outro
    allow_reuse_address = False
    daemon_threads = True


def port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


# ------------------------------------------------------------------ serviço
@dataclass
class GameSnapshot:
    running: set[str] = field(default_factory=set)   # ids dos jogos abertos
    installed: set[str] = field(default_factory=set)  # ids dos jogos instalados neste PC
    active: str = ""                                 # id do jogo que está mandando dados
    gsi_ok: bool = False
    chroma_ok: bool = False
    chroma_app: str = ""
    error: str = ""


class GameService:
    """Sobe os servidores, acompanha os processos e monta a cena do RGB ON GAME."""

    def __init__(self, config: dict) -> None:
        self.config = config
        self._planted_at: float | None = None
        self._last_win = ""
        self._result: tuple[tuple[RGB, RGB], float] | None = None  # (cores, quando o round acabou)
        self._lock = threading.Lock()
        self._state: GameState | None = None
        self._snap = GameSnapshot()
        self._gsi: ThreadingHTTPServer | None = None
        self._chroma: ThreadingHTTPServer | None = None
        self._session = 0
        self._chroma_app = ""
        self._chroma_grids: dict[str, list[list[RGB]]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = time.monotonic()
        self._events: list[tuple[str, float, float]] = []
        from .chroma_wrapper import WrapperReader

        self._dll = WrapperReader(self.push_chroma)  # método avançado: DLL do Chroma na pasta do jogo
        self._smooth = game_fx.ChromaSmoother()
        self.inputs = game_actions.Inputs(process_name)
        self.tracker = game_actions.Tracker()
        self.screen = screen_fx.ScreenWatcher()
        self._flash_at = -1e9
        self._screen_smooth = game_fx.ChromaSmoother()
        self.pad_input = None  # devolve os botões apertados nos controles (ligado pela janela)
        self._actions_cache: tuple[tuple, tuple] | None = None
        self._riot_last: int | None = None
        self._riot_thread: threading.Thread | None = None
        self._forza: socket.socket | None = None
        self._rl_thread: threading.Thread | None = None
        self._effects: dict[str, tuple[str, dict]] = {}  # efeitos do Chroma criados para aplicar depois

    # -- configuração -------------------------------------------------------
    def enabled(self, game_id: str) -> bool:
        return bool((self.config.get("enabled") or {}).get(game_id))

    def set_enabled(self, game_id: str, on: bool) -> None:
        self.config.setdefault("enabled", {})[game_id] = bool(on)
        self.sync()

    def profile_for(self, game_id: str) -> str:
        return str((self.config.get("profiles") or {}).get(game_id) or "")

    def set_profile(self, game_id: str, profile_id: str) -> None:
        self.config.setdefault("profiles", {})[game_id] = profile_id

    def actions_config(self, game_id: str) -> dict:
        return dict((self.config.get("actions") or {}).get(game_id) or {})

    def actions_on(self, game_id: str) -> bool:
        return self.actions_config(game_id).get("on", True)

    def screen_on(self, game_id: str) -> bool:
        """Reagir à tela: vale nos jogos que não mandam dados da partida (ligado de fábrica)."""
        info = GAMES_BY_ID.get(game_id)
        if info is None or info.kind not in ("process", "chroma", "gsi") or not info.processes or game_id == "dota2":
            return False
        return self.actions_config(game_id).get("screen", True)

    def set_screen_on(self, game_id: str, on: bool) -> None:
        self.config.setdefault("actions", {}).setdefault(game_id, {})["screen"] = bool(on)

    def health_mark(self, game_id: str) -> dict | None:
        """Barra de vida que a pessoa marcou na tela desse jogo."""
        mark = self.actions_config(game_id).get("health")
        if isinstance(mark, dict) and len(mark.get("rect") or ()) == 4 and len(mark.get("size") or ()) == 2 \
                and mark.get("mask") and len(mark.get("color") or ()) == 3:
            return mark
        return None

    def set_health_mark(self, game_id: str, mark: dict | None) -> None:
        entry = self.config.setdefault("actions", {}).setdefault(game_id, {})
        if mark is None:
            entry.pop("health", None)
        else:
            entry["health"] = mark

    def set_actions_on(self, game_id: str, on: bool) -> None:
        self.config.setdefault("actions", {}).setdefault(game_id, {})["on"] = bool(on)

    def set_action(self, game_id: str, action_id: str, keys: list[str] | None = None, color: str | None = None) -> None:
        entry = self.config.setdefault("actions", {}).setdefault(game_id, {})
        if keys is not None:
            entry.setdefault("map", {})[action_id] = list(keys)
        if color is not None:
            entry.setdefault("colors", {})[action_id] = color
        self._actions_cache = None

    def reset_actions(self, game_id: str) -> None:
        entry = (self.config.get("actions") or {}).get(game_id)
        if entry:
            entry.pop("map", None)
            entry.pop("colors", None)
        self._actions_cache = None

    def actions_for(self, game_id: str) -> tuple:
        """Ações do jogo com as trocas da pessoa (a mesma tupla enquanto nada muda: os LEDs são calculados uma vez)."""
        cfg = self.actions_config(game_id)
        key = (game_id, repr(cfg.get("map")), repr(cfg.get("colors")))
        if self._actions_cache is None or self._actions_cache[0] != key:
            self._actions_cache = (key, game_actions.game_actions(game_id, cfg))
        return self._actions_cache[1]

    # -- ciclo de vida ------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        refresh_gsi_cfgs()
        if self.enabled("rocketleague"):
            install_rl()
        self.sync()
        self._thread = threading.Thread(target=self._run, name="games", daemon=True)
        self._thread.start()
        self._riot_thread = threading.Thread(target=self._run_riot, name="riot", daemon=True)
        self._riot_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._close_gsi()
        self._close_chroma()
        self._close_forza()
        self._dll.stop()

    def sync(self) -> None:
        """Liga ou desliga os servidores conforme o que está marcado."""
        want_gsi = any(self.enabled(g.id) for g in GAMES if g.kind == "gsi")
        want_chroma = any(self.enabled(g.id) for g in GAMES if g.kind == "chroma")
        err = ""
        if want_gsi and self._gsi is None:
            try:
                handler = type("H", (_GsiHandler,), {"service": self})
                self._gsi = _Server(("127.0.0.1", GSI_PORT), handler)
                threading.Thread(target=self._gsi.serve_forever, name="gsi", daemon=True).start()
            except OSError as exc:
                err = f"Não foi possível abrir a porta {GSI_PORT}: {exc}"
                self._gsi = None
        elif not want_gsi:
            self._close_gsi()
        if want_chroma and self._chroma is None:
            try:
                handler = type("H", (_ChromaHandler,), {"service": self})
                self._chroma = _Server(("127.0.0.1", CHROMA_PORT), handler)
                threading.Thread(target=self._chroma.serve_forever, name="chroma", daemon=True).start()
            except OSError:
                err = ("A porta do Chroma já está ocupada. Feche o Razer Synapse para o Syntra "
                       "receber a luz dos jogos.")
                self._chroma = None
        elif not want_chroma:
            self._close_chroma()
        if self.enabled("forza5") and self._forza is None:
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.bind(("127.0.0.1", FORZA_PORT))
                sock.settimeout(0.5)
                self._forza = sock
                threading.Thread(target=self._run_forza, args=(sock,), name="forza", daemon=True).start()
            except OSError as exc:
                err = f"Não foi possível abrir a porta {FORZA_PORT} do Forza: {exc}"
        elif not self.enabled("forza5"):
            self._close_forza()
        want_dll = bool(self.dll_installs()) and any(self.enabled(g.id) for g in GAMES if g.kind == "chroma")
        if want_dll:
            self._dll.start()
        else:
            self._dll.stop()
        with self._lock:
            self._snap.gsi_ok = self._gsi is not None
            self._snap.chroma_ok = self._chroma is not None
            self._snap.error = err

    def _close_forza(self) -> None:
        sock, self._forza = self._forza, None
        if sock is not None:
            sock.close()

    def _run_forza(self, sock: socket.socket) -> None:
        while self._forza is sock and not self._stop.is_set():
            try:
                packet = sock.recv(1024)
            except socket.timeout:
                continue
            except OSError:
                return
            st = parse_forza(packet)
            if st is not None:
                self.push(st)
            elif len(packet) == 324:  # parado num menu
                self._drop("forza5")

    def _drop(self, game_id: str) -> None:
        with self._lock:
            if self._state is not None and self._state.game == game_id:
                self._state = None

    def _run_rocket(self) -> None:
        """Conexão com a Stats API enquanto o Rocket League está aberto."""
        reader = RocketLeague(str(self.config.get("rl_name") or ""))
        try:
            with socket.create_connection(("127.0.0.1", RL_PORT), timeout=2) as sock:
                sock.settimeout(1.0)
                log.info("rocket league: Stats API conectada")
                while not self._stop.is_set() and self.enabled("rocketleague") and "rocketleague" in self._snap.running:
                    try:
                        chunk = sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break
                    reader.player = str(self.config.get("rl_name") or "").strip().lower()
                    for event, data in reader.feed(chunk.decode("utf-8", "ignore")):
                        lights = reader.handle(event, data)
                        self.push(reader.state(), lights)
        except OSError:
            pass
        self._drop("rocketleague")

    def _run_riot(self) -> None:
        while not self._stop.is_set():
            self._poll_riot()
            self._stop.wait(0.35 if "lol" in self._snap.running else 1.0)

    def _close_gsi(self) -> None:
        if self._gsi is not None:
            self._gsi.shutdown()
            self._gsi.server_close()
            self._gsi = None

    def _close_chroma(self) -> None:
        if self._chroma is not None:
            self._chroma.shutdown()
            self._chroma.server_close()
            self._chroma = None
        self._chroma_grids.clear()
        self._chroma_app = ""

    # -- entrada de dados ---------------------------------------------------
    def push(self, st: GameState, lights: list[str] | tuple = ()) -> None:
        if not self.enabled(st.game):
            return
        now = time.monotonic()
        with self._lock:
            if st.game == "cs2":
                if not st.team and self._state is not None and self._state.game == "cs2":
                    st.team = self._state.team  # morto, assistindo: o seu time continua o mesmo
                if st.bomb == "planted":
                    if self._planted_at is None:
                        self._planted_at = now - BOMB_LATENCY
                else:
                    self._planted_at = None
                if st.win_team and st.win_team != self._last_win and st.team:
                    won = st.win_team == st.team
                    self._result = ((WIN_GREEN, WIN_LIGHT) if won else (LOSE_RED, LOSE_LIGHT), now)
                elif st.round_phase and st.round_phase != "over":
                    self._result = None  # o próximo round começou
                old = self._state if self._state is not None and self._state.game == "cs2" else None
                prev = old.flashed if old is not None else 0.0
                if st.flashed > prev + 0.02:  # qualquer cegueira nova: branco total na hora
                    self._flash_at = now
                    log.info("cs2: flashbang (%.0f%%)", st.flashed * 100)
                elif old is not None and old.bang_in_hand and st.alive and st.bangs < old.bangs \
                        and st.round_phase != "freezetime":  # a sua: estoura pouco depois de sair da mão
                    self._flash_at = now + FLASH_FUSE
                self._last_win = st.win_team
            if st.gear is None and st.rpm is not None and self._state is not None:
                st.gear = self._state.gear  # passando pelo neutro: segue a marcha anterior
            if st.grid is None:
                self._events = [e for e in self._events if now - e[1] < game_fx.EVENT_MAX]
                found = game_fx.events_between(self._state, st, now)
                if st.game == "cs2":  # nascer no round novo não é evento: a luz do time já muda
                    found = [e for e in found if e[0] not in ("respawn", "heal")]
                self._events += found + [(k, now, 1.0) for k in lights]
            self._state = st

    def chroma_session(self, title: str) -> int:
        with self._lock:
            self._session += 1
            self._chroma_app = title
            return self._session

    def chroma_touch(self) -> None:
        """O jogo avisou que continua lá: o quadro parado que ele mandou não vence."""
        with self._lock:
            if self._state is not None and self._state.grid is not None:
                self._state.at = time.monotonic()

    def chroma_create(self, device: str, body: dict) -> str:
        with self._lock:
            self._session += 1
            eid = f"syntra-{self._session}"
            if len(self._effects) > 512:
                self._effects.clear()
            self._effects[eid] = (device, body)
            return eid

    def chroma_apply(self, ids: list[str]) -> None:
        for eid in ids:
            device, body = self._effects.get(eid, ("", {}))
            grid = chroma_frame(device, body) if device else None
            if grid is not None:
                self.push_chroma(device, grid)

    def chroma_closed(self) -> None:
        with self._lock:
            self._chroma_app = ""
            self._chroma_grids.clear()
            if self._state is not None and self._state.grid is not None:
                self._state = None

    def chroma_target(self) -> str:
        """Qual jogo com Chroma está mandando a luz: o que estiver aberto, senão o genérico."""
        running = self._snap.running
        gid = next((g.id for g in GAMES if g.kind == "chroma" and g.id in running and self.enabled(g.id)), "")
        return gid or ("chroma" if self.enabled("chroma") else "")

    def push_chroma(self, device: str, grid: list[list[RGB]]) -> None:
        gid = self.chroma_target()
        if not gid:
            return
        with self._lock:
            self._chroma_grids[device] = grid
            best = self._chroma_grids.get("keyboard") or next(iter(self._chroma_grids.values()), None)
            if best is not None:
                self._state = GameState(game=gid, at=time.monotonic(), grid=best)

    # -- leitura ------------------------------------------------------------
    def snapshot(self) -> GameSnapshot:
        with self._lock:
            s = self._snap
            st = self._state
            return GameSnapshot(running=set(s.running), installed=set(s.installed), gsi_ok=s.gsi_ok, chroma_ok=s.chroma_ok,
                                chroma_app=self._chroma_app, error=s.error,
                                active=(st.game if st is not None and not st.stale(time.monotonic()) else ""))

    # -- RGB ON GAME --------------------------------------------------------
    @property
    def rgb_on_game(self) -> bool:
        return bool(self.config.get("rgb_on_game"))

    def set_rgb_on_game(self, on: bool) -> None:
        self.config["rgb_on_game"] = bool(on)

    def dll_installs(self) -> dict:
        """Método avançado: {id do jogo: pasta onde a DLL do Chroma foi instalada}."""
        return self.config.setdefault("advanced", {}).setdefault("dll", {})

    def keys_for(self, game_id: str) -> dict:
        return dict((self.config.get("keys") or {}).get(game_id) or {})

    def set_keys(self, game_id: str, keys: list[str] | None = None, color: str | None = None) -> None:
        k = self.config.setdefault("keys", {}).setdefault(game_id, {})
        if keys is not None:
            k["keys"] = sorted({str(x) for x in keys if x})
        if color is not None:
            k["color"] = color

    def current_game(self) -> str:
        """Jogo vinculado que está aberto agora (o que manda dados tem prioridade)."""
        snap = self.snapshot()
        if snap.active and self.enabled(snap.active):
            return snap.active
        return next((g.id for g in GAMES if g.id in snap.running and self.enabled(g.id)), "")

    def scene(self) -> Scene | None:
        """O que mostrar agora, ou ``None`` quando o RGB ON GAME está desligado ou nenhum jogo está aberto."""
        if not self.rgb_on_game:
            return None
        gid = self.current_game()
        if not gid:
            return None
        now = time.monotonic()
        actions, presses, held, scan = (), [], {}, {}
        info = GAMES_BY_ID.get(gid)
        if info is not None and self.actions_on(gid):
            actions = self.actions_for(gid)
        with self._lock:
            st = self._state
            if st is not None and st.stale(now):
                self._state = st = None
            planted, res = self._planted_at, self._result
            events = [(k, now - at, f) for k, at, f in self._events if 0 <= now - at < game_fx.EVENT_MAX]
            flash_age = now - self._flash_at
        if st is not None and st.game != gid:
            st = None
        if st is not None and st.grid is not None:  # Chroma: transição suave entre os quadros do jogo
            st = dataclasses.replace(st, grid=self._smooth.step(st.grid, now))
        if actions:
            from .layers import key_input

            scan = key_input().scan_codes()
            presses, held = self._read_actions(info, actions, st, now)
            if gid == "genshin" and any(p.action.kind == "swap" for p in presses):
                self.screen.hold_health(now)
        flash = 0.0
        if gid == "cs2" and flash_age >= 0:
            flash = max(0.0, min(1.0, 1 - (flash_age - FLASH_HOLD) / FLASH_FADE))
        look, colors = None, gid != "cs2"
        # a tela vale nos jogos sem dados, junto com a luz do Chroma, e no CS2 só para o clarão
        if info is not None and self.screen_on(gid) and (st is None or st.grid is not None or gid == "cs2") \
                and self._in_front(info):
            look, seen = self.screen.read(now, self.health_mark(gid))
            if look is not None:  # a tela é lida 10x por segundo e desenhada 30x: transição suave
                row = self._screen_smooth.step([list(look.columns)], now)[0]
                look = dataclasses.replace(look, columns=tuple(row))
            if colors:
                events += [(k, now - at, 0.6) for k, at in seen if k != "flash" or st is None]
        kc = self.keys_for(gid)
        try:
            key_color = RGB.from_hex(kc.get("color") or "#ffffff")
        except ValueError:
            key_color = WHITE
        return Scene(state=st, t=now - self._t0,
                     bomb=now - planted if (planted is not None and st is not None) else None,
                     result=(res[0], now - res[1]) if (res is not None and st is not None) else None,
                     keys=key_set(kc.get("keys")), key_color=key_color,
                     theme=game_fx.THEMES.get(gid), events=events, actions=actions, presses=presses, held=held,
                     scan=scan, screen=look, screen_colors=colors, flash=flash)

    def _in_front(self, info: GameInfo) -> bool:
        return self.inputs.front_process() in {p.lower() for p in info.processes}

    def _read_actions(self, info: GameInfo, actions, st: GameState | None, now: float):
        """O que a pessoa está apertando, só com a janela do jogo na frente."""
        if not self._in_front(info):
            self.tracker.reset()
            return [], {}
        vks = self.inputs.down([game_actions.KEYS[k][1] for a in actions for k in a.keys])
        pad = set(self.pad_input()) if self.pad_input is not None else set()

        def allow(a) -> bool:
            if st is None:
                return True
            if st.game == "cs2" and a.kind in ("reload", "attack"):
                return False  # o jogo informa o tiro e a recarga de verdade
            return st.ready.get(a.id, True)  # recarregando a habilidade: sem efeito

        return self.tracker.update(actions, vks, pad, now, allow)

    # -- laço ---------------------------------------------------------------
    def _run(self) -> None:
        last_install = -1e9
        while not self._stop.is_set():
            if time.monotonic() - last_install > 120:  # instalados: ao abrir e a cada 2 minutos
                last_install = time.monotonic()
                try:
                    inst = installed_games()
                except Exception as exc:  # pragma: no cover - registro do Windows
                    log.debug("não foi possível ver os jogos instalados: %s", exc)
                    inst = set()
                with self._lock:
                    self._snap.installed = inst
            self._scan_processes()
            if (self.enabled("rocketleague") and "rocketleague" in self._snap.running
                    and (self._rl_thread is None or not self._rl_thread.is_alive())):
                self._rl_thread = threading.Thread(target=self._run_rocket, name="rocket", daemon=True)
                self._rl_thread.start()
            self._stop.wait(1.0)

    def _scan_processes(self) -> None:
        procs = running_processes(max_age=0.5)
        found = {g.id for g in GAMES if g.processes and any(p.lower() in procs for p in g.processes)}
        with self._lock:
            self._snap.running = found

    def _poll_riot(self) -> None:
        if not self.enabled("lol") or "lol" not in self._snap.running:
            self._riot_last = None
            return
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            with urllib.request.urlopen(RIOT_URL, timeout=1.5, context=ctx) as r:  # noqa: S310
                data = json.loads(r.read().decode("utf-8", "ignore"))
        except Exception:
            return  # fora de partida: a API só responde durante o jogo
        st = parse_riot(data)
        if st is not None:
            lights, self._riot_last = riot_events(data, self._riot_last, st.team)
            self.push(st, lights)
