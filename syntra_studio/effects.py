"""Efeitos calculados em software e o loop que os envia aos dispositivos."""

from __future__ import annotations

import logging
import math
import random
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

from .color import BLACK, RGB, calibrate, interned
from . import layers as layers_mod
from .devices.base import Device, Zone

try:  # cálculo de cor em Rust (native/syntra_native); sem ele, tudo continua em Python
    import syntra_native as _native
except ImportError:  # pragma: no cover - depende do build
    _native = None


def _colors_from_bytes(buf: bytes) -> list[RGB]:
    return [interned(k) for k in zip(buf[0::3], buf[1::3], buf[2::3])]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EffectInfo:
    id: str
    name: str
    colors: int  # nº de cores usadas
    animated: bool


SOFTWARE_EFFECTS = [
    EffectInfo("off", "Desligado", 0, False),
    EffectInfo("static", "Estático", 1, False),
    EffectInfo("custom", "Personalizado (pintar LEDs)", 1, False),
    EffectInfo("gradient", "Gradiente", 2, False),
    EffectInfo("breathing", "Respiração", 1, True),
    EffectInfo("rainbow", "Arco-íris (onda)", 0, True),
    EffectInfo("spectrum", "Ciclo de espectro", 0, True),
    EffectInfo("color_wave", "Onda de cor", 2, True),
    EffectInfo("starlight", "Starlight", 1, True),
    EffectInfo("canvas", "Canvas", 2, True),
]
EFFECTS_BY_ID = {e.id: e for e in SOFTWARE_EFFECTS}


@lru_cache(maxsize=256)
def _positions_for(n: int, matrix: tuple[int, int] | None) -> tuple[float, ...]:
    if matrix:
        rows, cols = matrix
        return tuple((i % cols) / max(1, cols - 1) for i in range(n))
    return tuple(i / max(1, n - 1) for i in range(n))


def _positions(zone: Zone) -> tuple[float, ...]:
    """Posição horizontal normalizada (0-1) de cada LED, usada em ondas/gradientes (guardada: a zona não muda por quadro)."""
    return _positions_for(zone.led_count, tuple(zone.matrix[:2]) if zone.matrix else None)


def _lerp_all(c1: RGB, c2: RGB, ts) -> list[RGB]:
    """``c1.lerp(c2, t)`` para cada ``t`` (mesmas contas, sem o custo de uma chamada por LED)."""
    r1, g1, b1 = c1.r, c1.g, c1.b
    dr, dg, db = c2.r - r1, c2.g - g1, c2.b - b1
    return [RGB(round(r1 + dr * t), round(g1 + dg * t), round(b1 + db * t))
            for t in (0.0 if t < 0.0 else 1.0 if t > 1.0 else t for t in ts)]


# efeitos que pintam todos os LEDs da mesma cor: o brilho é aplicado uma vez só
_UNIFORM = frozenset({"off", "static", "breathing", "spectrum", "canvas"})


class EffectState:
    """Guarda estado entre quadros (ex.: starlight)."""

    def __init__(self) -> None:
        self.stars: dict[tuple[int, int], float] = {}


