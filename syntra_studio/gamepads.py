"""Serviço dos controles: detecta, lê o estado ao vivo e aplica luz/gatilhos/LEDs/vibração.

- DualSense (PS5) e DualShock 4 pelo HID, USB e Bluetooth. No Bluetooth o DualSense só manda o relatório
  completo (e aceita luz/gatilhos) depois de ler o Feature Report 0x05 da calibração.
- Xbox e compatíveis (GameSir, 8BitDo... no modo Xbox) pelo XInput. O nome vem do VID/PID da coleção HID
  "&IG_" correspondente (o XInput não diz a marca).
- Outros controles (DirectInput/Switch) pelo descritor HID: botões numerados e eixos.

A detecção roda numa thread; cada controle HID tem a própria thread de leitura. A interface só lê
``pads()``/``version`` (sem sinais Qt aqui).
"""
from __future__ import annotations

import logging
import sys
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable

from . import gamepad as gp
from . import hotplug, pad_learn
from .gamesir_link import GamesirLink
from .pad_vibe import VibeMixer
from .trigger_rumble import TriggerRumble

log = logging.getLogger(__name__)

SCAN_S = 2.0
XINPUT_HZ = 60


@dataclass
class Pad:
    id: str
    name: str
    family: str                # ps5 | ps4 | xbox | generic
    connection: str            # USB | Bluetooth | XInput
    state: gp.PadState = field(default_factory=gp.PadState)
    updated: float = 0.0
    vid: int = 0
    pid: int = 0
    edge: bool = False
    hide: list[str] = field(default_factory=list)  # instance paths que o HidHide esconde (controle virtual)

    @property
    def has_light(self) -> bool:
        return self.family == "ps5"

    @property
    def has_triggers(self) -> bool:
        return self.family == "ps5"

    @property
    def has_rumble(self) -> bool:
        return self.family in ("ps5", "xbox")


def _short(path: str) -> str:
    return f"{zlib.crc32(path.lower().encode()):08x}"


