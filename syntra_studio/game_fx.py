"""Efeitos do RGB ON GAME para todos os jogos menos o CS2 (que tem os dele em ``games.py``).

- Tema animado por jogo enquanto ele está aberto sem mandar dados (onda, brasas, aurora, neon, tempestade...).
- Com dados da partida (Dota 2, LoL): onda na cor do time, barras de vida e mana, batimento com vida baixa,
  e eventos que atravessam os LEDs: dano, cura, abate, nível, morte e volta à vida.
- Luz do Chroma: cores mais vivas e transição suave entre os quadros que o jogo manda.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .color import RGB

TAU = 2 * math.pi
RED, YELLOW, GREEN = RGB(255, 0, 0), RGB(255, 200, 0), RGB(0, 255, 60)
WHITE, GOLD, VIOLET = RGB(255, 255, 255), RGB(255, 180, 0), RGB(170, 40, 255)
MANA = RGB(0, 90, 255)


def vivid(c: RGB, k: float = 1.4) -> RGB:
    """Mais saturação sem perder o brilho (os LEDs desbotam cores misturadas)."""
    m = max(c.r, c.g, c.b)
    if m == 0:
        return c
    return RGB(*(max(0, min(255, round(m - (m - x) * k))) for x in (c.r, c.g, c.b)))


def _noise(i: int, n: int) -> float:
    """Aleatório fixo por (LED, instante): o mesmo quadro sempre sai igual."""
    h = (i * 73856093) ^ (n * 19349663) ^ 0x5BD1E995
    h = (h ^ (h >> 13)) * 1274126177 & 0xFFFFFFFF
    return (h & 0xFFFF) / 65535


def positions(zone) -> list[float]:
    """Posição de cada LED de 0 (esquerda/início) a 1, guardada na própria zona."""
    cached = zone.__dict__.get("_fx_pos")
    if cached is not None and len(cached) == zone.led_count:
        return cached
    n = zone.led_count
    geo = getattr(zone, "geometry", None)
    if geo:
        width = max((x + w for x, _y, w, _h in filter(None, geo)), default=1) or 1
        pos = [((g[0] + g[2] / 2) / width) if g else 0.5 for g in geo]
    elif zone.matrix:
        cols = zone.matrix[1]
        pos = [(i % cols) / max(1, cols - 1) for i in range(n)]
    else:
        pos = [i / max(1, n - 1) for i in range(n)]
    zone.__dict__["_fx_pos"] = pos
    return pos


def rows(zone) -> list[int] | None:
    """Fileira de cada LED nos teclados (0 = fileira F, 1 = números); ``None`` em fitas e fans."""
    if not zone.matrix:
        return None
    geo = getattr(zone, "geometry", None)
    if geo:
        return [round(g[1]) if g else -1 for g in geo]
    cols = zone.matrix[1]
    return [i // cols for i in range(zone.led_count)]


@dataclass(frozen=True)
class Theme:
    """Luz ambiente de um jogo: estilo + duas cores fortes."""

    style: str  # wave | pulse | aurora | embers | neon | storm
    a: RGB
    b: RGB
    speed: float = 1.0

    def color(self, p: float, t: float, i: int) -> RGB:
        s, a, b = self.speed, self.a, self.b
        if self.style == "pulse":
            k = 0.5 + 0.5 * math.sin(t * 2.0 * s + p * 3.5)
            return a.lerp(b, k).scaled(0.7 + 0.3 * k)
        if self.style == "aurora":
            k1 = 0.5 + 0.5 * math.sin(TAU * (p * 0.8 + t * 0.07 * s))
            k2 = 0.5 + 0.5 * math.sin(TAU * (p * 1.7 - t * 0.11 * s) + 1.3)
            return a.lerp(b, k1).scaled(0.55 + 0.45 * k2)
        if self.style == "embers":  # base quente respirando + faíscas que acendem e apagam
            base = a.scaled(0.5 + 0.3 * (0.5 + 0.5 * math.sin(t * 1.3 * s + p * 5)))
            f = t * 5 * s
            r = _noise(i, int(f))
            if r > 0.8:
                return base.lerp(b, min(1.0, (r - 0.8) / 0.12) * (1 - (f % 1)))
            return base
        if self.style == "neon":  # fundo escuro com duas varreduras indo e voltando
            c = a.scaled(0.28)
            for off in (0.0, 0.5):
                head = 0.5 + 0.6 * math.sin(TAU * (t * 0.25 * s + off))
                d = abs(p - head)
                if d < 0.18:
                    c = c.lerp(b if off else a, 1 - d / 0.18)
            return c
        if self.style == "storm":  # nuvem escura e relâmpagos de vez em quando
            c = a.scaled(0.55 + 0.3 * (0.5 + 0.5 * math.sin(t * 0.9 * s + p * 4)))
            f = t * 1.4 * s
            if _noise(7, int(f)) > 0.78:
                c = c.lerp(b, max(0.0, 1 - (f % 1) * 3.5))
            return c
        k = 0.5 + 0.5 * math.sin(TAU * (p * 1.2 - t * 0.3 * s))  # wave
        return a.lerp(b, k)


def render_theme(zone, theme: Theme, t: float) -> list[RGB]:
    pos = positions(zone)
    return [theme.color(pos[i], t, i) for i in range(zone.led_count)]


TEAM = {"radiant": (RGB(0, 255, 70), RGB(0, 200, 255)), "dire": (RGB(255, 20, 20), RGB(255, 110, 0)),
        "ORDER": (RGB(0, 110, 255), RGB(0, 230, 255)), "CHAOS": (RGB(255, 25, 60), RGB(255, 0, 170)),
        "blue": (RGB(0, 90, 255), RGB(0, 210, 255)), "orange": (RGB(255, 90, 0), RGB(255, 180, 0))}
STATUS = {"stunned": RGB(255, 230, 60), "silenced": RGB(160, 0, 255), "hexed": RGB(0, 255, 120),
          "magicimmune": RGB(255, 190, 0), "disarmed": RGB(255, 90, 0), "smoked": RGB(120, 120, 255)}
EVENT_LIFE = {"damage": 0.6, "heal": 0.8, "kill": 1.0, "level": 1.0, "death": 1.2, "respawn": 0.9,
              "headshot": 1.0, "multikill": 1.5, "ult_ready": 1.3, "shot": 0.12, "gear": 0.25, "demo": 1.2,
              "save": 1.0, "ace": 1.5, "baron": 1.5, "countdown": 0.9, "flash": 0.7, "win": 1.5, "lose": 1.5,
              "dragon": 1.5, "goal_blue": 1.5, "goal_orange": 1.5}
EVENT_MAX = max(EVENT_LIFE.values())
# eventos que são uma onda de uma cor atravessando tudo (várias voltas)
WAVES = {"multikill": (RGB(255, 0, 140), 3), "ace": (RGB(255, 200, 0), 3), "baron": (RGB(150, 0, 255), 2),
         "dragon": (RGB(255, 80, 0), 2), "goal_blue": (RGB(0, 110, 255), 3), "goal_orange": (RGB(255, 110, 0), 3),
         "win": (RGB(0, 255, 60), 2), "lose": (RGB(255, 0, 0), 2), "ult_ready": (RGB(255, 190, 0), 2),
         "save": (RGB(0, 255, 200), 1), "demo": (RGB(255, 40, 0), 2)}


def health_color(h: float) -> RGB:
    return RED.lerp(YELLOW, h * 2) if h < 0.5 else YELLOW.lerp(GREEN, (h - 0.5) * 2)


def _bar(c: RGB, lit: bool) -> RGB:
    return c if lit else c.scaled(0.07)


def render_live(zone, st, t: float, events, theme: Theme | None) -> list[RGB]:
    """Quadro de uma zona com os dados da partida (vida, mana, time, estados e eventos recentes)."""
    pos = positions(zone)
    rw = rows(zone)
    n = zone.led_count
    a, b = TEAM.get(st.team) or ((theme.a, theme.b) if theme else (RGB(150, 0, 255), RGB(0, 160, 255)))
    out: list[RGB] = []
    for i in range(n):
        p = pos[i]
        if st.alive:
            c = a.lerp(b, 0.5 + 0.5 * math.sin(TAU * (p * 1.2 - t * 0.3)))
        else:  # morto: vermelho escuro respirando devagar
            c = RGB(150, 0, 10).scaled(0.25 + 0.2 * (0.5 + 0.5 * math.sin(t * 2.2)))
        out.append(c)
    h, m = st.health, st.mana
    if st.alive and h is not None:
        hc = health_color(h)
        if rw is not None:  # teclado: vida na fileira dos números, mana na fileira F
            for i in range(n):
                if rw[i] == 1:
                    out[i] = _bar(hc, pos[i] <= h + 1e-6)
                elif rw[i] == 0 and m is not None:
                    out[i] = _bar(MANA.lerp(RGB(0, 220, 255), 0.5 + 0.5 * math.sin(t * 3 + pos[i] * 6)),
                                  pos[i] <= m + 1e-6)
        elif n >= 8:  # fitas e fans: a vida enche a partir do começo, o resto fica com o time apagado
            for i in range(n):
                out[i] = hc if pos[i] <= h + 1e-6 else out[i].scaled(0.3)
        if h < 0.3:
            out = heartbeat(out, t, h)
    for s in getattr(st, "status", ()) or ():
        sc = STATUS.get(s)
        if sc is None:
            continue
        if s == "stunned":  # atordoado: pisca rápido
            if int(t * 10) % 2:
                out = [c.lerp(sc, 0.7) for c in out]
        else:
            k = 0.35 + 0.15 * math.sin(t * 4)
            out = [c.lerp(sc, k) for c in out]
    return apply_events(out, pos, events)


def heartbeat(out: list[RGB], t: float, h: float) -> list[RGB]:
    """Vida baixa: batimento duplo em vermelho por cima de tudo."""
    ph = (t * 1.25) % 1
    k = math.exp(-((ph - 0.05) / 0.06) ** 2) + 0.7 * math.exp(-((ph - 0.27) / 0.06) ** 2)
    return [c.lerp(RED, min(0.9, k * (1 - h / 0.3 * 0.5))) for c in out]


def render_vitals(zone, out: list[RGB], health: float | None, danger: bool, t: float) -> list[RGB]:
    """Vida e perigo lidos da tela: barra na fileira F (os números são das ações) ou no anel/fita inteira."""
    # vida cheia: fans e fitas continuam com as cores do jogo (no teclado a fileira F mostra sempre)
    if health is not None and (health < 0.97 or zone.matrix):
        hc, pos, rw = health_color(health), positions(zone), rows(zone)
        if rw is not None:
            out = [_bar(hc, pos[i] <= health + 1e-6) if rw[i] == 0 else c for i, c in enumerate(out)]
        elif zone.led_count >= 8:
            out = [hc if pos[i] <= health + 1e-6 else c.scaled(0.25) for i, c in enumerate(out)]
    if danger:
        out = [c.lerp(RED, 0.45) for c in out]  # o vermelho fica; o batimento vem por cima
        out = heartbeat(out, t, min(0.29, health) if health is not None else 0.12)
    return out


def apply_events(out: list[RGB], pos: list[float], events) -> list[RGB]:
    """Eventos da partida (dano, abate, gol...) atravessando os LEDs."""
    for kind, age, strength in events:
        life = EVENT_LIFE.get(kind, 1.0)
        if age >= life:
            continue
        fade = 1 - age / life
        if kind == "damage":  # clarão vermelho proporcional ao dano
            k = min(0.9, (0.35 + strength) * math.exp(-age / 0.15))
            out = [c.lerp(RED, k) for c in out]
        elif kind == "heal":  # brilho verde ondulando
            out = [c.lerp(GREEN, 0.55 * fade * (0.6 + 0.4 * math.sin(TAU * (pos[i] * 3 - age * 2))))
                   for i, c in enumerate(out)]
        elif kind == "kill":  # anel dourado saindo do centro
            r = age * 1.6
            out = [c.lerp(GOLD.lerp(RGB(255, 0, 140), age), min(1.0, 1.3 * fade *
                          math.exp(-((abs(pos[i] - 0.5) * 2 - r) / 0.22) ** 2))) for i, c in enumerate(out)]
        elif kind == "level":  # varredura violeta da esquerda para a direita
            front = age / life * 1.3 - 0.15
            out = [c.lerp(VIOLET, fade * math.exp(-((pos[i] - front) / 0.12) ** 2)) for i, c in enumerate(out)]
        elif kind == "death":
            out = [c.lerp(RED, 0.9 * math.exp(-age / 0.3)) for c in out]
        elif kind == "respawn":  # clarão branco que revela a cor do time
            out = [c.lerp(WHITE, 0.85 * math.exp(-age / 0.22)) for c in out]
        elif kind == "headshot":  # estouro branco que vira vermelho
            k = min(1.0, 1.2 * fade)
            col = WHITE.lerp(RED, min(1.0, age * 2.5))
            out = [c.lerp(col, k) for c in out]
        elif kind == "shot":  # cada tiro: piscada curta
            out = [c.lerp(WHITE, 0.35 * fade) for c in out]
        elif kind == "gear":  # troca de marcha
            out = [c.lerp(WHITE, 0.6 * fade) for c in out]
        elif kind in ("countdown", "flash"):
            out = [c.lerp(WHITE, 0.8 * math.exp(-age / 0.2)) for c in out]
        elif kind in WAVES:
            col, turns = WAVES[kind]
            x = age / life
            front = (x * turns) % 1 * 1.3 - 0.15
            out = [c.lerp(col, min(1.0, (math.exp(-((pos[i] - front) / 0.18) ** 2) + 0.45) * min(1.0, 2 * fade)))
                   for i, c in enumerate(out)]
    return out


def events_between(prev, st, now: float) -> list[tuple[str, float, float]]:
    """Eventos novos comparando o estado anterior com o atual: (tipo, quando, força 0-1)."""
    if prev is None or prev.game != st.game:
        return []
    ev = []
    ready, before = getattr(st, "ready", None) or {}, getattr(prev, "ready", None) or {}
    if ready.get("ult") and before.get("ult") is False:
        ev.append(("ult_ready", now, 1.0))
    pa, am = getattr(prev, "ammo", None), getattr(st, "ammo", None)
    if pa is not None and am is not None and am < pa and prev.weapon == st.weapon:
        ev.append(("shot", now, 1.0))
    hs, phs = getattr(st, "headshots", None), getattr(prev, "headshots", None)
    if hs is not None and phs is not None and hs > phs:
        ev.append(("headshot", now, 1.0))
    if getattr(st, "gear", None) is not None and getattr(prev, "gear", None) is not None and st.gear != prev.gear:
        ev.append(("gear", now, 1.0))
    if prev.alive and not st.alive:
        ev.append(("death", now, 1.0))
    elif not prev.alive and st.alive:
        ev.append(("respawn", now, 1.0))
    elif st.alive and prev.health is not None and st.health is not None:
        d = st.health - prev.health
        if d < -0.03:
            ev.append(("damage", now, min(1.0, -d * 4)))
        elif d > 0.08:
            ev.append(("heal", now, min(1.0, d * 3)))
    pk, k = getattr(prev, "kills", None), getattr(st, "kills", None)
    if pk is not None and k is not None and k > pk:
        ev.append(("kill", now, 1.0))
    pl, lv = getattr(prev, "level", None), getattr(st, "level", None)
    if pl is not None and lv is not None and lv > pl:
        ev.append(("level", now, 1.0))
    return ev


def render_drive(zone, st, t: float) -> list[RGB]:
    """Carro (Forza): conta-giros enchendo, pisca no limite, freio vermelho; no teclado, a marcha na fileira de cima."""
    pos, rw = positions(zone), rows(zone)
    rpm = st.rpm or 0.0
    out = []
    for i in range(zone.led_count):
        p = pos[i]
        col = GREEN.lerp(YELLOW, min(1.0, p / 0.6)) if p < 0.6 else YELLOW.lerp(RED, (p - 0.6) / 0.35)
        out.append(col if p <= rpm + 1e-6 else col.scaled(0.06))
    if rpm > 0.9 and int(t * 14) % 2:  # hora de trocar de marcha
        out = [RGB(0, 80, 255)] * zone.led_count
    if st.brake > 0.05:
        out = [c.lerp(RED, min(0.9, st.brake)) for c in out]
    if st.handbrake:
        out = [c.lerp(RGB(255, 90, 0), 0.75) for c in out]
    if rw is not None and st.gear is not None:
        keys = [k.lower() for k in zone.labels] if zone.labels else []
        want = "r" if st.gear == 0 else str(st.gear % 10)
        for i, k in enumerate(keys[: zone.led_count]):
            if k == want and (st.gear == 0 or rw[i] == 1):
                out[i] = WHITE
    return out


def render_boost(zone, st, t: float, events) -> list[RGB]:
    """Rocket League: cor do time com o turbo enchendo por cima (quando o jogo informa o seu)."""
    pos = positions(zone)
    a, b = TEAM.get(st.team) or (RGB(150, 0, 255), RGB(0, 160, 255))
    boost = st.mana
    out = []
    for i in range(zone.led_count):
        p = pos[i]
        base = a.lerp(b, 0.5 + 0.5 * math.sin(TAU * (p * 1.2 - t * 0.4)))
        if boost is None:
            out.append(base)
        elif p <= boost + 1e-6:
            out.append(RGB(255, 60, 0).lerp(RGB(255, 210, 0), p))
        else:
            out.append(base.scaled(0.25))
    if not st.alive:  # demolido
        out = [c.lerp(RED, 0.6) for c in out]
    return apply_events(out, pos, events)


def render_reload(zone, out: list[RGB], t: float) -> list[RGB]:
    """Recarregando: uma barra âmbar correndo."""
    pos = positions(zone)
    front = (t * 1.6) % 1.3 - 0.15
    return [c.lerp(RGB(255, 190, 0), 0.9 * math.exp(-((pos[i] - front) / 0.16) ** 2)) for i, c in enumerate(out)]


def render_screen(zone, look, t: float, theme: Theme | None = None) -> list[RGB]:
    """Cores da tela espalhadas pelo aparelho (esquerda -> direita); morto, vermelho escuro respirando."""
    if look.dead:
        k = 0.45 + 0.35 * (0.5 + 0.5 * math.sin(t * 2.2))
        return [RGB(150, 0, 10).scaled(k)] * zone.led_count
    cols = look.columns
    last = len(cols) - 1
    out = []
    for p in positions(zone) if zone.led_count > 1 else [0.5]:  # um LED só: o meio da tela
        x = max(0.0, min(1.0, p)) * last
        i = min(int(x), last - 1)
        out.append(cols[i].lerp(cols[i + 1], x - i))
    bright = max(max(c.r, c.g, c.b) for c in cols)
    if theme is not None and bright < 60:  # tela quase preta: um pouco do tema, para o PC não apagar
        k = 0.55 * (1 - bright / 60)
        out = [c.lerp(d, k) for c, d in zip(out, render_theme(zone, theme, t))]
    return out


class ChromaSmoother:
    """Transição suave entre os quadros do Chroma (o jogo costuma mandar poucos por segundo)."""

    TAU_S = 0.07

    def __init__(self) -> None:
        self.view: list[list[RGB]] | None = None
        self.at = 0.0

    def step(self, target: list[list[RGB]], now: float) -> list[list[RGB]]:
        v = self.view
        if v is None or len(v) != len(target) or len(v[0]) != len(target[0]):
            self.view, self.at = [row[:] for row in target], now
            return self.view
        k = 1 - math.exp(-max(0.0, now - self.at) / self.TAU_S)
        self.at = now
        self.view = [[a.lerp(b, k) for a, b in zip(ra, rb)] for ra, rb in zip(v, target)]
        return self.view


# Luz de cada jogo quando ele está aberto sem mandar dados (o CS2 fica de fora: tem os efeitos próprios)
THEMES: dict[str, Theme] = {
    "dota2": Theme("wave", RGB(0, 255, 70), RGB(255, 20, 20), 0.8),
    "lol": Theme("aurora", RGB(0, 170, 255), RGB(255, 180, 0)),
    "overwatch": Theme("wave", RGB(255, 110, 0), RGB(0, 170, 255)),
    "diablo4": Theme("embers", RGB(255, 10, 0), RGB(255, 140, 0)),
    "apex": Theme("pulse", RGB(255, 20, 20), RGB(255, 120, 0)),
    "fortnite": Theme("aurora", RGB(150, 0, 255), RGB(0, 220, 255)),
    "cod": Theme("storm", RGB(0, 255, 80), RGB(255, 160, 0)),
    "r6": Theme("neon", RGB(0, 120, 255), RGB(255, 255, 255)),
    "cyberpunk": Theme("neon", RGB(255, 230, 0), RGB(0, 255, 240), 1.3),
    "tlou1": Theme("embers", RGB(255, 110, 0), RGB(80, 255, 60), 0.7),
    "tlou2": Theme("embers", RGB(255, 60, 0), RGB(80, 255, 60), 0.7),
    "chroma": Theme("aurora", RGB(0, 255, 120), RGB(160, 0, 255)),
    "valorant": Theme("neon", RGB(255, 40, 70), RGB(0, 255, 200)),
    "gta5": Theme("wave", RGB(0, 255, 90), RGB(255, 0, 150)),
    "minecraft": Theme("pulse", RGB(40, 255, 40), RGB(220, 120, 0), 0.6),
    "eldenring": Theme("embers", RGB(255, 150, 0), RGB(255, 230, 120), 0.6),
    "rocketleague": Theme("wave", RGB(0, 110, 255), RGB(255, 110, 0), 1.4),
    "pubg": Theme("pulse", RGB(255, 140, 0), RGB(255, 230, 0)),
    "bg3": Theme("aurora", RGB(140, 0, 255), RGB(255, 170, 0)),
    "rdr2": Theme("embers", RGB(200, 20, 0), RGB(255, 140, 20), 0.6),
    "marvelrivals": Theme("neon", RGB(255, 20, 40), RGB(255, 200, 0), 1.2),
    "eafc": Theme("wave", RGB(0, 255, 120), RGB(0, 120, 255)),
    "helldivers2": Theme("storm", RGB(255, 200, 0), RGB(255, 255, 255)),
    "witcher3": Theme("storm", RGB(220, 0, 20), RGB(220, 230, 255), 0.8),
    "roblox": Theme("aurora", RGB(255, 0, 80), RGB(0, 160, 255)),
    "genshin": Theme("aurora", RGB(0, 220, 255), RGB(255, 200, 60), 0.7),
    "forza5": Theme("wave", RGB(255, 0, 140), RGB(0, 230, 255), 1.3),
    "poe2": Theme("embers", RGB(180, 0, 20), RGB(255, 90, 0), 0.8),
    "dbd": Theme("storm", RGB(230, 0, 0), RGB(255, 40, 40), 1.1),
    "rust": Theme("embers", RGB(255, 80, 0), RGB(255, 200, 80)),
}
