"""Núcleo do OpenRGB simulado (para testes e para o modo demo sem a biblioteca).

Serializa controladores no formato do protocolo 4 (como a ponte nativa faz)
e registra os comandos recebidos.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from ..color import RGB
from . import openrgb as o


def _s(text: str) -> bytes:
    raw = text.encode() + b"\x00"
    return struct.pack("<H", len(raw)) + raw


def serialize_controller(c: o.ORGBController, proto: int = 4) -> bytes:
    body = struct.pack("<i", c.type) + _s(c.name)
    if proto >= 1:
        body += _s(c.vendor)
    body += _s(c.description) + _s(c.version) + _s(c.serial) + _s(c.location)
    body += struct.pack("<Hi", len(c.modes), c.active_mode)
    body += b"".join(o.pack_mode(m, proto) for m in c.modes)
    body += struct.pack("<H", len(c.zones))
    for z in c.zones:
        body += _s(z.name) + struct.pack("<iIII", z.type, z.leds_min, z.leds_max, z.leds_count)
        if z.matrix:
            h, w, cells = z.matrix
            body += struct.pack("<HII", 8 + 4 * h * w, h, w) + struct.pack(f"<{h * w}I", *cells)
        else:
            body += struct.pack("<H", 0)
        if proto >= 4:
            body += struct.pack("<H", 0)
    body += struct.pack("<H", len(c.led_names))
    for i, n in enumerate(c.led_names):
        body += _s(n) + struct.pack("<I", i)
    body += struct.pack("<H", len(c.colors)) + b"".join(o.pack_color(x) for x in c.colors)
    return struct.pack("<I", 4 + len(body)) + body


def mode(name: str, flags: int = 0, colors: int = 0, color_mode: int = o.COLORS_NONE) -> o.ORGBMode:
    return o.ORGBMode(name, 0, flags, 1, 5, 0, 100, colors, colors, 3, 100, 0, color_mode, [RGB(255, 0, 0)] * colors)


def sample_controllers() -> list[o.ORGBController]:
    """Um mouse, uma placa-mãe com header ARGB e uma memória RAM, como o OpenRGB mostraria."""
    mouse_modes = [
        mode("Direct", o.FLAG_HAS_PER_LED_COLOR, color_mode=o.COLORS_PER_LED),
        mode("Static", o.FLAG_HAS_MODE_SPECIFIC_COLOR, 1, o.COLORS_MODE_SPECIFIC),
        mode("Spectrum Cycle", o.FLAG_HAS_SPEED),
    ]
    mouse = o.ORGBController(0, 6, "Logitech G502 HERO", "Logitech", "Mouse", "", "M123", "HID: mouse",
                             0, mouse_modes, [o.ORGBZone("Logo", o.ZONE_SINGLE, 1, 1, 1), o.ORGBZone("Scroll", o.ZONE_SINGLE, 1, 1, 1)],
                             ["Logo", "Scroll"], [RGB(0, 0, 0)] * 2)
    mb_modes = [
        mode("Direct", o.FLAG_HAS_PER_LED_COLOR, color_mode=o.COLORS_PER_LED),
        mode("Rainbow Wave", o.FLAG_HAS_SPEED | o.FLAG_HAS_DIRECTION_LR),
    ]
    mb = o.ORGBController(1, 0, "ASUS ROG STRIX B550-F", "ASUS", "Motherboard", "", "", "I2C: /dev/i2c-1",
                          0, mb_modes,
                          [o.ORGBZone("Aura Mainboard", o.ZONE_LINEAR, 6, 6, 6), o.ORGBZone("Aura Addressable 1", o.ZONE_LINEAR, 0, 120, 0)],
                          [f"Mainboard LED {i}" for i in range(6)], [RGB(0, 0, 0)] * 6)
    ram = o.ORGBController(2, 1, "Corsair Vengeance RGB PRO", "Corsair", "DRAM", "", "", "I2C: 0x58",
                           0, [mode("Direct", o.FLAG_HAS_PER_LED_COLOR, color_mode=o.COLORS_PER_LED)],
                           [o.ORGBZone("RAM", o.ZONE_LINEAR, 10, 10, 10)], [f"LED {i}" for i in range(10)], [RGB(0, 0, 0)] * 10)
    return [mouse, mb, ram]


@dataclass
class Received:
    cmd: str
    index: int
    args: tuple


@dataclass
class FakeBackend:
    """Mesma interface de ``EmbeddedOpenRGB``, sem hardware."""

    controllers_data: list[o.ORGBController] = field(default_factory=sample_controllers)
    received: list[Received] = field(default_factory=list)
    detecting: bool = False
    protocol: int = 4
    connected: bool = False
    _version: int = 1

    def start(self) -> None:
        self.connected = True

    def is_detecting(self) -> bool:
        return self.detecting

    def detection_percent(self) -> int:
        return 50 if self.detecting else 100

    def list_version(self) -> int:
        return self._version

    def rescan(self) -> None:
        self._version += 1
        self.received.append(Received("rescan", -1, ()))

    def add_controller(self, c: o.ORGBController) -> None:
        self.controllers_data.append(c)
        self._version += 1

    def controller_count(self) -> int:
        return len(self.controllers_data)

    def controller(self, index: int) -> o.ORGBController:
        # passa pela serialização binária, como a ponte real
        return o.parse_controller(serialize_controller(self.controllers_data[index], 4), index, 4)

    def controllers(self) -> list[o.ORGBController]:
        return [] if self.detecting else [self.controller(i) for i in range(len(self.controllers_data))]

    def update_leds(self, index: int, colors: list[RGB]) -> None:
        payload = o.leds_payload(colors)
        size, n = struct.unpack_from("<IH", payload)
        assert size == len(payload) and n == len(colors)
        self.received.append(Received("leds", index, (list(colors),)))

    def set_custom_mode(self, index: int) -> None:
        self.received.append(Received("custom", index, ()))

    def update_mode(self, index: int, mode_idx: int, mode: o.ORGBMode) -> None:
        payload = o.mode_payload(mode_idx, mode)
        parsed = o.parse_mode(o._Reader(payload[8:]), 4)
        self.received.append(Received("mode", index, (mode_idx, parsed)))

    def save_mode(self, index: int) -> None:
        self.received.append(Received("save", index, ()))

    def resize_zone(self, index: int, zone_idx: int, size: int) -> None:
        c = self.controllers_data[index]
        c.zones[zone_idx].leds_count = size
        total = sum(z.leds_count for z in c.zones)
        c.led_names = [f"LED {i}" for i in range(total)]
        c.colors = [RGB(0, 0, 0)] * total
        self.received.append(Received("resize", index, (zone_idx, size)))

    def shutdown(self) -> None:
        self.connected = False

    def calls(self, cmd: str) -> list[Received]:
        return [r for r in self.received if r.cmd == cmd]