class _HidReader:
    """Uma thread por controle HID: lê, interpreta e (no DualSense) manda os comandos."""

    def __init__(self, service: "GamepadService", info, pad: Pad) -> None:
        self.service = service
        self.info = info
        self.pad = pad
        self.handle = None
        self.alive = True
        self.lock = threading.Lock()
        self.seq = 0
        self.released = False
        self.last_out: bytes | None = None
        self.thread = threading.Thread(target=self._run, name=f"pad-{pad.id}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.alive = False

    def _run(self) -> None:
        from .gamepad_win import HidHandle

        try:
            self.handle = HidHandle(self.info)
        except OSError as exc:
            log.info("controle %s: %s", self.pad.name, exc)
            self.service._lost(self.pad.id)
            return
        try:
            if self.pad.family == "ps5":
                if self.info.bluetooth:
                    self.handle.get_feature(0x05)  # liga o relatório completo no Bluetooth
                self.send(force=True)
            errors = 0
            while self.alive:
                try:
                    data = self.handle.read(100)
                except OSError as exc:
                    errors += 1
                    if errors > 3:
                        log.info("controle %s desconectado: %s", self.pad.name, exc)
                        break
                    continue
                errors = 0
                if not data:
                    continue
                st = self._parse(data)
                if st is not None:
                    prev = self.pad.state
                    self.pad.state = st
                    self.pad.updated = time.monotonic()
                    if self.pad.family == "ps5":
                        if "mute" in st.buttons and "mute" not in prev.buttons:
                            self.service.toggle_mic(self.pad.id)
                        if self.pad.edge:
                            self.service._remap_keys(self.pad)
                    self.service._feed_virtual(self.pad)
                    if (self.pad.family == "ps5" and self.info.bluetooth and data[0] == 0x01
                            and time.monotonic() - getattr(self, "_kick", 0) > 1.0):
                        self._kick = time.monotonic()  # ainda no modo simples: pede o completo de novo
                        self.handle.get_feature(0x05)
                        self.send(force=True)
        finally:
            h, self.handle = self.handle, None
            with self.lock:
                if h is not None:
                    h.close()
            self.service._lost(self.pad.id)

    def _parse(self, data: bytes):
        fam = self.pad.family
        if fam == "ps5":
            return gp.parse_dualsense(data, self.pad.edge)
        if fam == "ps4":
            return gp.parse_ds4(data)
        pressed, axes = self.handle.generic_state(data)
        s = gp.PadState(raw_buttons=pressed, raw_axes=axes)
        s.lx, s.ly = axes.get("x", 0.0), axes.get("y", 0.0)
        s.rx, s.ry = axes.get("z", axes.get("rx", 0.0)), axes.get("rz", axes.get("ry", 0.0))
        hat = axes.get("hat", -1)
        if 0 <= hat <= 7:
            for part in gp.HAT[int(hat)].split():
                s.buttons.add(part)
        return s

    def send(self, out: gp.DualSenseOutput | None = None, force: bool = False) -> bool:
        if self.pad.family != "ps5":
            return False
        out = out or self.service.output_for(self.pad.id)
        if not self.released:
            out.release_lightbar = True
        with self.lock:
            if self.handle is None:
                return False
            self.seq = (self.seq + 1) & 0x0F
            report = gp.dualsense_report(out, self.info.bluetooth, self.seq)
            key = report[3:-4] if self.info.bluetooth else report
            if not force and key == self.last_out and out.rumble is None:
                return True
            ok = self.handle.write(report)
            if ok:
                self.last_out = key
                self.released = True
            else:
                log.info("controle %s: comando não aceito", self.pad.name)
            return ok


class GamepadService:
    def __init__(self, settings_for: Callable[[str], dict] | None = None) -> None:
        self.settings_for = settings_for or (lambda _id: {})
        self._pads: dict[str, Pad] = {}
        self._readers: dict[str, _HidReader] = {}
        self._xslots: dict[int, str] = {}
        self._battery_raw: dict[int, tuple[int, int]] = {}
        self._mixers: dict[str, VibeMixer] = {}
        self._vibe_sent: dict[str, tuple[int, int, int, int]] = {}
        self._triggers = TriggerRumble()
        self._trigger_primed = False
        self.gamesir = GamesirLink()               # ligado só com a página do controle aberta
        self._vibe_retry: dict[str, float] = {}
        self._trig_reset: dict[tuple[str, str], int] = {}  # envios que ainda faltam para limpar um efeito de gatilho
        self._sync: dict[str, tuple[int, int, int]] = {}
        self._lights: dict[str, object] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.version = 0
        self.xinput = None
        self._hid_pads = []
        self.vpads = None  # vpad.VirtualPads, criado na primeira correção de drift ligada
        self.running_games: Callable[[], set[str]] = lambda: set()  # ids dos jogos abertos (perfis por jogo)
        self._running: set[str] = set()
        self._profile: dict[str, str] = {}
        self._mic: dict[str, bool] = {}
        self._keys_down: dict[str, set[int]] = {}
        self._spk_test_until = 0.0
        self._vib: dict[str, tuple[float, float, float]] = {}  # (esq., dir., até) para a animação
        self._flaps: dict[str, list[float]] = {}   # quedas logo depois de criar o virtual
        self._drift_blocked: set[str] = set()      # virtual desligado nesta sessão (evita loop)
        self.audio = None  # pad_audio.PadAudio, criado quando algo usa o áudio do controle

    # -- ciclo de vida -------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="gamepads", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.audio is not None:
            self.audio.stop()
        for pad_id in list(self._keys_down):
            self._release_keys(pad_id)
        for r in list(self._readers.values()):
            r.stop()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._stop_vibration()
        self.gamesir.stop()
        if self.vpads is not None:
            try:
                self.vpads.close()
            except Exception:  # noqa: BLE001
                log.exception("fechando controles virtuais")

    # -- correção de drift: controle virtual ---------------------------------------------------
    def drift_cfg(self, pad_id: str) -> dict:
        return (self.settings_for(pad_id) or {}).get("drift") or {}

    def virtual_status(self, pad_id: str) -> str:
        """Texto para a página: o que está acontecendo com o controle virtual deste controle."""
        pad = self._pads.get(pad_id)
        if pad is None or not self.drift_cfg(pad_id).get("on"):
            return "Desligado: os jogos leem o controle real."
        if pad_id in self._drift_blocked:
            return ("Controle virtual pausado: o controle real caía toda vez que o virtual era criado. A correção fica "
                    "sem efeito nos jogos até reiniciar o Syntra.")
        if pad.family == "generic":
            return "Este controle não está no modo Xbox: o controle virtual só funciona com PlayStation e Xbox."
        if self.vpads is not None and self.vpads.active(pad_id):
            from . import drivers

            hidden = drivers.hidhide_installed()
            return ("Controle virtual ativo: os jogos recebem o controle corrigido"
                    + (" e o real fica escondido pelo HidHide." if hidden else
                       ". Sem o HidHide, o jogo também vê o controle real (instale em Ajustes)."))
        err = self.vpads.error if self.vpads is not None else ""
        return f"Controle virtual indisponível: {err}" if err else "Ligando o controle virtual…"

    def xinput_battery_note(self) -> str:
        """O que o XInput respondeu sobre a bateria, sem interpretação (para o diagnóstico)."""
        got = "; ".join(f"slot {slot}: tipo {t}, nível {n}" for slot, (t, n) in sorted(self._battery_raw.items()))
        return f"XInput bateria: {got or 'sem resposta'}"

    def _feed_virtual(self, pad: Pad) -> None:
        cfg = self.drift_cfg(pad.id)
        on = bool(cfg.get("on")) and pad.family in ("ps5", "ps4", "xbox") and pad.id not in self._drift_blocked
        if not cfg.get("on"):  # desligar e ligar de novo tenta outra vez
            self._drift_blocked.discard(pad.id)
            self._flaps.pop(pad.id, None)
        if not on:
            if self.vpads is not None and self.vpads.active(pad.id):
                self.vpads.remove(pad.id)
            return
        if sys.platform != "win32":
            return
        if self.vpads is None:
            from .vpad import VirtualPads

            self.vpads = VirtualPads(self._game_rumble)
        try:
            state = gp.apply_remap(pad.state, self.cfg_for(pad.id).get("remap")) if pad.edge else pad.state
            self.vpads.update(pad.id, gp.apply_drift(state, cfg), pad.hide)
        except Exception:  # noqa: BLE001
            log.exception("controle virtual de %s", pad.id)

    def _game_rumble(self, pad_id: str, large: int, small: int) -> None:
        """Vibração que o jogo mandou para o controle virtual -> controle real."""
        pad = self._pads.get(pad_id)
        if pad is None:
            return
        cfg = self.cfg_for(pad_id)  # intensidade de cada motor (padrão 100%)
        large = int(large * max(0, min(100, int(cfg.get("rumble_l", 100)))) / 100)
        small = int(small * max(0, min(100, int(cfg.get("rumble_r", 100)))) / 100)
        self._vib[pad_id] = (large / 255, small / 255, time.monotonic() + (0.5 if large or small else 0))
        if pad.family == "xbox" and self.xinput is not None:
            self.xinput.vibrate(int(pad_id.split(":")[1]), large / 255, small / 255)
        elif pad.family == "ps5":
            r = self._readers.get(pad_id)
            if r is not None:
                out = self.output_for(pad_id)
                out.rumble = (large, small)
                r.send(out, force=True)

    # -- testes de vibração ---------------------------------------------------------------------
    PATTERNS = {
        "pulse": ("Pulsos", [(1.0, 1.0, .18), (0, 0, .18)] * 4),
        "wave": ("Onda", [(i / 10, (10 - i) / 10, .09) for i in range(1, 11)] + [((10 - i) / 10, i / 10, .09) for i in range(1, 11)]),
        "heart": ("Batimento", [(1.0, .6, .12), (0, 0, .1), (1.0, .6, .12), (0, 0, .7)] * 2),
        "ramp": ("Crescente", [(i / 12, i / 12, .12) for i in range(1, 13)]),
        "alt": ("Esquerda e direita", [(1.0, 0, .25), (0, 1.0, .25)] * 3),
    }

    def rumble_pattern(self, pad_id: str, key: str) -> bool:
        """Toca um padrão de vibração de teste (sem a intensidade dos ajustes: é para sentir o controle)."""
        if key not in self.PATTERNS or self._pads.get(pad_id) is None:
            return False
        self._pattern_token = token = getattr(self, "_pattern_token", 0) + 1

        def run() -> None:
            for left, right, seconds in self.PATTERNS[key][1]:
                if self._pattern_token != token or self._pads.get(pad_id) is None:
                    break
                self.rumble(pad_id, left, right, seconds + .05)
                time.sleep(seconds)
            if self._pattern_token == token:
                self.rumble(pad_id, 0, 0, 0.01)

        threading.Thread(target=run, name="vibracao-teste", daemon=True).start()
        return True

    def power_off(self, pad_id: str) -> tuple[bool, str]:
        """Desliga o controle sem fio. Devolve (deu certo, mensagem). Pode levar segundos: chamar fora da interface.

        Bluetooth: corta a conexão pelo Windows (o pareamento continua, é só apertar o botão para ligar de novo).
        Controle Xbox no adaptador sem fio: pede o desligamento pelo XInput. No cabo USB não há como desligar.
        """
        from . import gamepad_win as gw

        pad = self.pad(pad_id)
        if pad is None:
            return False, "O controle já está desconectado."
        if pad.connection == "USB":
            return False, "Ele está no cabo USB. Tire o cabo para desligar."
        names = {"ps5": ("dualsense", "wireless controller"), "ps4": ("wireless controller", "dualshock"),
                 "xbox": ("xbox",)}.get(pad.family, ())
        found = gw.bluetooth_gamepads()
        match = [(a, n) for a, n in found if any(k in n.lower() for k in names)
                 and (pad.family == "xbox" or "xbox" not in n.lower())]  # "Xbox Wireless Controller" não é PlayStation
        if not match and len(found) == 1:
            match = found
        for addr, name in match:
            if gw.bluetooth_disconnect(addr):
                log.info("controle desligado pelo Bluetooth: %s", name)
                return True, f"{pad.name} desligado."
        slot = next((s for s, pid in self._xslots.items() if pid == pad_id), None)
        if slot is not None and gw.xinput_power_off(slot):
            log.info("controle Xbox desligado pelo XInput (slot %d)", slot)
            return True, f"{pad.name} desligado."
        # Bluetooth LE (Xbox One/Series direto no Bluetooth do PC): o Windows não lista nem desconecta esse tipo
        from . import ble_power

        words = [w for w in {"xbox": ["Xbox"]}.get(pad.family, []) + [pad.name.replace("Controle ", "").strip()] if w]
        ok, msg = ble_power.power_cycle(words)
        if ok:
            return True, (f"{pad.name} desconectado: ele fica sem o PC por {ble_power.HOLD_SECONDS} s e desliga sozinho. "
                          "Para ligar de novo, aperte o botão dele.")
        if msg:
            return False, msg
        return False, "O Windows não deixou desligar este controle. Segure o botão de ligar nele por alguns segundos."

    def pads(self) -> list[Pad]:
        with self._lock:
            return sorted(self._pads.values(), key=lambda p: (p.family != "ps5", p.family, p.name, p.id))

    def pad(self, pad_id: str) -> Pad | None:
        return self._pads.get(pad_id)

    # -- detecção ------------------------------------------------------------------------
    def _loop(self) -> None:
        from .gamepad_win import XInput

        if sys.platform == "win32":
            try:
                from .vpad import restore_hidden

                restore_hidden()  # o app pode ter caído com um controle escondido
                from . import ble_power

                ble_power.restore()  # ... ou com um controle Bluetooth LE desativado pelo "Desligar"
            except Exception:  # noqa: BLE001
                log.exception("HidHide")

        try:
            self.xinput = XInput()
        except OSError as exc:
            log.info("XInput indisponível: %s", exc)
        next_scan, scanned, seen = 0.0, float("-inf"), -1
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + SCAN_S
                try:
                    changes = hotplug.count()
                    if seen != changes or now - scanned >= hotplug.interval(SCAN_S):
                        scanned, seen = now, changes  # a lista HID é cara: só quando algo mudou (e uma de segurança)
                        self._scan_hid()
                    self._scan_xinput(full=True)
                    self._check_profiles()
                    self._check_audio()
                except Exception:
                    log.exception("falha ao procurar controles")
            elif self._xslots:
                self._scan_xinput(full=False)
            self._stop.wait(1 / XINPUT_HZ if self._xslots else 0.25)

    def _scan_hid(self) -> None:
        from .gamepad_win import list_pads

        infos = list_pads()
        self._hid_pads = infos
        seen = set()
        for info in infos:
            if info.xinput:
                continue  # lido pelo XInput (só serve para dar nome)
            if info.vid == gp.SONY and info.pid in gp.DUALSENSE_PIDS:
                fam = "ps5"
            elif info.vid == gp.SONY and info.pid in gp.DS4_PIDS:
                fam = "ps4"
            else:
                fam = "generic"
            ident = (info.serial or "").replace(":", "").lower() or _short(info.path)
            pid = f"{fam}:{ident}"
            seen.add(pid)
            if pid in self._readers:
                continue
            pad = Pad(pid, gp.brand_name(info.vid, info.pid, info.product), fam,
                      "Bluetooth" if info.bluetooth else "USB", vid=info.vid, pid=info.pid,
                      edge=info.pid == 0x0DF2, hide=[gp.instance_id(info.path)])
            reader = _HidReader(self, info, pad)
            with self._lock:
                self._pads[pid] = pad
                self._readers[pid] = reader
                self.version += 1
            log.info("controle conectado: %s (%s, %04X:%04X)", pad.name, pad.connection, info.vid, info.pid)
            reader.start()

    def _xinput_names(self) -> list[tuple[str, int, int, str]]:
        named = [(gp.brand_name(i.vid, i.pid, i.product), i.vid, i.pid, i.path)
                 for i in sorted(self._hid_pads, key=lambda i: i.path) if i.xinput]
        virtual = self.vpads.count() if self.vpads is not None else 0
        if virtual:  # os Xbox 360 virtuais (045E:028E) não são controles reais
            keep, skip = [], virtual
            for n in reversed(named):
                if skip and n[1] == 0x045E and n[2] == 0x028E:
                    skip -= 1
                    continue
                keep.append(n)
            named = list(reversed(keep))
        return named

    def _scan_xinput(self, full: bool) -> None:
        x = self.xinput
        if x is None or not x.available:
            return
        slots = range(4) if full else list(self._xslots)
        names = self._xinput_names() if full else []
        virtual = self.vpads.slots() if self.vpads is not None else set()
        for slot in slots:
            if slot in virtual and slot not in self._xslots:
                continue  # nunca derruba um controle real por causa do virtual
            st = x.state(slot)
            pad_id = f"xbox:{slot}"
            if st is None:
                if slot in self._xslots:
                    self._lost(pad_id)
                continue
            if slot not in self._xslots and self.vpads is not None:
                pend = self.vpads.pending()
                if pend:  # slot novo logo depois de criar um virtual: é o virtual, não um controle real
                    t = next((t for t in pend if t.reported == slot), pend[0])
                    self.vpads.assign(t, slot)
                    continue
            s = gp.parse_xinput(st.wButtons, st.bLeftTrigger, st.bRightTrigger, st.sThumbLX, st.sThumbLY,
                                st.sThumbRX, st.sThumbRY)
            pad = self._pads.get(pad_id)
            if pad is None:
                pad = Pad(pad_id, "Controle Xbox", "xbox", "XInput")
                with self._lock:
                    self._pads[pad_id] = pad
                    self._xslots[slot] = pad_id
                    self.version += 1
                log.info("controle XInput no slot %d", slot)
            if full:
                connected = sorted(self._xslots)
                if names and len(names) >= len(connected):
                    name, vid, pid, path = names[connected.index(slot)] if slot in connected else names[0]
                    pad.hide = [gp.instance_id(path)]
                    if name != pad.name:
                        pad.name, pad.vid, pad.pid = name, vid, pid
                        self.version += 1
                bat = x.battery(slot)
                if bat is not None:
                    btype, level = bat
                    pad.connection = "USB" if btype == 1 else "Sem fio"
                    s.battery = gp.xinput_battery(btype, level)
                    s.charging = btype == 1
                    if self._battery_raw.get(slot) != bat:
                        self._battery_raw[slot] = bat
                        log.info("controle no slot %d: bateria tipo %d, nível %d", slot, btype, level)
            else:
                s.battery, s.charging = pad.state.battery, pad.state.charging
            pad.state = s
            self._gamesir(pad, pad.state)
            pad.updated = time.monotonic()
            self._feed_virtual(pad)
            self._vibe(pad, slot)

    @staticmethod
    def is_gamesir(pad) -> bool:
        return getattr(pad, "vid", 0) == 0x3537 or "gamesir" in pad.name.lower()

    def _gamesir(self, pad: Pad, state) -> None:
        """Junta à leitura do XInput o que só o canal da GameSir traz (pás, M, Share, bateria em %)."""
        if not self.is_gamesir(pad):
            return
        now = time.monotonic()
        down = self.gamesir.signals(now)
        if down:                                     # botões que a pessoa ensinou (o canal próprio pode estar mudo)
            state.buttons |= pad_learn.pressed(pad_learn.with_paddles(self.cfg_for(pad.id).get("extras")), down)
        found = self.gamesir.current(now)
        if found is None:
            return
        state.buttons |= found.buttons
        if found.battery is not None:
            state.battery, state.charging = found.battery, found.charging

    def _vibe(self, pad: Pad, slot: int) -> None:
        """Vibração marcada na página (LT/RT e efeitos por botão). Só escreve quando o valor muda."""
        cfg = self.cfg_for(pad.id).get("vibe") or {}
        sent = self._vibe_sent.get(pad.id, (0, 0, 0, 0))
        if not cfg and not any(sent):
            return
        mixer = self._mixers.get(pad.id)
        if mixer is None:
            mixer = self._mixers[pad.id] = VibeMixer(self.PATTERNS)
        now = time.monotonic()
        values = mixer.mix(cfg, pad.state.buttons, pad.state.lt, pad.state.rt, now)
        if cfg.get("triggers") and not self._trigger_primed:
            self._trigger_primed = True
            self._triggers.gamepads()                # a lista do Windows só enche depois do primeiro pedido
        key = tuple(round(v * 100) for v in values)
        if key[0] or key[1]:
            self._vib[pad.id] = (values[0], values[1], now + .15)
        retry = self._vibe_retry.get(pad.id)
        if key == sent and (retry is None or now < retry):
            return
        self._vibe_sent[pad.id] = key
        self._vibe_retry.pop(pad.id, None)
        left, right, lt, rt = values
        if key[:2] != sent[:2]:
            self.xinput.vibrate(slot, left, right)   # os lados sempre pelo XInput, que é o caminho conhecido
        if key[2] or key[3] or sent[2] or sent[3]:
            try:
                done = self._triggers.set(left, right, lt, rt)
            except (OSError, ValueError):
                log.exception("vibração dos gatilhos")
                done = 0
            if not done and (key[2] or key[3]):
                self._vibe_retry[pad.id] = now + .5

    def _stop_vibration(self) -> None:
        """Nenhum motor fica ligado quando o app fecha."""
        for slot, pad_id in list(self._xslots.items()):
            sent = self._vibe_sent.pop(pad_id, (0, 0, 0, 0))
            if any(sent) and self.xinput is not None:
                self.xinput.vibrate(slot, 0, 0)
                if sent[2] or sent[3]:
                    try:
                        self._triggers.set(0.0, 0.0, 0.0, 0.0)
                    except (OSError, ValueError):
                        log.exception("vibração dos gatilhos")

    def _lost(self, pad_id: str) -> None:
        with self._lock:
            pad = self._pads.pop(pad_id, None)
            r = self._readers.pop(pad_id, None)
            for slot, pid in list(self._xslots.items()):
                if pid == pad_id:
                    del self._xslots[slot]
            self._vibe_sent.pop(pad_id, None)
            self._mixers.pop(pad_id, None)
            if pad is not None:
                self.version += 1
                log.info("controle desconectado: %s", pad.name)
                hotplug.changed()  # pode ter sido só um tropeço: procura de novo por alguns segundos
        if r is not None:
            r.stop()
        if pad is not None and self.vpads is not None and self.vpads.active(pad_id):
            born = self.vpads.created_at(pad_id) or 0.0
            if time.monotonic() - born < 10.0:  # caiu logo depois de criar o virtual
                now = time.monotonic()
                flaps = [t for t in self._flaps.get(pad_id, []) if now - t < 60] + [now]
                self._flaps[pad_id] = flaps
                if len(flaps) >= 2:
                    self._drift_blocked.add(pad_id)
                    log.warning("controle virtual de %s pausado: o controle real caiu %d vezes logo após criar",
                                pad_id, len(flaps))
        self._release_keys(pad_id)
        self._mic.pop(pad_id, None)
        if self.vpads is not None and self.vpads.active(pad_id):
            self.vpads.remove(pad_id)

    # -- perfis por jogo ----------------------------------------------------------------------
    def active_game(self, pad_id: str) -> str:
        """Jogo aberto que tem perfil neste controle ("" = padrão)."""
        return gp.game_profile(self.settings_for(pad_id) or {}, self._running)

    def cfg_for(self, pad_id: str) -> dict:
        raw = self.settings_for(pad_id) or {}
        return gp.effective_cfg(raw, gp.game_profile(raw, self._running))

    def _check_profiles(self) -> None:
        try:
            self._running = set(self.running_games() or ())
        except Exception:  # noqa: BLE001
            log.exception("jogos abertos")
            return
        for pad in self.pads():
            if pad.family != "ps5":
                continue
            game = self.active_game(pad.id)
            if self._profile.get(pad.id, "") != game:
                self._profile[pad.id] = game
                log.info("controle %s: perfil %s", pad.name, game or "padrão")
                self.apply(pad.id)

    # -- microfone ------------------------------------------------------------------------------
    def mic_muted(self, pad_id: str) -> bool:
        return self._mic.get(pad_id, bool((self.settings_for(pad_id) or {}).get("mic_mute", False)))

    def set_mic(self, pad_id: str, muted: bool) -> None:
        self._mic[pad_id] = bool(muted)
        self.apply(pad_id)

    def toggle_mic(self, pad_id: str) -> None:
        """Botão de mudo do controle: liga/desliga o microfone (como no PS5)."""
        if (self.settings_for(pad_id) or {}).get("mute_button", True):
            self.set_mic(pad_id, not self.mic_muted(pad_id))

    # -- botões extras do Edge no teclado ----------------------------------------------------------
    def _remap_keys(self, pad: Pad) -> None:
        _, keys = gp.remap_actions(pad.state, self.cfg_for(pad.id).get("remap"))
        down = self._keys_down.get(pad.id, set())
        if keys == down:
            return
        try:
            from .gamepad_win import key_event

            for vk in down - keys:
                key_event(vk, False)
            for vk in keys - down:
                key_event(vk, True)
        except OSError as exc:
            log.info("tecla do botão extra: %s", exc)
        self._keys_down[pad.id] = keys

    def _release_keys(self, pad_id: str) -> None:
        down = self._keys_down.pop(pad_id, set())
        if down:
            try:
                from .gamepad_win import key_event

                for vk in down:
                    key_event(vk, False)
            except OSError:
                pass

    # -- áudio do controle (hápticos e alto-falante, só USB) -----------------------------------------
    def audio_settings(self) -> dict:
        out = {"haptic": False, "gain": 3.0, "speaker": False, "spk_gain": 1.0}
        for pad in self.pads():
            if pad.family != "ps5" or pad.connection != "USB":
                continue
            cfg = self.cfg_for(pad.id)
            h = cfg.get("haptic") or {}
            if h.get("on"):
                out["haptic"] = True
                out["gain"] = max(0.2, float(h.get("gain", 50)) / 100 * 6)
            if cfg.get("spk_pc"):
                out["speaker"] = True
        return out

    def _audio(self):
        if self.audio is None:
            from .pad_audio import PadAudio

            self.audio = PadAudio(self.audio_settings)
        return self.audio

    def _check_audio(self) -> None:
        if sys.platform != "win32":
            return
        want = self.audio_settings()
        if want["haptic"] or want["speaker"]:
            self._audio().kick()

    def audio_status(self) -> str:
        return self.audio.status if self.audio is not None else ""

    def haptic_test(self, kind: str) -> None:
        if sys.platform == "win32":
            self._audio().play_pattern(kind)

    def speaker_test(self, pad_id: str) -> None:
        if sys.platform != "win32":
            return
        self._spk_test_until = time.monotonic() + 1.5
        self.apply(pad_id)  # saída de som no alto-falante enquanto toca
        self._audio().play_chime()
        threading.Timer(1.6, lambda: self.apply(pad_id)).start()

    # -- comandos --------------------------------------------------------------------------
    def output_for(self, pad_id: str) -> gp.DualSenseOutput:
        cfg = self.cfg_for(pad_id)
        out = gp.DualSenseOutput()
        for key, attr in (("spk_vol", "speaker_volume"), ("hp_vol", "headphone_volume"), ("mic_vol", "mic_volume")):
            if cfg.get(key) is not None:
                setattr(out, attr, int(cfg[key]))
        if pad_id in self._mic or "mic_mute" in cfg:
            out.mic_mute = self.mic_muted(pad_id)
        if cfg.get("spk_pc") or time.monotonic() < self._spk_test_until:
            out.audio_path = "speaker"
            if out.speaker_volume is None:
                out.speaker_volume = 70
        elif "spk_pc" in cfg:
            out.audio_path = "headphone"
        light = cfg.get("light", "sync")
        if light == "color":
            out.lightbar = _rgb(cfg.get("color", "#5FE1FF"))
        elif light == "off":
            out.lightbar = (0, 0, 0)
        elif pad_id in self._sync:
            out.lightbar = self._sync[pad_id]
        if cfg.get("players") is not None:
            out.player_leds = int(cfg["players"])
        if cfg.get("mute") is not None:
            out.mute_led = int(cfg["mute"])
        for side in ("l", "r"):
            t = cfg.get(f"t{side}") or {}
            eff = gp.trigger_effect(t.get("preset", "game"), t.get("strength", 5), t.get("start", 3),
                                    t.get("freq", 30))
            key = (pad_id, side)
            if eff is not None:
                self._trig_reset[key] = 4
            elif self._trig_reset.get(key, 0) > 0:
                # "O jogo controla": o efeito que o Syntra mandou fica gravado no gatilho. Limpa algumas vezes
                # (o relatório pode se perder) e só depois deixa o jogo mandar.
                eff = gp.TRIGGER_OFF
                self._trig_reset[key] -= 1
            if eff is not None:
                setattr(out, "left_trigger" if side == "l" else "right_trigger", eff)
        return out

    def apply(self, pad_id: str) -> bool:
        """Manda de novo as configurações (depois de mudar algo na página do controle)."""
        r = self._readers.get(pad_id)
        return bool(r and r.send(force=True))

    def set_sync_color(self, pad_id: str, rgb: tuple[int, int, int]) -> None:
        """Cor vinda dos efeitos do Syntra (motor de efeitos). Só vale com a luz em "seguir efeitos"."""
        rgb = tuple(int(v) for v in rgb)
        if self._sync.get(pad_id) == rgb:
            return
        self._sync[pad_id] = rgb
        if self.cfg_for(pad_id).get("light", "sync") == "sync":
            r = self._readers.get(pad_id)
            if r is not None:
                r.send()

    def vibration(self, pad_id: str) -> tuple[float, float]:
        """Quanto cada motor está vibrando agora (0-1), para a animação da página."""
        l, r, until = self._vib.get(pad_id, (0.0, 0.0, 0.0))
        return (l, r) if time.monotonic() < until else (0.0, 0.0)

    def rumble(self, pad_id: str, left: float = 0.8, right: float = 0.8, seconds: float = 0.6) -> bool:
        pad = self._pads.get(pad_id)
        if pad is None:
            return False
        self._vib[pad_id] = (left, right, time.monotonic() + seconds)
        if pad.family == "xbox":
            slot = int(pad_id.split(":")[1])
            self.xinput.vibrate(slot, left, right)
            threading.Timer(seconds, lambda: self.xinput.vibrate(slot, 0, 0)).start()
            return True
        r = self._readers.get(pad_id)
        if r is None or pad.family != "ps5":
            return False
        out = self.output_for(pad_id)
        out.rumble = (int(left * 255), int(right * 255))
        ok = r.send(out, force=True)

        def stop():
            o = self.output_for(pad_id)
            o.rumble = (0, 0)
            r.send(o, force=True)

        threading.Timer(seconds, stop).start()
        return ok

    # -- barra de luz como dispositivo do Syntra -----------------------------------------------
    def light_devices(self) -> list:
        """Um ``Device`` por DualSense conectado (a barra de luz entra em "Todos os dispositivos")."""
        from .devices.dualsense import DualSenseLight

        out = []
        for pad in self.pads():
            if pad.has_light:
                dev = self._lights.get(pad.id)
                if dev is None:
                    dev = self._lights[pad.id] = DualSenseLight(self, pad.id, pad.name)
                out.append(dev)
        return out

    def light_ids(self) -> frozenset[str]:
        return frozenset(p.id for p in self.pads() if p.has_light)


def _rgb(value: str) -> tuple[int, int, int]:
    v = str(value or "").lstrip("#")
    try:
        return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    except (ValueError, IndexError):
        return 95, 225, 255
