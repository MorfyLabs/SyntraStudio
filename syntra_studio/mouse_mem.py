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
            # do 0xA7 em diante o mouse pode ter espaço nunca gravado (tudo FF, visto numa leitura real): não é erro, e o
            # Syntra não escreve ali
            blank = a >= 0xA7 and chk == 0xFF and data == b"\xff" * size
            out.append(Block(a, data, chk, blank or chk == checksum(data), note))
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


# Botões: 0x60 + 4·vaga. A ordem das linhas segue os 8 botões do software oficial (Cfg.ini K1..K8) e bate com a leitura real
# do mouse; os tipos são os do projeto OpenMouse (Redragon CompX). Combinação de teclas/multimídia (tipo 5) só é devolvida
# pelo Restaurar: o conteúdo dela fica em 0x100 + 0x20·vaga, que o Syntra nunca escreve.
BUTTON_ADDR = 0x60
BUTTON_SLOTS = (0, 1, 2, 8, 4, 3, 10, 11)     # esquerdo, direito, roda, lateral 1, lateral 2, lateral 3, DPI +, DPI −
BUTTON_CODES = {
    "left": (1, 0x01, 0), "right": (1, 0x02, 0), "middle": (1, 0x04, 0), "back": (1, 0x08, 0), "forward": (1, 0x10, 0),
    "dpi_cycle": (2, 1, 0), "dpi_up": (2, 2, 0), "dpi_down": (2, 3, 0), "triple_click": (4, 0x32, 3),
    "polling_switch": (7, 0, 0), "rgb_toggle": (8, 0, 0), "profile_switch": (9, 0, 0), "off": (0, 0, 0),
}
_RESTORABLE = set(BUTTON_CODES.values()) | {(5, 0, 0)}
_MODIFIERS = ((0x01, "Ctrl"), (0x02, "Shift"), (0x04, "Alt"), (0x08, "Win"))
_MEDIA = {0xCD: "tocar/pausar", 0xB5: "próxima faixa", 0xB6: "faixa anterior", 0xB7: "parar", 0xE2: "mudo",
          0xE9: "volume +", 0xEA: "volume −", 0x183: "player de mídia", 0x18A: "e-mail", 0x192: "calculadora",
          0x194: "explorador de arquivos", 0x223: "página inicial", 0x224: "voltar no navegador"}
