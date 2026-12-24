"""Equalizador do fone e do microfone pelo Equalizer APO (programa gratuito à parte, instalado pela pessoa).

O Syntra não processa áudio: escreve ``syntra_jbl.txt`` na pasta de configuração do APO, que aplica ao vivo, e
acrescenta um ``Include`` no fim do ``config.txt`` (guardando uma cópia antes da primeira mudança)."""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

DOWNLOAD = "https://sourceforge.net/projects/equalizerapo/"
FILE, INCLUDE = "syntra_jbl.txt", "Include: syntra_jbl.txt"
BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
MIC_BANDS = (200, 500, 2000, 4000, 6000)
LIMIT = 12
# "cs2" é o perfil que o usuário usa no programa da JBL
PRESETS = {"flat": ("Plano", (0,) * 10), "cs2": ("CS2", (-6, -4, -3, -2, 2, 3, 4, 4, 3, 0))}
FOOTSTEP = (0, 0, 0, 0, 0, 0, 2, 2, 1, 0)     # por nível: reforço onde os passos se destacam (aproximação)


@dataclass
class Sound:
    """Ajustes de som guardados pelo Syntra."""
    on: bool = False
    preset: str = "flat"
    bands: list[int] = field(default_factory=lambda: [0] * len(BANDS))
    footstep: int = 0                                          # 0 desligado, 1 a 3
    mic_on: bool = False
    mic_bands: list[int] = field(default_factory=lambda: [0] * len(MIC_BANDS))

    @classmethod
    def from_dict(cls, data: object) -> "Sound":
        d = data if isinstance(data, dict) else {}

        def gains(value, size: int) -> list[int]:
            if isinstance(value, list) and len(value) == size and all(isinstance(v, int) for v in value):
                return [max(-LIMIT, min(LIMIT, v)) for v in value]
            return [0] * size

        out = cls(on=bool(d.get("on")), mic_on=bool(d.get("mic_on")), bands=gains(d.get("bands"), len(BANDS)),
                  mic_bands=gains(d.get("mic_bands"), len(MIC_BANDS)))
        if d.get("preset") in PRESETS or d.get("preset") == "custom":
            out.preset = d["preset"]
        if d.get("footstep") in (0, 1, 2, 3):
            out.footstep = d["footstep"]
        return out

    def to_dict(self) -> dict:
        return {"on": self.on, "preset": self.preset, "bands": list(self.bands), "footstep": self.footstep,
                "mic_on": self.mic_on, "mic_bands": list(self.mic_bands)}

    def output_bands(self) -> list[int]:
        return list(PRESETS[self.preset][1]) if self.preset in PRESETS else list(self.bands)

    def set_band(self, i: int, value: int) -> None:
        self.bands = self.output_bands()
        self.preset = "custom"
        self.bands[i] = max(-LIMIT, min(LIMIT, value))


def _curve(freqs, gains) -> list[str]:
    peak = max(0, *gains)     # abaixa o volume na mesma medida do maior reforço, para não distorcer
    return [f"Preamp: {-peak} dB", "GraphicEQ: " + "; ".join(f"{f} {g}" for f, g in zip(freqs, gains))]


def text(sound: Sound) -> str:
    lines = ["# gerado pelo Syntra Studio"]
    if sound.on or sound.footstep:
        base = sound.output_bands() if sound.on else [0] * len(BANDS)
        lines += ["Device: Quantum 610", "Stage: post-mix",
                  *_curve(BANDS, [b + f * sound.footstep for b, f in zip(base, FOOTSTEP)])]
    if sound.mic_on:
        lines += ["Device: Quantum 610", "Stage: capture", *_curve(MIC_BANDS, sound.mic_bands)]
    return "\n".join([*lines, "Device: all", "Stage: post-mix capture", ""])


def config_dir() -> Path | None:
    """Pasta de configuração do Equalizer APO, ou ``None`` se ele não está instalado."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            path = Path(winreg.QueryValueEx(key, "ConfigPath")[0])
    except OSError:
        return None
    return path if path.is_dir() else None


def apply(sound: Sound, folder: Path) -> None:
    (folder / FILE).write_text(text(sound), encoding="utf-8")
    main = folder / "config.txt"
    current = main.read_text(encoding="utf-8", errors="replace") if main.exists() else ""
    if INCLUDE not in current.splitlines():
        backup = folder / "config.antes-do-syntra.txt"
        if main.exists() and not backup.exists():
            backup.write_bytes(main.read_bytes())
        with main.open("a", encoding="utf-8") as f:
            f.write(("" if not current or current.endswith("\n") else "\n") + INCLUDE + "\n")
