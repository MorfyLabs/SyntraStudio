"""Redragon Ucal Pro (258A:010C) direto por USB HID, com os relatórios capturados no software original.

Fatos (captura): Feature Report 0x06 de 520 bytes na interface MI_01.
- Global: 0x84 -> 0x04(global) -> 0x0A, com R/G/B nos offsets 29/30/31 do 0x0A.
- Individual: 0x84 -> 0x04(individual) -> 0x06, três planos de 126 bytes: A=8+N, B=134+N, C=260+N.
Hipóteses (precisam de teste no teclado): A=R, C=G, B=B; valores intermediários (0-255) por canal;
começar do snapshot com os três planos zerados como estado "tudo apagado".
Não se inventa nenhum byte: os relatórios saem dos templates (ucal_pro.json) e só os offsets acima mudam.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..color import RGB
from ..config import config_dir
from . import ucal_live
from .base import Device, HardwareEffect, Zone

log = logging.getLogger(__name__)

VID, PID, INTERFACE, LENGTH = 0x258A, 0x010C, "mi_01", 520
GLOBAL_RGB = (29, 30, 31)
PLANE_A, PLANE_B, PLANE_C, SLOTS = 8, 134, 260, 126
CHANNEL_PLANES = {"r": PLANE_A, "g": PLANE_C, "b": PLANE_B}  # inferência condicional (ver docstring)
TAIL = (386, 520)
REPORT_GAP = 0.004  # pausa entre os 3 relatórios de uma transação
# CONFIRMADO no pacote do fabricante (Redragon K673WB-RGB-PRO Setup v2.0 20240914, Dev/kb/KB.ini):
#   Psd=3,0,0,0,1,89  -> resposta do comando 0x82 (página 1), bytes [8:14] = 03 00 00 00 01 89.
# A assinatura antiga (...00ba) não tem nenhuma evidência e nunca casava com o teclado real.
UCAL_PRO_SIGNATURE = bytes.fromhex("030000000189")
# KB.ini: LedOpt1..18 = efeitos de hardware 1-18 e 21 = personalizado por tecla; Light=0..4 e Speed=0..4.
# Tabela de parâmetros: offset 0x38 + 2*id (brilho; velocidade no nibble alto do byte seguinte; nibble 7 = multicolor).
# (nome, offset, tem_cor): "tem_cor" vem da coluna "color" do LedOpt; 3, 15, 16 e 17 não têm seletor de cor.
LEVEL_MAX = 4
PALETTE_SLOTS = 7       # slot 0 = cor do usuário; 1-6 = predefinidas do firmware (OpenAula)
PALETTE_BLOCK = 21      # bytes por efeito na tabela de cores
MULTICOLOR_SLOT = 7     # nibble 7 = o efeito percorre todas as cores
CUSTOM_EFFECT_ID = 21
PER_KEY_LENGTH = 0x17A                         # 3 planos de 126 bytes; o relatório declara 0x180
COLOR_TABLE_LENGTH = 0x200                    # 24 blocos de 21 bytes (504) + 8 bytes finais
COLOR_BLOCKS_LENGTH = 24 * PALETTE_BLOCK
# Fim da tabela como o fabricante GRAVA (captura do 0x0A): a assinatura 5A A5 fica em 506-507.
# A LEITURA (0x8A) não é validada por ela: no K673 real a tabela lida não trouxe 5A A5 em 506
# ("Assinatura do bloco HID 0x8A não confere"); só a gravação escreve esse final.
COLOR_TABLE_TRAILER = bytes([0x00, 0x00, 0x5A, 0xA5, 0x00, 0x00, 0x00, 0x00])


def _effect_offset(effect_id: int) -> int:
    return 0x38 + 2 * effect_id


NATIVE_EFFECTS = {
    0: ("Desligado", None, False),
    1: ("Fixo", _effect_offset(1), True),
    2: ("Respiração", _effect_offset(2), True),
    3: ("Ciclo de cores", _effect_offset(3), False),
    4: ("Piscante", _effect_offset(4), True),
    5: ("Pingos de chuva", _effect_offset(5), True),
    6: ("Roda de arco-íris", _effect_offset(6), True),
    7: ("Ondas brilhantes", _effect_offset(7), True),
    8: ("Estrelas cintilantes", _effect_offset(8), True),
    9: ("Sombra oculta", _effect_offset(9), True),
    10: ("Cobra retrô", _effect_offset(10), True),
    11: ("Fluxo neon", _effect_offset(11), True),
    12: ("Reação", _effect_offset(12), True),
    13: ("Onda senoidal", _effect_offset(13), True),
    14: ("Varredura lateral", _effect_offset(14), True),
    15: ("Moinho girando", _effect_offset(15), False),
    16: ("Cachoeira colorida", _effect_offset(16), False),
    17: ("Florescer", _effect_offset(17), False),
    18: ("Furacão", _effect_offset(18), True),
}
USER_COLOR_EFFECTS = {i for i, (_n, off, has_color) in NATIVE_EFFECTS.items() if has_color and off is not None}
# Blocos de efeito do app que têm um modo equivalente rodando no próprio teclado, pelo que o dono viu nele
# (relatório de 24/12/2026): o 3 troca o teclado inteiro de cor junto e o 11 é a onda arco-íris. Os demais
# (Gradiente, Onda de cor, Canvas) não têm equivalente: viram uma imagem por tecla, parada.
APP_EFFECT_NATIVE = {"off": 0, "static": 1, "breathing": 2, "rainbow": 11, "spectrum": 3, "starlight": 8}
MACRO_PAGE_SIZE = 512
MACRO_MAX_PAGES = 1  # catálogo em uma página de 512 B (OemDrv via OpenAula); mais páginas não provadas
KEYMAP_LAYERS = 3
KEYMAP_PAYLOAD_SIZE = 504


# ---------------------------------------------------------------- codificação do que o teclado guarda
# Um só jeito de montar (gravar) e de ler (comparar) cada campo: o que a interface chama de "sincronizado" é
# exatamente igual ao que a gravação escreve, inclusive arredondamentos e campos que só valem em alguns efeitos.
def effect_levels(effect_id: int, brightness: float, speed: float, color_slot: int | None) -> tuple[int, int, int]:
    """(brilho 0-4, velocidade 0-4, cor 0-7) como o teclado guarda o efeito nativo."""
    _name, _offset, has_color = NATIVE_EFFECTS[effect_id]
    level = max(0, min(LEVEL_MAX, round(float(brightness) * LEVEL_MAX)))
    speed_level = max(0, min(LEVEL_MAX, round(float(speed))))
    if has_color:
        nibble = 0 if color_slot is None else max(0, min(MULTICOLOR_SLOT, int(color_slot)))
    else:
        nibble = MULTICOLOR_SLOT  # capturado nos efeitos sem seletor de cor
    return level, speed_level, nibble


def encode_effect_config(config: bytes, effect_id: int, brightness: float, speed: float,
                         color_slot: int | None) -> bytes:
    """Bloco 0x84 com o efeito nativo escolhido: só 0x0A, 0x09 e o par do efeito mudam; o resto é preservado."""
    out = bytearray(config)
    out[0x0A] = effect_id
    out[0x09] = 0
    offset = NATIVE_EFFECTS[effect_id][1]
    if offset is not None:
        level, speed_level, nibble = effect_levels(effect_id, brightness, speed, color_slot)
        out[offset] = level
        out[offset + 1] = (speed_level << 4) | nibble
    return bytes(out)


def encode_custom_config(config: bytes) -> bytes:
    """Bloco 0x84 no modo por tecla (efeito 21); o resto do bloco é preservado."""
    out = bytearray(config)
    out[0x0A] = CUSTOM_EFFECT_ID
    out[0x09] = 1
    return bytes(out)


def encode_per_key(slots: dict[int, RGB]) -> bytes:
    """Três planos de 126 bytes (R, G, B), um byte por slot da grade do firmware (OpenAula: planar R/G/B)."""
    per_key = bytearray(PER_KEY_LENGTH)
    for n, c in slots.items():
        if not 0 <= n < SLOTS:
            raise ValueError(f"slot {n} fora de 0-{SLOTS - 1}")
        per_key[n] = c.r
        per_key[0x7E + n] = c.g
        per_key[0xFC + n] = c.b
    return bytes(per_key)


def decode_per_key(per_key: bytes) -> list[RGB]:
    """Inverso de encode_per_key: a cor de cada um dos 126 slots."""
    if len(per_key) < PER_KEY_LENGTH:
        raise ValueError("bloco por tecla incompleto")
    return [RGB(per_key[n], per_key[0x7E + n], per_key[0xFC + n]) for n in range(SLOTS)]


def native_signature(effect_id: int, level: int, speed_level: int, nibble: int,
                     palette: tuple[RGB, ...] | None) -> tuple:
    """O que identifica um efeito nativo guardado: só entram os campos que valem para ele.

    Desligado não tem parâmetros; Fixo e Desligado não têm velocidade; o seletor de cor só vale nos efeitos com cor;
    a paleta (7 cores) só nos efeitos que usam a tabela de cores. Rascunho e teclado passam pela mesma regra."""
    _name, offset, has_color = NATIVE_EFFECTS[effect_id]
    if offset is None:
        return (effect_id,)
    sig: list = [effect_id, level]
    if effect_id not in (0, 1):
        sig.append(speed_level)
    if has_color:
        sig.append(nibble)
    if effect_id in USER_COLOR_EFFECTS and palette is not None:
        sig.append(tuple(palette))
    return tuple(sig)


def draft_signature(effect_id: int, brightness: float, speed: float, color_slot: int | None,
                    palette: list[RGB] | None) -> tuple:
    """Assinatura do que a gravação escreveria para este rascunho (mesmos arredondamentos da gravação)."""
    level, speed_level, nibble = effect_levels(effect_id, brightness, speed, color_slot)
    return native_signature(effect_id, level, speed_level, nibble, None if palette is None else tuple(palette))


@dataclass(frozen=True)
class EffectSetting:
    """Parâmetros que o teclado guarda para um efeito nativo."""

    brightness: int  # 0-4
    speed: int       # 0-4
    color: int       # 0-6 = uma das 7 cores do efeito; 7 = multicolor


@dataclass(frozen=True)
class UcalState:
    """Tudo o que se recupera da memória do teclado (só leitura): a configuração inteira, não só o efeito ativo."""

    effect: int                                  # id do efeito ativo em 0x0A (0-18 nativos; 21 = imagem por tecla)
    effects: dict[int, EffectSetting]            # parâmetros guardados de cada efeito nativo
    palettes: dict[int, tuple[RGB, ...]]         # as 7 cores de cada efeito que usa cores
    per_key: bytes                               # planos por tecla (0x86), como o teclado devolveu
    config: bytes                                # bloco 0x84 como veio
    color_table_tail: bytes                      # 8 bytes finais da tabela de cores, como vieram

    @property
    def is_custom(self) -> bool:
        return self.effect == CUSTOM_EFFECT_ID

    @property
    def is_native(self) -> bool:
        return self.effect in NATIVE_EFFECTS

    def signature(self, effect_id: int) -> tuple:
        """Assinatura do efeito como o teclado o guarda (ver native_signature)."""
        if NATIVE_EFFECTS[effect_id][1] is None:
            return (effect_id,)
        e = self.effects[effect_id]
        return native_signature(effect_id, e.brightness, e.speed, e.color, self.palettes.get(effect_id))

    def palette_recorded(self, effect_id: int) -> bool:
        """False quando o bloco do efeito está zerado: o teclado não tem cores gravadas para ele."""
        return any(c.r or c.g or c.b for c in self.palettes.get(effect_id, ()))


def templates() -> dict[str, bytes]:
    """Os 6 relatórios capturados, conferidos pelo SHA-256 antes de qualquer uso."""
    data = json.loads((Path(__file__).with_name("ucal_pro.json")).read_text(encoding="utf-8"))
    out = {}
    for key, t in data["templates"].items():
        body = bytes.fromhex(t["hex"])
        if len(body) != LENGTH or body[0] != 0x06 or hashlib.sha256(body).hexdigest() != t["sha256"]:
            raise ValueError(f"template {key} inválido")
        out[key] = body
    return out


def build_global(t: dict[str, bytes], color: RGB) -> list[bytes]:
    """0x84 -> 0x04 -> 0x0A com os templates globais; só os 3 bytes RGB do 0x0A mudam."""
    body = bytearray(t["global:0x0a"])
    body[GLOBAL_RGB[0]], body[GLOBAL_RGB[1]], body[GLOBAL_RGB[2]] = color.r, color.g, color.b
    return [t["global:0x84"], t["global:0x04"], bytes(body)]


def blank_individual(t: dict[str, bytes]) -> bytes:
    """Snapshot capturado com os três planos zerados (cabeçalho e cauda 386-519 preservados)."""
    body = bytearray(t["individual:0x06"])
    for start in (PLANE_A, PLANE_B, PLANE_C):
        body[start:start + SLOTS] = bytes(SLOTS)
    return bytes(body)


def build_individual(t: dict[str, bytes], base: bytes, slots: dict[int, RGB]) -> list[bytes]:
    """0x84 -> 0x04 -> 0x06 com os templates individuais; só os bytes dos slots pedidos mudam."""
    body = bytearray(base)
    for n, c in slots.items():
        if not 0 <= n < SLOTS:
            raise ValueError(f"slot {n} fora de 0-{SLOTS - 1}")
        body[CHANNEL_PLANES["r"] + n] = c.r
        body[CHANNEL_PLANES["g"] + n] = c.g
        body[CHANNEL_PLANES["b"] + n] = c.b
    return [t["individual:0x84"], t["individual:0x04"], bytes(body)]


# --------------------------------------------------------------- layout físico
# Disposição 75% do Ucal Pro (fileira F, números, letras, navegação à direita, setas). O knob não tem LED.
def _row(y, start, keys):
    """keys: nome ou (nome, largura[, altura]) ou ("+", espaço)."""
    out, x = [], start
    for k in keys:
        name, w, h = (k, 1, 1) if isinstance(k, str) else (k + (1,))[:3] if len(k) == 2 else k
        if name != "+":
            out.append((name, x, y, w, h))
        x += w
    return out


# ABNT2 75% do Ucal Pro K673 (foto oficial vista de cima), em unidades de tecla. 82 LEDs; o knob (acima do Ins)
# não tem LED. F1 começa a 1 tecla do Esc, os grupos de F têm meia tecla entre si, a coluna da direita
# (Ins, Del, PgUp, PgDn) fica meia tecla afastada e as setas um pouco mais baixas.
GEOMETRY = [
    _row(0, 0, ["Escape", ("+", 1), "F1", "F2", "F3", "F4", ("+", .5), "F5", "F6", "F7", "F8", ("+", .5),
                "F9", "F10", "F11", "F12"]),
    _row(1.25, 0, ["'", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "-", "=", ("Backspace", 2),
                   ("+", .5), "Insert"]),
    _row(2.25, 0, [("Tab", 1.5), "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "´", "[",
                   ("+", .25), ("Enter", 1.25, 2), ("+", .5), "Delete"]),
    _row(3.25, 0, [("Caps Lock", 1.75), "A", "S", "D", "F", "G", "H", "J", "K", "L", "Ç", "~", "]",
                   ("+", 1.75), "Page Up"]),
    _row(4.25, 0, [("Left Shift", 1.25), "\\", "Z", "X", "C", "V", "B", "N", "M", ",", ".", ";",
                   ("/", 1.75), ("+", .25), "Up Arrow", ("+", .25), "Page Down"]),
    _row(5.25, 0, [("Left Control", 1.25), ("Left Windows", 1.25), ("Left Alt", 1.25), ("Space", 6.25),
                   "Right Alt", "Fn", "Right Control", ("+", .25), "Left Arrow", "Down Arrow", "Right Arrow"]),
]
ARROW_DROP = 0.15  # o bloco das setas fica um pouco abaixo da fileira
GEOMETRY = [[(k, x, y + (ARROW_DROP if k.endswith("Arrow") else 0), w, h) for k, x, y, w, h in r] for r in GEOMETRY]
ROWS = [[k[0] for k in r] for r in GEOMETRY]
SHORT = {"Escape": "Esc", "Insert": "Ins", "Delete": "Del", "Backspace": "Bksp", "Page Up": "PgUp",
         "Page Down": "PgDn", "Caps Lock": "Caps", "Left Shift": "Shift", "Left Control": "Ctrl",
         "Right Control": "Ctrl", "Left Windows": "Win", "Left Alt": "Alt", "Right Alt": "Alt", "Up Arrow": "↑",
         "Down Arrow": "↓", "Left Arrow": "←", "Right Arrow": "→", "Space": ""}
# Os 82 slots que acendem na captura. O firmware usa uma grade de 21 colunas x 6 linhas, por coluna:
# slot = 6 * coluna + linha. Cada linha da grade tem exatamente as teclas da fileira (13, 15, 14, 15, 15, 10);
# o Enter ISO acende pela linha de baixo (a do Caps).
ACTIVE_SLOTS = [0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 24, 25, 26, 27, 28,
                30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 42, 43, 44, 45, 46, 48, 49, 50, 51, 52, 53, 54, 55, 56,
                57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 72, 73, 74, 75, 76, 78, 79, 81, 82, 83, 88, 89,
                91, 92, 93, 94, 95]


def layout_zone() -> Zone:
    cols = max(len(r) for r in GEOMETRY)
    keys, geo = [], []
    for r in GEOMETRY:
        for i in range(cols):
            k = r[i] if i < len(r) else None
            keys.append(k[0] if k else "")
            geo.append(tuple(k[1:]) if k else None)
    labels = [SHORT.get(k, k) for k in keys]
    z = Zone("Teclado", len(keys), (len(GEOMETRY), cols), labels, keys, geo)
    z.knobs = [(15.5, 0, 1, 1)]  # o knob (sem LED) acima do Ins, só no desenho
    z.naming = "abnt"  # nomes pelas legendas ABNT2 (camadas: tecla pressionada -> LED pela posição)
    return z


def default_mapping() -> dict[str, int]:
    """Tecla -> slot pela grade do firmware: em cada linha, as teclas da esquerda para a direita."""
    rows = [list(r) for r in ROWS]
    rows[2].remove("Enter")
    rows[3].insert(rows[3].index("Page Up"), "Enter")
    out = {}
    for r, keys in enumerate(rows):
        slots = sorted(n for n in ACTIVE_SLOTS if n % 6 == r)
        assert len(slots) == len(keys), (r, len(slots), len(keys))
        out.update(zip(keys, slots))
    return out


# ------------------------------------------------------------------- aparelho
class _NoTransport:
    def close(self) -> None:
        pass


class UcalAusente(OSError):
    """O Windows não lista mais o teclado: evidência de desconexão, e não só uma leitura que falhou."""


class UcalTransport:
    """Abre a coleção certa e escreve transações inteiras, uma de cada vez (sem intercalar)."""

    def __init__(self, path: str) -> None:
        from . import hidwin

        self.hid = hidwin
        self.path = path
        self.handle = None
        self.lock = threading.Lock()
        self.last_used = -10.0      # quando a memória foi lida ou gravada: o envio ao vivo espera

    def retarget(self, path: str) -> None:
        """O teclado voltou em outra porta USB (outro caminho HID): solta o handle antigo e passa a abrir o novo."""
        with self.lock:
            self._close_unlocked()
            self.path = path

    def _ensure_open_unlocked(self) -> None:
        if self.handle is None:
            self.handle = self.hid.open_path(self.path)
            if self.handle is None:
                raise OSError("não foi possível abrir o Ucal Pro (desconectado ou em uso)")

    def _close_unlocked(self) -> None:
        if self.handle is not None:
            self.hid.close(self.handle)
            self.handle = None

    def send(self, reports: list[bytes]) -> None:
        with self.lock:
            self.last_used = time.monotonic()
            if not reports:
                raise ValueError("transação HID vazia")
            self._ensure_open_unlocked()
            for attempt in (1, 2):
                ok = True
                failed_report = 0
                for r in reports:
                    if len(r) != LENGTH or r[0] != 0x06:
                        raise ValueError("relatório fora do formato capturado")
                    if not self.hid.set_feature(self.handle, r):
                        ok = False
                        failed_report = r[1]
                        break
                    time.sleep(REPORT_GAP)
                if ok:
                    return
                log.warning("Ucal Pro: falha ao escrever o relatório 0x%02X (tentativa %d)", failed_report, attempt)
                self._close_unlocked()
                if attempt == 1:
                    self._ensure_open_unlocked()
            raise OSError("o Ucal Pro recusou o relatório")


    def read_feature(self, request: bytes, attempts: int = 4) -> bytes:
        """Solicita um Feature Report e lê a resposta. Apenas leitura, sem comandos de escrita."""
        if len(request) != LENGTH or request[0] != 0x06 or (request[1] & 0x80) == 0:
            raise ValueError("solicitação HID de leitura inválida")
        with self.lock:
            self.last_used = time.monotonic()
            for attempt in range(attempts):
                self._ensure_open_unlocked()
                if not self.hid.set_feature(self.handle, request):
                    self._close_unlocked()
                    time.sleep(0.04)
                    continue
                time.sleep(0.05)
                response = self.hid.get_feature(self.handle, request[0], len(request))
                if (response is not None and len(response) == LENGTH
                        and response[0] == request[0] and response[1] == request[1]
                        and response[2] == request[2]):
                    return response
                time.sleep(0.04)
            raise OSError(f"o Ucal Pro não respondeu à leitura HID 0x{request[1]:02X}")

    def close(self) -> None:
        with self.lock:
            self._close_unlocked()


def _quant(c: RGB) -> RGB:
    """Arredonda em degraus de 8: diferenças invisíveis não viram uma transação USB a mais."""
    return RGB(min(255, (c.r + 4) & ~7), min(255, (c.g + 4) & ~7), min(255, (c.b + 4) & ~7))


class UcalProDevice(Device):
    """Redragon Ucal Pro: alterações ficam em rascunho até a pessoa mandar gravar.

    Cada transação de Feature Report é persistida pelo controlador do teclado. Portanto,
    set_frame nunca escreve no USB: a gravação só ocorre em store_frame/store_global,
    acionados explicitamente pelo botão "Gravar na memória do teclado".
    """

    kind = "ucal"
    palette_slots = PALETTE_SLOTS  # a página mostra as 7 cores de cada efeito nativo

    def __init__(self, transport, mapping: dict[str, int] | None = None) -> None:
        super().__init__(_NoTransport(), "Redragon Ucal Pro", "258A:010C")
        self.io = transport
        self.t = templates()
        self.base = blank_individual(self.t)
        self.mapping = mapping if mapping is not None else {}
        self._zone = layout_zone()
        self._preview_slots: dict[int, RGB] = {}
        self._last_stored_slots: dict[int, RGB] | None = None
        self._pending_global_color: RGB | None = None
        self.signature: bytes | None = None
        self.macro_supported = False
        self.macro_status = "Identidade do controlador ainda não verificada."
        self._last_stored_kind = ""
        self._last_native_snapshot: tuple[bytes, bytes | None] | None = None
        self._last_perkey_snapshot: bytes | None = None
        self._last_stored_reports: list[bytes] | None = None
        self._live: ucal_live.LiveChannel | None = None    # modo ao vivo (opcional): ver ``ucal_live``
        self.live_error = ""
        self.live_sent = [0, 0]                            # quadros aceitos, recusados
        self._live_fails, self._live_retry = 0, 0.0
        self.live_listing = ""                             # o que o Windows mostrou quando o canal não apareceu

    # -- modo ao vivo (opcional, desligado por padrão; não grava na memória) ----------------------------------
    @property
    def live(self) -> bool:
        return self._live is not None

    @property
    def static_only(self) -> bool:
        """Sem o modo ao vivo a luz só muda gravando na memória."""
        return self._live is None

    @property
    def needs_stream(self) -> bool:
        """O teclado volta ao que está gravado se os quadros pararem: até cor parada é reenviada."""
        return self._live is not None

    def start_live(self, opener=None) -> bool:
        if self._live is not None:
            return True
        if not self.macro_supported and self.signature is None:
            try:
                self.probe_macro_support()      # só leitura
            except OSError as exc:
                self.live_error = str(exc)
                return False
        if not self.macro_supported:
            self.live_error = "o teclado não foi identificado como o modelo que tem este canal"
            return False
        self.live_listing = ""
        try:
            self._live = (opener or ucal_live.open_channel)()
        except OSError as exc:
            self.live_error = str(exc)
            self.live_listing = getattr(exc, "listing", "")
            log.info("Ucal Pro: modo ao vivo: %s", exc)
            return False
        self.live_error, self.live_sent = "", [0, 0]
        self._live_fails, self._live_retry = 0, 0.0
        log.info("Ucal Pro: modo ao vivo ligado (quadro de %s bytes)", getattr(self._live, "length", "?"))
        return True

    def stop_live(self) -> None:
        channel, self._live = self._live, None
        if channel is not None:
            channel.close()
            log.info("Ucal Pro: modo ao vivo desligado (quadros aceitos %d, recusados %d)", *self.live_sent)

    def _send_live(self, slots: dict[int, RGB]) -> None:
        """Um quadro. Nunca levanta erro: o motor largaria o teclado."""
        channel = self._live
        now = time.monotonic()
        if channel is None or now < self._live_retry or now - getattr(self.io, "last_used", -10.0) < 0.6:
            return                      # falhando em série, ou a memória acabou de ser usada: espera
        lock = getattr(self.io, "lock", None)
        if lock is not None and not lock.acquire(blocking=False):
            return                      # lendo ou gravando agora: não atravessa
        try:
            ok = channel.send(slots)
        except Exception as exc:  # noqa: BLE001
            ok = False
            self.live_error = str(exc)
        else:
            if not ok:
                import ctypes

                self.live_error = f"o teclado recusou as cores (erro {getattr(ctypes, 'get_last_error', int)()})"
        finally:
            if lock is not None:
                lock.release()
        if ok:
            self._live_fails, self.live_error = 0, ""
        else:
            self._live_fails += 1
            self.live_error = self.live_error or "o teclado está recusando as cores"
            if self._live_fails >= 10:          # não prende o motor das outras luzes: tenta de novo daqui a pouco
                self._live_fails, self._live_retry = 0, time.monotonic() + 5.0
        if not self.live_sent[not ok]:
            log.info("Ucal Pro: modo ao vivo: %s", "quadro aceito" if ok else self.live_error)
        self.live_sent[not ok] += 1

    def _read_request(self, command: int, index: int, length: int) -> bytes:
        frame = bytearray(LENGTH)
        frame[0], frame[1], frame[2] = 0x06, command, index
        frame[3:6] = bytes([0x00, 0x01, 0x00])
        frame[6:8] = int(length).to_bytes(2, "little")
        return bytes(frame)

    def probe_macro_support(self) -> bool:
        """Só libera escrita de macros após identificar o Ucal Pro pelo código de modelo."""
        try:
            response = self.io.read_feature(self._read_request(0x82, 1, 6))
            signature = response[8:14]
            self.signature = bytes(signature) if len(signature) == 6 else None
            self.macro_supported = self.signature == UCAL_PRO_SIGNATURE
            self.macro_status = (
                "Redragon K673WB-RGB-PRO identificado (Psd 03 00 00 00 01 89 do KB.ini do fabricante)."
                if self.macro_supported
                else ("Identidade do controlador não confere com o K673WB-RGB-PRO "
                      f"(esperado {UCAL_PRO_SIGNATURE.hex()}, lido {self.signature.hex() if self.signature else 'nada'}); "
                      "gravações avançadas bloqueadas.")
            )
        except Exception as exc:
            self.signature = None
            self.macro_supported = False
            self.macro_status = f"Não foi possível identificar o teclado para macros: {exc}"
        return self.macro_supported

    def read_keymap_layer(self, layer: int, stable: bool = True) -> bytes:
        if not 0 <= int(layer) < KEYMAP_LAYERS:
            raise ValueError("camada de teclado fora de 0–2")
        request = self._read_request(0x83, int(layer), KEYMAP_PAYLOAD_SIZE)
        first = self.io.read_feature(request)[8:8 + KEYMAP_PAYLOAD_SIZE]
        if len(first) != KEYMAP_PAYLOAD_SIZE:
            raise OSError("keymap incompleto")
        if stable:
            second = self.io.read_feature(request)[8:8 + KEYMAP_PAYLOAD_SIZE]
            if first != second:
                raise OSError(f"leitura instável do keymap da camada {layer}; nada foi gravado")
        if layer == 0 and not any(first):
            raise OSError("camada principal veio zerada; leitura recusada por segurança")
        return bytes(first)

    def read_all_keymaps(self) -> list[bytes]:
        if not self.macro_supported:
            raise PermissionError(self.macro_status)
        return [self.read_keymap_layer(layer) for layer in range(KEYMAP_LAYERS)]

    def write_macro_blob(self, blob: bytes) -> int:
        """Grava o catálogo em páginas 512 B. Não existe leitura de retorno dos macros."""
        if not self.macro_supported:
            raise PermissionError(self.macro_status)
        if not blob or len(blob) > MACRO_PAGE_SIZE * MACRO_MAX_PAGES:
            raise ValueError("bloco de macros vazio ou acima do limite seguro")
        chunks = [blob[i:i + MACRO_PAGE_SIZE] for i in range(0, len(blob), MACRO_PAGE_SIZE)]
        total = len(chunks)
        for page, chunk in enumerate(chunks):
            frame = bytearray(LENGTH)
            frame[0:6] = bytes([0x06, 0x05, 0x00, 0x00, total, page])
            frame[6:8] = len(chunk).to_bytes(2, "little")
            frame[8:8 + len(chunk)] = chunk
            self.io.send([bytes(frame)])
            time.sleep(0.06)
        return total

    def write_keymap_layer(self, layer: int, payload: bytes) -> None:
        """Grava camada de macros e verifica a releitura antes de declarar sucesso."""
        if not self.macro_supported:
            raise PermissionError(self.macro_status)
        if not 0 <= int(layer) < KEYMAP_LAYERS:
            raise ValueError("camada de teclado fora de 0–2")
        if len(payload) != KEYMAP_PAYLOAD_SIZE:
            raise ValueError(f"keymap deve ter {KEYMAP_PAYLOAD_SIZE} bytes")
        if layer == 0 and not any(payload):
            raise ValueError("não é permitido apagar a camada principal inteira")
        data = bytearray(512)
        data[:KEYMAP_PAYLOAD_SIZE] = payload
        data[510:512] = bytes([0x5A, 0xA5])
        frame = bytearray(LENGTH)
        frame[0:8] = bytes([0x06, 0x03, int(layer), 0x00, 0x01, 0x00,
                            KEYMAP_PAYLOAD_SIZE & 0xFF, KEYMAP_PAYLOAD_SIZE >> 8])
        frame[8:520] = data
        self.io.send([bytes(frame)])
        time.sleep(0.06)
        actual = self.read_keymap_layer(layer, stable=True)
        if actual != payload:
            raise OSError("o Ucal Pro não confirmou o keymap gravado; compare com o backup local")

    @property
    def id(self) -> str:
        return "ucal:258A:010C"

    @property
    def type_name(self) -> str:
        return "Teclado"

    @property
    def zones(self) -> list[Zone]:
        return [self._zone]

    def hardware_effects(self) -> list[HardwareEffect]:
        if not self.macro_supported:
            return [HardwareEffect("global", "Cor única (modo legado)", 1, False, False, False)]
        if self.live:
            return []           # ao vivo, quem desenha é o Syntra
        effects = []
        for effect_id, (name, offset, _has_color) in NATIVE_EFFECTS.items():
            effects.append(HardwareEffect(
                f"native_{effect_id}", name,
                1 if effect_id in USER_COLOR_EFFECTS else 0,
                bool(effect_id not in (0, 1) and offset is not None), False, bool(effect_id)
            ))
        return effects

    def native_for_app_effect(self, effect: str) -> str | None:
        """Id do modo do teclado que equivale a um efeito do app (ex.: "rainbow" -> "native_11"), se houver."""
        n = APP_EFFECT_NATIVE.get(effect)
        return f"native_{n}" if n is not None and self.macro_supported and not self.live else None

    def app_effect_color_slot(self, effect: str) -> int | None:
        """A cor que o modo do teclado precisa para parecer o efeito do app (None: a que já está)."""
        return MULTICOLOR_SLOT if effect == "rainbow" else None

    def app_effect_for_native(self, hw_id: str) -> str | None:
        """O inverso: o bloco do app que representa este modo do teclado (para destacá-lo), se houver."""
        for effect, n in APP_EFFECT_NATIVE.items():
            if f"native_{n}" == hw_id:
                return effect
        return None

    def apply_hardware_effect(self, effect_id, colors=None, speed=2, direction=1) -> None:
        """Guarda a seleção nativa como rascunho; a memória só muda no botão Gravar."""
        if effect_id == "global":
            self._pending_global_color = (colors or [RGB(255, 255, 255)])[0]
        else:
            self._pending_native_effect = str(effect_id)

    def slots_for(self, colors: list[RGB]) -> dict[int, RGB]:
        """Cor de cada slot: a calibração da pessoa vale; o resto usa o mapa provisório."""
        used = set(self.mapping.values())
        prov = {k: n for k, n in default_mapping().items() if n not in used}
        out = {}
        for i, key in enumerate(self._zone.keys):
            n = self.mapping.get(key, prov.get(key))
            if n is not None and i < len(colors):
                out[n] = colors[i]
        return out

    def send_slots(self, slots: dict[int, RGB]) -> None:
        """Escrita imediata reservada à calibração de um LED por vez."""
        self.io.send(build_individual(self.t, self.base, slots))

    def set_frame(self, frame: dict[int, list[RGB]]) -> None:
        """Nunca grava na memória: guarda a prévia e, no modo ao vivo, manda o quadro."""
        slots = self.slots_for(frame.get(0) or [])
        self._preview_slots = {n: _quant(c) for n, c in slots.items()}
        if self._live is not None:
            self._send_live(slots)

    def store_frame(self, frame: dict[int, list[RGB]]) -> int:
        """Grava uma imagem por tecla sem substituir campos desconhecidos da configuração."""
        slots = {n: _quant(c) for n, c in self.slots_for(frame.get(0) or []).items()}
        if self.macro_supported:
            config = self._read_checked_block(0x84, 0x80, 0x7E)
            old_per_key = self._read_raw_block(0x86, 0x17A)
            backup = self._backup_native_state(config, None, old_per_key)
            per_key = bytearray(encode_per_key(slots))
            self._write_block(0x06, bytes(per_key), declared_length=0x180)
            if self._read_raw_block(0x86, PER_KEY_LENGTH) != bytes(per_key):
                raise OSError(f"O teclado não confirmou a imagem por tecla; backup salvo em {backup.name}.")
            mutable_config = bytearray(encode_custom_config(config))
            self._write_block(0x04, bytes(mutable_config))
            if self._read_checked_block(0x84, 0x80, 0x7E) != bytes(mutable_config):
                raise OSError(f"O teclado não confirmou o modo por tecla; backup salvo em {backup.name}.")
            self._last_native_snapshot = (bytes(mutable_config), None)
            self._last_perkey_snapshot = bytes(per_key)
            self._last_stored_reports = None
            self._last_stored_kind = "native"
        else:
            reports = build_individual(self.t, self.base, slots)
            self.io.send(reports)
            self._last_stored_reports = reports
            self._last_stored_kind = "individual"
        self._last_stored_slots = dict(slots)
        self._preview_slots = dict(slots)
        self._pending_global_color = None
        return len(slots)

    def _read_raw_block(self, command: int, length: int) -> bytes:
        request = self._read_request(command, 0, length)
        first = self.io.read_feature(request)[8:8 + length]
        second = self.io.read_feature(request)[8:8 + length]
        if len(first) != length or first != second:
            raise OSError(f"Leitura instável do bloco HID 0x{command:02X}; nada foi gravado.")
        return bytes(first)

    def _read_checked_block(self, command: int, length: int, marker_offset: int | None = None) -> bytes:
        data = self._read_raw_block(command, length)
        if not any(data):
            raise OSError(f"Bloco HID 0x{command:02X} veio zerado; gravação bloqueada.")
        if marker_offset is not None:
            if data[marker_offset:marker_offset + 2] != bytes([0x5A, 0xA5]):
                raise OSError(f"Assinatura do bloco HID 0x{command:02X} não confere; gravação bloqueada.")
        return data

    def _read_color_table(self, allow_empty: bool = False) -> bytes:
        """Tabela de cores (0x8A): duas leituras iguais e não zeradas; sem exigir a assinatura 5A A5.

        Só a leitura de estado (allow_empty) aceita uma tabela inteira zerada: ela só mostra o que o teclado tem.
        Qualquer gravação continua exigindo uma tabela com conteúdo."""
        data = self._read_raw_block(0x8A, COLOR_TABLE_LENGTH)
        if not allow_empty and not any(data[:COLOR_BLOCKS_LENGTH]):
            raise OSError("Bloco HID 0x8A veio zerado; gravação bloqueada.")
        log.info("Ucal Pro: tabela de cores lida; final (504-511) = %s", data[COLOR_BLOCKS_LENGTH:].hex(" "))
        return data

    @staticmethod
    def _color_table_for_write(table: bytes) -> bytes:
        """Blocos de cores lidos do teclado + o final que o fabricante grava (com a assinatura 5A A5)."""
        return bytes(table[:COLOR_BLOCKS_LENGTH]) + COLOR_TABLE_TRAILER

    def _write_block(self, command: int, data: bytes, declared_length: int | None = None) -> None:
        if len(data) > LENGTH - 8:
            raise ValueError("Bloco excede o tamanho do relatório HID.")
        length = len(data) if declared_length is None else int(declared_length)
        if length < len(data) or length > LENGTH - 8:
            raise ValueError("Comprimento declarado do relatório HID inválido.")
        frame = bytearray(LENGTH)
        frame[0:8] = bytes([0x06, command, 0, 0, 1, 0, length & 0xFF, (length >> 8) & 0xFF])
        frame[8:8 + len(data)] = data
        self.io.send([bytes(frame)])
        time.sleep(0.06)

    def _backup_native_state(self, config: bytes, colors: bytes | None, per_key: bytes | None = None) -> Path:
        directory = config_dir() / "ucal-rgb-backups"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"ucal-rgb-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
        payload = {
            "format": 1,
            "device_signature": self.signature.hex() if self.signature else None,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "config_hex": config.hex(),
            "color_table_hex": colors.hex() if colors is not None else None,
            "per_key_hex": per_key.hex() if per_key is not None else None,
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def capture_state_for_restore(self) -> None:
        """Lê o estado atual antes da calibração temporária, sem escrever no teclado."""
        if not self.macro_supported or self.signature != UCAL_PRO_SIGNATURE:
            return
        config = self._read_checked_block(0x84, 0x80, 0x7E)
        per_key = self._read_raw_block(0x86, 0x17A)
        current_effect = config[0x0A]
        colors = None
        if current_effect in USER_COLOR_EFFECTS:
            colors = self._read_color_table()
        self._last_native_snapshot = (config, colors)
        self._last_perkey_snapshot = per_key
        self._last_stored_reports = None
        self._last_stored_kind = "native"

    def read_effect_palette(self, effect_id: int) -> tuple[list[RGB], int]:
        """Lê da memória do teclado as 7 cores do efeito e a cor escolhida (0-6; 7 = multicolor).

        Tabela de cores (0x8A): 7 blocos RGB de 3 bytes por efeito, em 21*id (OpenAula/K673 Control).
        O nibble baixo do 2º byte do efeito na configuração é a cor usada (7 = multicolor)."""
        if not self.macro_supported:
            raise PermissionError(self.macro_status)
        if effect_id not in NATIVE_EFFECTS or NATIVE_EFFECTS[effect_id][1] is None:
            raise ValueError(f"Modo nativo {effect_id} não está validado para este firmware.")
        config = self._read_checked_block(0x84, 0x80, 0x7E)
        table = self._read_color_table()
        base = effect_id * PALETTE_BLOCK
        colors = [RGB(*table[base + 3 * k: base + 3 * k + 3]) for k in range(PALETTE_SLOTS)]
        slot = config[NATIVE_EFFECTS[effect_id][1] + 1] & 0x0F
        return colors, min(slot, MULTICOLOR_SLOT)

    def read_state(self) -> UcalState:
        """Lê a memória do teclado inteira que se consegue recuperar. Só leitura: nada é gravado.

        A configuração (0x84, com a assinatura 5A A5), a tabela de cores (0x8A, sem exigir a assinatura) e a imagem
        por tecla (0x86). Cada bloco só vale com duas leituras iguais; o que o teclado não devolve não é inventado."""
        if not self.macro_supported or self.signature != UCAL_PRO_SIGNATURE:
            raise PermissionError(self.macro_status)
        config = self._read_checked_block(0x84, 0x80, 0x7E)
        table = self._read_color_table(allow_empty=True)
        per_key = self._read_raw_block(0x86, PER_KEY_LENGTH)
        effects = {}
        for effect_id, (_name, offset, _has_color) in NATIVE_EFFECTS.items():
            if offset is not None:
                effects[effect_id] = EffectSetting(config[offset], config[offset + 1] >> 4, config[offset + 1] & 0x0F)
        palettes = {}
        for effect_id in USER_COLOR_EFFECTS:
            base = effect_id * PALETTE_BLOCK
            palettes[effect_id] = tuple(RGB(*table[base + 3 * k: base + 3 * k + 3]) for k in range(PALETTE_SLOTS))
        return UcalState(config[0x0A], effects, palettes, bytes(per_key), bytes(config),
                         bytes(table[COLOR_BLOCKS_LENGTH:]))

    def _key_slots(self) -> list[int | None]:
        """Slot do firmware de cada célula da zona (calibração da pessoa; o resto usa o mapa provisório)."""
        used = set(self.mapping.values())
        prov = {k: n for k, n in default_mapping().items() if n not in used}
        return [self.mapping.get(key, prov.get(key)) if key else None for key in self._zone.keys]

    def colors_from_slots(self, per_key: bytes) -> list[RGB]:
        """Imagem por tecla lida do teclado -> cor de cada célula da zona (célula sem tecla = preto)."""
        planes = decode_per_key(per_key)
        return [planes[n] if n is not None and 0 <= n < SLOTS else RGB(0, 0, 0) for n in self._key_slots()]

    def image_matches(self, frame: list[RGB], per_key: bytes) -> bool:
        """A imagem que seria gravada é a que está no teclado?

        Os dois lados passam pelo arredondamento da gravação (degraus de 8): uma imagem gravada por outro programa,
        com valores quebrados, é a mesma que o Syntra gravaria. Só compara os slots que a gravação escreve; o que o
        teclado tem em slots sem tecla não conta."""
        planes = decode_per_key(per_key)
        wanted = {n: _quant(c) for n, c in self.slots_for(frame).items()}
        return all(_quant(planes[n]) == c for n, c in wanted.items())

    def store_native_effect(self, effect_id: int, color: RGB | None = None,
                            brightness: float = 1.0, speed: float = 1.0,
                            palette: list[RGB] | None = None, color_slot: int | None = None) -> Path:
        """Altera modo nativo via read-modify-write, exige identidade e marcadores e confirma por releitura."""
        if not self.macro_supported or self.signature != UCAL_PRO_SIGNATURE:
            raise PermissionError(self.macro_status)
        if effect_id not in NATIVE_EFFECTS:
            raise ValueError(f"Modo nativo {effect_id} não está validado para este firmware.")

        config = self._read_checked_block(0x84, 0x80, 0x7E)
        per_key = self._read_raw_block(0x86, 0x17A)
        _name, _offset, has_color = NATIVE_EFFECTS[effect_id]
        color_table = None
        old_color_table = None

        if has_color and effect_id in USER_COLOR_EFFECTS:
            color_table = self._read_color_table()
            old_color_table = color_table
            mutable = bytearray(color_table)
            palette_offset = effect_id * PALETTE_BLOCK
            if palette is not None:
                if len(palette) != PALETTE_SLOTS:
                    raise ValueError(f"A paleta precisa ter {PALETTE_SLOTS} cores.")
                for k, c in enumerate(palette):
                    mutable[palette_offset + 3 * k: palette_offset + 3 * k + 3] = bytes([c.r, c.g, c.b])
            elif color is not None:
                mutable[palette_offset:palette_offset + 3] = bytes([color.r, color.g, color.b])
            color_table = self._color_table_for_write(bytes(mutable))

        mutable_config = bytearray(encode_effect_config(config, effect_id, brightness, speed, color_slot))

        backup_path = self._backup_native_state(config, old_color_table, per_key)
        if color_table is not None and color_table[:COLOR_BLOCKS_LENGTH] != old_color_table[:COLOR_BLOCKS_LENGTH]:
            self._write_block(0x0A, color_table)
            check_colors = self._read_color_table()
            base = effect_id * PALETTE_BLOCK
            if check_colors[base:base + PALETTE_BLOCK] != color_table[base:base + PALETTE_BLOCK]:
                raise OSError("O teclado não confirmou a gravação da tabela RGB; consulte o backup local.")
            if check_colors[:COLOR_BLOCKS_LENGTH] != color_table[:COLOR_BLOCKS_LENGTH]:
                log.warning("Ucal Pro: a releitura da tabela de cores difere fora do efeito %d", effect_id)
        self._write_block(0x04, bytes(mutable_config))
        check_config = self._read_checked_block(0x84, 0x80, 0x7E)
        if check_config != bytes(mutable_config):
            raise OSError("O teclado não confirmou o modo RGB gravado; consulte o backup local.")

        self._last_native_snapshot = (bytes(mutable_config), color_table or old_color_table)
        self._last_perkey_snapshot = per_key
        self._last_stored_reports = None
        self._last_stored_kind = "native"
        self._pending_native_effect = f"native_{effect_id}"
        return backup_path

    def store_custom_frame(self, frame: dict[int, list[RGB]]) -> int:
        """Grava o desenho personalizado por tecla na memória não volátil."""
        return self.store_frame(frame)

    def store_global(self, color: RGB) -> None:
        """Cor única persistida como o modo nativo fixo, quando a identificação foi confirmada."""
        if self.macro_supported:
            self.store_native_effect(1, color, brightness=1.0, speed=0.0)
            self._pending_global_color = color
            return
        reports = build_global(self.t, color)
        self.io.send(reports)
        self._pending_global_color = color
        self._last_stored_slots = None
        self._last_stored_kind = "global"
        self._last_stored_reports = reports

    def restore_last_stored(self) -> None:
        """Restaura a última configuração confirmada depois de um teste de calibração."""
        if self._last_stored_kind == "native" and self._last_native_snapshot is not None:
            config, colors = self._last_native_snapshot
            problems = []  # uma parte que não confirma não impede de restaurar as outras
            if colors is not None:
                self._write_block(0x0A, self._color_table_for_write(colors))
                check_colors = self._read_color_table()
                if check_colors[:COLOR_BLOCKS_LENGTH] != colors[:COLOR_BLOCKS_LENGTH]:
                    problems.append("A tabela RGB original não foi restaurada.")
            if self._last_perkey_snapshot is not None:
                self._write_block(0x06, self._last_perkey_snapshot, declared_length=0x180)
                if self._read_raw_block(0x86, 0x17A) != self._last_perkey_snapshot:
                    problems.append("A iluminação por tecla original não foi restaurada.")
            self._write_block(0x04, config)
            if self._read_checked_block(0x84, 0x80, 0x7E) != config:
                problems.append("O modo RGB original não foi restaurado.")
            if problems:
                raise OSError(" ".join(problems))
        elif self._last_stored_reports is not None:
            self.io.send(self._last_stored_reports)
        elif self._last_stored_kind == "individual":
            slots = self._last_stored_slots or {}
            self.io.send(build_individual(self.t, self.base, slots))

    def close(self) -> None:
        self.stop_live()
        self.io.close()


def locate() -> str | None:
    """Caminho HID do Ucal Pro na lista do Windows; ``None`` se o teclado não aparece nela. Só enumera.

    Fora do Windows (ou se a lista falhar) levanta ``OSError``/outro erro: assim "não deu para conferir" nunca é
    tomado por "desconectado"."""
    if sys.platform != "win32":
        raise OSError("lista de dispositivos HID indisponível neste sistema")
    from . import hidwin

    info = hidwin.find(VID, PID, INTERFACE, LENGTH, usage_page=0xFF00, usage=0x0001)
    if info is not None:
        return info.path
    # ``find`` também devolve None quando o caminho existe mas não abriu (outro programa segurando o teclado, falha
    # passageira): isso não é ausência. Só "nenhum caminho do Ucal na lista" é evidência de desconexão.
    key = f"vid_{VID:04x}&pid_{PID:04x}"
    if any(key in path.lower() and INTERFACE in path.lower() for path in hidwin._paths()):
        raise OSError("o teclado está na lista do Windows, mas a coleção HID não pôde ser aberta (em uso?)")
    return None


def detect(mapping: dict[str, int] | None = None) -> UcalProDevice | None:
    from . import hidwin

    try:
        info = hidwin.find(VID, PID, INTERFACE, LENGTH, usage_page=0xFF00, usage=0x0001)
    except Exception as exc:
        log.warning("Ucal Pro: falha ao listar HID: %s", exc)
        return None
    if info is None:
        return None
    log.info("Ucal Pro encontrado: %s (usage page 0x%04X, usage 0x%04X)", info.path, info.usage_page, info.usage)
    device = UcalProDevice(UcalTransport(info.path), mapping)
    device.probe_macro_support()
    log.info("Ucal Pro macro capability: %s", device.macro_status)
    return device
