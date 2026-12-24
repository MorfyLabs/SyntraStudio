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
BALANCE = 0x62     # rodinha jogo/voz (só leitura): 0 a 16, meio em 8 (o programa da JBL usa máximo 16)
BALANCE_MAX = 16


def mix(raw: int) -> tuple[int, int]:
    """(voz %, jogo %) para a posição da rodinha: no meio os dois ficam em 100; virando, um lado abaixa.

    Qual lado é a voz ainda não foi conferido no fone."""
    half = BALANCE_MAX / 2
    raw = min(BALANCE_MAX, max(0, raw))
    return round(min(1.0, raw / half) * 100), round(min(1.0, (BALANCE_MAX - raw) / half) * 100)
# o que o Syntra pode escrever. Reset de fábrica (0x60), reinício e firmware ficam de fora
WRITE_ALLOWED = frozenset({LIGHT_SET, ANIMATION, KEYFRAME, SIDETONE_SET, AUTO_OFF})

LOGO = 0
EFFECTS = (("solid", "Fixa", 1), ("breathing", "Respiração", 0), ("wave", "Onda", 2), ("glitch", "Glitch", 3))
SPEEDS = (("0.5x", 100), ("1x", 75), ("1.5x", 50), ("2x", 25))
SIDETONE = (("0", "Desligado"), ("1", "Baixo"), ("2", "Médio"), ("3", "Alto"))
AUTO_OFF_CHOICES = (("0", "Nunca"), ("6", "30 min"), ("12", "1 hora"), ("24", "2 horas"))
SEGMENTS = 10        # o efeito é dividido em 10 pedaços; cada bloco começa num deles (até 10 blocos)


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
    """O que a pessoa escolheu para a luz do logo. ``keys`` são os blocos do modo personalizado."""
    on: bool = True
    preset: str = "sound"          # chave de PRESETS ou "custom"
    speed: int = 75
    keys: list[Key] = field(default_factory=lambda: [Key("#ff6a00", "solid", 0)])

    @classmethod
    def from_dict(cls, data: object) -> "Light":
        d = data if isinstance(data, dict) else {}
        out = cls()
        out.on = bool(d.get("on", True))
        if d.get("preset") in PRESETS or d.get("preset") == "custom":
            out.preset = d["preset"]
        if d.get("speed") in {v for _n, v in SPEEDS}:
            out.speed = d["speed"]
        effects = {k for k, _n, _v in EFFECTS}
        keys: dict[int, Key] = {}
        for item in d.get("keys") if isinstance(d.get("keys"), list) else []:
            if not (isinstance(item, list) and len(item) == 3):
                continue
            color, effect, start = item
            if (isinstance(color, str) and _rgb(color) is not None and effect in effects
                    and isinstance(start, int) and 0 <= start < SEGMENTS):
                keys[start] = Key(color.lower(), effect, start)
        if keys:
            blocks = [keys[s] for s in sorted(keys)]
            out.keys = [Key(blocks[0].color, blocks[0].effect, 0), *blocks[1:]]
        return out

    def to_dict(self) -> dict:
        return {"on": self.on, "preset": self.preset, "speed": self.speed,
                "keys": [[k.color, k.effect, k.start] for k in self.keys]}

    def frames(self) -> tuple[int, tuple[Key, ...]]:
        """(velocidade, blocos) a enviar."""
        if self.preset != "custom":
            _name, speed, keys = PRESETS[self.preset]
            return speed, keys
        return self.speed, tuple(self.keys)

    # -- edição dos blocos: mexer num efeito pronto passa para o personalizado, partindo dele ----------------------
    def customize(self) -> None:
        if self.preset != "custom":
            speed, keys = self.frames()
            self.preset, self.keys = "custom", list(keys)
            self.speed = min((v for _n, v in SPEEDS), key=lambda v: abs(v - speed))

    def length(self, i: int) -> int:
        _speed, keys = self.frames()
        return (keys[i + 1].start if i + 1 < len(keys) else SEGMENTS) - keys[i].start

    def split(self, i: int) -> bool:
        """A tesoura: divide o bloco ao meio."""
        size = self.length(i)
        if size < 2:
            return False
        self.customize()
        k = self.keys[i]
        self.keys.insert(i + 1, Key(k.color, k.effect, k.start + size // 2))
        return True

    def remove(self, i: int) -> bool:
        """A lixeira: o bloco vizinho ocupa o lugar."""
        if len(self.frames()[1]) < 2:
            return False
        self.customize()
        del self.keys[i]
        first = self.keys[0]
        self.keys[0] = Key(first.color, first.effect, 0)
        return True

    def set_key(self, i: int, color: str | None = None, effect: str | None = None) -> None:
        self.customize()
        k = self.keys[i]
        self.keys[i] = Key((color or k.color).lower(), effect or k.effect, k.start)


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
