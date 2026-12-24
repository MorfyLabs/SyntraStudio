"""OpenRGB embutido: o núcleo do OpenRGB roda dentro do Syntra Studio.

O núcleo (detecção e drivers de ~200 famílias de dispositivos) é compilado
como biblioteca (``prisma_openrgb.dll`` / ``.so``, ver ``native/``) e
carregado aqui via ctypes. Não é preciso instalar nem abrir o OpenRGB.

A ponte devolve os dados de cada dispositivo no formato binário do protocolo
SDK do OpenRGB (versão 4), lido por ``parse_controller``.
"""

from __future__ import annotations

import ctypes
import json
import logging
import time
import os
import struct
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from ..color import BLACK, RGB
from . import commander_xt
from .base import Device, HardwareEffect, Zone, ZoneOrder

log = logging.getLogger(__name__)

PROTOCOL = 4
LIB_ABI_VERSION = 1

FLAG_HAS_SPEED = 1 << 0
FLAG_HAS_DIRECTION_LR = 1 << 1
FLAG_HAS_DIRECTION_UD = 1 << 2
FLAG_HAS_DIRECTION_HV = 1 << 3
FLAG_HAS_BRIGHTNESS = 1 << 4
FLAG_HAS_PER_LED_COLOR = 1 << 5
FLAG_HAS_MODE_SPECIFIC_COLOR = 1 << 6
FLAG_HAS_RANDOM_COLOR = 1 << 7
FLAG_MANUAL_SAVE = 1 << 8      # o modo pode ser gravado na memória do aparelho
FLAG_AUTOMATIC_SAVE = 1 << 9   # o aparelho grava sozinho ao trocar para este modo

COLORS_NONE, COLORS_PER_LED, COLORS_MODE_SPECIFIC, COLORS_RANDOM = 0, 1, 2, 3
ZONE_SINGLE, ZONE_LINEAR, ZONE_MATRIX = 0, 1, 2
NO_LED = 0xFFFFFFFF

DEVICE_TYPES = [
    "Placa-mãe", "Memória RAM", "Placa de vídeo", "Cooler", "Fita de LED", "Teclado", "Mouse",
    "Mousepad", "Headset", "Suporte de headset", "Controle", "Luz", "Caixa de som", "Virtual",
    "Armazenamento", "Gabinete", "Microfone", "Acessório", "Keypad", "Dispositivo",
]


# --------------------------------------------------------------------------
# Estruturas e (de)serialização
# --------------------------------------------------------------------------
@dataclass
class ORGBMode:
    name: str
    value: int
    flags: int
    speed_min: int
    speed_max: int
    brightness_min: int
    brightness_max: int
    colors_min: int
    colors_max: int
    speed: int
    brightness: int
    direction: int
    color_mode: int
    colors: list[RGB] = field(default_factory=list)


@dataclass
class ORGBZone:
    name: str
    type: int
    leds_min: int
    leds_max: int
    leds_count: int
    matrix: tuple[int, int, list[int]] | None = None  # (altura, largura, mapa)


@dataclass
class ORGBController:
    index: int
    type: int
    name: str
    vendor: str
    description: str
    version: str
    serial: str
    location: str
    active_mode: int
    modes: list[ORGBMode]
    zones: list[ORGBZone]
    led_names: list[str]
    colors: list[RGB]


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, fmt: str):
        s = struct.Struct("<" + fmt)
        values = s.unpack_from(self.data, self.pos)
        self.pos += s.size
        return values if len(values) > 1 else values[0]

    def string(self) -> str:
        n = self.take("H")
        raw = self.data[self.pos : self.pos + n]
        self.pos += n
        return raw.rstrip(b"\x00").decode("utf-8", errors="replace")

    def color(self) -> RGB:
        v = self.take("I")
        return RGB(v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)


def pack_color(c: RGB) -> bytes:
    return struct.pack("<I", c.r | (c.g << 8) | (c.b << 16))


def _pack_string(s: str) -> bytes:
    raw = s.encode("utf-8") + b"\x00"
    return struct.pack("<H", len(raw)) + raw


