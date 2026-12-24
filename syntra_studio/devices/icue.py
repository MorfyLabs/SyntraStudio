"""Aparelhos Corsair pelo iCUE SDK oficial (v4).

O Syntra não embute a DLL da Corsair: ela é baixada pela pessoa, do repositório oficial
(github.com/CorsairOfficial/cue-sdk), para a pasta de configurações. O iCUE precisa estar aberto
com "Habilitar SDK" ligado nas configurações dele: quem fala com o aparelho é o próprio iCUE.
"""

from __future__ import annotations

import ctypes
import io
import json
import logging
import os
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from ..color import RGB
from ..config import config_dir
from .base import Device, Zone

log = logging.getLogger(__name__)

DLL_NAME = "iCUESDK.x64_2019.dll"
RELEASES = "https://api.github.com/repos/CorsairOfficial/cue-sdk/releases/latest"
S, M = 64, 128
CSS_CONNECTED = 6
# tipos do iCUE SDK v4 (iCUESDK.h, CorsairDeviceType)
TYPES = {0x1: "Teclado", 0x2: "Mouse", 0x4: "Mousepad", 0x8: "Headset", 0x10: "Suporte de headset",
         0x20: "Controladora de fans", 0x40: "Controladora de LEDs", 0x80: "Memória", 0x100: "Water cooler",
         0x200: "Placa-mãe", 0x400: "Placa de vídeo", 0x800: "Touchbar", 0x1000: "Controle"}
MEMORY = 0x80
CLG_DIY1 = 11  # grupo dos LEDs do canal 1 (12 e 13 para os canais 2 e 3); o grupo fica nos 16 bits de cima do id
# CorsairChannelDeviceType -> nome da parte
CHANNEL_TYPES = {1: "Fan HD", 2: "Fan SP", 3: "Fan LL", 4: "Fan ML", 5: "Fan QL", 6: "Fan", 7: "Fita",
                 8: "DAP", 9: "Bomba", 10: "Memória", 11: "Water block", 12: "Fan QX"}
CDPI_DEVICE_LEDS, CDPI_DEVICE_TYPES, CT_INT32_ARRAY = 12, 13, 17


def dll_path() -> Path:
    return config_dir() / "icue" / DLL_NAME


def installed() -> bool:
    """O programa iCUE está neste PC? Sem ele não há quem controle a Corsair pelo SDK."""
    if sys.platform != "win32":
        return True
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        # só o programa vale: a desinstalação deixa pastas "iCUE" vazias ou com restos para trás
        root = Path(os.environ.get(var, "")) / "Corsair"
        if root.is_dir() and any("icue" in p.name.lower() and (p / "iCUE.exe").is_file() for p in root.iterdir()):
            return True
    from ..games import running_processes

    return "icue.exe" in running_processes()   # instalado em outra pasta, mas aberto


def available() -> bool:
    return sys.platform == "win32" and dll_path().exists()


