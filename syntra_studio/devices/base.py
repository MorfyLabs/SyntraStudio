"""Interface comum para todos os dispositivos."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..color import RGB
from ..transport import Transport


@dataclass
class Zone:
    """Um conjunto de LEDs endereçáveis (teclado inteiro, canal ARGB...)."""

    name: str
    led_count: int
    # Para zonas em matriz (teclado): (linhas, colunas). LED i = linha*cols + col.
    matrix: tuple[int, int] | None = None
    # Rótulo opcional de cada LED (ex.: nome da tecla).
    labels: list[str] = field(default_factory=list)
    # Nome completo de cada LED, único por tecla ("Left Control" e "Right Control" são diferentes).
    keys: list[str] = field(default_factory=list)
    # Desenho físico opcional: (x, y, largura, altura) em "unidades de tecla" de cada célula (None = vazia)
    geometry: list[tuple[float, float, float, float] | None] | None = None


@dataclass(frozen=True)
class HardwareEffect:
    """Efeito executado pelo próprio firmware do dispositivo."""

    id: str
    name: str
    colors: int = 0  # quantas cores o efeito aceita (0, 1 ou 2)
    has_speed: bool = False
    has_direction: bool = False
    has_brightness: bool = True


class ZoneOrder:
    """Ordem das saídas escolhida pela pessoa: ``order[posição]`` é a peça que aparece nela."""

    order: list[int]

    def _piece_count(self) -> int:
        raise NotImplementedError

    def _reorder(self) -> None:
        raise NotImplementedError

    def can_move(self, i: int, j: int) -> bool:
        n = len(self.order)
        return i != j and 0 <= i < n and 0 <= j < n

    def set_order(self, order: list[int] | None) -> None:
        if order and sorted(order) == list(range(self._piece_count())):
            self.order = list(order)
            self._reorder()

    def move_zone(self, i: int, j: int) -> list[int]:
        """Troca duas saídas de lugar e devolve a ordem nova."""
        if self.can_move(i, j):
            order = list(self.order)
            order[i], order[j] = order[j], order[i]
            self.order = order
            self._reorder()
        return list(self.order)


class Device(ABC):
    kind: str = "device"
    # True: o aparelho grava a luz na memória a cada envio (não aguenta efeito ao vivo); o motor manda só
    # uma imagem quando o efeito muda
    static_only: bool = False

    def __init__(self, transport: Transport, name: str, serial: str = "") -> None:
        self.transport = transport
        self.name = name
        self.serial = serial
        self.lock = threading.Lock()
        self.usb_ids: tuple[int, int] | None = None  # (vid, pid) quando conhecido
        self.location: str = ""                       # caminho HID quando conhecido

    # ganhos de vermelho, verde e azul (``Config.calibration``); o motor corrige as cores antes de enviar
    calibration: list[float] | None = None

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.serial or self.name}"

    @property
    @abstractmethod
    def zones(self) -> list[Zone]: ...

    @abstractmethod
    def set_frame(self, frame: dict[int, list[RGB]]) -> None:
        """Envia cores por LED. ``frame`` mapeia índice da zona -> lista de cores."""

    def hardware_effects(self) -> list[HardwareEffect]:
        return []

    def apply_hardware_effect(
        self,
        effect_id: str,
        colors: list[RGB] | None = None,
        speed: int = 2,
        direction: int = 1,
    ) -> None:
        raise NotImplementedError(f"{self.name} não suporta efeitos de hardware")

    # -- luz guardada no próprio aparelho (o que acende ao ligar o PC, antes do Syntra abrir) --
    def memory_effects(self) -> list[HardwareEffect]:
        """Efeitos que o aparelho consegue guardar na memória dele (vazio: não guarda, ou não se sabe como)."""
        return []

    def store_memory(self, effect_id: str, colors: list[RGB], speed: int = 2, direction: int = 1, brightness: float = 1.0,
                     zone_colors: dict[int, RGB] | None = None) -> None:
        """Grava uma vez. ``zone_colors``: cor própria de algumas saídas (só vale nos modos com cor por LED)."""
        raise NotImplementedError(f"{self.name} não guarda a luz na memória")

    @property
    def type_name(self) -> str:
        return "Teclado" if self.zones and self.zones[0].matrix else "Dispositivo"

    def resizable_zones(self) -> list[tuple[int, int, int]]:
        """Zonas cujo nº de LEDs o usuário define: (índice, mínimo, máximo)."""
        return []

    def resize_zones(self, sizes: dict[int, int]) -> None:
        raise NotImplementedError

    def invalidate(self) -> None:
        """Esquece o que já foi enviado (depois de suspender, o aparelho não guarda mais)."""

    def on_software_mode(self) -> None:
        """Chamado quando o app passa a controlar os LEDs diretamente."""

    def set_brightness(self, value: float) -> bool:
        """Brilho por hardware (0-1). Retorna False se não suportado."""
        return False

    def close(self) -> None:
        self.transport.close()
