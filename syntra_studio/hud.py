"""Vida lida da própria tela: a pessoa marca a barra (ou o anel, os corações) com a vida cheia, e a leitura conta
quanto daquela cor continua ali. Vale para qualquer formato e não precisa saber a posição de cada jogo."""

from __future__ import annotations

from statistics import median

CROP_W, CROP_H = 240, 60  # tamanho máximo do recorte lido
MIN_PIXELS = 20
MATCH = 150               # soma das diferenças de cor para o ponto ainda contar como vida
HOLD = 2.0                # segundos repetindo a última leitura quando a barra some (menu, cena)


def crop_size(rect, width: int, height: int) -> tuple[int, int]:
    """Tamanho do recorte para uma marcação (frações da tela) num monitor de ``width`` x ``height``."""
    return max(8, min(CROP_W, round(rect[2] * width))), max(4, min(CROP_H, round(rect[3] * height)))


def crop(image: bytes, width: int, height: int, rect, size: tuple[int, int]) -> bytes:
    """Recorta a marcação de uma foto RGB, amostrando como o Windows faz ao copiar um pedaço da tela."""
    w, h = size
    x0, y0, rw, rh = rect[0] * width, rect[1] * height, rect[2] * width, rect[3] * height
    out = bytearray()
    for y in range(h):
        row = min(height - 1, int(y0 + (y + 0.5) * rh / h)) * width
        for x in range(w):
            i = (row + min(width - 1, int(x0 + (x + 0.5) * rw / w))) * 3
            out += image[i:i + 3]
    return bytes(out)


def calibrate(data: bytes, rect, size: tuple[int, int]) -> dict | None:
    """Guarda a cor da barra cheia e onde ela está dentro do recorte. ``None``: não há cor bastante para ler."""
    pixels = [tuple(data[i:i + 3]) for i in range(0, size[0] * size[1] * 3, 3)]
    strong = [p for p in pixels if max(p) > 90 and max(p) - min(p) > 60]
    if len(strong) < max(MIN_PIXELS, len(pixels) // 20):
        strong = [p for p in pixels if max(p) > 170]  # barra branca ou cinza-clara
    if len(strong) < MIN_PIXELS:
        return None
    buckets: dict[tuple, list] = {}
    for p in strong:
        buckets.setdefault(tuple(v // 64 for v in p), []).append(p)
    main = max(buckets.values(), key=len)
    color = [round(sum(p[c] for p in main) / len(main)) for c in range(3)]
    mask = [i for i, p in enumerate(pixels) if sum(abs(p[c] - color[c]) for c in range(3)) < MATCH]
    if len(mask) < MIN_PIXELS:
        return None
    mask = mask[::max(1, -(-len(mask) // 1500))]  # ler 10x por segundo sem pesar
    return {"rect": [round(v, 5) for v in rect], "size": list(size), "color": color, "mask": mask}


def fill(data: bytes, mark: dict) -> float | None:
    """Fração da barra que ainda está acesa (0..1); ``None`` se ela não está na tela."""
    r0, g0, b0 = mark["color"]
    mask = mark["mask"]
    if not mask or len(data) < (max(mask) + 1) * 3:
        return None
    on = 0
    for i in mask:
        r, g, b = data[i * 3], data[i * 3 + 1], data[i * 3 + 2]
        # muitos jogos deixam a barra amarela, laranja ou vermelha conforme a vida cai: isso também é barra
        if abs(r - r0) + abs(g - g0) + abs(b - b0) < MATCH or (r > 140 and r - b > 100 and g < 1.15 * r):
            on += 1
    part = on / len(mask)
    return None if part < 0.03 else min(1.0, part / 0.97)


class HealthReader:
    """Leituras seguidas viram um valor firme: mediana das três últimas e um tempo de espera quando some."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.values: list[float] = []
        self.value: float | None = None
        self.seen = 0.0

    def feed(self, value: float | None, now: float) -> float | None:
        if value is None:
            if now - self.seen > HOLD:
                self.values, self.value = [], None
            return self.value
        self.seen = now
        self.values = self.values[-2:] + [value]
        self.value = median(self.values)
        return self.value
