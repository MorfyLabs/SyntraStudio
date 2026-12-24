"""Luz guardada na memória do aparelho: nomes em português e qual efeito combina com o que está na tela (sem Qt)."""

from __future__ import annotations

OFF = "off"
# nome no driver (minúsculo) -> nome na tela
NAMES = {
    "static": "Cor fixa", "custom": "Cor fixa", "breathing": "Respiração", "color pulse": "Respiração",
    "color shift": "Troca entre duas cores", "color cycle": "Ciclo de cores", "spectrum cycle": "Ciclo de cores",
    "rainbow": "Arco-íris", "rainbow wave": "Onda arco-íris", "wave": "Onda", "wave 1": "Onda 1", "wave 2": "Onda 2",
    "wave 3": "Onda 3", "wave 4": "Onda 4", "color wave": "Onda de cor", "flashing": "Piscando",
    "double flash": "Piscada dupla", "random": "Aleatório", "visor": "Vaivém", "rain": "Chuva", "marquee": "Letreiro",
    "sequential": "Sequencial",
    # Commander Core XT: cores sorteadas pela própria controladora
    "spiral rainbow": "Arco-íris em espiral", "color warp": "Distorção de cores",
    "random color shift": "Troca de cores (sorteadas)", "random color pulse": "Respiração (cores sorteadas)",
    "random color wave": "Onda de cores (sorteadas)", "random arc": "Arco (cores sorteadas)",
    "random heartbeat": "Batimento (cores sorteadas)", "random rain": "Chuva (cores sorteadas)",
    "random sequential": "Sequencial (cores sorteadas)", "random strobing": "Piscando (cores sorteadas)",
    "random visor": "Vaivém (cores sorteadas)",
}
_SOLID = ("custom", "static")
# efeito do Syntra -> nomes que servem, do mais parecido para o menos
_LIKE = {
    "breathing": ("breathing", "color pulse", "random color pulse"),
    "rainbow": ("rainbow wave", "wave", "rainbow", "color cycle", "spectrum cycle"),
    "spectrum": ("color cycle", "spectrum cycle", "rainbow", "rainbow wave"),
    "color_wave": ("color wave", "wave", "random color wave"),
    "canvas": ("rainbow wave", "wave", "rainbow", "color cycle"),
}


def _find(effects, names) -> str:
    by_name = {e.name.lower(): e.id for e in reversed(effects)}
    return next((by_name[n] for n in names if n in by_name), "")


def solid(effects) -> str:
    """Id do modo de cor fixa, ou vazio."""
    return _find(effects, _SOLID)


def options(effects) -> list[tuple[str, str]]:
    """(id, nome) de cada escolha; "Apagado" é cor fixa preta."""
    out = [(e.id, NAMES.get(e.name.lower(), e.name)) for e in effects]
    return out + [(OFF, "Apagado")] if solid(effects) else out


def suggest(effects, mode: str) -> str:
    """A escolha mais parecida com o efeito de agora (``DeviceSettings.mode``)."""
    kind, _, eff = mode.partition(":")
    eff = eff or kind
    if kind == "hw" and any(e.id == eff for e in effects):
        return eff
    if eff == "off" and solid(effects):
        return OFF
    return _find(effects, _LIKE.get(eff, ())) or solid(effects) or (effects[0].id if effects else "")