def parse_mode(r: _Reader, proto: int) -> ORGBMode:
    name = r.string()
    value, flags, speed_min, speed_max = r.take("iIII")
    bmin = bmax = 0
    if proto >= 3:
        bmin, bmax = r.take("II")
    colors_min, colors_max, speed = r.take("III")
    brightness = r.take("I") if proto >= 3 else 0
    direction, color_mode = r.take("II")
    n = r.take("H")
    colors = [r.color() for _ in range(n)]
    return ORGBMode(name, value, flags, speed_min, speed_max, bmin, bmax, colors_min, colors_max,
                    speed, brightness, direction, color_mode, colors)


def pack_mode(m: ORGBMode, proto: int) -> bytes:
    out = _pack_string(m.name) + struct.pack("<iIII", m.value, m.flags, m.speed_min, m.speed_max)
    if proto >= 3:
        out += struct.pack("<II", m.brightness_min, m.brightness_max)
    out += struct.pack("<III", m.colors_min, m.colors_max, m.speed)
    if proto >= 3:
        out += struct.pack("<I", m.brightness)
    out += struct.pack("<IIH", m.direction, m.color_mode, len(m.colors))
    out += b"".join(pack_color(c) for c in m.colors)
    return out


def parse_controller(data: bytes, index: int, proto: int) -> ORGBController:
    r = _Reader(data)
    r.take("I")  # tamanho total
    dev_type = r.take("i")
    name = r.string()
    vendor = r.string() if proto >= 1 else ""
    description = r.string()
    version = r.string()
    serial = r.string()
    location = r.string()
    num_modes = r.take("H")
    active_mode = r.take("i")
    modes = [parse_mode(r, proto) for _ in range(num_modes)]
    zones = []
    for _ in range(r.take("H")):
        zname = r.string()
        ztype, lmin, lmax, lcount = r.take("iIII")
        matrix_len = r.take("H")
        matrix = None
        if matrix_len > 0:
            h, w = r.take("II")
            cells = [r.take("I") for _ in range(h * w)]
            matrix = (h, w, cells)
        if proto >= 4:
            for _ in range(r.take("H")):  # segmentos: lidos e ignorados
                r.string()
                r.take("iII")
        zones.append(ORGBZone(zname, ztype, lmin, lmax, lcount, matrix))
    led_names = []
    for _ in range(r.take("H")):
        led_names.append(r.string())
        r.take("I")
    colors = [r.color() for _ in range(r.take("H"))]
    return ORGBController(index, dev_type, name, vendor, description, version, serial, location,
                          active_mode, modes, zones, led_names, colors)


def leds_payload(colors: list[RGB]) -> bytes:
    """Corpo do comando UPDATELEDS: u32 tamanho | u16 n | n cores."""
    body = struct.pack("<H", len(colors)) + b"".join(pack_color(c) for c in colors)
    return struct.pack("<I", 4 + len(body)) + body


def mode_payload(mode_idx: int, mode: ORGBMode, proto: int = PROTOCOL) -> bytes:
    """Corpo do comando UPDATEMODE: u32 tamanho | i32 modo | descrição."""
    body = struct.pack("<i", mode_idx) + pack_mode(mode, proto)
    return struct.pack("<I", 4 + len(body)) + body


# --------------------------------------------------------------------------
# Núcleo embutido (biblioteca nativa)
# --------------------------------------------------------------------------
LIB_NAME = {"win32": "prisma_openrgb.dll", "darwin": "prisma_openrgb.dylib"}.get(sys.platform, "prisma_openrgb.so")

# Detectores que versões antigas (com driver próprio para Razer/Nollie) desligavam
# no OpenRGB.json do núcleo; write_openrgb_settings os religa.
DETECTOR_BY_USB = {
    (0x1532, 0x024E): "Razer Blackwidow V3",
    (0x1532, 0x025A): "Razer Blackwidow V3 Pro (Wired)",
    (0x1532, 0x025C): "Razer Blackwidow V3 Pro (Wireless)",
    (0x1532, 0x0A24): "Razer Blackwidow V3 TKL",
    (0x1532, 0x0258): "Razer Blackwidow V3 Mini (Wired)",
    (0x1532, 0x0271): "Razer Blackwidow V3 Mini (Wireless)",
    (0x3061, 0x4714): "Nollie 32CH",
    (0x3061, 0x4716): "Nollie 16CH",
    (0x16D2, 0x1F01): "Nollie 8CH",
    (0x16D2, 0x1F11): "Nollie 1CH",
    (0x16D2, 0x1616): "Nollie 28 12",
    (0x16D2, 0x1617): "Nollie 28 L1",
    (0x16D2, 0x1618): "Nollie 28 L2",
    (0x16D5, 0x4714): "Nollie 32_OS2",
    (0x16D5, 0x4716): "Nollie 16_OS2",
    (0x16D5, 0x1F01): "Nollie 8_OS2",
    (0x16D5, 0x1F11): "Nollie 1_OS2",
    (0x16D5, 0x2A32): "Nollie 32_OS2_1",
    (0x16D5, 0x2A16): "Nollie 16_OS2_1",
    (0x16D5, 0x2A08): "Nollie 8_OS2_1",
    (0x16D5, 0x2C08): "Prism8 8_OS2_1",
    (0x16D5, 0x2A01): "Nollie 1_OS2_1",
    (0x3A59, 0x92A8): "Nollie 8 Plus",
}