def download() -> Path:
    """Baixa o SDK oficial (última versão) e extrai só a DLL de 64 bits."""
    req = urllib.request.Request(RELEASES, headers={"User-Agent": "SyntraStudio"})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - endereço fixo da Corsair
        rel = json.loads(r.read().decode("utf-8"))
    asset = next((a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")), None)
    if asset is None:
        raise RuntimeError("a página da Corsair não tem o pacote do SDK")
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "SyntraStudio"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
        data = r.read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        member = next((n for n in z.namelist() if n.replace("\\", "/").endswith("x64/" + DLL_NAME)
                       or n.endswith(DLL_NAME)), None)
        if member is None:
            raise RuntimeError(f"{DLL_NAME} não está no pacote")
        target = dll_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(z.read(member))
    log.info("iCUE SDK %s baixado", rel.get("tag_name", "?"))
    return target


# --------------------------------------------------------------- estruturas C
class _Version(ctypes.Structure):
    _fields_ = [("major", ctypes.c_int), ("minor", ctypes.c_int), ("patch", ctypes.c_int)]


class _Details(ctypes.Structure):
    _fields_ = [("clientVersion", _Version), ("serverVersion", _Version), ("serverHostVersion", _Version)]


class _StateChanged(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("details", _Details)]


class _Filter(ctypes.Structure):
    _fields_ = [("deviceTypeMask", ctypes.c_int)]


class _DeviceInfo(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("id", ctypes.c_char * M), ("serial", ctypes.c_char * M),
                ("model", ctypes.c_char * M), ("ledCount", ctypes.c_int), ("channelCount", ctypes.c_int)]


class _LedPosition(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("cx", ctypes.c_double), ("cy", ctypes.c_double)]


class _LedColor(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("r", ctypes.c_ubyte), ("g", ctypes.c_ubyte), ("b", ctypes.c_ubyte),
                ("a", ctypes.c_ubyte)]


class _IntArray(ctypes.Structure):
    _fields_ = [("items", ctypes.c_void_p), ("count", ctypes.c_uint)]


class _Value(ctypes.Union):
    _fields_ = [("boolean", ctypes.c_bool), ("int32", ctypes.c_int32), ("float64", ctypes.c_double),
                ("string", ctypes.c_char_p), ("array", _IntArray)]


class _Property(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("value", _Value)]


_HANDLER = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(_StateChanged))


CE_SUCCESS, CE_NOT_CONNECTED, CE_NO_CONTROL, CE_INVALID_ARGS = 0, 1, 2, 4
ERRORS = {0: "ok", 1: "sem conexão com o iCUE", 2: "sem controle da luz", 3: "protocolo incompatível",
          4: "argumentos inválidos", 5: "operação inválida", 6: "aparelho não encontrado", 7: "não permitido"}
STATES = {0: "inválido", 1: "fechado", 2: "conectando", 3: "tempo esgotado", 4: "conexão recusada",
          5: "conexão perdida", 6: "conectado"}
CAL_EXCLUSIVE_LIGHTING = 1


class ICueSession:
    """Conexão com o iCUE (uma por processo). Depois de conectado nenhuma chamada levanta exceção:
    cada erro do SDK vai para o log com o nome da função e o código."""

    def __init__(self, dll=None) -> None:
        self.dll = dll if dll is not None else ctypes.CDLL(str(dll_path()))
        self._declare()
        self.state = 0
        self.generation = 0  # +1 a cada (re)conexão: os aparelhos pedem o controle de novo
        self.lock = threading.Lock()
        self._seen: dict[tuple[str, int], int] = {}
        self._reconnecting = False
        self._last_try = 0.0
        self._lost_at = 0.0
        self.details: dict = {}
        self._cb = _HANDLER(self._on_state)  # guardado: o iCUE chama de volta depois
        self._connect()

    def _declare(self) -> None:
        """Tipos de cada função (sem isso o ctypes adivinha e ponteiros podem ser cortados)."""
        sig = {"CorsairConnect": [_HANDLER, ctypes.c_void_p],
               "CorsairGetDevices": [ctypes.POINTER(_Filter), ctypes.c_int, ctypes.POINTER(_DeviceInfo),
                                     ctypes.POINTER(ctypes.c_int)],
               "CorsairGetLedPositions": [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(_LedPosition),
                                          ctypes.POINTER(ctypes.c_int)],
               "CorsairSetLedColors": [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(_LedColor)],
               "CorsairRequestControl": [ctypes.c_char_p, ctypes.c_int],
               "CorsairReadDeviceProperty": [ctypes.c_char_p, ctypes.c_int, ctypes.c_uint,
                                             ctypes.POINTER(_Property)],
               "CorsairFreeProperty": [ctypes.POINTER(_Property)],
               "CorsairGetLedColors": [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(_LedColor)],
               "CorsairSetLayerPriority": [ctypes.c_uint]}
        for name, args in sig.items():
            fn = getattr(self.dll, name, None)
            if fn is not None:
                fn.argtypes, fn.restype = args, ctypes.c_int

    def check(self, func: str, err: int) -> int:
        """Registra o erro de uma chamada (o 1º de cada tipo e depois a cada 200, para não lotar o log)."""
        if err:
            k = (func, int(err))
            n = self._seen[k] = self._seen.get(k, 0) + 1
            if n == 1 or n % 200 == 0:
                log.warning("iCUE %s: erro %d (%s)%s", func, err, ERRORS.get(err, "?"), f" x{n}" if n > 1 else "")
        return err

    def _connect(self) -> None:
        err = self.check("CorsairConnect", self.dll.CorsairConnect(self._cb, None))
        if err != 0:
            raise RuntimeError(f"iCUE recusou a conexão (erro {err}: {ERRORS.get(err, '?')})")
        t0 = time.monotonic()
        while self.state != CSS_CONNECTED and time.monotonic() - t0 < 5:
            time.sleep(0.05)
        if self.state != CSS_CONNECTED:
            try:
                self.dll.CorsairDisconnect()  # não deixa uma conexão pela metade para a próxima tentativa
            except Exception:
                pass
            raise RuntimeError("o iCUE não respondeu: abra o iCUE e ligue 'Habilitar SDK' nas configurações dele")

    def _on_state(self, _ctx, ev) -> None:
        st = ev.contents.state
        try:
            d = ev.contents.details
            v = lambda x: f"{x.major}.{x.minor}.{x.patch}"  # noqa: E731
            self.details = {"cliente": v(d.clientVersion), "servidor": v(d.serverVersion),
                            "icue": v(d.serverHostVersion)}
        except Exception:  # pragma: no cover - estrutura vinda do SDK
            pass
        if st != CSS_CONNECTED and self.state == CSS_CONNECTED:
            self._lost_at = time.monotonic()
        if st != self.state:
            log.info("iCUE: %s", STATES.get(st, st))
            if st == CSS_CONNECTED:
                self.generation += 1
        self.state = st

    @property
    def connected(self) -> bool:
        return self.state == CSS_CONNECTED

    def maybe_reconnect(self) -> None:
        """iCUE fechou ou reiniciou: tenta de novo em segundo plano, no máximo a cada 5 s."""
        if self.connected or self._reconnecting or time.monotonic() - self._last_try < 5:
            return
        if self.state in (2, 3, 5) and time.monotonic() - self._lost_at < 30:
            return  # conectando / tempo esgotado / perdida: o SDK reconecta sozinho (chamar Connect dava erro 5)
        self._reconnecting, self._last_try = True, time.monotonic()

        def job():
            try:
                with self.lock:
                    try:
                        self.dll.CorsairDisconnect()
                    except Exception:
                        pass
                self._connect()
            except Exception as exc:
                log.info("iCUE ainda indisponível: %s", exc)
            finally:
                self._reconnecting = False

        threading.Thread(target=job, name="icue-reconnect", daemon=True).start()

    def read_colors(self, device_id: bytes, ids: list[int]) -> tuple[int, list[RGB]]:
        """Cores que o iCUE diz ter para esses LEDs (diagnóstico)."""
        fn = getattr(self.dll, "CorsairGetLedColors", None)
        if fn is None or not ids:
            return -1, []
        arr = (_LedColor * len(ids))()
        for i, lid in enumerate(ids):
            arr[i].id = lid
        with self.lock:
            err = self.check("CorsairGetLedColors", fn(device_id, len(ids), arr))
        return err, [RGB(arr[i].r, arr[i].g, arr[i].b) for i in range(len(ids))]

    def request_control(self, device_id: bytes) -> int:
        with self.lock:
            err = self.check("CorsairRequestControl",
                             self.dll.CorsairRequestControl(device_id, CAL_EXCLUSIVE_LIGHTING))
            # nossa camada fica acima da iluminação do iCUE mesmo sem o controle exclusivo
            fn = getattr(self.dll, "CorsairSetLayerPriority", None)
            if fn is not None:
                self.check("CorsairSetLayerPriority", fn(ctypes.c_uint(255)))
        if err == CE_NO_CONTROL:
            log.info("iCUE não deu o controle exclusivo de %s: outro programa (SignalRGB, outro Syntra aberto) "
                     "pode estar com ele; seguimos no modo compartilhado", device_id.decode("utf-8", "ignore"))
        return err

    def devices(self) -> list["ICueDevice"]:
        arr = (_DeviceInfo * 64)()
        n = ctypes.c_int(0)
        flt = _Filter(-1)
        with self.lock:
            err = self.check("CorsairGetDevices",
                             self.dll.CorsairGetDevices(ctypes.byref(flt), 64, arr, ctypes.byref(n)))
        if err != 0:
            return []
        out = []
        log.info("iCUE SDK informou: %s", [(i.model.decode("utf-8", "ignore"), hex(i.type), i.ledCount,
                                             f"{i.channelCount} canais") for i in arr[: n.value]])
        for info in arr[: n.value]:
            # placa-mãe e placa de vídeo ficam com o OpenRGB (no iCUE são plugins de terceiros: viraria duplicata)
            if info.ledCount <= 0 or info.type in (0x200, 0x400):
                continue
            pos = (_LedPosition * max(1, info.ledCount))()
            m = ctypes.c_int(0)
            with self.lock:
                self.check("CorsairGetLedPositions",
                           self.dll.CorsairGetLedPositions(info.id, info.ledCount, pos, ctypes.byref(m)))
            leds = [(p.id, p.cx, p.cy) for p in pos[: m.value]]
            groups: dict[int, list[int]] = {}
            for p in leds:
                groups.setdefault(p[0] >> 16, []).append(p[0] & 0xFFFF)
            log.info("%s: LEDs por grupo %s", info.model.decode("utf-8", "ignore"),
                     {g: f"{len(v)} ({min(v)}-{max(v)})" for g, v in sorted(groups.items())})
            channels = [self._channel(info.id, c) for c in range(max(0, info.channelCount))]
            out.append(ICueDevice(self, info, leds, channels))
        return out

    def _int_array(self, device_id: bytes, prop: int, index: int) -> list[int] | None:
        p = _Property()
        try:
            with self.lock:
                err = self.dll.CorsairReadDeviceProperty(device_id, prop, index, ctypes.byref(p))
            if err != 0:
                log.debug("iCUE propriedade %d do canal %d: erro %d", prop, index, err)
                return None
            if p.type != CT_INT32_ARRAY or not p.value.array.items:
                return None
            arr = ctypes.cast(p.value.array.items, ctypes.POINTER(ctypes.c_int32))
            return [int(arr[i]) for i in range(p.value.array.count)]
        except Exception as exc:
            log.debug("propriedade %d do iCUE: %s", prop, exc)
            return None
        finally:
            try:
                self.dll.CorsairFreeProperty(ctypes.byref(p))
            except Exception:
                pass

    def _channel(self, device_id: bytes, index: int) -> list[tuple[int, int]]:
        """(LEDs, tipo) de cada aparelho ligado no canal, na ordem em que o iCUE mostra."""
        leds = self._int_array(device_id, CDPI_DEVICE_LEDS, index) or []
        types = self._int_array(device_id, CDPI_DEVICE_TYPES, index) or []
        return [(n, types[i] if i < len(types) else 0) for i, n in enumerate(leds) if n > 0]

    def set_colors(self, device_id: bytes, ids: list[int], colors: list[RGB]) -> int:
        """Envia as cores; devolve o código do SDK (0 = ok)."""
        n = min(len(ids), len(colors))
        if n == 0:
            return 0
        arr = (_LedColor * n)()
        for i in range(n):
            c = colors[i]
            arr[i] = _LedColor(ids[i], c.r, c.g, c.b, 255)
        with self.lock:
            return self.check("CorsairSetLedColors", self.dll.CorsairSetLedColors(device_id, n, arr))

    def close(self) -> None:
        try:
            self.dll.CorsairDisconnect()
        except Exception:
            pass


class _NoTransport:
    def close(self) -> None:
        pass


MODULE_SIZES = (12, 11, 10, 6, 8)  # LEDs por pente: Dominator Platinum 12, Titanium 11, Vengeance Pro 10, RS 6


def _clusters(leds: list[tuple[int, float, float]]) -> list[list[tuple[int, float, float]]]:
    """Separa por posição: no layout do iCUE cada fan fica num bloco, com um espaço maior até o próximo."""
    n = len(leds)
    if n < 4:
        return [leds]

    def d(a, b):
        return ((a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5

    nn = sorted(min(d(leds[i], leds[j]) for j in range(n) if j != i) for i in range(n))
    thr = max(nn[n // 2] * 1.5, 1e-6)  # vizinho bem mais longe que o normal = outra fan
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if d(leds[i], leds[j]) <= thr:
                parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(leds[i])
    out = sorted(groups.values(), key=lambda g: (min(p[1] for p in g), min(p[2] for p in g)))
    if not 1 < len(out) <= 12 or min(len(g) for g in out) < 2:
        return [leds]
    return out


def split_zones(device_type: int, leds: list[tuple[int, float, float]],
                channels: list[list[tuple[int, int]]] | None = None) -> list[tuple[str, list[int]]]:
    """(nome, ids na ordem) de cada parte do aparelho: pente, canal, fan.

    ``channels``: o que o próprio iCUE informa por canal, [(LEDs, tipo), ...] de cada fan/fita na ordem.
    """
    if not leds:
        return []
    ordered = sorted(leds, key=lambda p: p[0])
    if device_type == MEMORY:  # memória: um pente por bloco de LEDs do mesmo tamanho
        n = len(ordered)
        size = next((s for s in MODULE_SIZES if n % s == 0 and 1 < n // s <= 8), 0)
        if size:
            return [(f"Pente {i + 1}", [p[0] for p in ordered[i * size:(i + 1) * size]]) for i in range(n // size)]
        return [("LEDs", [p[0] for p in ordered])]
    infos = [ch for ch in (channels or [])]
    if infos and sum(n for ch in infos for n, _t in ch) == len(ordered):
        # Os grupos do iCUE nem sempre são os canais: no Commander Core XT do usuário o iCUE informa
        # 6 QL (204) + 6 LL (96) = 300, mas agrupa os LEDs como 284 + 16. A ordem dos LEDs segue a das fans,
        # então a lista inteira é dividida na ordem informada e nenhum LED fica sem cor.
        zones, pos = [], 0
        multi = sum(1 for ch in infos if ch) > 1
        for ci, ch in enumerate(infos, 1):
            count: dict[str, int] = {}
            for n, t in ch:
                tname = CHANNEL_TYPES.get(t, "Parte")
                count[tname] = count.get(tname, 0) + 1
                label_ = f"{tname} {count[tname]}"
                zones.append((f"Canal {ci} · {label_}" if multi else label_, [p[0] for p in ordered[pos:pos + n]]))
                pos += n
        return zones
    groups: dict[int, list] = {}
    for p in ordered:
        groups.setdefault(p[0] >> 16, []).append(p)  # o iCUE guarda o grupo/canal nos 16 bits de cima do id
    zones = []
    multi = len(groups) > 1
    for gi, (g, items) in enumerate(sorted(groups.items()), 1):
        base = f"Canal {gi}" if multi else ""
        ch = g - CLG_DIY1
        info = channels[ch] if channels and 0 <= ch < len(channels) else []
        # do jeito que o iCUE mostra; o canal costuma ter mais LEDs reservados do que os ligados (ex.: 284 para
        # 6 fans LL de 16): os que sobram não pertencem a nenhuma fan e ficam de fora
        if info and sum(n for n, _t in info) <= len(items):
            count: dict[str, int] = {}
            pos = 0
            for n, t in info:
                tname = CHANNEL_TYPES.get(t, "Parte")
                count[tname] = count.get(tname, 0) + 1
                label_ = f"{tname} {count[tname]}"
                zones.append((f"{base} · {label_}" if base else label_, [p[0] for p in items[pos:pos + n]]))
                pos += n
            continue
        parts = _clusters(items)  # reserva: posição no layout
        for fi, part in enumerate(parts, 1):
            ids = [p[0] for p in sorted(part, key=lambda p: p[0])]
            if len(parts) > 1:
                name = f"{base} · Fan {fi}" if base else f"Fan {fi}"
            else:
                name = base or "LEDs"
            zones.append((name, ids))
    return zones


class ICueDevice(Device):
    kind = "icue"

    def __init__(self, session: ICueSession, info: _DeviceInfo, leds: list[tuple[int, float, float]],
                 channels: list[list[tuple[int, int]]] | None = None) -> None:
        name = info.model.decode("utf-8", "ignore").strip() or "Aparelho Corsair"
        super().__init__(_NoTransport(), name, info.serial.decode("utf-8", "ignore").strip())
        self.session = session
        self.device_id = bytes(info.id)
        self._type = TYPES.get(info.type, "Corsair")
        parts = split_zones(info.type, leds, channels) or [("LEDs", [p[0] for p in leds])]
        if channels:
            log.info("%s: canais do iCUE %s", name, channels)
        self._names = [n for n, _ids in parts]
        self._base = [ids for _n, ids in parts]  # na ordem em que o iCUE entrega
        self._gen = -1
        self._bad: set[int] = set()
        # LEDs que o iCUE lista mas que não couberam em nenhuma zona: recebem a cor da zona anterior a eles
        # (até a 0.5.9 ficavam sem cor, e no Commander Core XT do usuário eram justamente fans ligadas)
        assigned = {i for ids in self._base for i in ids}
        firsts = sorted((min(ids), b) for b, ids in enumerate(self._base) if ids)
        self._spill: list[tuple[int, int, int]] = []  # (id do LED, peça de origem, índice do LED na peça)
        for k, lid in enumerate(i for i in sorted(p[0] for p in leds) if i not in assigned):
            src = next((b for first, b in reversed(firsts) if first < lid), firsts[0][1] if firsts else 0)
            self._spill.append((lid, src, k % max(1, len(self._base[src]))))
        if self._spill:
            log.info("%s: %d LEDs fora das zonas recebem a cor da zona anterior", name, len(self._spill))
        self.order = list(range(len(parts)))
        self._apply()
        log.info("%s: %s", name, ", ".join(f"{n}={len(ids)}" for n, ids in parts))

    def _apply(self) -> None:
        # o nome fica na posição ("Pente 1"), os LEDs vêm da peça escolhida para ela
        self.zone_ids = [self._base[k] for k in self.order]
        self._pos_of = {b: pos for pos, b in enumerate(self.order)}  # peça -> posição na lista de saídas
        self._zones = [Zone(self._names[i], len(ids)) for i, ids in enumerate(self.zone_ids)]

    def set_order(self, order: list[int] | None) -> None:
        """Ordem salva das peças (ex.: [2, 1, 0, 3] = a peça do slot 3 vira o Pente 1)."""
        if order and sorted(order) == list(range(len(self._base))):
            self.order = list(order)
            self._apply()

    def move_zone(self, i: int, j: int) -> list[int]:
        if 0 <= i < len(self.order) and 0 <= j < len(self.order):
            self.order[i], self.order[j] = self.order[j], self.order[i]
            self._apply()
        return list(self.order)

    @property
    def id(self) -> str:
        return f"icue:{self.serial or self.name}"

    @property
    def type_name(self) -> str:
        return self._type

    @property
    def zones(self) -> list[Zone]:
        return self._zones

    def on_software_mode(self) -> None:
        self._gen = -1  # pede o controle exclusivo no próximo quadro

    def set_frame(self, frame: dict[int, list[RGB]]) -> None:
        """Nunca levanta exceção (o motor largaria o aparelho de vez): os erros vão para o log."""
        s = self.session
        if not s.connected:
            s.maybe_reconnect()
            return
        if self._gen != s.generation:
            # controle exclusivo da luz: sem isso o perfil do iCUE se mistura com as cores do Syntra
            s.request_control(self.device_id)
            self._gen = s.generation
        ids: list[int] = []
        colors: list[RGB] = []
        for zi, zids in enumerate(self.zone_ids):
            cs = frame.get(zi) or []
            n = min(len(zids), len(cs))
            ids += zids[:n]
            colors += cs[:n]
        for lid, b, k in self._spill:
            cs = frame.get(self._pos_of.get(b, 0)) or []
            if cs:
                ids.append(lid)
                colors.append(cs[k % len(cs)])
        if self._bad:
            keep = [i for i, x in enumerate(ids) if x not in self._bad]
            ids, colors = [ids[i] for i in keep], [colors[i] for i in keep]
        err = s.set_colors(self.device_id, ids, colors)
        if err in (CE_NOT_CONNECTED, CE_NO_CONTROL):
            self._gen = -1  # perdeu a conexão ou o controle: pede de novo no próximo quadro
        elif err == CE_INVALID_ARGS:
            # um LED recusado derruba o lote inteiro: acha quais são e tira só eles
            for zi, zids in enumerate(self.zone_ids):
                cs = (frame.get(zi) or [])[:len(zids)]
                if cs and s.set_colors(self.device_id, zids[:len(cs)], cs) == CE_INVALID_ARGS:
                    for x, c in zip(zids, cs):
                        if s.set_colors(self.device_id, [x], [c]) == CE_INVALID_ARGS:
                            self._bad.add(x)
            log.warning("%s: LEDs recusados pelo iCUE: %s", self.name, sorted(self._bad)[:20])


_session: ICueSession | None = None


def scan() -> list[ICueDevice]:
    """Aparelhos Corsair pelo iCUE; vazio (com aviso no log) se o SDK ou o iCUE não estiverem prontos."""
    global _session
    if not available():
        return []
    try:
        from ..games import running_processes

        procs = running_processes()
        if procs and "icue.exe" not in procs:
            log.info("iCUE fechado: aparelhos Corsair pelo iCUE ficam para quando ele abrir")
            return []
        if _session is None:
            _session = ICueSession()
        elif not _session.connected:
            _session._connect()  # o iCUE foi reaberto: mesma sessão, conecta de novo
        return _session.devices()
    except Exception as exc:
        log.warning("iCUE SDK indisponível: %s", exc)
        return []


def shutdown() -> None:
    global _session
    if _session is not None:
        _session.close()
        _session = None
