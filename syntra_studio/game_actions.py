"""Ações de cada jogo no RGB ON GAME: as teclas do jogo ficam marcadas por cor e cada uma tem um efeito próprio.

O Syntra só lê o teclado, o mouse e o controle (nunca a memória do jogo, que daria banimento), então sabe que a
tecla foi apertada, não se a habilidade estava carregada. Onde o jogo publica isso (Dota 2), a tecla só acende
quando está pronta. Só reage com a janela do jogo na frente. As teclas são as de fábrica e dá para trocar.
"""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from dataclasses import dataclass

from .color import RGB
from .game_fx import positions

# ------------------------------------------------------------------ teclas
KEYS: dict[str, tuple[str, int]] = {}


def _key(token: str, label: str, vk: int) -> None:
    KEYS[token] = (label, vk)


for _i in range(26):
    _key(chr(97 + _i), chr(65 + _i), 0x41 + _i)
for _i in range(10):
    _key(str(_i), str(_i), 0x30 + _i)
for _i in range(12):
    _key(f"f{_i + 1}", f"F{_i + 1}", 0x70 + _i)
for _t, _l, _v in (("space", "Espaço", 0x20), ("lshift", "Shift", 0xA0), ("rshift", "Shift direito", 0xA1),
                   ("lctrl", "Ctrl", 0xA2), ("rctrl", "Ctrl direito", 0xA3), ("lalt", "Alt", 0xA4),
                   ("ralt", "Alt Gr", 0xA5), ("tab", "Tab", 0x09), ("caps", "Caps Lock", 0x14), ("enter", "Enter", 0x0D),
                   ("esc", "Esc", 0x1B), ("backspace", "Backspace", 0x08), ("up", "Seta ↑", 0x26),
                   ("down", "Seta ↓", 0x28), ("left", "Seta ←", 0x25), ("right", "Seta →", 0x27),
                   ("insert", "Insert", 0x2D), ("delete", "Delete", 0x2E), ("home", "Home", 0x24), ("end", "End", 0x23),
                   ("pgup", "Page Up", 0x21), ("pgdn", "Page Down", 0x22), ("lmb", "Clique esquerdo", 0x01),
                   ("rmb", "Clique direito", 0x02), ("mmb", "Botão da roda", 0x04), ("x1", "Mouse lateral 1", 0x05),
                   ("x2", "Mouse lateral 2", 0x06)):
    _key(_t, _l, _v)

VK_TOKEN = {vk: token for token, (_label, vk) in KEYS.items()}

PAD_LABELS = {"south": "A / ✕", "east": "B / ○", "west": "X / □", "north": "Y / △", "l1": "LB", "r1": "RB",
              "l2b": "LT", "r2b": "RT", "l3": "L3", "r3": "R3", "up": "D-pad ↑", "down": "D-pad ↓",
              "left": "D-pad ←", "right": "D-pad →", "start": "Start", "select": "Select"}


def key_label(token: str) -> str:
    return KEYS.get(token, (token.upper(), 0))[0]


def keys_text(keys: tuple[str, ...]) -> str:
    return " ".join(key_label(k) for k in keys) if keys else "sem tecla"


# ------------------------------------------------------------------ ações
RED, ORANGE, GOLD = RGB(255, 0, 0), RGB(255, 90, 0), RGB(255, 170, 0)
YELLOW, LIME, GREEN = RGB(255, 230, 0), RGB(140, 255, 0), RGB(0, 255, 60)
CYAN, SKY, BLUE = RGB(0, 230, 255), RGB(0, 130, 255), RGB(0, 40, 255)
VIOLET, PINK, WHITE = RGB(150, 0, 255), RGB(255, 0, 150), RGB(255, 255, 255)
SOFT = RGB(120, 160, 255)

# efeito de cada tipo de ação: duração em segundos (0 = só a tecla acende, sem efeito nos aparelhos)
KINDS = {"move": 0.0, "hold": 0.0, "ult": 1.5, "skill": 0.7, "dodge": 0.4, "jump": 0.3, "attack": 0.18,
         "heal": 1.1, "reload": 1.3, "use": 0.35, "swap": 0.5, "boost": 0.35}


