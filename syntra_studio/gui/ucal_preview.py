"""Prévia dos efeitos nativos do Ucal Pro (sem Qt).

O teclado executa estes efeitos no firmware; o Syntra só desenha uma APROXIMAÇÃO na tela, para a pessoa ver as
cores que vai gravar (a paleta de 7 cores e a cor escolhida) em movimento. O formato exato de cada animação do
firmware não está documentado: o que vale aqui são as cores e o ritmo geral, não a coreografia tecla a tecla.
"""

from __future__ import annotations

import math

from ..color import BLACK, RGB
from ..devices.base import Zone

# Paleta de fábrica de cada efeito (captura do pacote do fabricante): vermelho, verde, azul, amarelo, magenta,
# ciano, branco.
DEFAULT_PALETTE = [RGB(255, 0, 0), RGB(0, 255, 0), RGB(0, 0, 255), RGB(255, 255, 0),
                   RGB(255, 0, 255), RGB(0, 255, 255), RGB(255, 255, 255)]
MULTICOLOR = 7  # nibble 7 = o efeito percorre todas as cores da paleta
RAINBOW_EFFECTS = {3, 15, 16, 17}  # sem seletor de cor no fabricante: sempre arco-íris


def _hash(i: int, salt: int = 0) -> float:
    """Número fixo e espalhado entre 0 e 1 para (i, salt): "aleatório" que não muda de um quadro para o outro."""
    x = (i * 0x9E3779B1 + salt * 0x85EBCA6B + 0x27D4EB2F) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 0x2C1B3C6D) & 0xFFFFFFFF
    x ^= x >> 12
    x = (x * 0x297A2D39) & 0xFFFFFFFF
    x ^= x >> 15
    return x / 0xFFFFFFFF


