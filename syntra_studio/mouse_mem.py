"""Leitura (só leitura) da memória do M686: confere os checksums e mostra cada bloco.

Confirmado numa leitura real do mouse (10/12/2026): toda a memória é feita de blocos pequenos cujo último byte é
``(0x55 - soma dos bytes anteriores) & 0xFF`` (pares valor+checksum, grupos de 3 bytes+checksum e o bloco de 6 bytes+checksum
em 0xA0). O que cada bloco *significa* (DPI, cor, botão, luz) é hipótese até alguém comparar com o software do fabricante.
"""
from __future__ import annotations

from dataclasses import dataclass

IMAGE_SIZE = 0xB0

# Tabela DPI -> byte do sensor PMW3335 (100 a 16000, passo 100), copiada do OemDrv.exe (0x5CA670 / 0x5CA8F0).
# Corrobora a leitura real: 1000->0x0B, 4000->0x2F, 8000->0x5F, 16000->0xBD, e 2000->0x17.
DPI_STEP = 100
DPI_MIN, DPI_MAX = 100, 16000
DPI_BYTES: tuple[int, ...] = (
    0, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 16, 17, 18,
    19, 20, 22, 23, 24, 25, 26, 27, 29, 30, 31, 32, 33, 35, 37, 38,
    39, 40, 41, 42, 44, 45, 46, 47, 48, 50, 51, 52, 53, 54, 56, 57,
    58, 59, 60, 62, 63, 64, 65, 66, 68, 69, 70, 71, 72, 74, 75, 76,
    77, 78, 80, 81, 82, 83, 84, 86, 87, 88, 89, 90, 92, 93, 94, 95,
    96, 98, 99, 100, 101, 102, 104, 105, 106, 107, 108, 110, 111, 112, 113, 114,
    116, 117, 118, 119, 120, 122, 123, 124, 125, 126, 128, 129, 130, 131, 132, 134,
    135, 136, 137, 138, 140, 141, 142, 143, 144, 146, 147, 148, 149, 150, 152, 153,
    154, 155, 156, 158, 159, 160, 161, 162, 164, 165, 166, 167, 168, 170, 171, 172,
    173, 174, 176, 177, 178, 179, 180, 181, 182, 183, 184, 185, 186, 187, 188, 189,
)