@dataclass(frozen=True)
class Action:
    id: str
    name: str
    keys: tuple[str, ...]
    color: RGB
    kind: str
    pad: tuple[str, ...] = ()


def A(aid: str, name: str, keys: str, color: RGB, kind: str, pad: str = "") -> Action:
    return Action(aid, name, tuple(keys.split()), color, kind, tuple(pad.split()))


def _move(keys: str = "w a s d") -> Action:
    return A("move", "Movimento", keys, WHITE, "move")


ACTIONS: dict[str, tuple[Action, ...]] = {
    "cs2": (
        _move(), A("jump", "Pular", "space", SOFT, "jump"), A("walk", "Andar / agachar", "lshift lctrl", SKY, "hold"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("use", "Usar / desarmar", "e", LIME, "use"),
        A("weapons", "Armas", "1 2 3 5", ORANGE, "swap"), A("nades", "Granadas", "4", GREEN, "swap"),
        A("drop", "Largar arma / comprar", "g b", PINK, "use"),
    ),
    "dota2": (
        A("q", "Habilidade Q", "q", CYAN, "skill"), A("w", "Habilidade W", "w", SKY, "skill"),
        A("e", "Habilidade E", "e", BLUE, "skill"), A("d", "Habilidade D", "d", VIOLET, "skill"),
        A("f", "Habilidade F", "f", PINK, "skill"), A("ult", "Ultimate", "r", GOLD, "ult"),
        A("items", "Itens", "z x c v b n", LIME, "use"), A("tp", "Portal (TP)", "t", WHITE, "swap"),
        A("attack", "Atacar mover / parar", "a s", ORANGE, "attack"),
    ),
    "lol": (
        A("q", "Habilidade Q", "q", CYAN, "skill"), A("w", "Habilidade W", "w", SKY, "skill"),
        A("e", "Habilidade E", "e", VIOLET, "skill"), A("ult", "Ultimate", "r", GOLD, "ult"),
        A("spells", "Feitiços (Flash etc.)", "d f", YELLOW, "dodge"), A("items", "Itens", "1 2 3 5 6 7", LIME, "use"),
        A("ward", "Ward", "4", GREEN, "use"), A("back", "Voltar à base", "b", BLUE, "swap"),
        A("attack", "Atacar mover", "a", ORANGE, "attack"),
    ),
    "overwatch": (
        _move(), A("ult", "Ultimate", "q", GOLD, "ult"), A("a1", "Habilidade 1", "lshift", CYAN, "skill"),
        A("a2", "Habilidade 2", "e", SKY, "skill"), A("jump", "Pular", "space", SOFT, "jump"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("melee", "Corpo a corpo", "v", ORANGE, "attack"),
        A("crouch", "Agachar", "lctrl", BLUE, "hold"), A("fire", "Atirar", "lmb rmb", RED, "attack"),
    ),
    "diablo4": (
        A("skills", "Habilidades", "1 2 3 4", CYAN, "skill"), A("dodge", "Esquivar", "space", WHITE, "dodge"),
        A("potion", "Poção", "q", RED, "heal"), A("mount", "Montaria", "z", GOLD, "swap"),
        A("portal", "Portal da cidade", "t", BLUE, "swap"), A("interact", "Interagir / mapa", "tab m", LIME, "use"),
        A("attack", "Ataque básico e principal", "lmb rmb", ORANGE, "attack"),
    ),
    "apex": (
        _move(), A("ult", "Suprema", "z", GOLD, "ult"), A("tac", "Tática", "q", CYAN, "skill"),
        A("jump", "Pular", "space", SOFT, "jump"), A("slide", "Agachar / deslizar", "lctrl c", SKY, "dodge"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("heal", "Curar", "4", GREEN, "heal"),
        A("nade", "Granada", "g", ORANGE, "skill"), A("loot", "Interagir / mochila", "e tab", LIME, "use"),
        A("fire", "Atirar", "lmb", RED, "attack"),
    ),
    "fortnite": (
        _move(), A("build", "Construir", "q z x c v", SKY, "swap"), A("jump", "Pular", "space", SOFT, "jump"),
        A("sprint", "Correr / agachar", "lshift lctrl", BLUE, "hold"), A("reload", "Recarregar", "r", YELLOW, "reload"),
        A("use", "Interagir", "e", LIME, "use"), A("weapons", "Picareta e armas", "f 1 2 3 4 5", ORANGE, "swap"),
        A("fire", "Atirar", "lmb", RED, "attack"), A("map", "Inventário / mapa", "tab m", VIOLET, "use"),
    ),
    "cod": (
        _move(), A("lethal", "Letal", "g", ORANGE, "skill"), A("tactical", "Tático", "q", CYAN, "skill"),
        A("field", "Aprimoramento de campo", "x", GOLD, "ult"), A("streak", "Sequência de baixas", "3 4 5 6", PINK, "ult"),
        A("jump", "Pular", "space", SOFT, "jump"), A("sprint", "Correr / agachar", "lshift c lctrl", BLUE, "dodge"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("melee", "Corpo a corpo", "v", VIOLET, "attack"),
        A("fire", "Atirar", "lmb", RED, "attack"),
    ),
    "r6": (
        _move(), A("gadget", "Gadget do operador", "4", CYAN, "skill"), A("second", "Gadget secundário", "g", SKY, "skill"),
        A("drone", "Drone / câmeras", "5 6", VIOLET, "swap"), A("lean", "Inclinar", "q e", LIME, "hold"),
        A("stance", "Agachar / deitar", "c lctrl", BLUE, "hold"), A("reload", "Recarregar", "r", YELLOW, "reload"),
        A("use", "Interagir / reforçar", "f", GREEN, "use"), A("melee", "Corpo a corpo", "v", ORANGE, "attack"),
        A("fire", "Atirar", "lmb", RED, "attack"),
    ),
    "cyberpunk": (
        _move(), A("scan", "Scanner", "tab", CYAN, "skill"), A("cyber", "Cyberware / granada", "e g", GOLD, "ult"),
        A("heal", "Curar", "x", GREEN, "heal"), A("jump", "Pular", "space", SOFT, "jump"),
        A("dodge", "Correr / esquivar", "lshift lctrl c", PINK, "dodge"), A("use", "Interagir", "f", LIME, "use"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("car", "Chamar veículo", "v", SKY, "swap"),
        A("attack", "Atacar", "lmb", RED, "attack"),
    ),
    "tlou1": (
        _move(), A("listen", "Modo escuta", "q", CYAN, "skill", "r1"), A("heal", "Curar", "4 h", GREEN, "heal", "up"),
        A("melee", "Soco / agarrar", "f", ORANGE, "attack", "west"), A("use", "Interagir", "e", LIME, "use", "north"),
        A("dodge", "Correr", "lshift", PINK, "hold", "l1"), A("crouch", "Agachar", "c", BLUE, "hold", "east"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("fire", "Mirar e atirar", "lmb rmb", RED, "attack", "r2b"),
        A("light", "Lanterna", "t", WHITE, "use", "r3"),
    ),
    "tlou2": (
        _move(), A("listen", "Modo escuta", "q", CYAN, "skill", "r1"), A("dodge", "Esquivar", "space", WHITE, "dodge", "l1"),
        A("heal", "Curar", "4 h", GREEN, "heal", "up"), A("melee", "Golpear", "f", ORANGE, "attack", "west"),
        A("use", "Interagir", "e", LIME, "use", "north"), A("crouch", "Agachar / deitar", "c lctrl", BLUE, "hold", "east"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("fire", "Mirar e atirar", "lmb rmb", RED, "attack", "r2b"),
        A("light", "Lanterna", "t", GOLD, "use", "r3"),
    ),
    "valorant": (
        _move(), A("ult", "Ultimate", "x", GOLD, "ult"), A("c", "Habilidade C", "c", CYAN, "skill"),
        A("q", "Habilidade Q", "q", SKY, "skill"), A("e", "Habilidade E", "e", VIOLET, "skill"),
        A("jump", "Pular", "space", SOFT, "jump"), A("walk", "Andar / agachar", "lshift lctrl", BLUE, "hold"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("spike", "Spike / usar", "4 f", RED, "use"),
        A("fire", "Atirar", "lmb", PINK, "attack"),
    ),
    "gta5": (
        _move(), A("special", "Habilidade especial", "caps", GOLD, "ult", "l3"), A("car", "Entrar no veículo", "f", LIME, "use", "north"),
        A("jump", "Pular / freio de mão", "space", SOFT, "jump", "west"), A("sprint", "Correr", "lshift", CYAN, "hold", "south"),
        A("cover", "Cobertura", "q", BLUE, "hold", "r1"), A("reload", "Recarregar", "r", YELLOW, "reload", "east"),
        A("wheel", "Roda de armas / celular", "tab up", VIOLET, "swap", "l1"),
        A("fire", "Mirar e atirar / acelerar", "lmb rmb", RED, "attack", "r2b"),
    ),
    "minecraft": (
        _move(), A("jump", "Pular", "space", CYAN, "jump", "south"), A("sneak", "Agachar / correr", "lshift lctrl", BLUE, "hold", "r3"),
        A("inv", "Inventário", "e", GOLD, "use", "north"), A("drop", "Largar / trocar de mão", "q f", PINK, "use"),
        A("slots", "Barra de itens", "1 2 3 4 5 6 7 8 9", LIME, "swap"),
        A("break", "Quebrar / atacar", "lmb", ORANGE, "attack", "r2b"), A("place", "Colocar / usar", "rmb", GREEN, "use", "l2b"),
    ),
    "eldenring": (
        _move(), A("roll", "Rolar / correr", "space", WHITE, "dodge", "east"), A("jump", "Pular", "f", SKY, "jump", "south"),
        A("flask", "Usar item (frasco)", "r", RED, "heal", "west"), A("skill", "Arte de guerra", "x2 mmb", VIOLET, "ult", "l2b"),
        A("interact", "Interagir", "e", LIME, "use", "north"), A("lock", "Travar mira", "q", CYAN, "use", "r3"),
        A("guard", "Defender", "rmb", BLUE, "hold", "l1"), A("attack", "Atacar", "lmb", ORANGE, "attack", "r1 r2b"),
        A("swap", "Trocar equipamento", "up down left right", GOLD, "swap", "up down left right"),
    ),
    "rocketleague": (
        _move(), A("boost", "Turbo", "lmb", ORANGE, "boost", "east"), A("jump", "Pular / esquivar", "rmb", CYAN, "dodge", "south"),
        A("slide", "Derrapar", "lshift", VIOLET, "hold", "west"), A("cam", "Câmera da bola", "space", WHITE, "use", "north"),
        A("roll", "Girar no ar", "q e", SKY, "hold", "l1"), A("chat", "Mensagem rápida", "1 2 3 4", GREEN, "use", "up left right down"),
    ),
    "pubg": (
        _move(), A("heal", "Curar / energético", "7 8 9 0", GREEN, "heal"), A("jump", "Pular", "space", SOFT, "jump"),
        A("stance", "Agachar / deitar", "c z", BLUE, "hold"), A("lean", "Inclinar", "q e", LIME, "hold"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("nade", "Granada", "g 4", ORANGE, "skill"),
        A("loot", "Saquear / mochila", "f tab", CYAN, "use"), A("weapons", "Armas", "1 2 3 x", VIOLET, "swap"),
        A("fire", "Atirar", "lmb", RED, "attack"),
    ),
    "bg3": (
        _move(), A("end", "Encerrar turno", "space", GOLD, "swap"), A("turn", "Modo por turnos", "lshift", VIOLET, "ult"),
        A("hotbar", "Barra de ações", "1 2 3 4 5 6 7 8 9", CYAN, "skill"), A("jump", "Saltar", "z", SKY, "jump"),
        A("stealth", "Furtividade", "c", BLUE, "use"), A("hide", "Destacar objetos", "lalt", LIME, "hold"),
        A("party", "Personagens", "f1 f2 f3 f4", PINK, "swap"), A("menus", "Inventário / mapa", "i m", GREEN, "use"),
        A("act", "Selecionar / atacar", "lmb", ORANGE, "attack"),
    ),
    "rdr2": (
        _move(), A("deadeye", "Dead Eye", "caps mmb", GOLD, "ult", "r3"), A("horse", "Assobiar pro cavalo", "h", LIME, "swap", "up"),
        A("wheel", "Roda de armas", "tab", VIOLET, "swap", "l1"), A("cover", "Cobertura", "q", BLUE, "hold", "r1"),
        A("sprint", "Correr / galopar", "lshift", CYAN, "hold", "south"), A("jump", "Pular", "space", SOFT, "jump", "west"),
        A("use", "Interagir / montar", "e", GREEN, "use", "north"), A("reload", "Recarregar", "r", YELLOW, "reload", "east"),
        A("fire", "Mirar e atirar", "lmb rmb", RED, "attack", "r2b"),
    ),
    "marvelrivals": (
        _move(), A("ult", "Ultimate", "q", GOLD, "ult"), A("a1", "Habilidade 1", "lshift", CYAN, "skill"),
        A("a2", "Habilidade 2", "e", SKY, "skill"), A("a3", "Habilidade 3", "f", VIOLET, "skill"),
        A("team", "Team-up", "z x c", PINK, "skill"), A("jump", "Pular", "space", SOFT, "jump"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("melee", "Corpo a corpo", "v", ORANGE, "attack"),
        A("fire", "Atirar", "lmb rmb", RED, "attack"),
    ),
    "eafc": (
        A("move", "Movimento", "up down left right", WHITE, "move"), A("shoot", "Chute", "d", RED, "ult", "east"),
        A("pass", "Passe", "s", CYAN, "skill", "south"), A("through", "Enfiada", "w", GOLD, "skill", "north"),
        A("cross", "Cruzamento / carrinho", "a", ORANGE, "skill", "west"), A("sprint", "Correr", "lshift", LIME, "hold", "r2b"),
        A("finesse", "Chute colocado / proteger", "c", VIOLET, "hold", "r1 l2b"),
        A("switch", "Trocar jogador", "q", SKY, "swap", "l1"),
    ),
    "helldivers2": (
        _move(), A("strat", "Menu de estratagemas", "lctrl", GOLD, "hold", "l1"),
        A("arrows", "Código do estratagema", "up down left right", YELLOW, "use", "up down left right"),
        A("stim", "Estimulante", "v", GREEN, "heal"), A("nade", "Granada", "g", ORANGE, "skill"),
        A("reload", "Recarregar", "r", CYAN, "reload", "west"), A("dive", "Mergulhar", "lalt", WHITE, "dodge", "east"),
        A("use", "Interagir", "e", LIME, "use", "north"), A("fire", "Atirar", "lmb", RED, "attack", "r2b"),
    ),
    "witcher3": (
        _move(), A("sign", "Lançar sinal", "q", VIOLET, "skill", "r2b"), A("signs", "Escolher sinal", "1 2 3 4 5", SKY, "swap"),
        A("roll", "Rolar / esquivar", "space lalt", WHITE, "dodge", "east"), A("potion", "Poção / item", "r f", GREEN, "heal", "up"),
        A("senses", "Sentidos de bruxo", "rmb", GOLD, "hold", "l2b"), A("horse", "Chamar Carpeado", "x", LIME, "swap"),
        A("attack", "Ataque rápido e forte", "lmb", ORANGE, "attack", "west north"), A("use", "Interagir", "e", CYAN, "use", "south"),
    ),
    "roblox": (
        _move(), A("jump", "Pular", "space", CYAN, "jump", "south"), A("sprint", "Correr / travar câmera", "lshift", VIOLET, "hold"),
        A("use", "Interagir", "e f", LIME, "use", "west"), A("slots", "Itens", "1 2 3 4 5", GOLD, "swap"),
        A("act", "Usar", "lmb", RED, "attack", "r2b"),
    ),
    "genshin": (
        _move(), A("ult", "Supremo (explosão elemental)", "q", GOLD, "ult", "north"),
        A("skill", "Habilidade elemental", "e", CYAN, "skill", "r2b"), A("sprint", "Correr / esquivar", "lshift rmb", WHITE, "dodge", "r1"),
        A("jump", "Pular / planar", "space", SKY, "jump", "west"), A("attack", "Atacar", "lmb", ORANGE, "attack", "east"),
        A("party", "Trocar personagem", "1 2 3 4", PINK, "swap"), A("use", "Interagir", "f", LIME, "use", "south"),
        A("gadget", "Engenhoca", "z", VIOLET, "skill", "l2b"), A("aim", "Mirar", "r", BLUE, "use"),
    ),
    "forza5": (
        A("drive", "Acelerar, frear e virar", "w a s d", WHITE, "move"), A("hand", "Freio de mão", "space", ORANGE, "dodge", "south"),
        A("gears", "Marchas", "e q", CYAN, "swap", "east west"), A("rewind", "Rebobinar", "r", VIOLET, "swap", "north"),
        A("anna", "ANNA / foto", "tab p", LIME, "use"), A("horn", "Buzina", "h", YELLOW, "use", "r3"),
    ),
    "poe2": (
        A("skills", "Habilidades", "q w e r t", CYAN, "skill"), A("dodge", "Rolar", "space", WHITE, "dodge", "east"),
        A("life", "Frasco de vida", "1", RED, "heal"), A("mana", "Frasco de mana", "2", BLUE, "heal"),
        A("charms", "Portal / itens", "i", GOLD, "swap"), A("tree", "Árvore e mapa", "p tab", LIME, "use"),
        A("attack", "Atacar", "lmb rmb mmb", ORANGE, "attack"),
    ),
    "dbd": (
        _move(), A("run", "Correr (sobrevivente)", "lshift", CYAN, "hold", "l1"), A("act", "Ação / pular janela", "space", GOLD, "use", "south"),
        A("item", "Item / habilidade", "e", GREEN, "skill", "r1"), A("power", "Poder do assassino", "rmb", VIOLET, "ult", "l2b"),
        A("crouch", "Agachar", "lctrl", BLUE, "hold", "r3"), A("attack", "Atacar / consertar", "lmb", RED, "attack", "r2b"),
    ),
    "rust": (
        _move(), A("jump", "Pular", "space", SOFT, "jump"), A("sprint", "Correr / agachar", "lshift lctrl", BLUE, "hold"),
        A("reload", "Recarregar", "r", YELLOW, "reload"), A("use", "Interagir", "e", LIME, "use"),
        A("slots", "Barra de itens", "1 2 3 4 5 6", CYAN, "swap"), A("inv", "Inventário / mapa", "tab g", GOLD, "use"),
        A("fire", "Atirar / coletar", "lmb", RED, "attack"), A("aim", "Mirar", "rmb", ORANGE, "hold"),
    ),
}


def game_actions(game_id: str, overrides: dict | None = None) -> tuple[Action, ...]:
    """Ações do jogo com as teclas e cores que a pessoa trocou (``{"map": {id: [..]}, "colors": {id: hex}}``)."""
    ov = overrides or {}
    keymap, colors = ov.get("map") or {}, ov.get("colors") or {}
    out = []
    for a in ACTIONS.get(game_id, ()):
        keys = keymap.get(a.id)
        keys = tuple(k for k in keys if k in KEYS) if isinstance(keys, list) else a.keys
        try:
            color = RGB.from_hex(colors[a.id]) if a.id in colors else a.color
        except (ValueError, TypeError):
            color = a.color
        out.append(Action(a.id, a.name, keys, color, a.kind, a.pad))
    return tuple(out)


# ------------------------------------------------------------------ leitura
class Inputs:
    """Teclas e botões do mouse apertados agora, e se a janela da frente é a do jogo."""

    def __init__(self, name_of_pid=None) -> None:
        self._name_of_pid = name_of_pid
        self._tried = 0.0
        self._user32 = self._kernel = None
        self._front: tuple[int, str] = (0, "")
        if sys.platform == "win32":
            from ctypes import wintypes

            u = ctypes.WinDLL("user32")
            u.GetAsyncKeyState.argtypes, u.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short
            u.GetForegroundWindow.restype = wintypes.HWND
            u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            k = ctypes.WinDLL("kernel32")
            k.OpenProcess.argtypes, k.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
            k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                     ctypes.POINTER(wintypes.DWORD)]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            self._user32, self._kernel = u, k

    def down(self, vks) -> set[int]:
        if self._user32 is None:
            return set()
        get = self._user32.GetAsyncKeyState
        return {vk for vk in vks if get(vk) & 0x8000}

    def front_process(self) -> str:
        """Nome do executável da janela da frente, em minúsculas (guardado enquanto a janela é a mesma)."""
        if self._user32 is None:
            return ""
        from ctypes import wintypes

        hwnd = self._user32.GetForegroundWindow() or 0
        if hwnd == self._front[0] and (self._front[1] or time.monotonic() - self._tried < 2.0):
            return self._front[1]
        self._tried = time.monotonic()
        name = ""
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self._kernel.OpenProcess(0x1000, False, pid.value)  # só consultar o nome
        if handle:
            buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
            if self._kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                name = buf.value.rsplit("\\", 1)[-1].lower()
            self._kernel.CloseHandle(handle)
        if not name and self._name_of_pid is not None:
            name = self._name_of_pid(pid.value)
        self._front = (hwnd, name)
        return name


@dataclass(frozen=True)
class Press:
    action: Action
    age: float  # segundos desde o aperto


class Tracker:
    """Transforma o que está apertado em ações seguradas e efeitos em andamento."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._down: set[str] = set()      # teclas ("k:q") e botões do controle ("p:south") do quadro anterior
        self._live: list[tuple[Action, float]] = []
        self.held: dict[str, set[str]] = {}

    def reset(self) -> None:
        with self.lock:
            self._down, self._live, self.held = set(), [], {}

    def update(self, actions: tuple[Action, ...], vks: set[int], pad: set[str], now: float,
               allow=lambda _a: True) -> tuple[list[Press], dict[str, set[str]]]:
        down = {f"k:{VK_TOKEN[v]}" for v in vks if v in VK_TOKEN} | {f"p:{b}" for b in pad}
        with self.lock:
            new, self._down = down - self._down, down
            held: dict[str, set[str]] = {}
            for a in actions:
                keys = {k for k in a.keys if f"k:{k}" in down}
                by_pad = any(f"p:{b}" in down for b in a.pad)
                if keys or by_pad:
                    held[a.id] = keys
                pressed = any(f"k:{k}" in new for k in a.keys) or any(f"p:{b}" in new for b in a.pad)
                if pressed and KINDS.get(a.kind, 0) and allow(a):
                    self._live = [(x, at) for x, at in self._live if x.id != a.id]
                    self._live.append((a, now))
            self._live = [(a, at) for a, at in self._live if now - at < KINDS[a.kind]][-8:]
            self.held = held
            return [Press(a, now - at) for a, at in self._live], held


# ------------------------------------------------------------------ desenho
def key_leds(zone, actions: tuple[Action, ...], scan: dict[int, int]) -> dict[str, dict[str, list[int]]]:
    """Ação -> tecla -> LEDs, para as teclas que existem nesta zona (guardado na zona)."""
    from .layers import zone_keymap

    cache = zone.__dict__.get("_act_map")
    if cache is not None and cache[0] is actions:
        return cache[1]
    vkmap = zone_keymap(zone, scan) if zone.matrix else {}
    out = {a.id: {k: vkmap[KEYS[k][1]] for k in a.keys if KEYS[k][1] in vkmap} for a in actions}
    zone.__dict__["_act_map"] = (actions, out)
    return out


def paint_keys(zone, colors: list[RGB], actions, held: dict[str, set[str]], ready: dict[str, bool],
               scan: dict[int, int], t: float, dim: float = 0.22) -> list[RGB]:
    """Teclado: o fundo escurece e cada ação fica na sua cor; apertada brilha, ultimate respira."""
    leds = key_leds(zone, actions, scan)
    if not any(leds.values()):
        return colors
    out = [c.scaled(dim) for c in colors] if dim < 1 else list(colors)
    n = len(out)
    for a in actions:
        pressed = held.get(a.id)
        state = ready.get(a.id)
        for key, idx in leds.get(a.id, {}).items():
            if pressed and key in pressed:
                c = WHITE if a.kind != "move" else a.color
            elif state is False:  # o jogo avisou que não está pronta
                c = RGB(90, 0, 0)
            elif a.kind == "move":
                c = a.color.scaled(0.4)
            elif a.kind == "ult" or state is True:
                c = a.color.scaled(0.65 + 0.35 * math.sin(t * 4.5))
            else:
                c = a.color.scaled(0.6)
            for i in idx:
                if i < n:
                    out[i] = c
    return out


def _bell(x: float, width: float) -> float:
    return math.exp(-(x / width) ** 2)


def paint_presses(zone, colors: list[RGB], presses: list[Press]) -> list[RGB]:
    """Efeito de cada ação apertada, em qualquer aparelho (teclado, fita, fan, mouse)."""
    if not presses:
        return colors
    pos = positions(zone)
    out = list(colors)
    for press in presses:
        a, age = press.action, press.age
        x = age / KINDS[a.kind]  # 0 ao apertar, 1 quando o efeito acaba
        col, kind = a.color, a.kind
        if kind == "ult":  # clarão e depois um anel saindo do centro, duas vezes
            flash = max(0.0, 1 - x * 5)
            for i, c in enumerate(out):
                d = abs(pos[i] - 0.5) * 2
                ring = max(_bell(d - x * 2.2, 0.22), _bell(d - (x * 2.2 - 0.8), 0.18) if x > 0.36 else 0.0)
                k = max(flash, min(1.0, ring * (1.25 - x)), 0.55 * (1 - x))
                out[i] = c.lerp(col.lerp(WHITE, flash * 0.6), k)
        elif kind == "skill":  # onda da esquerda para a direita
            front = x * 1.4 - 0.2
            out = [c.lerp(col, min(1.0, _bell(pos[i] - front, 0.2) + 0.25 * (1 - x))) for i, c in enumerate(out)]
        elif kind == "dodge":  # risco rápido dos dois lados para o centro
            out = [c.lerp(col, _bell(abs(pos[i] - 0.5) * 2 - (1 - x), 0.18) * (1 - x * 0.5))
                   for i, c in enumerate(out)]
        elif kind == "heal":  # brilho ondulando que vai sumindo
            out = [c.lerp(col, 0.75 * (1 - x) * (0.6 + 0.4 * math.sin(6.283 * (pos[i] * 2 - age * 2.5))))
                   for i, c in enumerate(out)]
        elif kind == "reload":  # barra enchendo e um clarão no fim
            done = min(1.0, x / 0.85)
            flash = _bell(x - 0.9, 0.07)
            out = [(c.lerp(col, 0.85) if pos[i] <= done else c.scaled(0.35)).lerp(WHITE, flash)
                   for i, c in enumerate(out)]
        elif kind == "swap":  # troca de arma ou personagem: a cor passa e some
            out = [c.lerp(col, 0.7 * (1 - x)) for c in out]
        else:  # attack, jump, use, boost: toque curto
            k = {"attack": 0.45, "jump": 0.4, "boost": 0.7, "use": 0.3}.get(kind, 0.35) * (1 - x)
            out = [c.lerp(col, k) for c in out]
    return out
