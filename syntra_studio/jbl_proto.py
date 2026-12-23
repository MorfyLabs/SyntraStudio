"""Protocolo HID "HIDV1" do fone JBL Quantum 610 (dongle ``0ECB:205C``), sem Qt e sem USB.

Tudo é Feature Report ``[ID][valores]`` na coleção de usage page ``0xFF13``. Só as configurações que ficam no
próprio fone estão aqui: equalizador, som espacial, Footstep Booster e redução de ruído são processados pelo
driver da JBL no PC, não pelo fone. Ver ``docs/hardware/jbl-quantum-610.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

VID, PID = 0x0ECB, 0x205C
USB_ID = "0ECB:205C"
USAGE_PAGE = 0xFF13

BATTERY, FIRMWARE, LIGHT_GET, LIGHT_SET, ANIMATION, KEYFRAME = 0x49, 0x51, 0x4A, 0x4B, 0x4C, 0x4D
SIDETONE_GET, SIDETONE_SET, CONNECTED, AUTO_OFF = 0x5C, 0x5D, 0x68, 0x75
# o que o Syntra pode escrever. Reset de fábrica (0x60), reinício e firmware ficam de fora
WRITE_ALLOWED = frozenset({LIGHT_SET, ANIMATION, KEYFRAME, SIDETONE_SET, AUTO_OFF})

LOGO = 0
EFFECTS = (("solid", "Fixa", 1), ("breathing", "Respiração", 0), ("wave", "Onda", 2), ("glitch", "Glitch", 3))
SPEEDS = (("0.5x", 100), ("1x", 75), ("1.5x", 50), ("2x", 25))
SIDETONE = (("0", "Desligado"), ("1", "Baixo"), ("2", "Médio"), ("3", "Alto"))
AUTO_OFF_CHOICES = (("0", "Nunca"), ("6", "30 min"), ("12", "1 hora"), ("24", "2 horas"))
MAX_COLORS, SEGMENTS = 5, 10


@dataclass(frozen=True)
class Key:
    color: str
    effect: str
    start: int


# os efeitos prontos do software da JBL para o Quantum 610
PRESETS: dict[str, tuple[str, int, tuple[Key, ...]]] = {
    "sound": ("Sound is survival", 100, tuple(Key(c, "wave", i * 2) for i, c in enumerate(
        ("#33ffcc", "#33ffcc", "#ff00cc", "#33ffcc", "#33ffcc")))),
    "dystopia": ("Dystopia", 100, (Key("#ff1900", "breathing", 0), Key("#ff7f00", "breathing", 5))),
    "sniper": ("Sniper", 100, (Key("#4d8000", "breathing", 0), Key("#000000", "breathing", 4),
                               Key("#008049", "breathing", 7))),
    "spectrum": ("Spectrum", 60, tuple(Key(c, "breathing", i * 2) for i, c in enumerate(
        ("#1eff00", "#ff0000", "#bf0086", "#3300ff", "#00ffff")))),
}


@dataclass
class Light:
    """O que a pessoa escolheu para a luz do logo."""
    on: bool = True
    preset: str = "sound"          # chave de PRESETS ou "custom"
    effect: str = "solid"
    speed: int = 75
    colors: list[str] = field(default_factory=lambda: ["#ff6a00"])

    @classmethod
    def from_dict(cls, data: object) -> "Light":
        d = data if isinstance(data, dict) else {}
        out = cls()
        out.on = bool(d.get("on", True))
        if d.get("preset") in PRESETS or d.get("preset") == "custom":
            out.preset = d["preset"]
        if d.get("effect") in {k for k, _n, _v in EFFECTS}:
            out.effect = d["effect"]
        if d.get("speed") in {v for _n, v in SPEEDS}:
            out.speed = d["speed"]
        colors = d.get("colors")
        if isinstance(colors, list):
            valid = [c.lower() for c in colors if isinstance(c, str) and _rgb(c) is not None]
            out.colors = valid[:MAX_COLORS] or out.colors
        return out

    def to_dict(self) -> dict:
        return {"on": self.on, "preset": self.preset, "effect": self.effect, "speed": self.speed,
                "colors": list(self.colors)}

    def frames(self) -> tuple[int, tuple[Key, ...]]:
        """(velocidade, quadros) a enviar."""
        if self.preset != "custom":
            _name, speed, keys = PRESETS[self.preset]
            return speed, keys
        n = len(self.colors)
        return self.speed, tuple(Key(c, self.effect, i * SEGMENTS // n) for i, c in enumerate(self.colors))


def _rgb(color: str) -> tuple[int, int, int] | None:
    if len(color) != 7 or color[0] != "#":
        return None
    try:
        return int(color[1:3], 16), int(color[3:5], 16), int(color[5:], 16)
    except ValueError:
        return None


def light_reports(light: Light) -> list[bytes]:
    """Animação e quadros do logo, na ordem do software oficial (ligar e desligar é à parte, ``LIGHT_SET``)."""
    speed, keys = light.frames()
    effect_byte = {k: v for k, _n, v in EFFECTS}
    out = [bytes((ANIMATION, LOGO, speed, len(keys)))]
    out += [bytes((KEYFRAME, LOGO, i, *_rgb(k.color), effect_byte[k.effect], k.start)) for i, k in enumerate(keys)]
    return out


def value_of(reply: bytes | None, report_id: int, size: int = 1) -> bytes | None:
    """Os bytes de valor de uma resposta, ou ``None`` se ela não for do ID pedido."""
    if not reply or len(reply) < 1 + size or reply[0] != report_id:
        return None
    return reply[1:1 + size]


def firmware_text(value: bytes) -> str:
    """12 bytes: (build, minor, major) de 4 chips."""
    return " / ".join(f"{value[i + 2]}.{value[i + 1]}.{value[i]}" for i in range(0, len(value) - 2, 3)
                      if any(value[i:i + 3]))