def find_library() -> Path | None:
    """Procura a biblioteca: variável de ambiente, executável congelado, pacote, build local."""
    candidates = []
    if os.environ.get("SYNTRA_OPENRGB_LIB"):
        candidates.append(Path(os.environ["SYNTRA_OPENRGB_LIB"]))
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates += [base / LIB_NAME, Path(sys.executable).parent / LIB_NAME]
    here = Path(__file__).resolve().parent.parent
    root = here.parent / "native"
    candidates += [here / "native" / LIB_NAME, root / "out" / LIB_NAME, root / "build" / LIB_NAME,
                   root / "build" / "RelWithDebInfo" / LIB_NAME, root / "build" / "Release" / LIB_NAME]
    return next((c for c in candidates if c.is_file()), None)


# O CH340 1A86:7523 é o display do Isengard, que o Syntra controla. Estes detectores do núcleo abrem
# essa porta para procurar outros aparelhos: com o display ali, a busca do OpenRGB nunca terminava
# (e a Commander Core XT e a RAM, já achadas, não apareciam).
ISENGARD_PORT_DETECTORS = ("Arctic RGB controller", "Skydimo Serial")


def write_openrgb_settings(config_dir: Path, disabled_detectors: list[str], extra: dict | None = None,
                           corsair_off: bool = False) -> None:
    """Ajusta o OpenRGB.json do núcleo embutido (detectores desligados etc.).

    ``corsair_off``: com os aparelhos Corsair pelo iCUE, o OpenRGB não pode abri-los (o iCUE perde o acesso).
    O núcleo escreve todos os detectores no arquivo na primeira execução; vale a partir da próxima abertura.
    """
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "OpenRGB.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    detectors = settings.setdefault("Detectors", {}).setdefault("detectors", {})
    for name in DETECTOR_BY_USB.values():
        detectors[name] = name not in disabled_detectors
    # lista completa dos detectores Corsair do núcleo: vale já na 1ª abertura (o arquivo ainda não tem os nomes).
    # Se o OpenRGB abrir o Commander Core, o keepalive dele briga com o iCUE e as fans não acendem pelo SDK.
    try:
        corsair = json.loads((Path(__file__).with_name("corsair_detectors.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        corsair = []
    for name in set(corsair) | {n for n in detectors if "corsair" in n.lower()}:
        detectors[name] = not corsair_off
    for name in ISENGARD_PORT_DETECTORS:
        detectors[name] = False
    for key, value in (extra or {}).items():
        settings[key] = value
    path.write_text(json.dumps(settings, indent=4), encoding="utf-8")


class EmbeddedOpenRGB:
    """Acesso ao núcleo do OpenRGB compilado dentro do app.

    O núcleo é um singleton em C++: inicializa uma vez por processo e só é
    encerrado na saída do app.
    """

    protocol = PROTOCOL

    def __init__(self, lib_path: Path, config_dir: Path) -> None:
        self.lib_path = lib_path
        self.config_dir = config_dir
        self._lib = ctypes.CDLL(str(lib_path))
        L = self._lib
        L.prisma_orgb_abi_version.restype = ctypes.c_int
        L.prisma_orgb_openrgb_version.restype = ctypes.c_char_p
        L.prisma_orgb_init.argtypes = [ctypes.c_char_p]
        L.prisma_orgb_is_detecting.restype = ctypes.c_int
        L.prisma_orgb_detection_percent.restype = ctypes.c_int
        L.prisma_orgb_list_version.restype = ctypes.c_uint32
        L.prisma_orgb_count.restype = ctypes.c_int
        L.prisma_orgb_describe.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32]
        L.prisma_orgb_describe.restype = ctypes.c_int
        L.prisma_orgb_update_leds.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        L.prisma_orgb_set_custom_mode.argtypes = [ctypes.c_int]
        L.prisma_orgb_update_mode.argtypes = [ctypes.c_int, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32]
        L.prisma_orgb_save_mode.argtypes = [ctypes.c_int]
        L.prisma_orgb_resize_zone.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        abi = L.prisma_orgb_abi_version()
        if abi != LIB_ABI_VERSION:
            raise RuntimeError(f"biblioteca do OpenRGB incompatível (ABI {abi}, esperado {LIB_ABI_VERSION})")
        self.version = L.prisma_orgb_openrgb_version().decode()
        self._lock = threading.RLock()
        self._started = False

    @property
    def connected(self) -> bool:
        return self._started

    def start(self) -> None:
        with self._lock:
            if not self._started:
                self._lib.prisma_orgb_init(str(self.config_dir).encode("utf-8"))
                self._started = True
                log.info("OpenRGB %s embutido iniciado (%s)", self.version, self.lib_path.name)

    def is_detecting(self) -> bool:
        return bool(self._lib.prisma_orgb_is_detecting())

    def detection_percent(self) -> int:
        return int(self._lib.prisma_orgb_detection_percent())

    def wait_detection(self) -> None:
        self._lib.prisma_orgb_wait_detection()

    def list_version(self) -> int:
        return int(self._lib.prisma_orgb_list_version())

    def rescan(self) -> None:
        with self._lock:
            self._lib.prisma_orgb_rescan()

    def controller_count(self) -> int:
        return int(self._lib.prisma_orgb_count())

    def controller(self, index: int) -> ORGBController:
        with self._lock:
            size = self._lib.prisma_orgb_describe(index, PROTOCOL, None, 0)
            if size < 0:
                raise IndexError(f"dispositivo {index} não existe")
            buf = ctypes.create_string_buffer(size)
            self._lib.prisma_orgb_describe(index, PROTOCOL, buf, size)
            return parse_controller(buf.raw[:size], index, PROTOCOL)

    def controllers(self) -> list[ORGBController]:
        if self.is_detecting():
            return []  # a lista muda durante a detecção; esperamos ela terminar
        return [self.controller(i) for i in range(self.controller_count())]

    def _check(self, rc: int, what: str) -> None:
        if rc != 0:
            raise RuntimeError(f"OpenRGB: falha em {what} (código {rc})")

    def update_leds(self, index: int, colors: list[RGB]) -> None:
        data = leds_payload(colors)
        with self._lock:
            self._check(self._lib.prisma_orgb_update_leds(index, data, len(data)), "atualizar LEDs")

    def set_custom_mode(self, index: int) -> None:
        with self._lock:
            self._check(self._lib.prisma_orgb_set_custom_mode(index), "modo direto")

    def update_mode(self, index: int, mode_idx: int, mode: ORGBMode) -> None:
        data = mode_payload(mode_idx, mode)
        with self._lock:
            self._check(self._lib.prisma_orgb_update_mode(index, PROTOCOL, data, len(data)), "trocar modo")

    def save_mode(self, index: int) -> None:
        # sem a trava: espera a fila deste aparelho, e os outros não podem parar enquanto isso
        rc = self._lib.prisma_orgb_save_mode(index)
        if rc == -3:
            raise RuntimeError("o aparelho não confirmou a gravação (a releitura veio diferente)")
        self._check(rc, "gravar na memória")

    def resize_zone(self, index: int, zone_idx: int, size: int) -> None:
        with self._lock:
            self._check(self._lib.prisma_orgb_resize_zone(index, zone_idx, size), "redimensionar zona")

    def shutdown(self) -> None:
        with self._lock:
            if self._started:
                self._lib.prisma_orgb_shutdown()
                self._started = False


# --------------------------------------------------------------------------
# Dispositivo
# --------------------------------------------------------------------------
class _NullTransport:
    def close(self) -> None:
        pass


def display_name(ctrl: ORGBController) -> str:
    """Nome para mostrar; alguns drivers (ex.: placas Gigabyte) às vezes não informam o nome."""
    for text in (ctrl.name, ctrl.description):
        if text and text.strip():
            return text.strip()
    kind = DEVICE_TYPES[ctrl.type] if 0 <= ctrl.type < len(DEVICE_TYPES) else DEVICE_TYPES[-1]
    return f"{ctrl.vendor.strip()} {kind}".strip() if ctrl.vendor and ctrl.vendor.strip() else kind


class OpenRGBDevice(ZoneOrder, Device):
    """Um dispositivo controlado pelo núcleo do OpenRGB embutido."""

    kind = "openrgb"

    def __init__(self, client, ctrl: ORGBController) -> None:
        super().__init__(_NullTransport(), display_name(ctrl), ctrl.serial)
        self.client = client
        self.ctrl = ctrl
        self._direct = False
        self._last: list | None = None   # último quadro enviado: quadro igual não vai de novo ao USB
        self._last_at = 0.0
        self._hw_mode: tuple[int, ORGBMode] | None = None  # modo do OpenRGB ativo
        self.order = list(range(len(ctrl.zones)))
        self._build_zones()

    @property
    def id(self) -> str:
        key = self.ctrl.serial or self.ctrl.location or str(self.ctrl.index)
        return f"openrgb:{self.ctrl.name}:{key}"

    @property
    def type_name(self) -> str:
        t = self.ctrl.type
        return DEVICE_TYPES[t] if 0 <= t < len(DEVICE_TYPES) else DEVICE_TYPES[-1]

    def _build_zones(self) -> None:
        self._zones: list[Zone] = []
        self._maps: list[list[int] | None] = []  # célula da grade -> índice global do LED
        start = 0
        for z in self.ctrl.zones:
            names = self.ctrl.led_names[start : start + z.leds_count]
            if z.type == ZONE_MATRIX and z.matrix and z.leds_count:
                h, w, cells = z.matrix
                grid = [start + c if c != NO_LED and c < z.leds_count else -1 for c in cells]
                labels = [_short(names[c - start]) if c >= 0 else "" for c in grid]
                full = [_full(names[c - start]) if c >= 0 else "" for c in grid]
                self._zones.append(Zone(z.name, h * w, (h, w), labels, full))
                self._maps.append(grid)
            else:
                self._zones.append(Zone(z.name, z.leds_count))
                self._maps.append(None)
            start += z.leds_count
        self.total_leds = start
        if sorted(self.order) != list(range(len(self._zones))):
            self.order = list(range(len(self._zones)))
        self._zones = [self._zones[k] for k in self.order]
        self._maps = [self._maps[k] for k in self.order]

    def _piece_count(self) -> int:
        return len(self.ctrl.zones)

    def _reorder(self) -> None:
        with self.lock:
            self._last = None
            self._build_zones()

    def can_move(self, i: int, j: int) -> bool:
        if commander_xt.is_xt(self.ctrl.name) and 0 in (i, j):  # a entrada RGB não é uma porta de fan
            return False
        return super().can_move(i, j)

    @property
    def zones(self) -> list[Zone]:
        return self._zones

    def zone_offsets(self) -> list[int]:
        out, start = [], 0
        for z in self.ctrl.zones:
            out.append(start)
            start += z.leds_count
        return [out[k] for k in self.order]

    def set_frame(self, frame: dict[int, list[RGB]]) -> None:
        colors = [BLACK] * self.total_leds
        offsets = self.zone_offsets()
        for zi, zone in enumerate(self._zones):
            src = frame.get(zi, [])
            grid = self._maps[zi]
            if grid is None:
                for i, c in enumerate(src[: zone.led_count]):
                    colors[offsets[zi] + i] = c
            else:
                for cell, led in enumerate(grid):
                    if led >= 0 and cell < len(src):
                        colors[led] = src[cell]
        with self.lock:
            if not self._direct:
                self.client.set_custom_mode(self.ctrl.index)
                self._direct = True
                self._last = None
            now = time.monotonic()
            if colors == self._last and now - self._last_at < 5.0:
                # nada mudou: poupa USB e CPU. Depois de 5 s um quadro igual vai de novo, se o motor mandar outro
                return  # (efeito parado só é enviado quando muda)
            self.client.update_leds(self.ctrl.index, colors)
            self._last, self._last_at = colors, now

    def invalidate(self) -> None:
        with self.lock:
            self._direct = False
            self._last = None

    # -- modos do próprio dispositivo (via OpenRGB) ---------------------------
    def hardware_effects(self) -> list[HardwareEffect]:
        # na Commander Core XT os modos além do direto só existem para gravar: escolher um não muda a luz ao vivo
        return [] if commander_xt.is_xt(self.name) else self._mode_effects()

    def _mode_effects(self) -> list[HardwareEffect]:
        out = []
        for i, m in enumerate(self.ctrl.modes):
            if m.name.lower() == "direct":
                continue
            ncolors = 0
            if m.flags & FLAG_HAS_MODE_SPECIFIC_COLOR:
                ncolors = max(1, min(2, m.colors_max or len(m.colors) or 1))
            elif m.flags & FLAG_HAS_PER_LED_COLOR:
                ncolors = 1
            has_dir = bool(m.flags & (FLAG_HAS_DIRECTION_LR | FLAG_HAS_DIRECTION_UD | FLAG_HAS_DIRECTION_HV))
            out.append(HardwareEffect(f"mode{i}", m.name, colors=ncolors,
                                      has_speed=bool(m.flags & FLAG_HAS_SPEED), has_direction=has_dir,
                                      has_brightness=bool(m.flags & FLAG_HAS_BRIGHTNESS)))
        return out

    def _mode_for(self, effect_id: str, colors: list[RGB] | None, speed: int, direction: int) -> tuple[int, ORGBMode, bool]:
        """(índice, modo pronto para enviar, se a cor vai LED por LED)."""
        idx = int(effect_id.removeprefix("mode"))
        base = self.ctrl.modes[idx]
        m = ORGBMode(**{**base.__dict__, "colors": list(base.colors)})
        colors = [c for c in (colors or []) if c is not None]
        if m.flags & FLAG_HAS_SPEED:
            frac = max(0.0, min(1.0, (speed - 1) / 7))
            m.speed = round(m.speed_min + (m.speed_max - m.speed_min) * frac)
        if m.flags & (FLAG_HAS_DIRECTION_LR | FLAG_HAS_DIRECTION_UD | FLAG_HAS_DIRECTION_HV):
            if m.flags & FLAG_HAS_DIRECTION_LR:
                m.direction = 0 if direction == 1 else 1
            elif m.flags & FLAG_HAS_DIRECTION_UD:
                m.direction = 2 if direction == 1 else 3
            else:
                m.direction = 4 if direction == 1 else 5
        per_led = False
        if colors and m.flags & FLAG_HAS_MODE_SPECIFIC_COLOR:
            n = max(m.colors_min, min(len(colors), m.colors_max or len(colors)))
            m.colors = (colors * n)[:n] if n else []
            m.color_mode = COLORS_MODE_SPECIFIC
        elif colors and m.flags & FLAG_HAS_PER_LED_COLOR:
            m.color_mode = COLORS_PER_LED
            per_led = True
        return idx, m, per_led

    def apply_hardware_effect(self, effect_id: str, colors: list[RGB] | None = None, speed: int = 2, direction: int = 1) -> None:
        idx, m, per_led = self._mode_for(effect_id, colors, speed, direction)
        colors = [c for c in (colors or []) if c is not None]
        with self.lock:
            self._direct = False
            self._last = None
            self._hw_mode = (idx, m)
            self.client.update_mode(self.ctrl.index, idx, m)
            if per_led:
                self.client.update_leds(self.ctrl.index, [colors[0]] * self.total_leds)

    def memory_effects(self) -> list[HardwareEffect]:
        flags = FLAG_MANUAL_SAVE | FLAG_AUTOMATIC_SAVE
        return [e for e in self._mode_effects() if self.ctrl.modes[int(e.id.removeprefix("mode"))].flags & flags]

    def store_memory(self, effect_id: str, colors: list[RGB], speed: int = 2, direction: int = 1, brightness: float = 1.0,
                     zone_colors: dict[int, RGB] | None = None) -> None:
        if effect_id not in {e.id for e in self.memory_effects()}:
            raise RuntimeError("este aparelho não guarda esse efeito")
        idx, m, per_led = self._mode_for(effect_id, colors, speed, direction)
        level = max(0.0, min(1.0, brightness))
        if m.flags & FLAG_HAS_BRIGHTNESS:
            m.brightness = round(m.brightness_min + (m.brightness_max - m.brightness_min) * level)
        else:
            m.colors = [c.scaled(level) for c in m.colors]
        leds = [colors[0].scaled(level)] * self.total_leds if per_led else []
        if per_led:
            for zi, start in enumerate(self.zone_offsets()):
                c = (zone_colors or {}).get(zi)
                if c is not None:
                    n = self.ctrl.zones[self.order[zi]].leds_count
                    leds[start:start + n] = [c.scaled(level)] * n
        with self.lock:
            self._direct = False   # o próximo quadro volta ao modo direto, que não mexe no que foi gravado
            self._last = None
            self.client.update_mode(self.ctrl.index, idx, m)
            if per_led:
                self.client.update_leds(self.ctrl.index, leds)
            self.client.save_mode(self.ctrl.index)

    def on_software_mode(self) -> None:
        self._hw_mode = None

    def set_brightness(self, value: float) -> bool:
        """Só existe brilho por hardware em alguns modos do OpenRGB; no modo direto o app escala as cores."""
        if self._hw_mode is None:
            return False
        idx, m = self._hw_mode
        if not m.flags & FLAG_HAS_BRIGHTNESS:
            return False
        m.brightness = round(m.brightness_min + (m.brightness_max - m.brightness_min) * max(0.0, min(1.0, value)))
        with self.lock:
            self.client.update_mode(self.ctrl.index, idx, m)
        return True

    # -- zonas de tamanho configurável (headers ARGB) ------------------------
    def resizable_zones(self) -> list[tuple[int, int, int]]:
        zones = [self.ctrl.zones[k] for k in self.order]
        return [(i, z.leds_min, z.leds_max) for i, z in enumerate(zones) if z.leds_min != z.leds_max]

    def resize_zones(self, sizes: dict[int, int]) -> None:
        with self.lock:
            for pos, size in sizes.items():
                zi = self.order[pos]
                z = self.ctrl.zones[zi]
                size = max(z.leds_min, min(z.leds_max, int(size)))
                if size != z.leds_count:
                    self.client.resize_zone(self.ctrl.index, zi, size)
            self.ctrl = self.client.controller(self.ctrl.index)
            self._direct = False
            self._last = None
            self._build_zones()

    def close(self) -> None:
        pass  # o núcleo é compartilhado e encerrado pelo gerenciador


_KEY_ABBREV = {
    "Escape": "Esc", "Print Screen": "PrtSc", "Scroll Lock": "ScrLk", "Pause/Break": "Pause",
    "Backspace": "Bksp", "Insert": "Ins", "Page Up": "PgUp", "Page Down": "PgDn", "Delete": "Del",
    "Caps Lock": "Caps", "Left Shift": "Shift", "Right Shift": "Shift", "Left Control": "Ctrl",
    "Right Control": "Ctrl", "Left Windows": "Win", "Right Windows": "Win", "Left Alt": "Alt",
    "Right Alt": "AltGr", "Left Fn": "Fn", "Right Fn": "Fn", "Up Arrow": "↑", "Down Arrow": "↓",
    "Left Arrow": "←", "Right Arrow": "→", "Num Lock": "Num", "Number Pad Enter": "Ent",
    "Enter (ISO)": "Enter", "Windows Lock": "WinLk", "Media Play/Pause": "⏯", "Media Previous": "⏮",
    "Media Next": "⏭", "Media Stop": "⏹", "Media Mute": "Mute", "Media Volume -": "Vol-",
    "Media Volume +": "Vol+", "Brightness": "Brilho",
}


def _full(name: str) -> str:
    """Nome completo e único da tecla, sem o prefixo ("Key: Left Control" -> "Left Control")."""
    for prefix in ("Key: ", "Keyboard "):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _short(name: str) -> str:
    """Rótulo curto para a tecla/LED desenhado na prévia."""
    for prefix in ("Key: ", "Keyboard ", "LED "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    if name in _KEY_ABBREV:
        return _KEY_ABBREV[name]
    if name.startswith("Number Pad "):
        return name[len("Number Pad "):]
    name = name.replace(" (ANSI)", "").replace(" (ISO)", "")
    return name if len(name) <= 6 else name[:6]
