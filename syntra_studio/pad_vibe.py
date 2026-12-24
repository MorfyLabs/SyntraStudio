"""Vibração marcada na página do controle: LT/RT conforme a pressão e efeitos disparados por botão (sem Qt/USB)."""
from __future__ import annotations

BUTTONS = {"south": "A", "east": "B", "west": "X", "north": "Y", "l1": "LB", "r1": "RB", "up": "Cima", "down": "Baixo",
           "left": "Esquerda", "right": "Direita", "l3": "L3", "r3": "R3", "select": "View", "start": "Menu"}
DEFAULT_BUTTON = {"pulse": "south", "wave": "east", "heart": "west", "ramp": "north", "alt": "r1"}


def effect_button(cfg: dict, key: str) -> str:
    button = (cfg.get("fx") or {}).get(key, {}).get("button")
    return button if button in BUTTONS else DEFAULT_BUTTON.get(key, "south")


class VibeMixer:
    """Junta, a cada leitura, o que os gatilhos e os efeitos pedem de vibração (tudo de 0 a 1)."""

    def __init__(self, patterns: dict) -> None:
        self.patterns = patterns
        self._pressed: set[str] = set()
        self._running: dict[str, float] = {}          # efeito -> quando começou

    def mix(self, cfg: dict, buttons: set[str], lt: float, rt: float, now: float) -> tuple[float, float, float, float]:
        """(motor esquerdo, motor direito, gatilho LT, gatilho RT)."""
        lt, rt = max(0.0, min(1.0, lt)), max(0.0, min(1.0, rt))
        left = right = ltrig = rtrig = 0.0
        if cfg.get("sides"):                          # como pedido: LT vibra o lado direito, RT o esquerdo
            left, right = rt, lt
        if cfg.get("triggers"):
            ltrig, rtrig = lt, rt
        fx = cfg.get("fx") or {}
        new = buttons - self._pressed
        self._pressed = set(buttons)
        for key in self.patterns:
            if not fx.get(key, {}).get("on"):
                self._running.pop(key, None)
                continue
            if effect_button(cfg, key) in new:
                self._running[key] = now
            start = self._running.get(key)
            if start is None:
                continue
            at = now - start
            for el, er, seconds in self.patterns[key][1]:
                if at < seconds:
                    left, right = max(left, el), max(right, er)
                    break
                at -= seconds
            else:
                del self._running[key]
        return left, right, ltrig, rtrig