class _Layout:
    """Posição de cada LED (0-1), coluna física, teclas que existem e a ordem de uma "cobra" entre elas."""

    def __init__(self, zone: Zone) -> None:
        self.n = zone.led_count
        rows, cols = zone.matrix or (1, max(1, self.n))
        geo = zone.geometry or []
        centers = [(g[0] + g[2] / 2, g[1] + g[3] / 2) for g in geo if g]
        self.width = max((c[0] for c in centers), default=cols) + 0.5   # em unidades de tecla
        self.height = max((c[1] for c in centers), default=rows) + 0.5
        self.x, self.y, self.col, self.valid = [], [], [], []
        for i in range(self.n):
            g = geo[i] if i < len(geo) else None
            if g:
                cx, cy = g[0] + g[2] / 2, g[1] + g[3] / 2
            else:  # célula sem tecla: posição da grade (só aparece na barra de cima)
                cx, cy = ((i % cols) + 0.5) / cols * self.width, ((i // cols) + 0.5) / rows * self.height
            self.x.append(cx / self.width)
            self.y.append(cy / self.height)
            self.col.append(int(cx))
            named = (zone.keys[i] if i < len(zone.keys) else "") or (zone.labels[i] if i < len(zone.labels) else "")
            self.valid.append(bool(g) or bool(named))
        self.cells = [i for i in range(self.n) if self.valid[i]]
        order: list[int] = []
        for r in range(rows):  # cobra: linha a linha, indo e voltando
            row = [i for i in self.cells if i // cols == r]
            row.sort(key=lambda i: self.x[i], reverse=bool(r % 2))
            order += row
        self.snake = {cell: k for k, cell in enumerate(order)}


def _layout(zone: Zone) -> _Layout:
    cached = getattr(zone, "_ucal_preview_layout", None)
    if cached is None or cached.n != zone.led_count:
        cached = _Layout(zone)
        zone._ucal_preview_layout = cached  # type: ignore[attr-defined]
    return cached


def _smooth(palette: list[RGB], phase: float) -> RGB:
    """Percorre a paleta em círculo (depois da última cor volta para a primeira)."""
    n = len(palette)
    p = (phase % 1.0) * n
    k = int(p)
    return palette[k % n].lerp(palette[(k + 1) % n], p - k)


def active_color(palette: list[RGB] | None, slot: int) -> RGB:
    """A cor que o teclado usa quando uma das 7 está escolhida (no multicolor, a primeira)."""
    pal = _full_palette(palette)
    return pal[min(max(0, int(slot)), 6)]


def _full_palette(palette: list[RGB] | None) -> list[RGB]:
    pal = list(palette or [])
    return (pal + DEFAULT_PALETTE[len(pal):])[:7]


def native_preview(effect_id: int, zone: Zone, t: float, palette: list[RGB] | None, slot: int,
                   speed: float = 1.0, brightness: float = 1.0) -> list[RGB]:
    """Cores de cada LED do teclado para o efeito nativo ``effect_id`` no instante ``t`` (segundos)."""
    n = zone.led_count
    if n == 0 or effect_id == 0:
        return [BLACK] * n
    pal = _full_palette(palette)
    slot = max(0, min(MULTICOLOR, int(slot)))
    multi = slot == MULTICOLOR
    active = pal[min(slot, 6)]
    lay = _layout(zone)
    a = t * max(0.3, float(speed))  # relógio da animação
    xs, ys, _valid = lay.x, lay.y, lay.valid

    def tint(phase: float) -> RGB:
        """Cor "da vez": a escolhida, ou a paleta inteira em movimento no multicolor."""
        return _smooth(pal, phase) if multi else active

    def pick(i: int, salt: int) -> RGB:
        """Cor fixa de um elemento sorteado (gota, estrela): a escolhida, ou uma da paleta no multicolor."""
        return pal[int(_hash(i, salt) * 7) % 7] if multi else active

    cells = [BLACK] * n
    if effect_id in RAINBOW_EFFECTS:
        cells = _rainbow(effect_id, lay, a)
    elif effect_id == 1:  # Fixo
        cells = [_smooth(pal, xs[i]) if multi else active for i in range(n)]
    elif effect_id == 2:  # Respiração: a cada respiração, a próxima cor no multicolor
        level = 0.5 - 0.5 * math.cos(a * 1.4)
        base = pal[int(a * 1.4 / (2 * math.pi)) % 7] if multi else active
        cells = [base.scaled(level)] * n
    elif effect_id == 4 and lay.cells:  # Piscante: a fileira inteira da tecla apertada acende
        for b, cell, age in _presses(lay, a, 1.5, 2):
            fade = 1.0 - age / 1.5
            if fade > 0:
                for i in lay.cells:
                    if abs(ys[i] - ys[cell]) * lay.height < 0.5:
                        cells[i] = pick(b, 3).scaled(fade)
    elif effect_id == 5:  # Pingos de chuva: uma gota por coluna, descendo com o rastro em cima
        for i in lay.cells:
            col = lay.col[i]
            head = (a * (0.3 + 0.3 * _hash(col, 4)) + _hash(col, 5)) % 1.0
            fade = max(0.0, 1.0 - ((head - ys[i]) % 1.0) / 0.4)
            if fade:
                cells[i] = pick(col, int(a * 0.3) + col).scaled(fade)
    elif effect_id == 6:  # Roda de arco-íris
        for i in range(n):
            ang = math.atan2((ys[i] - 0.5) * lay.height, (xs[i] - 0.5) * lay.width)
            if multi:
                cells[i] = _smooth(pal, ang / (2 * math.pi) - a * 0.08)
            else:
                cells[i] = active.scaled(0.1 + 0.9 * (0.5 + 0.5 * math.cos(ang - a * 0.9)) ** 2)
    elif effect_id == 7 and lay.cells:  # Ondas brilhantes: uma onda sai da tecla apertada e varre o teclado
        for _b, cell, age in _presses(lay, a, 0.6, 4):
            for i in lay.cells:
                dist = math.hypot((xs[i] - xs[cell]) * lay.width, (ys[i] - ys[cell]) * lay.height)
                fade = max(0.0, 1.0 - abs(dist - age * 9.0) / 2.0)
                if fade:
                    cells[i] = pick(i, _b).scaled(fade)
    elif effect_id == 8:  # Estrelas cintilantes
        for i in lay.cells:
            turn = a * 0.5 / (1.6 + 2.4 * _hash(i, 6)) * 2 + _hash(i, 7)
            fade = max(0.0, 1.0 - (turn % 1.0) / 0.2)
            if fade:
                cells[i] = pick(i, int(turn)).scaled(fade)
    elif effect_id == 9 and lay.cells:  # Sombra oculta: tudo aceso; a tecla apertada apaga e reacende devagar
        for i in lay.cells:
            cells[i] = pick(i, 12)
        for _b, cell, age in _presses(lay, a, 2.0, 8):
            cells[cell] = pick(cell, 12).scaled(min(1.0, age / 4.0))
    elif effect_id == 10:  # Cobra retrô
        total = max(1, len(lay.snake))
        head = (a * 8) % total
        for cell, k in lay.snake.items():
            fade = max(0.0, 1.0 - ((head - k) % total) / 14.0)
            if fade:
                cells[cell] = (_smooth(pal, k / total) if multi else active).scaled(fade)
    elif effect_id == 11:  # Fluxo neon
        for i in range(n):
            phase = xs[i] * 1.1 - a * 0.1
            if multi:
                cells[i] = _smooth(pal, phase)
            else:
                cells[i] = active.scaled(0.15 + 0.85 * (0.5 + 0.5 * math.sin(2 * math.pi * phase)))
    elif effect_id == 12 and lay.cells:  # Reação: teclas que acendem como se alguém digitasse
        rate = 3.0
        for b in range(int(a * rate) - 7, int(a * rate) + 1):
            cell = lay.cells[int(_hash(b, 8) * len(lay.cells)) % len(lay.cells)]
            fade = 1.0 - (a * rate - b) / 5.0
            if fade > 0:
                cells[cell] = pick(b, 9).scaled(fade)
    elif effect_id == 13:  # Onda senoidal
        for i in range(n):
            line = 0.5 + 0.3 * math.sin(2 * math.pi * (xs[i] * 0.9 - a * 0.1))
            cells[i] = tint(a * 0.03 + xs[i] * 0.25).scaled(max(0.0, 1.0 - abs(ys[i] - line) / 0.28))
    elif effect_id == 14:  # Varredura lateral
        sweep = (a * 0.3) % 1.4 - 0.2
        for i in range(n):
            cells[i] = tint(sweep).scaled(max(0.0, 1.0 - abs(xs[i] - sweep) / 0.16))
    elif effect_id == 18:  # Furacão
        for i in range(n):
            dx, dy = (xs[i] - 0.5) * lay.width, (ys[i] - 0.5) * lay.height
            ang, rad = math.atan2(dy, dx), math.hypot(dx, dy)
            arm = 0.5 + 0.5 * math.cos(2 * ang + rad * 0.9 - a * 1.2)
            cells[i] = tint(ang / (2 * math.pi) + 0.5).scaled(0.08 + 0.92 * arm ** 1.5)
    else:  # efeito sem desenho próprio: a cor escolhida parada
        cells = [active] * n

    if brightness < 1.0:
        cells = [c.scaled(brightness) for c in cells]
    return cells


def _presses(lay: _Layout, a: float, rate: float, keep: int):
    """Teclas apertadas de mentira, para os efeitos que só reagem ao toque: (número, célula, idade)."""
    for b in range(int(a * rate) - keep + 1, int(a * rate) + 1):
        yield b, lay.cells[int(_hash(b, 8) * len(lay.cells)) % len(lay.cells)], a - b / rate


def _rainbow(effect_id: int, lay: _Layout, a: float) -> list[RGB]:
    """Arco-íris, moinho, cachoeira e florescer: os efeitos que o fabricante não deixa escolher a cor."""
    out = []
    for i in range(lay.n):
        x, y = lay.x[i], lay.y[i]
        dx, dy = (x - 0.5) * lay.width, (y - 0.5) * lay.height
        ang, rad = math.atan2(dy, dx), math.hypot(dx, dy)
        if effect_id == 3:  # Ciclo de cores: o teclado inteiro junto
            out.append(RGB.from_hsv(a * 0.08))
        elif effect_id == 15:  # Moinho girando
            blade = max(0.0, math.cos(2 * (ang - a * 0.7))) ** 1.2
            out.append(RGB.from_hsv(ang / (2 * math.pi)).scaled(0.1 + 0.9 * blade))
        elif effect_id == 16:  # Cachoeira colorida
            out.append(RGB.from_hsv(_hash(lay.col[i], 11) + y * 0.7 - a * 0.25))
        else:  # 17: Florescer
            ring = 0.5 + 0.5 * math.cos(rad * 1.3 - a * 1.6)
            out.append(RGB.from_hsv(rad * 0.1 - a * 0.1).scaled(0.2 + 0.8 * ring))
    return out
