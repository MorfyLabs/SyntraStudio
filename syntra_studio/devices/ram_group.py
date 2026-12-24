"""Vários pentes de memória RAM como um dispositivo só, cada pente com a sua própria saída (e o seu efeito)."""

from __future__ import annotations

from ..color import RGB
from .base import Device, HardwareEffect, Zone, ZoneOrder
from .openrgb import OpenRGBDevice


class RamGroup(ZoneOrder, Device):
    kind = "ram"

    def __init__(self, sticks: list[OpenRGBDevice]) -> None:
        super().__init__(sticks[0].transport, sticks[0].name)
        self.sticks = sticks
        self.usb_ids = None
        self._pieces = [(si, zi) for si, stick in enumerate(sticks) for zi in range(len(stick.zones))]
        self.order = list(range(len(self._pieces)))
        self._reorder()

    def _piece_count(self) -> int:
        return len(self._pieces)

    def _reorder(self) -> None:
        # o nome fica na posição ("Pente 1"); os LEDs vêm da peça escolhida para ela
        where = [self._pieces[k] for k in self.order]  # saída do grupo -> (pente, saída do pente)
        zones = []
        for pos, (si, zi) in enumerate(where):
            zone = self.sticks[si].zones[zi]
            name = f"Pente {pos + 1}" if len(self._pieces) == len(self.sticks) else f"Pente {si + 1} · {zone.name}"
            zones.append(Zone(name, zone.led_count, zone.matrix, zone.labels, zone.keys, zone.geometry))
        self._where, self._zones = where, zones

    @property
    def id(self) -> str:
        return "ram:" + "+".join(sorted(s.id for s in self.sticks))

    @property
    def type_name(self) -> str:
        return "Memória RAM"

    @property
    def zones(self) -> list[Zone]:
        return self._zones

    def set_frame(self, frame: dict[int, list[RGB]]) -> None:
        parts: list[dict[int, list[RGB]]] = [{} for _ in self.sticks]
        for gi, (si, zi) in enumerate(self._where):
            if gi in frame:
                parts[si][zi] = frame[gi]
        for stick, part in zip(self.sticks, parts):
            stick.set_frame(part)

    # modos do próprio aparelho: só os que todos os pentes têm, aplicados a todos
    def hardware_effects(self) -> list[HardwareEffect]:
        first = self.sticks[0].hardware_effects()
        names = [{e.id: e.name for e in s.hardware_effects()} for s in self.sticks]
        return [e for e in first if all(n.get(e.id) == e.name for n in names)]

    def apply_hardware_effect(self, effect_id: str, colors: list[RGB] | None = None, speed: int = 2,
                              direction: int = 1) -> None:
        for stick in self.sticks:
            stick.apply_hardware_effect(effect_id, colors, speed=speed, direction=direction)

    def memory_effects(self) -> list[HardwareEffect]:
        names = [{e.id: e.name for e in s.memory_effects()} for s in self.sticks]
        return [e for e in self.sticks[0].memory_effects() if all(n.get(e.id) == e.name for n in names)]

    def store_memory(self, effect_id: str, colors: list[RGB], speed: int = 2, direction: int = 1, brightness: float = 1.0,
                     zone_colors: dict[int, RGB] | None = None) -> None:
        parts: list[dict[int, RGB]] = [{} for _ in self.sticks]
        for gi, (si, zi) in enumerate(self._where):
            if gi in (zone_colors or {}):
                parts[si][zi] = zone_colors[gi]
        for stick, part in zip(self.sticks, parts):
            stick.store_memory(effect_id, colors, speed, direction, brightness, part)

    def invalidate(self) -> None:
        for stick in self.sticks:
            stick.invalidate()

    def on_software_mode(self) -> None:
        for stick in self.sticks:
            stick.on_software_mode()

    def set_brightness(self, value: float) -> bool:
        return all([stick.set_brightness(value) for stick in self.sticks])

    def close(self) -> None:
        pass
