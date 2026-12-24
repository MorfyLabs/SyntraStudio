"""Corsair Commander Core XT pelo núcleo embutido: tipo de fan de cada porta RGB de 4 pinos.

O tipo segue o número de LEDs da porta (o driver do núcleo faz a mesma conta em ``native/patch_commander_xt.py``).
Fans comuns ligadas com adaptador não se identificam: a pessoa escolhe o tipo, como na configuração manual do iCUE.
"""

from __future__ import annotations

NAME = "Corsair Commander Core XT"
HEADER = "Corsair RGB Header"

# (LEDs por porta, texto), com os nomes da "Configuração manual" do iCUE
FAN_TYPES: tuple[tuple[int, str], ...] = (
    (0, "Nada ligado"),
    (4, "ML RGB PRO (4)"),
    (8, "8 LEDs (8)"),
    (10, "Fita de LED (10)"),
    (12, "HD (12)"),
    (16, "LL / fan comum (16)"),
    (34, "QL RGB (34)"),
)
DEFAULT = 16    # as fans genéricas do usuário acendiam no iCUE configuradas como LL
PORTS_VERSION = 1


def is_xt(name: str) -> bool:
    return name == NAME


def port_size(leds: int) -> int:
    """O tamanho de tipo que comporta ``leds``."""
    return next((n for n, _ in FAN_TYPES if n >= leds), FAN_TYPES[-1][0])


def sizes(saved: list[int] | None, count: int, migrated: bool) -> list[int]:
    """LEDs de cada zona ao abrir: a entrada "RGB Header" como está; as portas no tipo escolhido.

    Antes desta escolha existir, todas as portas iam como QL e o número salvo não dizia o tipo: recomeça em LL."""
    head = saved[0] if saved else 0
    if saved is None or not migrated:
        return [head] + [DEFAULT] * (count - 1)
    ports = [port_size(n) for n in saved[1:count]]
    return [head] + ports + [DEFAULT] * (count - 1 - len(ports))