def dpi_to_byte(dpi: int) -> int:
    """Byte do sensor para o DPI (arredondado ao passo de 100 e limitado a 100..16000)."""
    n = max(DPI_MIN, min(DPI_MAX, int(dpi / DPI_STEP + 0.5) * DPI_STEP))
    return DPI_BYTES[n // DPI_STEP - 1]


def byte_to_dpi(value: int) -> int | None:
    """DPI para o byte guardado no mouse (None se o byte não existe na tabela)."""
    try:
        return (DPI_BYTES.index(value) + 1) * DPI_STEP
    except ValueError:
        return None

# (endereço inicial, quantidade, bytes de dado por bloco, rótulo da hipótese)
REGIONS: tuple[tuple[int, int, int, str], ...] = (
    (0x00, 6, 1, "valores de 1 byte (taxa de polling? ainda não identificado)"),
    (0x0C, 8, 3, "DPI por estágio? (x, y, 0)"),
    (0x2C, 8, 3, "cor do estágio de DPI? (R, G, B)"),
    (0x4C, 1, 1, "DpiRGB (o software lê aqui ao trocar de DPI)"),
    (0x4E, 1, 1, "valor"),
    (0x50, 1, 1, "valor"),
    (0x52, 1, 1, "valor"),
    (0x54, 1, 3, "cor? (R, G, B)"),
    (0x58, 1, 1, "LogoRGB (o software lê aqui)"),
    (0x5A, 1, 1, "valor"),
    (0x5C, 1, 1, "valor"),
    (0x5E, 1, 1, "valor"),
    (0x60, 12, 3, "botões? (tipo, parâmetro, 0)"),
    (0xA0, 1, 6, "luz principal: modo, R, G, B, código do efeito, código de velocidade"),
    (0xA7, 1, 1, "valor"),
    (0xA9, 1, 1, "valor"),
)


@dataclass
class Block:
    addr: int
    data: bytes
    check: int
    ok: bool
    note: str

    def line(self) -> str:
        shown = " ".join(f"{b:02x}" for b in self.data)
        return f"{self.addr:04x}: {shown} | {self.check:02x} {'ok' if self.ok else 'CHECKSUM NÃO CONFERE'}  ({self.note})"


def checksum(data: bytes) -> int:
    return (0x55 - sum(data)) & 0xFF


def image_from_blocks(blocks: dict[int, bytes | None]) -> bytes | None:
    """Junta os blocos lidos numa imagem 0x00..0xAF; None se faltar algum trecho."""
    img = bytearray(IMAGE_SIZE)
    seen = bytearray(IMAGE_SIZE)
    for addr, data in blocks.items():
        if data is None:
            continue
        for i, b in enumerate(data):
            if addr + i < IMAGE_SIZE:
                img[addr + i] = b
                seen[addr + i] = 1
    return bytes(img) if all(seen) else None


def decode(img: bytes) -> list[Block]:
    out: list[Block] = []
    for start, count, size, note in REGIONS:
        for i in range(count):
            a = start + i * (size + 1)
            if a + size + 1 > len(img):
                continue
            data = bytes(img[a:a + size])
            chk = img[a + size]
            out.append(Block(a, data, chk, chk == checksum(data), note))
    return out


def summary(img: bytes) -> list[str]:
    """Leitura dos estágios de DPI e das cores, pela tabela do sensor (corroborada, não testada com escrita)."""
    out = []
    for i in range(8):
        x, y, flag, _ = img[0x0C + 4 * i: 0x10 + 4 * i]
        r, g, b, _ = img[0x2C + 4 * i: 0x30 + 4 * i]
        dx, dy = byte_to_dpi(x), byte_to_dpi(y)
        out.append(f"estágio {i + 1}: DPI {dx if dx else '?'}" + ("" if dx == dy else f"/{dy if dy else '?'}")
                   + f", cor #{r:02x}{g:02x}{b:02x}")
    return out


def report(blocks: dict[int, bytes | None]) -> str:
    img = image_from_blocks(blocks)
    if img is None:
        return "Leitura incompleta: não deu para conferir os blocos."
    decoded = decode(img)
    good = sum(b.ok for b in decoded)
    head = (f"Blocos conferidos: {good} de {len(decoded)} com checksum 0x55 − soma correto "
            "(estrutura confirmada; o significado de cada bloco ainda é hipótese).")
    return "\n".join([head, "Estágios de DPI lidos (pela tabela do sensor):"] + summary(img) + [b.line() for b in decoded])


# --- gravação (só DPI: valores, cores e quantos estágios ficam ligados) --------------------------------------------
STAGES = 5                       # estágios que a tela do software oficial e o Syntra mostram (a memória tem 8 vagas)
DPI_ADDR, COLOR_ADDR, COUNT_ADDR = 0x0C, 0x2C, 0x02
ACTIVE_ADDR = 0x04     # estágio de DPI em uso, a partir de 0 (leitura real + documentação da família CompX)


@dataclass(frozen=True)
class Op:
    addr: int
    data: bytes
    label: str


def _pair(n: int) -> bytes:
    return bytes([n & 0xFF, checksum(bytes([n & 0xFF]))])


def _entry(b0: int, b1: int, b2: int) -> bytes:
    body = bytes([b0, b1, b2])
    return body + bytes([checksum(body)])


def allowed(addr: int, data: bytes) -> bool:
    """Lista branca: só estes blocos podem ser gravados, e sempre com o checksum certo."""
    if not data or data[-1] != checksum(data[:-1]):
        return False
    if len(data) == 4 and addr in range(DPI_ADDR, DPI_ADDR + 4 * STAGES, 4):
        return data[2] == 0 and data[0] == data[1] and byte_to_dpi(data[0]) is not None
    if len(data) == 4 and addr in range(COLOR_ADDR, COLOR_ADDR + 4 * STAGES, 4):
        return True
    if len(data) != 2:
        return False
    if addr == ACTIVE_ADDR:
        return 0 <= data[0] < STAGES
    return addr == COUNT_ADDR and 1 <= data[0] <= STAGES


def active_stage(data: bytes) -> int | None:
    """Estágio em uso a partir dos 2 bytes do endereço 0x04; ``None`` se não estão no formato conhecido."""
    if len(data) < 2 or data[1] != checksum(data[:1]) or data[0] >= STAGES:
        return None
    return data[0]


def _rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def light_text(img: bytes) -> str:
    """O que dá para dizer da luz guardada no mouse. Só o modo 0 (Fluxo) e o brilho máximo estão corroborados."""
    d = img[0xA0:0xA7]
    if d[6] != checksum(d[:6]):
        return "Luz: não consegui ler."
    mode = "Fluxo" if d[0] == 0 else f"modo {d[0]} (ainda não sei qual efeito é)"
    bright = ", brilho máximo" if d[5] == 0xFF else ""
    return f"Luz no mouse: {mode}{bright} [{d[:6].hex(' ')}]. O modo Eco ainda não dá para identificar."


def adopt_dpi(img: bytes) -> list[tuple[bool, int, str]] | None:
    """Estágios (ligado, DPI, cor) que o mouse guarda; ``None`` se a memória não está num formato conhecido."""
    count = img[COUNT_ADDR]
    if img[COUNT_ADDR + 1] != checksum(bytes([count])) or not 1 <= count <= STAGES:
        return None
    out = []
    for i in range(STAGES):
        d = img[DPI_ADDR + 4 * i: DPI_ADDR + 4 * i + 4]
        c = img[COLOR_ADDR + 4 * i: COLOR_ADDR + 4 * i + 4]
        dpi = byte_to_dpi(d[0])
        if dpi is None or d[3] != checksum(d[:3]) or c[3] != checksum(c[:3]):
            return None
        out.append((i < count, dpi, "#%02x%02x%02x" % (c[0], c[1], c[2])))
    return out


def plan_dpi(img: bytes, stages: list[tuple[bool, int, str]], active: int | None = None) -> tuple[list[Op], str | None]:
    """Gravações que levam a memória ``img`` aos ``stages`` desejados (só o que mudou). Devolve (ops, problema)."""
    if len(stages) != STAGES:
        return [], "o mouse tem 5 estágios de DPI"
    on = [s[0] for s in stages]
    count = sum(on)
    if count < 1 or on != [True] * count + [False] * (STAGES - count):
        return [], "o mouse só aceita os estágios ligados em sequência, a partir do primeiro"
    ops: list[Op] = []
    want_count = _pair(count)
    if img[COUNT_ADDR:COUNT_ADDR + 2] != want_count:
        ops.append(Op(COUNT_ADDR, want_count, f"estágios ligados: {count}"))
    for i, (_, dpi, color) in enumerate(stages):
        b = dpi_to_byte(dpi)
        entry = _entry(b, b, 0)
        a = DPI_ADDR + 4 * i
        if img[a:a + 4] != entry:
            ops.append(Op(a, entry, f"estágio {i + 1}: {byte_to_dpi(img[a]) or '?'} → {byte_to_dpi(b)} DPI"))
        rgb = _entry(*_rgb(color))
        a = COLOR_ADDR + 4 * i
        if img[a:a + 4] != rgb:
            ops.append(Op(a, rgb, f"estágio {i + 1}: cor #%02x%02x%02x → {color}" % tuple(img[a:a + 3])))
    if active is not None:
        if not 0 <= active < count:
            return [], "o DPI em uso precisa ser um estágio ligado"
        if img[ACTIVE_ADDR:ACTIVE_ADDR + 2] != _pair(active):
            ops.append(Op(ACTIVE_ADDR, _pair(active), f"DPI em uso: estágio {active + 1}"))
    bad = [o for o in ops if not allowed(o.addr, o.data)]
    return ([], "bloco fora da lista permitida") if bad else (ops, None)


def same_blocks(a: bytes, b: bytes) -> bool:
    """As duas imagens são iguais nos blocos que o Syntra pode gravar (contagem, DPI e cores)."""
    spans = [(COUNT_ADDR, COUNT_ADDR + 2), (ACTIVE_ADDR, ACTIVE_ADDR + 2), (DPI_ADDR, DPI_ADDR + 4 * STAGES), (COLOR_ADDR, COLOR_ADDR + 4 * STAGES)]
    return all(a[x:y] == b[x:y] for x, y in spans)


def plan_restore(img: bytes, backup: bytes) -> list[Op]:
    """Gravações que devolvem os blocos permitidos ao que estava na leitura ``backup``."""
    ops = []
    addrs = [COUNT_ADDR, ACTIVE_ADDR] + [DPI_ADDR + 4 * i for i in range(STAGES)] + [COLOR_ADDR + 4 * i for i in range(STAGES)]
    for a in addrs:
        n = 2 if a in (COUNT_ADDR, ACTIVE_ADDR) else 4
        if img[a:a + n] != backup[a:a + n] and allowed(a, bytes(backup[a:a + n])):
            ops.append(Op(a, bytes(backup[a:a + n]), "restaurar bloco %04x" % a))
    return ops