def render(
    effect: str,
    zone_idx: int,
    zone: Zone,
    t: float,
    colors: list[RGB],
    speed: float = 1.0,
    brightness: float = 1.0,
    custom: list[RGB] | None = None,
    state: EffectState | None = None,
) -> list[RGB]:
    n = zone.led_count
    if n == 0:
        return []
    c1 = colors[0] if colors else RGB(255, 255, 255)
    c2 = colors[1] if len(colors) > 1 else BLACK
    if _native is not None:
        buf = _native.render(effect, n, zone.matrix[1] if zone.matrix else 0, t, (c1.r, c1.g, c1.b),
                             (c2.r, c2.g, c2.b), speed, brightness)
        if buf is not None:
            return _colors_from_bytes(buf)
    pos = _positions(zone)
    s = max(0.05, speed)

    if effect == "off":
        out = [BLACK] * n
    elif effect == "static":
        out = [c1] * n
    elif effect == "custom":
        custom = custom or []
        out = [custom[i] if i < len(custom) else BLACK for i in range(n)]
    elif effect == "gradient":
        out = _lerp_all(c1, c2, pos)
    elif effect == "breathing":
        level = (math.sin(t * s * 2.0) + 1) / 2
        out = [c1.scaled(level)] * n
    elif effect == "rainbow":
        out = [RGB.hue(p - t * 0.25 * s) for p in pos]
    elif effect == "spectrum":
        out = [RGB.hue(t * 0.1 * s)] * n
    elif effect == "color_wave":
        out = _lerp_all(c1, c2, [(math.sin((p * 2 - t * 0.6 * s) * math.pi) + 1) / 2 for p in pos])
    elif effect == "canvas":  # sem o canvas (prévia isolada): apagado
        out = [BLACK] * n
    elif effect == "starlight":
        st = state or EffectState()
        decay = 0.9 ** s
        for key in [k for k in st.stars if k[0] == zone_idx]:
            st.stars[key] *= decay
            if st.stars[key] < 0.02:
                del st.stars[key]
        for _ in range(max(1, n // 40)):
            if random.random() < 0.5 * s:
                st.stars[(zone_idx, random.randrange(n))] = 1.0
        out = [c1.scaled(st.stars.get((zone_idx, i), 0.0)) for i in range(n)]
    else:
        raise ValueError(f"efeito desconhecido: {effect}")

    if brightness < 1.0:
        if effect in _UNIFORM:
            out = [out[0].scaled(brightness)] * n
        else:
            out = [c.scaled(brightness) for c in out]
    return out


@dataclass
class DeviceJob:
    effect: str
    colors: list[RGB]
    speed: float = 1.0
    brightness: float = 1.0
    custom: list[RGB] | None = None
    zones: dict[int, "DeviceJob"] = field(default_factory=dict)  # saídas com efeito próprio
    layers: list = field(default_factory=list)  # camadas por cima (teclado): layers.Layer

    def for_zone(self, zone_idx: int) -> "DeviceJob":
        return self.zones.get(zone_idx, self)

    @property
    def animated(self) -> bool:
        jobs = [self, *self.zones.values()]
        if self.layers:
            return True
        return any((EFFECTS_BY_ID.get(j.effect) is None) or EFFECTS_BY_ID[j.effect].animated for j in jobs)


def _fine_timer():
    """Pede ao Windows temporizador de 1 ms enquanto o motor roda; devolve a função que desfaz o pedido."""
    if sys.platform != "win32":
        return lambda: None
    try:
        import ctypes

        winmm = ctypes.windll.winmm
        if winmm.timeBeginPeriod(1) != 0:
            return lambda: None
        return lambda: winmm.timeEndPeriod(1)
    except Exception:  # pragma: no cover
        return lambda: None


RETRY_WAITS = (0.5, 1.0, 2.0, 4.0)  # espera antes de cada nova tentativa; depois da última, o aparelho é largado


class EffectEngine:
    """Thread que renderiza e envia quadros (~30 fps) aos dispositivos em modo software."""

    def __init__(self, fps: float = 30.0, on_error: Callable[[Device, Exception], None] | None = None) -> None:
        self.fps = fps
        self.on_error = on_error
        self._jobs: dict[str, tuple[Device, DeviceJob]] = {}
        self._states: dict[str, EffectState] = {}
        self._dirty: set[str] = set()
        self._failing: dict[str, tuple[int, float]] = {}  # aparelho com erro -> (falhas seguidas, quando tentar)
        self._lock = threading.Lock()
        self._tick_lock = threading.Lock()  # set_job(None) espera o quadro em andamento
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = time.monotonic()
        self.paused = False  # PC suspendendo: nada pode reacender os LEDs
        self.test_color: RGB | None = None  # calibração: a mesma cor em todos, para comparar o tom
        # Identificar: dispositivo -> (aparelho, zona ou None, fim, ao terminar)
        self._ended: list[Callable[[], None]] = []  # retornos de "Identificar" a rodar depois do quadro
        self.canvas = None  # Canvas compartilhado (efeito "canvas")
        self.game = None  # GameService: com um jogo aberto, a cena dele vai por cima do efeito
        self._gamed: set[str] = set()
        self._blinks: dict[str, tuple[Device, int | None, float, Callable[[], None] | None]] = {}

    def blink(self, device: Device, zone: int | None = None, seconds: float = 3.0,
              on_done: Callable[[], None] | None = None) -> None:
        """Pisca em branco o dispositivo (ou só uma zona) para identificar; depois volta ao normal."""
        with self._lock:
            self._blinks[device.id] = (device, zone, time.monotonic() + seconds, on_done)

    def blinking(self, device_id: str) -> bool:
        with self._lock:
            return device_id in self._blinks

    def set_job(self, device: Device, job: DeviceJob | None) -> None:
        if job is None:
            with self._tick_lock, self._lock:
                self._jobs.pop(device.id, None)
                self._blinks.pop(device.id, None)
                self._failing.pop(device.id, None)
            return
        with self._lock:
            self._failing.pop(device.id, None)
            self._jobs[device.id] = (device, job)
            self._states.setdefault(device.id, EffectState())
            self._dirty.add(device.id)

    def refresh(self) -> None:
        """Reenvia tudo no próximo quadro (efeito parado só é enviado quando muda)."""
        with self._lock:
            self._dirty.update(self._jobs)

    @staticmethod
    def _send(device: Device, frame: dict[int, list[RGB]]) -> None:
        gains = getattr(device, "calibration", None)
        if gains:
            frame = {zi: calibrate(colors, gains) for zi, colors in frame.items()}
        device.set_frame(frame)

    def pause(self) -> None:
        with self._tick_lock:  # espera o quadro em andamento terminar
            self.paused = True

    def resume(self) -> None:
        with self._lock:
            self._dirty.update(self._jobs)  # efeitos parados também precisam ser reenviados
        self.paused = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="prisma-effects", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def tick(self) -> None:
        """Renderiza um quadro para todos os jobs (público para testes)."""
        try:
            with self._tick_lock:
                if not self.paused:
                    self._tick()
        finally:  # fora do lock: o retorno de "Identificar" reaplica o aparelho, que pode chamar set_job(None)
            self._run_ended()

    def _run_ended(self) -> None:
        ended, self._ended = self._ended, []
        for cb in ended:
            if self.paused:  # suspendendo: não reacende (o retorno da suspensão reaplica tudo)
                break
            try:
                cb()
            except Exception as exc:
                log.warning("falha ao restaurar após identificar: %s", exc)

    def _tick(self) -> None:
        t = time.monotonic() - self._t0
        now = time.monotonic()
        with self._lock:
            jobs = list(self._jobs.items())
            blinks = dict(self._blinks)
            ended = [k for k, (_d, _z, until, _cb) in blinks.items() if until <= now]
            for k in ended:
                self._blinks.pop(k, None)
            self._dirty.update(ended)  # volta a enviar o efeito normal
            dirty, self._dirty = self._dirty, set()
        self._ended += [blinks[k][3] for k in ended if blinks[k][3]]
        for dev_id, (device, zone, until, _cb) in blinks.items():
            if until <= now:
                continue
            on = int(t * 4) % 2 == 0  # 4 piscadas por segundo
            frame = {zi: ([RGB(255, 255, 255)] if on and (zone is None or zone == zi) else [BLACK]) * z.led_count
                     for zi, z in enumerate(device.zones)}
            try:
                self._send(device, frame)
            except Exception as exc:
                log.warning("falha ao piscar %s: %s", device.name, exc)
        scene = None
        if self.game is not None:
            try:
                scene = self.game.scene()
            except Exception as exc:
                log.warning("falha na cena do jogo: %s", exc)
        for dev_id, (device, job) in jobs:
            if dev_id in blinks and blinks[dev_id][2] > now:
                continue
            if now < self._failing.get(dev_id, (0, 0.0))[1]:  # uma leitura só: outra thread pode tirar o aparelho
                if dev_id in dirty:
                    with self._lock:
                        self._dirty.add(dev_id)  # o quadro pendente espera a próxima tentativa
                continue
            # aparelho que grava a luz na memória (Ucal Pro): uma "foto" do efeito, só quando ele muda;
            # sem animação, camadas nem jogo (cada gravação faz o teclado piscar)
            static_only = getattr(device, "static_only", False)
            if static_only and dev_id not in dirty:
                continue
            test = None if static_only else self.test_color
            dev_scene = None if static_only or test is not None else scene
            tt = 0.0 if static_only else t  # a "foto" é sempre o mesmo instante (igual à prévia na tela)
            # efeitos estáticos só precisam ser enviados quando mudam (ou quando o jogo entra/sai)
            if not job.animated and dev_id not in dirty and dev_scene is None and dev_id not in self._gamed \
                    and not getattr(device, "needs_stream", False):
                continue
            frame = {}
            for zi, z in enumerate(device.zones):
                j = job.for_zone(zi)
                if j.effect == "canvas" and self.canvas is not None:
                    c1 = j.colors[0] if j.colors else RGB(255, 255, 255)
                    c2 = j.colors[1] if len(j.colors) > 1 else BLACK
                    frame[zi] = self.canvas.sample(dev_id, zi, z, tt, c1, c2, j.speed, j.brightness)
                    continue
                frame[zi] = render(j.effect, zi, z, tt, j.colors, j.speed, j.brightness, j.custom, self._states[dev_id])
            if test is not None:
                frame = {zi: [test] * z.led_count for zi, z in enumerate(device.zones)}
            if job.layers and not static_only and test is None:  # efeito personalizado: tecla acende, onda... por cima do efeito
                inp = layers_mod.key_input()
                inp.poll(now)
                for zi, z in enumerate(device.zones):
                    if z.matrix and zi in frame:
                        frame[zi] = layers_mod.apply_layers(z, frame[zi], job.layers, now, inp)
            if dev_scene is not None:
                frame = dev_scene.apply(device, frame)
                self._gamed.add(dev_id)
            else:
                self._gamed.discard(dev_id)
            try:
                self._send(device, frame)
                if self._failing.pop(dev_id, None):
                    log.info("%s voltou a responder", device.name)
            except Exception as exc:
                self._send_failed(dev_id, device, job, exc)

    def _send_failed(self, dev_id: str, device: Device, job: DeviceJob, exc: Exception) -> None:
        """Um tropeço do USB não apaga o aparelho até reabrir o app: tenta de novo, com espera crescente."""
        with self._lock:
            if self._jobs.get(dev_id, (None, None))[1] is not job:
                return  # a pessoa trocou o efeito nesse meio-tempo: o novo pedido recomeça do zero
            count = self._failing.get(dev_id, (0, 0.0))[0] + 1
            if count <= len(RETRY_WAITS):
                self._failing[dev_id] = (count, time.monotonic() + RETRY_WAITS[count - 1])
                self._dirty.add(dev_id)
            else:
                self._failing.pop(dev_id, None)
                self._jobs.pop(dev_id, None)
        log.warning("falha ao atualizar %s (%d de %d): %s", device.name, count, len(RETRY_WAITS) + 1, exc)
        if count > len(RETRY_WAITS):
            if self.on_error:
                self.on_error(device, exc)
            return
        invalidate = getattr(device, "invalidate", None)
        if invalidate is not None:
            try:
                invalidate()  # manda o modo e as cores de novo na próxima tentativa
            except Exception as again:
                log.debug("invalidate de %s: %s", device.name, again)

    def _run(self) -> None:
        period = 1.0 / self.fps
        last_error = ""
        timer = _fine_timer()  # no Windows o relógio padrão tem passo de 15,6 ms: 30 quadros/s saíam irregulares
        try:
            due = time.monotonic()
            while not self._stop.is_set():
                try:
                    self.tick()
                    last_error = ""
                except Exception as exc:  # um quadro com erro não pode parar a luz de todos até reabrir o app
                    if repr(exc) != last_error:  # 30 quadros/s: anota uma vez
                        last_error = repr(exc)
                        log.exception("falha no motor de efeitos")
                    self._stop.wait(1.0)
                # próximo quadro no horário certo (e não "período depois do fim deste"): sem acumular atraso
                due += period
                now = time.monotonic()
                if due < now - period:  # ficou muito para trás (PC suspenso, quadro lento): recomeça sem rajada
                    due = now
                self._stop.wait(max(0.0, due - now))
        finally:
            timer()
