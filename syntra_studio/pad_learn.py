"""Botões extras do controle (L4, R4, L5, R5, M, Share) reconhecidos pelo que cada um manda ao Windows.

No receptor do G7 Pro em modo PC (``3537:6701``) o canal próprio da GameSir fica mudo. O que sobra é a função que o
próprio controle deu ao botão: tecla de multimídia, tecla do teclado ou um botão comum. A pessoa aperta um de cada
vez, o Syntra guarda o sinal e passa a acender o botão quando ele chega. Um botão que manda o mesmo que outro (pá
mapeada para o A, por exemplo) não tem como ser separado. Nada é enviado ao controle.
"""
from __future__ import annotations

BUTTONS = {"l4": "L4", "r4": "R4", "l5": "L5", "r5": "R5", "m": "M", "share": "Share"}
WAIT = 6.0                       # segundos esperando o aperto
MEDIA = {0xB5: "próxima faixa", 0xB6: "faixa anterior", 0xCD: "tocar/pausar", 0xB7: "parar", 0xE2: "mudo",
         0xE9: "volume +", 0xEA: "volume -", 0x6F: "brilho +", 0x70: "brilho -"}
# as pás do G7 Pro do dono trocam a música do Spotify; qual lado é qual foi presumido (ensinar corrige)
PADDLES = {"l4": "midia:00b6", "r4": "midia:00b5"}
NOTHING = "nada"                 # apertou e não chegou nada


def media_codes(report: bytes) -> frozenset[str]:
    """Relatório de multimídia (coleção 000C, id 02): códigos de 16 bits apertados agora; zero é "solto"."""
    if not report or report[0] != 0x02:
        return frozenset()
    codes = (int.from_bytes(report[i:i + 2], "little") for i in range(1, len(report) - 1, 2))
    return frozenset(f"midia:{c:04x}" for c in codes if c)


def describe(signal: str, names: dict | None = None) -> str:
    kind, _, value = signal.partition(":")
    if kind == "midia":
        code = int(value, 16)
        return "tecla de mídia: " + MEDIA.get(code, f"código {code:02X}")
    if kind == "tecla":
        return f"tecla do teclado (código {value})"
    if kind == "pad":
        return f"igual ao {(names or {}).get(value, value)}: não dá para separar"
    return "não mandou nada ao Windows"


def usable(signal: str) -> bool:
    return signal.startswith(("midia:", "tecla:"))


def with_paddles(saved: dict | None) -> dict:
    """O que foi ensinado, com L4/R4 pré-reconhecidos pelas teclas de faixa que ninguém mais usa."""
    out = dict(saved or {})
    taught = {s for s in out.values() if usable(s)}
    for name, signal in PADDLES.items():
        if usable(out.get(name, "")):
            continue
        free = [s for s in (signal, *PADDLES.values()) if s not in taught]
        if free:
            out[name] = free[0]
            taught.add(free[0])
    return out


def pressed(learned: dict, down: frozenset) -> set[str]:
    """Quais extras estão apertados. O mesmo sinal em dois botões não diz qual foi: não acende nenhum."""
    values = list(learned.values())
    return {name for name, signal in learned.items()
            if name in BUTTONS and usable(signal) and signal in down and values.count(signal) == 1}


class Learner:
    """Espera o primeiro sinal novo depois de começar (o que já estava apertado não conta)."""

    def __init__(self, target: str, down: frozenset, now: float) -> None:
        self.target, self.end = target, now + WAIT
        self._held = set(down)

    def feed(self, down: frozenset, now: float) -> str | None:
        """O sinal achado, ``NOTHING`` quando o tempo acaba, ou ``None`` enquanto espera."""
        fresh = sorted(set(down) - self._held, key=lambda s: not usable(s))
        self._held &= set(down)
        if fresh:
            return fresh[0]
        return NOTHING if now >= self.end else None