_KEYS = {**{4 + i: c for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")},
         **{30 + i: c for i, c in enumerate("1234567890")}, **{58 + i: f"F{i + 1}" for i in range(12)},
         40: "Enter", 41: "Esc", 42: "Backspace", 43: "Tab", 44: "Espaço", 74: "Home", 75: "PgUp", 76: "Delete",
         77: "End", 78: "PgDn", 79: "→", 80: "←", 81: "↓", 82: "↑"}


def combo_address(slot: int) -> int:
    return 0x100 + 0x20 * slot


def combo_text(payload: bytes) -> str:
    """"Ctrl+C", "multimídia: mudo" ou "" quando o conteúdo não está no formato conhecido."""
    if not payload or not 1 <= payload[0] <= 9 or len(payload) < 2 + 3 * payload[0]:
        return ""
    end = 1 + 3 * payload[0]
    if payload[end] != checksum(payload[:end]):
        return ""
    names: list[str] = []
    for i in range(1, end, 3):
        kind, code, high = payload[i: i + 3]
        if kind == 0x80:
            names += [name for bit, name in _MODIFIERS if code & bit]
        elif kind == 0x81:
            names.append(_KEYS.get(code, f"tecla {code:02x}"))
        elif kind == 0x82:
            names.append("multimídia: " + _MEDIA.get(code | high << 8, f"{code | high << 8:04x}"))
    return "+".join(names)


def button_at(img: bytes, row: int) -> str:
    """O que a linha ``row`` faz no mouse: uma chave de ``BUTTON_CODES``, "combo" ou "keep" (formato desconhecido)."""
    a = BUTTON_ADDR + 4 * BUTTON_SLOTS[row]
    entry = img[a:a + 4]
    if entry[3] != checksum(entry[:3]):
        return "keep"
    if tuple(entry[:3]) == (5, 0, 0):
        return "combo"
    return next((k for k, v in BUTTON_CODES.items() if v == tuple(entry[:3])), "keep")


def plan_buttons(img: bytes, actions: list[str]) -> tuple[list[Op], str | None]:
    """Gravações que levam os botões aos ``actions``; ação sem código conhecido ("keep", macro...) não muda nada."""
    after = bytearray(img)
    ops: list[Op] = []
    for row, action in enumerate(actions[:len(BUTTON_SLOTS)]):
        code = BUTTON_CODES.get(action)
        if code is None:
            continue
        a = BUTTON_ADDR + 4 * BUTTON_SLOTS[row]
        entry = _entry(*code)
        if img[a:a + 4] != entry:
            after[a:a + 4] = entry
            ops.append(Op(a, entry, f"botão {row + 1}"))
    left = _entry(*BUTTON_CODES["left"])
    if ops and not any(after[BUTTON_ADDR + 4 * s: BUTTON_ADDR + 4 * s + 4] == left for s in BUTTON_SLOTS):
        return [], "um dos botões precisa continuar sendo o clique esquerdo"
    return ops, None


def allowed(addr: int, data: bytes) -> bool:
    """Lista branca: só estes blocos podem ser gravados, e sempre com o checksum certo."""
    if not data or data[-1] != checksum(data[:-1]):
        return False
    if len(data) == 4 and addr in range(DPI_ADDR, DPI_ADDR + 4 * STAGES, 4):
        return data[2] == 0 and data[0] == data[1] and byte_to_dpi(data[0]) is not None
    if len(data) == 4 and addr in {BUTTON_ADDR + 4 * s for s in BUTTON_SLOTS}:
        return tuple(data[:3]) in _RESTORABLE
    if len(data) == 4 and addr in range(COLOR_ADDR, COLOR_ADDR + 4 * STAGES, 4):
        return True
    if addr == LIGHT_ADDR:
        return (len(data) == 7 and data[0] in LIGHT_MODES.values() and data[4] in SPEED_STREAM + SPEED_OTHER + (0,)
                and data[5] in BRIGHTNESS + (0,))
    if len(data) != 2:
        return False
    if addr == POLL_ADDR:
        return data[0] in POLLING_CODES.values()
    if addr == LED_DPI_ADDR:
        return data[0] in DPI_LED_MODES.values()
    if addr == ACTIVE_ADDR:
        return 0 <= data[0] < STAGES
    return addr == COUNT_ADDR and 1 <= data[0] <= STAGES


# Luz, luz do DPI e polling: formato tirado do OemDrv.exe e igual ao do projeto aberto OpenMouse (Redragon da família CompX).
POLL_ADDR, LED_DPI_ADDR, LIGHT_ADDR = 0x00, 0x4C, 0xA0
LIGHT_MODES = {"streaming": 0, "breathing": 1, "steady": 2, "off": 4}     # "neon" não tem número conhecido
SPEED_STREAM = (0x2D, 0x28, 0x23, 0x1E, 0x19, 0x13, 0x0F, 0x0A, 0x05, 0x03)   # níveis 1 a 10
SPEED_OTHER = (0xFF, 0xE6, 0xD2, 0xBE, 0xAA, 0x96, 0x82, 0x6E, 0x46, 0x28)
BRIGHTNESS = (0x19, 0x32, 0x4B, 0x64, 0x7D, 0x96, 0xAF, 0xC8, 0xE1, 0xFF)
DPI_LED_MODES = {"off": 0, "steady": 1, "breathing": 2}
POLLING_CODES = {1000: 1, 500: 2, 250: 4, 125: 8}


def _level(percent: int) -> int:
    return max(1, min(10, int(percent / 10 + 0.5)))


def dpi_look(colors: bytes, mode: bytes) -> tuple[list[str | None], str | None]:
    """(cor de cada estágio, efeito da luz do DPI) como o mouse guarda; ``None`` no que não confere."""
    out: list[str | None] = []
    for i in range(5):
        e = colors[4 * i:4 * i + 4]
        out.append("#%02x%02x%02x" % tuple(e[:3]) if len(e) == 4 and (0x55 - sum(e[:3])) & 0xFF == e[3] else None)
    ok = len(mode) == 2 and (0x55 - mode[0]) & 0xFF == mode[1]
    return out, next((k for k, v in DPI_LED_MODES.items() if ok and v == mode[0]), None)


def plan_settings(img: bytes, light: tuple[str, str, int, int], dpi_effect: str, polling: int) -> list[Op]:
    """Gravações de luz (efeito, cor, brilho %, velocidade %), efeito da luz do DPI e taxa de polling; só o que mudou."""
    ops: list[Op] = []
    code = POLLING_CODES.get(polling)
    if code is not None and img[POLL_ADDR:POLL_ADDR + 2] != _pair(code):
        ops.append(Op(POLL_ADDR, _pair(code), f"taxa de polling: {polling} Hz"))
    mode = DPI_LED_MODES.get(dpi_effect)
    if mode is not None and img[LED_DPI_ADDR:LED_DPI_ADDR + 2] != _pair(mode):
        ops.append(Op(LED_DPI_ADDR, _pair(mode), f"luz do DPI: {dict(off='desligada', steady='fixa', breathing='respiração')[dpi_effect]}"))
    effect, color, brightness, speed = light
    mode = LIGHT_MODES.get(effect)
    if mode is not None:
        body = bytearray(img[LIGHT_ADDR:LIGHT_ADDR + 6])
        body[0] = mode
        if effect != "off":      # apagar muda só o modo, como o software oficial
            table = SPEED_STREAM if effect == "streaming" else SPEED_OTHER
            body[1:4] = bytes(_rgb(color))
            body[4] = table[_level(speed) - 1]
            body[5] = BRIGHTNESS[_level(brightness) - 1]
        record = bytes(body) + bytes([checksum(bytes(body))])
        if img[LIGHT_ADDR:LIGHT_ADDR + 7] != record:
            name = dict(streaming="Fluxo", breathing="Respiração", steady="Fixo", off="Desligada")[effect]
            ops.append(Op(LIGHT_ADDR, record, f"luz: {name}" + ("" if effect == "off" else
                                                                 f", cor {color}, brilho {_level(brightness) * 10}%")))
    return ops


def read_settings(img: bytes) -> dict:
    """O que o mouse guarda de luz e polling; só as chaves reconhecidas."""
    out: dict = {}
    pair = img[POLL_ADDR:POLL_ADDR + 2]
    for hz, code in POLLING_CODES.items():
        if pair == _pair(code):
            out["polling"] = hz
    pair = img[LED_DPI_ADDR:LED_DPI_ADDR + 2]
    for key, mode in DPI_LED_MODES.items():
        if pair == _pair(mode):
            out["dpi_effect"] = key
    d = img[LIGHT_ADDR:LIGHT_ADDR + 7]
    if len(d) == 7 and d[6] == checksum(d[:6]):
        for key, mode in LIGHT_MODES.items():
            if d[0] == mode:
                out["effect"] = key
                out["color"] = "#%02x%02x%02x" % (d[1], d[2], d[3])
                table = SPEED_STREAM if key == "streaming" else SPEED_OTHER
                if d[4] in table:
                    out["speed"] = (table.index(d[4]) + 1) * 10
                if d[5] in BRIGHTNESS:
                    out["brightness"] = (BRIGHTNESS.index(d[5]) + 1) * 10
    return out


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
    spans = [(POLL_ADDR, POLL_ADDR + 2), (LED_DPI_ADDR, LED_DPI_ADDR + 2), (LIGHT_ADDR, LIGHT_ADDR + 7),
             (BUTTON_ADDR, BUTTON_ADDR + 4 * 12),
             (COUNT_ADDR, COUNT_ADDR + 2), (DPI_ADDR, DPI_ADDR + 4 * STAGES), (COLOR_ADDR, COLOR_ADDR + 4 * STAGES)]
    return all(a[x:y] == b[x:y] for x, y in spans)


def plan_restore(img: bytes, backup: bytes) -> list[Op]:
    """Gravações que devolvem os blocos permitidos ao que estava na leitura ``backup``."""
    ops = []
    pairs = (POLL_ADDR, LED_DPI_ADDR, COUNT_ADDR, ACTIVE_ADDR)
    addrs = [*pairs, LIGHT_ADDR] + [DPI_ADDR + 4 * i for i in range(STAGES)] + [COLOR_ADDR + 4 * i for i in range(STAGES)]
    addrs += [BUTTON_ADDR + 4 * s for s in BUTTON_SLOTS]
    for a in addrs:
        n = 7 if a == LIGHT_ADDR else 2 if a in pairs else 4
        if img[a:a + n] != backup[a:a + n] and allowed(a, bytes(backup[a:a + n])):
            ops.append(Op(a, bytes(backup[a:a + n]), "restaurar bloco %04x" % a))
    return ops
