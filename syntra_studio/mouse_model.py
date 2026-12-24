"""Rascunho de configuração do Redragon Vampire Elite M686 (sem Qt).

Reproduz o que o software oficial v3.1 mostra (luz, DPI, polling, botões, macros, 5 perfis; telas e ``text.xml`` enviados
pelo usuário). O que vai ao mouse (DPI, luz, polling e botões) é decidido em ``mouse_mem``; o resto (macros, logo) fica só aqui
(``docs/hardware/redragon-m686-mouse.md``).
O rascunho fica no ``ui.json`` do Syntra (``devices["periph:..."]["mouse"]``) e pode ser exportado/importado como arquivo.

Brilho e velocidade são guardados em 0-100 (escala da tela); a conversão para os valores do mouse (o software oficial
usa 3-255 para velocidade, menor = mais rápido) só será definida quando o protocolo estiver confirmado.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

from .color import RGB

LED_EFFECTS = (("steady", "Fixo"), ("breathing", "Respiração"), ("neon", "Neon"), ("streaming", "Fluxo"), ("off", "Desligado"))
DPI_EFFECTS = (("steady", "Fixo"), ("breathing", "Respiração"), ("off", "Desligado"))
POLLING_RATES = (125, 250, 500, 1000)
DPI_MIN, DPI_MAX, DPI_STEP = 100, 16000, 100
PROFILE_COUNT = 5
BUTTON_COUNT = 8
DPI_STAGE_COUNT = 5
# funções de botão do software oficial que o rascunho consegue representar sem captura de teclas
BUTTON_ACTIONS = (
    ("keep", "Manter como está no mouse"), ("off", "Desativado"), ("left", "Botão esquerdo"), ("right", "Botão direito"), ("middle", "Botão do meio"), ("back", "Voltar"),
    ("forward", "Avançar"), ("double_click", "Duplo clique"), ("triple_click", "Três cliques"), ("fire", "Tecla de fogo"),
    ("dpi_up", "DPI +"), ("dpi_down", "DPI −"), ("dpi_cycle", "Alternar DPI"), ("dpi_lock", "Travar DPI"),
    ("rgb_toggle", "Ligar/apagar a luz"), ("polling_switch", "Trocar taxa de polling"), ("profile_switch", "Trocar perfil"),
    ("macro", "Macro"),
)
# atribuição de partida (ordem dos 8 botões do software oficial, ver ``mouse_mem.BUTTON_SLOTS``); a leitura do mouse manda
DEFAULT_BUTTONS = ("left", "right", "middle", "forward", "back", "keep", "dpi_up", "dpi_down")
DEFAULT_DPI = ((1000, "#ff1744"), (2000, "#1e5bff"), (4000, "#00e63c"), (8000, "#ffe600"), (16000, "#ff8a00"))
REPEAT_MODES = (("once", "Uma vez"), ("until_release", "Até soltar a tecla"), ("until_press", "Até apertar outra tecla"),
                ("times", "Número de vezes"))

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _color(v, default: str) -> str:
    s = str(v or "").strip()
    return s.lower() if _HEX.match(s) else default


def _clamp(v, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _key(v, options, default: str) -> str:
    v = str(v)
    return v if any(v == k for k, _ in options) else default


def snap_dpi(v) -> int:
    n = _clamp(v, DPI_MIN, DPI_MAX, 1000)
    return max(DPI_MIN, min(DPI_MAX, int(n / DPI_STEP + 0.5) * DPI_STEP))


@dataclass
class Light:
    effect: str = "streaming"
    brightness: int = 100
    speed: int = 50
    color: str = "#ff1744"
    logo_effect: str = "steady"

    @classmethod
    def from_dict(cls, d) -> "Light":
        d = d if isinstance(d, dict) else {}
        return cls(_key(d.get("effect"), LED_EFFECTS, "streaming"), _clamp(d.get("brightness"), 0, 100, 100),
                   _clamp(d.get("speed"), 0, 100, 50), _color(d.get("color"), "#ff1744"),
                   _key(d.get("logo_effect"), LED_EFFECTS, "steady"))

    def rgb(self) -> RGB:
        return RGB.from_hex(self.color)


@dataclass
class DpiStage:
    enabled: bool = True
    value: int = 1000
    color: str = "#ff1744"

    @classmethod
    def from_dict(cls, d, default: tuple[int, str]) -> "DpiStage":
        d = d if isinstance(d, dict) else {}
        return cls(bool(d.get("enabled", True)), snap_dpi(d.get("value", default[0])), _color(d.get("color"), default[1]))


@dataclass
class Macro:
    name: str = "Macro"
    repeat: str = "once"
    times: int = 1
    auto_delay: bool = True

    @classmethod
    def from_dict(cls, d) -> "Macro":
        d = d if isinstance(d, dict) else {}
        return cls(str(d.get("name") or "Macro")[:40], _key(d.get("repeat"), REPEAT_MODES, "once"),
                   _clamp(d.get("times"), 1, 999, 1), bool(d.get("auto_delay", True)))


@dataclass
class ButtonMap:
    action: str = "left"
    macro: int = -1   # índice em ``MouseProfile.macros`` quando ``action == "macro"``

    @classmethod
    def from_dict(cls, d, default: str) -> "ButtonMap":
        d = d if isinstance(d, dict) else {}
        return cls(_key(d.get("action"), BUTTON_ACTIONS, default), _clamp(d.get("macro"), -1, 999, -1))


@dataclass
class MouseProfile:
    name: str = ""
    light: Light = field(default_factory=Light)
    dpi: list[DpiStage] = field(default_factory=lambda: [DpiStage(True, v, c) for v, c in DEFAULT_DPI])
    dpi_active: int = 0
    dpi_effect: str = "breathing"
    dpi_effect_speed: int = 50
    polling: int = 1000
    buttons: list[ButtonMap] = field(default_factory=lambda: [ButtonMap(a) for a in DEFAULT_BUTTONS])
    macros: list[Macro] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d, index: int = 0) -> "MouseProfile":
        d = d if isinstance(d, dict) else {}
        stages = d.get("dpi") if isinstance(d.get("dpi"), list) else []
        buttons = d.get("buttons") if isinstance(d.get("buttons"), list) else []
        macros = d.get("macros") if isinstance(d.get("macros"), list) else []
        polling = _clamp(d.get("polling"), 0, 100000, 1000)
        prof = cls(
            name=str(d.get("name") or f"Perfil {index + 1}")[:40],
            light=Light.from_dict(d.get("light")),
            dpi=[DpiStage.from_dict(stages[i] if i < len(stages) else None, DEFAULT_DPI[i]) for i in range(DPI_STAGE_COUNT)],
            dpi_active=_clamp(d.get("dpi_active"), 0, DPI_STAGE_COUNT - 1, 0),
            dpi_effect=_key(d.get("dpi_effect"), DPI_EFFECTS, "breathing"),
            dpi_effect_speed=_clamp(d.get("dpi_effect_speed"), 0, 100, 50),
            polling=polling if polling in POLLING_RATES else 1000,
            buttons=[ButtonMap.from_dict(buttons[i] if i < len(buttons) else None, DEFAULT_BUTTONS[i])
                     for i in range(BUTTON_COUNT)],
            macros=[Macro.from_dict(m) for m in macros[:50]],
        )
        for i, b in enumerate(prof.buttons):   # macro apagado ou índice fora da lista não deixa o botão apontando para o nada
            if b.action == "macro" and not 0 <= b.macro < len(prof.macros):
                b.action, b.macro = DEFAULT_BUTTONS[i], -1
        return prof

    def to_dict(self) -> dict:
        from dataclasses import asdict
        return asdict(self)

    def enabled_dpi(self) -> list[int]:
        """Índices dos estágios ligados (o software oficial exige ao menos um)."""
        return [i for i, s in enumerate(self.dpi) if s.enabled]


@dataclass
class MouseDraft:
    active: int = 0
    profiles: list[MouseProfile] = field(default_factory=lambda: [MouseProfile(name=f"Perfil {i + 1}") for i in range(PROFILE_COUNT)])

    @classmethod
    def from_dict(cls, d) -> "MouseDraft":
        d = d if isinstance(d, dict) else {}
        raw = d.get("profiles") if isinstance(d.get("profiles"), list) else []
        return cls(_clamp(d.get("active"), 0, PROFILE_COUNT - 1, 0),
                   [MouseProfile.from_dict(raw[i] if i < len(raw) else None, i) for i in range(PROFILE_COUNT)])

    def to_dict(self) -> dict:
        return {"active": self.active, "profiles": [p.to_dict() for p in self.profiles]}

    @property
    def current(self) -> MouseProfile:
        return self.profiles[self.active]


FILE_TAG = "syntra-mouse-profile"


def export_profile(profile: MouseProfile) -> str:
    return json.dumps({"format": FILE_TAG, "version": 1, "profile": profile.to_dict()}, ensure_ascii=False, indent=2)


def import_profile(text: str, index: int = 0) -> MouseProfile:
    """Lê um perfil exportado pelo Syntra; levanta ``ValueError`` se o arquivo não for um."""
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise ValueError("o arquivo não é um perfil do Syntra Studio") from e
    if not isinstance(raw, dict) or raw.get("format") != FILE_TAG or not isinstance(raw.get("profile"), dict):
        raise ValueError("o arquivo não é um perfil do Syntra Studio")
    return MouseProfile.from_dict(raw["profile"], index)


def preview_colors(light: Light, n: int = 24) -> list[RGB]:
    """Cores só para a prévia na tela (a animação real é do firmware): fixa/respiração usam a cor; neon e fluxo, o arco-íris."""
    if light.effect == "off" or light.brightness <= 0:
        return [RGB(0, 0, 0)] * n
    k = light.brightness / 100
    if light.effect in ("neon", "streaming"):
        return [RGB.from_hsv(i / n).scaled(k) for i in range(n)]
    return [light.rgb().scaled(k)] * n


ANIMATED = ("breathing", "neon", "streaming")


def live_colors(effect: str, color: str, brightness: int, speed: int, t: float, n: int = 12) -> list[RGB]:
    """Cores da luz no instante ``t`` (segundos), de cima para baixo. É só a prévia na tela: a animação real é do firmware,
    e o ritmo aqui é aproximado."""
    k = max(0, min(100, brightness)) / 100
    if effect == "off" or k == 0:
        return [RGB(0, 0, 0)] * n
    period = 8.0 - 6.5 * max(0, min(100, speed)) / 100      # segundos por volta: 8 no mais lento, 1,5 no mais rápido
    phase = (t / period) % 1.0
    if effect == "streaming":
        return [RGB.from_hsv((i / n * .75 - phase) % 1.0).scaled(k) for i in range(n)]
    if effect == "neon":
        return [RGB.from_hsv(phase).scaled(k)] * n
    if effect == "breathing":
        k *= .5 - .5 * math.cos(2 * math.pi * phase)
    return [RGB.from_hex(color).scaled(k)] * n


def battery_text(level: int | None) -> str:
    """Texto da bateria (percentual lido do mouse); ``None`` = ainda sem leitura."""
    if level is None:
        return "Bateria: sem leitura"
    return f"Bateria: {max(0, min(100, int(level)))}%"
