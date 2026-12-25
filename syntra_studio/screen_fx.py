"""Reação à tela para os jogos que não informam nada: cores do jogo em todo o RGB, dano, explosão e morte.

Só lê a imagem do monitor (como um programa de gravação faria), reduzida a 64x36: não toca no jogo. São palpites
pela cor: dano é o vermelho que aparece de repente nas bordas, morte é a tela escurecer logo depois de apanhar.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from dataclasses import dataclass, replace

from . import hud
from .color import RGB

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 64, 36
COLUMNS = 8
INTERVAL = 0.1
RED_JUMP = 0.07        # fração das bordas que precisa ficar vermelha de repente
RED_TINT = 1.35        # quanto o vermelho passa das outras cores para contar
DANGER_JUMP = 0.12     # bordas vermelhas acima do costume, sem passar: vida no fim
DANGER_AFTER = 1.2
DANGER_MAX = 20.0      # mais que isso é o cenário que é vermelho
DARK = 18.0            # brilho médio (0-255) de tela apagada
DEAD_MAX = 8.0         # depois disso o escuro passa a ser o normal (renasceu num lugar escuro)


@dataclass(frozen=True)
class Look:
    columns: tuple[RGB, ...]  # cor de cada faixa da tela, da esquerda para a direita
    dead: bool = False
    danger: bool = False          # bordas vermelhas paradas: o jogo avisando vida baixa
    white: float = 0.0            # 0..1: tela inteira branca de repente (clarão)
    health: float | None = None   # barra de vida marcada pela pessoa


class Analyzer:
    """Recebe quadros pequenos (RGB sequencial) e diz as cores e o que aconteceu."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT) -> None:
        self.w, self.h = width, height
        border = max(2, height // 6)
        dots = [(x, y, (y * width + x) * 3) for y in range(height) for x in range(width)]
        self._sides = [[i for x, y, i in dots if y < border], [i for x, y, i in dots if y >= height - border],
                       [i for x, y, i in dots if x < border], [i for x, y, i in dots if x >= width - border]]
        self._edge = [i for x, y, i in dots
                      if x < border or x >= width - border or y < border or y >= height - border]
        self._centre = [i for x, y, i in dots
                        if width // 4 <= x < width - width // 4 and height // 4 <= y < height - height // 4]
        self.reset()

    def reset(self) -> None:
        self.seen = False              # já veio alguma imagem que não era preta
        self.red: float | None = None  # vermelho de costume nas bordas
        self.light: float | None = None
        self.hurt_at = self.dark_since = self.died_at = -1e9
        self.dead = False
        self.danger = False
        self.calm: float | None = None  # vermelho de costume, lento (não engole a vinheta de vida baixa)
        self.tense_since: float | None = None
        self.clear_at = self.blind_at = -1e9
        self._dark = False

    def feed(self, data: bytes, now: float) -> tuple[Look | None, list[str]]:
        total = self.w * self.h * 3
        if len(data) < total:
            return None, []
        data = data[:total]
        light = sum(data) / total
        self.seen = self.seen or light > DARK
        if not self.seen:  # tela cheia exclusiva devolve preto: deixa o tema do jogo
            return None, []
        events: list[str] = []
        red = self._vignette(data)
        white = self._white(data, now)
        if self.red is None:
            self.red, self.light = red, light
        usual = self.light or light
        if not self.dead and red - self.red > RED_JUMP and now - self.hurt_at > 0.6:
            self.hurt_at = now
            events.append("damage")
        elif light - usual > 80:
            events.append("flash")
        self._watch_danger(red, now)
        dark = light < max(DARK, usual * 0.35)
        if dark and not self._dark:
            self.dark_since = now
        self._dark = dark
        # só conta como morte o escuro que começou logo depois de apanhar (não o que já estava escuro)
        if not self.dead and dark and now - self.dark_since > 0.5 and 0 <= self.dark_since - self.hurt_at < 6.0:
            self.dead, self.died_at, self.hurt_at = True, now, -1e9
            events.append("death")
        elif self.dead and now - self.died_at > DEAD_MAX:
            self.dead, self.red, self.light = False, red, light
            events.append("respawn")
        elif self.dead and not dark:
            self.dead = False
            events.append("respawn")
        if not dark:  # o costume acompanha devagar; no escuro fica como estava
            self.red += (red - self.red) * 0.12
            self.light += (light - self.light) * 0.08
        return Look(self._columns(data), self.dead, self.danger and not self.dead, white), events

    def _vignette(self, data: bytes) -> float:
        """Quanto as bordas têm de vermelho-sangue a mais que o meio, em pelo menos três lados.

        Marrom, laranja de pôr do sol e sala vermelha não contam: falta o tom ou o formato de moldura."""
        def part(dots) -> float:
            return sum(1 for i in dots if data[i] > 45 and data[i] > RED_TINT * max(data[i + 1], data[i + 2])
                       and data[i + 1] - data[i + 2] < 0.12 * data[i]) / len(dots)

        if sum(1 for side in self._sides if part(side) > 0.05) < 3:
            return 0.0
        return max(0.0, part(self._edge) - part(self._centre))

    def _white(self, data: bytes, now: float) -> float:
        """Quanto a tela está tomada de branco, só quando isso veio de repente (menu branco não conta)."""
        dots = range(0, self.w * self.h * 3, 6)
        part = sum(1 for i in dots if data[i] > 205 and data[i + 1] > 205 and data[i + 2] > 205) / len(dots)
        if part < 0.35:
            self.clear_at = now
        if part < 0.45:
            self.blind_at = -1e9
            return 0.0
        if now - self.clear_at < 0.4:
            self.blind_at = now
        return min(1.0, (part - 0.45) / 0.3) if now - self.blind_at < 4.0 else 0.0

    def _watch_danger(self, red: float, now: float) -> None:
        if self.calm is None:
            self.calm = red
        extra = red - self.calm
        if extra > DANGER_JUMP or (self.danger and extra > DANGER_JUMP * 0.6):
            self.tense_since = now if self.tense_since is None else self.tense_since
            self.danger = now - self.tense_since > DANGER_AFTER
            if now - self.tense_since > DANGER_MAX:  # é o cenário: passa a ser o costume
                self.calm, self.danger, self.tense_since = red, False, None
        else:
            self.danger, self.tense_since = False, None
            self.calm += (red - self.calm) * 0.02

    def _columns(self, data: bytes) -> tuple[RGB, ...]:
        """Cor viva de cada faixa vertical: os pontos coloridos pesam mais que o cinza."""
        out = []
        for c in range(COLUMNS):
            x0, x1 = c * self.w // COLUMNS, (c + 1) * self.w // COLUMNS
            r = g = b = weight = 0.0
            for y in range(0, self.h, 2):
                for x in range(x0, x1, 2):
                    i = (y * self.w + x) * 3
                    pr, pg, pb = data[i], data[i + 1], data[i + 2]
                    k = 1 + (max(pr, pg, pb) - min(pr, pg, pb))
                    r, g, b, weight = r + pr * k, g + pg * k, b + pb * k, weight + k
            r, g, b = r / weight, g / weight, b / weight
            top, low = max(r, g, b), min(r, g, b)
            if top < 1:
                out.append(RGB(0, 0, 0))
                continue
            gain = min(3.0, max(1.0, 200 / top))  # os LEDs precisam de mais cor e brilho que o monitor
            low *= 0.7
            out.append(RGB(*(max(0, min(255, round((v - low) * top / (top - low) * gain))) for v in (r, g, b))))
        return tuple(out)


class _Gdi:
    """Foto reduzida do monitor onde está a janela da frente."""

    def __init__(self, width: int = WIDTH, height: int = HEIGHT, smooth: bool = False) -> None:
        from ctypes import wintypes

        self.width, self.height = width, height

        u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        class HEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
                        ("used", wintypes.DWORD), ("important", wintypes.DWORD)]

        H = wintypes.HANDLE
        u.GetForegroundWindow.restype = wintypes.HWND
        u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], H
        u.GetMonitorInfoW.argtypes = [H, ctypes.c_void_p]
        u.GetDC.argtypes, u.GetDC.restype = [wintypes.HWND], H
        u.ReleaseDC.argtypes = [wintypes.HWND, H]
        g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [H], H
        g.CreateDIBSection.argtypes = [H, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), H,
                                       wintypes.DWORD]
        g.CreateDIBSection.restype = H
        g.SelectObject.argtypes, g.SelectObject.restype = [H, H], H
        g.SetStretchBltMode.argtypes = [H, ctypes.c_int]
        g.StretchBlt.argtypes = [H] + [ctypes.c_int] * 4 + [H] + [ctypes.c_int] * 4 + [wintypes.DWORD]
        self.u, self.g, self._info = u, g, MONITORINFO
        self.screen = u.GetDC(None)
        self.mem = g.CreateCompatibleDC(self.screen)
        head = HEADER(ctypes.sizeof(HEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        self.bitmap = g.CreateDIBSection(self.screen, ctypes.byref(head), 0, ctypes.byref(self.bits), None, 0)
        g.DeleteDC.argtypes, g.DeleteObject.argtypes = [H], [H]
        if not (self.screen and self.mem and self.bitmap and self.bits):
            self.close()
            raise OSError("GDI não criou a imagem")
        g.SelectObject(self.mem, self.bitmap)
        g.SetStretchBltMode(self.mem, 4 if smooth else 3)

    def close(self) -> None:
        if self.mem:
            self.g.DeleteDC(self.mem)
        if self.bitmap:
            self.g.DeleteObject(self.bitmap)
        if self.screen:
            self.u.ReleaseDC(None, self.screen)
        self.mem = self.bitmap = self.screen = None

    def monitor(self) -> tuple[int, int, int, int] | None:
        """Esquerda, topo, largura e altura do monitor da janela da frente."""
        info = self._info()
        info.cbSize = ctypes.sizeof(info)
        monitor = self.u.MonitorFromWindow(self.u.GetForegroundWindow(), 2)
        if not self.u.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def grab(self, rect=None) -> bytes:
        """O monitor inteiro (ou só ``rect``, em frações dele) no tamanho desta foto, em RGB."""
        mon = self.monitor()
        if mon is None:
            return b""
        left, top, width, height = mon
        if rect is not None:
            left, top = left + round(rect[0] * width), top + round(rect[1] * height)
            width, height = max(1, round(rect[2] * width)), max(1, round(rect[3] * height))
        if not self.g.StretchBlt(self.mem, 0, 0, self.width, self.height, self.screen, left, top, width, height,
                                 0x00CC0020):
            return b""
        raw = ctypes.string_at(self.bits, self.width * self.height * 4)
        rgb = bytearray(self.width * self.height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
        return bytes(rgb)


def capture_full() -> tuple[int, int, bytes] | None:
    """Foto em tamanho real do monitor da janela da frente, para marcar a barra de vida."""
    if sys.platform != "win32":
        return None
    try:
        probe = _Gdi(8, 8)
        mon = probe.monitor()
        probe.close()
        if mon is None:
            return None
        gdi = _Gdi(mon[2], mon[3])
        try:
            data = gdi.grab()
        finally:
            gdi.close()
    except (OSError, AttributeError) as exc:  # pragma: no cover
        log.warning("não foi possível fotografar a tela: %s", exc)
        return None
    return (mon[2], mon[3], data) if data else None


class ScreenWatcher:
    """Fotografa a tela numa linha própria, só enquanto alguém está pedindo."""

    def __init__(self) -> None:
        self.analyzer = Analyzer()
        self.lock = threading.Lock()
        self._look: Look | None = None
        self._events: list[tuple[str, float]] = []
        self._wanted = 0.0
        self._broken = False  # o Windows não deixou ler a tela: não fica tentando
        self._thread: threading.Thread | None = None
        self._mark: dict | None = None
        self._ref: float | None = None  # vida de antes da queda atual
        self._hold = self._hit_at = -1e9
        self.health = hud.HealthReader()
        self._told = ""

    def read(self, now: float | None = None, mark: dict | None = None
             ) -> tuple[Look | None, list[tuple[str, float]]]:
        """O que a tela mostra e os eventos recentes (tipo, quando). Liga a captura se estava parada."""
        now = time.monotonic() if now is None else now
        self._wanted = now
        if mark != self._mark:
            self._mark = mark
            self.health.reset()
            self._ref = None
        if sys.platform == "win32" and not self._broken and (self._thread is None or not self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, name="tela", daemon=True)
            self._thread.start()
        with self.lock:
            self._events = [e for e in self._events if now - e[1] < 1.5]
            return self._look, list(self._events)

    def hold_health(self, now: float) -> None:
        """Troca de personagem: a barra muda sozinha, então recomeça a comparar daqui a pouco."""
        self._hold = now + 1.0

    def feed(self, data: bytes, now: float, bar: bytes | None = None) -> None:
        look, events = self.analyzer.feed(data, now)
        mark = self._mark
        if look is not None and mark is not None and bar is not None:
            value = self.health.feed(hud.fill(bar, mark), now)
            if value is not None:
                look = replace(look, health=value, danger=look.danger or (value < 0.3 and not look.dead))
                if self._ref is None or now < self._hold:
                    self._ref = value
                elif value < self._ref - 0.03:  # compara com antes da queda: barra que desce devagar conta
                    self._ref = value
                    self.analyzer.hurt_at = now  # vale para saber que o escuro depois é morte
                    if now - self._hit_at > 0.4 and "damage" not in events:
                        self._hit_at = now
                        events = events + ["damage"]
                elif value > self._ref:
                    if value - self._ref > 0.08:
                        events = events + ["heal"]
                    self._ref = value
        state = "lendo" if look is not None else "preta"
        if state != self._told:  # para o registro dizer se o Windows deixa ver o jogo
            self._told = state
            log.info("tela: %s", "lendo o jogo" if look is not None else "só preto (tela cheia exclusiva?)")
        for e in events:
            log.info("tela: %s", e)
        with self.lock:
            self._look = look
            self._events += [(e, now) for e in events]

    def _run(self) -> None:
        try:
            gdi = _Gdi()
            part, size = None, None
        except (OSError, AttributeError) as exc:  # pragma: no cover
            log.warning("não foi possível ler a tela: %s", exc)
            self._broken = True
            return
        try:
            while time.monotonic() - self._wanted < 2.0:
                mark = self._mark
                wanted = tuple(mark["size"]) if mark else None
                if wanted != size:
                    if part is not None:
                        part.close()
                    part, size = (_Gdi(*wanted), wanted) if wanted else (None, None)
                self.feed(gdi.grab(), time.monotonic(), part.grab(mark["rect"]) if part is not None else None)
                time.sleep(INTERVAL)
        finally:
            gdi.close()
            if part is not None:
                part.close()
        with self.lock:
            self._look, self._events = None, []
        self.analyzer.reset()
        self.health.reset()
        self._told = ""
