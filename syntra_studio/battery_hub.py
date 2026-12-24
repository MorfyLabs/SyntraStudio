"""Bateria de todos os aparelhos num lugar só (sem Qt/USB): última leitura, histórico, previsão e aviso de fraca.

A ideia vem do Battery Hub (github.com/battery-hub/battery-hub, MIT); aqui só entram aparelhos que o Syntra já lê.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

KEEP = 7 * 24 * 3600        # histórico guardado
MAX_SAMPLES = 400           # por aparelho
AGAIN = 600                 # mesmo nível: anota de novo só depois disto
STALE = 900                 # leitura mais velha que isso é "última leitura"
MIN_SPAN = 20 * 60          # menos que isso não dá previsão
RISE = 3                    # leituras mais altas seguidas para valer como recarga


class BatteryBook:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.items: dict[str, dict] = {}
        self._warned: set[str] = set()
        self._dirty = False
        if path is not None:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.items = {str(k): v for k, v in raw.items()
                              if isinstance(v, dict) and isinstance(v.get("samples"), list)}
            except (OSError, ValueError, AttributeError):
                pass

    def update(self, key: str, name: str, level: int | None, charging: bool = False, now: float | None = None,
               low: int = 20, coarse: bool = False) -> bool:
        """Guarda a leitura; ``True`` quando é hora de avisar que está fraca (uma vez por descarga)."""
        if level is None or not 0 <= level <= 100:
            return False
        now = time.time() if now is None else now
        item = self.items.setdefault(key, {"samples": []})
        samples = item["samples"]
        rising = bool(samples) and level > samples[-1][1] + 2
        item["rise"] = item.get("rise", 0) + 1 if rising and not charging else 0
        if charging or item["rise"] >= RISE:             # carregou de verdade: a descarga recomeça
            samples.clear()
            item["rise"] = 0
            if charging or level > low + 5:
                self._warned.discard(key)
        elif rising:                                     # o nível balança (20/30/20): espera se firmar
            item.update(name=name, level=level, charging=False, at=now, coarse=coarse)
            return False
        if not samples or samples[-1][1] != level or now - samples[-1][0] >= AGAIN:
            samples.append([now, level])
            del samples[:-MAX_SAMPLES]
            self._dirty = True
        while samples and now - samples[0][0] > KEEP:
            samples.pop(0)
        item.update(name=name, level=level, charging=bool(charging), at=now, coarse=coarse)
        if low and not charging and level <= low and key not in self._warned:
            self._warned.add(key)
            return True
        return False

    def hours_left(self, key: str) -> float | None:
        item = self.items.get(key)
        if not item or item.get("charging") or item.get("coarse") or len(item["samples"]) < 2:
            return None
        (t0, first), (t1, last) = item["samples"][0], item["samples"][-1]
        if t1 - t0 < MIN_SPAN or first - last < 3:
            return None
        return last / ((first - last) / (t1 - t0)) / 3600

    def describe(self, key: str, now: float | None = None) -> str:
        item = self.items.get(key)
        if not item:
            return ""
        now = time.time() if now is None else now
        text = f"Bateria {item['level']}%"
        if item.get("charging"):
            return text + ", carregando"
        if now - item.get("at", 0) > STALE:
            minutes = int((now - item["at"]) // 60)
            return text + (f" (lida há {minutes // 60} h)" if minutes >= 120 else f" (lida há {minutes} min)")
        hours = self.hours_left(key)
        if hours is not None:
            text += f", cerca de {hours:.0f} h restantes" if hours >= 1.5 else ", cerca de 1 h restante"
        return text

    def save(self) -> None:
        if self.path is None or not self._dirty:
            return
        try:
            self.path.write_text(json.dumps(self.items), encoding="utf-8")
            self._dirty = False
        except OSError as exc:
            log.warning("bateria: %s", exc)
