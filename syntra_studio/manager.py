"""Liga configuração, dispositivos (todos do OpenRGB embutido) e motor de efeitos."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from . import memory_light
from .color import BLACK, RGB, calibrate
from .config import Config, DeviceSettings, config_dir
from .devices import Device
from .devices import commander_xt, openrgb
from .effects import EFFECTS_BY_ID, DeviceJob, EffectEngine
from .layers import parse_layers

log = logging.getLogger(__name__)


def mode_options(device: Device) -> list[tuple[str, str]]:
    """(id, nome) de todos os modos disponíveis para o dispositivo."""
    opts = [(f"sw:{e.id}", e.name) for e in EFFECTS_BY_ID.values()]
    opts += [(f"hw:{e.id}", f"{e.name} (do dispositivo)") for e in device.hardware_effects() if e.id != "off"]
    return opts


def _parse_colors(values: list[str]) -> list[RGB]:
    out = []
    for v in values:
        try:
            out.append(RGB.from_hex(v))
        except ValueError:
            pass
    return out


class Manager:
    DETECT_WAIT = 20.0  # segundos esperando a redetecção do OpenRGB antes de listar
    def __init__(self, config: Config | None = None, config_path: Path | None = None, openrgb_backend=None) -> None:
        self.config_path = config_path
        self.config = config or Config.load(config_path)
        self.devices: list[Device] = []
        self.engine = EffectEngine()
        from .canvas import Canvas

        self.canvas = Canvas(self.config.canvas)
        self.engine.canvas = self.canvas
        self.errors: list[str] = []
        # Núcleo do OpenRGB embutido (ou um substituto nos testes/demo)
        self.openrgb = openrgb_backend
        self.openrgb_error = ""
        self._seen_version = -1
        self.corsair_off = False    # o núcleo abriu com os detectores Corsair desligados (Corsair pelo iCUE)

        def on_error(device: Device, exc: Exception) -> None:
            self.errors.append(f"{device.name}: {exc}")

        self.engine.on_error = on_error

    # -- detecção ----------------------------------------------------------
    @property
    def openrgb_status(self) -> str:
        if not self.config.openrgb_enabled:
            return "desativado"
        if self.openrgb is None or not self.openrgb.connected:
            return "indisponível"
        if self.openrgb.is_detecting():
            return f"procurando… {self.openrgb.detection_percent()}%"
        return f"{len(self.devices)} dispositivo(s)"

    def openrgb_list_changed(self) -> bool:
        """True quando o OpenRGB terminou uma detecção ainda não refletida na lista."""
        b = self.openrgb
        if b is None or not b.connected or not self.config.openrgb_enabled:
            return False
        return not b.is_detecting() and b.list_version() != self._seen_version

    def _release(self) -> None:
        for d in self.devices:
            self.engine.set_job(d, None)
            d.close()
        self.devices = []

    def _ensure_openrgb(self) -> None:
        """Liga o núcleo do OpenRGB na primeira vez (uma vez por processo)."""
        if not self.config.openrgb_enabled:
            return
        if self.openrgb is None:
            lib = openrgb.find_library()
            if lib is None:
                self.openrgb_error = "módulo de detecção não encontrado"
                log.warning("OpenRGB embutido indisponível: %s", self.openrgb_error)
                return
            try:
                self.openrgb = openrgb.EmbeddedOpenRGB(lib, config_dir() / "openrgb")
            except Exception as exc:
                self.openrgb_error = str(exc)
                log.warning("OpenRGB embutido indisponível: %s", exc)
                return
        if not self.openrgb.connected:
            config_path = getattr(self.openrgb, "config_dir", None)
            if config_path is not None:
                # Todos os detectores ligados (versões antigas desligavam Razer e Nollie)
                use_icue = bool(getattr(self.config, "icue_enabled", False))
                if use_icue:
                    from .devices import icue

                    use_icue = icue.installed()   # iCUE desinstalado: o Syntra volta a procurar a Corsair sozinho
                # o núcleo lê isto uma vez por abertura do app
                self.corsair_off = use_icue
                openrgb.write_openrgb_settings(Path(config_path), [], corsair_off=use_icue)
            self.openrgb.start()
            self.openrgb_error = ""

    def scan(self, rescan: bool = False) -> list[Device]:
        """Detecta tudo de novo. Todos os dispositivos vêm do OpenRGB embutido."""
        self._release()
        ctrls: list[openrgb.ORGBController] = []
        self._ensure_openrgb()
        b = self.openrgb if self.config.openrgb_enabled else None
        if b is not None and b.connected:
            if rescan:
                b.rescan()
            # espera a detecção do núcleo terminar (estamos numa thread de fundo): antes a lista voltava vazia e
            # a interface ficava ~2 s sem nenhum dispositivo até a próxima atualização
            t0 = time.monotonic()
            while rescan and b.is_detecting() and time.monotonic() - t0 < self.DETECT_WAIT:
                time.sleep(0.1)
            self._seen_version = b.list_version()
            try:
                ctrls = b.controllers()
            except Exception as exc:
                log.warning("falha ao listar dispositivos do OpenRGB: %s", exc)
            if ctrls:
                log.info("OpenRGB: %s", [c.name for c in ctrls])
        self.devices = self.build_devices(ctrls)
        self.corsair_conflict = False
        log.info("Corsair: opção do iCUE %s; busca direta pelo Syntra %s",
                 "ligada" if getattr(self.config, "icue_enabled", False) else "desligada",
                 "desligada" if self.corsair_off else "ligada")
        kb = self._find_ucal()  # Ucal Pro: sempre procurado no USB
        if kb is not None:
            self.devices.append(kb)
        pads = getattr(self, "gamepads", None)
        if pads is not None:
            lights = pads.light_devices()
            if lights:
                # o Syntra fala direto com o DualSense (USB e Bluetooth): tira a cópia USB do OpenRGB
                self.devices = [d for d in self.devices if "dualsense" not in d.name.lower()] + lights
        if getattr(self.config, "icue_enabled", False):
            from .devices import icue

            corsair = icue.scan()
            # o núcleo já abriu algum Corsair nesta sessão (antes do iCUE ligado): só reabrindo o app ele solta
            self.corsair_conflict = any("corsair" in c.name.lower() for c in ctrls)
            for d in corsair:
                if hasattr(d, "set_order"):
                    d.set_order(self.config.zone_order.get(d.id))
            if corsair:
                # o iCUE é quem fala com os aparelhos Corsair: tira as cópias que o OpenRGB achou
                self.devices = [d for d in self.devices if "corsair" not in d.name.lower()] + corsair
                log.info("iCUE: %s", [f"{d.name} ({sum(z.led_count for z in d.zones)} LEDs)" for d in corsair])
        return self.devices

    def _find_ucal(self) -> Device | None:
        from .devices import ucal

        kb = ucal.detect(self.config.ucal_map)  # mesmo objeto de mapa: a calibração salva direto
        if kb is not None:
            kb.mapping = self.config.ucal_map
        return kb

    def add_ucal(self) -> Device | None:
        """Procura só o Ucal Pro e o põe na lista, sem varrer o resto (teclado ligado com o app já aberto).

        Devolve o aparelho novo, ou ``None`` se ele já estava na lista ou não foi encontrado. Roda no worker de
        hardware; a lista é trocada por inteiro para quem estiver lendo a antiga."""
        if any(getattr(d, "kind", "") == "ucal" for d in self.devices):
            return None
        kb = self._find_ucal()
        if kb is not None:
            self.devices = [*self.devices, kb]
        return kb

    def _saved_zones(self, dev: openrgb.OpenRGBDevice) -> list[int] | None:
        saved = self.config.zone_sizes.get(dev.id)
        if saved is None and dev.ctrl.serial:
            # versões antigas (driver próprio da Nollie) guardavam como "nollie:<serial>"
            old = self.config.zone_sizes.pop(f"nollie:{dev.ctrl.serial}", None)
            if old is not None:
                log.info("%s: LEDs por porta trazidos da configuração antiga", dev.name)
                self.config.zone_sizes[dev.id] = saved = old
        return saved

    def build_devices(self, ctrls: list[openrgb.ORGBController]) -> list[Device]:
        result: list[Device] = []
        for ctrl in ctrls:
            dev = openrgb.OpenRGBDevice(self.openrgb, ctrl)
            saved = self._saved_zones(dev)
            if commander_xt.is_xt(ctrl.name):
                saved = commander_xt.sizes(saved, len(ctrl.zones),
                                           self.config.xt_ports >= commander_xt.PORTS_VERSION)
                self.config.zone_sizes[dev.id] = list(saved)
                self.config.xt_ports = commander_xt.PORTS_VERSION
            if saved and dev.resizable_zones():
                try:
                    dev.resize_zones({i: n for i, n in enumerate(saved) if i < len(ctrl.zones)})
                except Exception as exc:
                    log.warning("não foi possível restaurar zonas de %s: %s", dev.name, exc)
            # diagnóstico: saídas e quantos LEDs cada uma tem (0 LEDs = a cor não vai a lugar nenhum)
            log.info("%s: %s", dev.name, ", ".join(f"{z.name}={z.led_count}" for z in dev.zones) or "sem zonas")
            result.append(dev)
        result = self._group_ram(result)
        for dev in result:  # ordem das saídas escolhida pela pessoa (pentes, fans, saídas da placa)
            dev.set_order(self.config.zone_order.get(dev.id))
        return result

    @staticmethod
    def _group_ram(devices: list[Device]) -> list[Device]:
        """Os pentes de memória viram um dispositivo só (cada pente é uma saída com efeito próprio)."""
        sticks = [d for d in devices if isinstance(d, openrgb.OpenRGBDevice) and d.ctrl.type == 1]
        if len(sticks) < 2:
            return devices
        from .devices.ram_group import RamGroup

        group = RamGroup(sticks)
        log.info("memórias: %s juntas em um dispositivo", [s.name for s in sticks])
        # diagnóstico: o OpenRGB não diz em que slot cada pente está; estes campos servem para estudar o casamento
        # com a lista do Windows (Ajustes > Dispositivos > Hardware do PC)
        for s in sticks:
            log.info("  pente %s: local=%r serial=%r", s.name, getattr(s.ctrl, "location", ""), getattr(s.ctrl, "serial", ""))
        first = next(i for i, d in enumerate(devices) if d is sticks[0])
        rest = [d for d in devices if all(d is not s for s in sticks)]
        return rest[:first] + [group] + rest[first:]

    # -- aplicação ---------------------------------------------------------
    def settings(self, device: Device) -> DeviceSettings:
        return self.config.settings_for(device.id)

    def set_calibration(self, device: Device, gains: list[float]) -> None:
        """Guarda e passa a usar a correção de cor deste aparelho (1, 1, 1 = sem correção)."""
        if all(g >= 0.999 for g in gains):
            self.config.calibration.pop(device.id, None)
        else:
            self.config.calibration[device.id] = [round(float(g), 3) for g in gains]
        device.calibration = self.config.calibration.get(device.id)
        self.engine.refresh()

    def set_test_color(self, color: RGB | None) -> None:
        """A mesma cor em todos os aparelhos (cada um com a sua correção); ``None`` volta ao efeito."""
        if color == self.engine.test_color:
            return
        self.engine.test_color = color
        self.engine.refresh()

    def apply(self, device: Device) -> None:
        device.calibration = self.config.calibration.get(device.id)
        # O Ucal Pro grava cada transação na memória interna. A aplicação de perfis,
        # a inicialização e as mudanças do editor não devem escrever no controlador:
        # a pessoa confirma a gravação pelo botão próprio da página do teclado.
        if getattr(device, "kind", "") == "ucal":
            # a exceção é o modo ao vivo, que a pessoa liga na página do teclado: cores na hora, sem gravar
            if self.config.ucal_live:
                device.start_live()
            else:
                device.stop_live()
            if not device.live:
                self.engine.set_job(device, None)
                return
        s = self.settings(device)
        if getattr(s, "released", False):
            # liberado: nada é enviado, o software do fabricante assume
            self.engine.set_job(device, None)
            return
        colors = _parse_colors(s.colors)
        kind, _, effect = s.mode.partition(":")
        if kind == "hw":
            hw = {e.id: e for e in device.hardware_effects()}
            if effect in hw:
                self.engine.set_job(device, None)
                device.apply_hardware_effect(effect, calibrate(colors[: hw[effect].colors], device.calibration), speed=round(s.speed * 2) or 1, direction=s.direction)
                device.set_brightness(s.brightness)
                return
            # modo de outro dispositivo (ex.: sincronizado): cai para um efeito em software
            effect = "rainbow"
        if not effect:  # configurações antigas: "static" sem o prefixo "sw:"
            effect = kind
        if effect not in EFFECTS_BY_ID:
            effect = "static"
        device.on_software_mode()
        # Brilho por hardware quando existir; senão escala as cores em software
        hw_brightness = device.set_brightness(s.brightness)
        job = DeviceJob(
            effect=effect,
            colors=colors,
            speed=s.speed,
            brightness=1.0 if hw_brightness else s.brightness,
            custom=_parse_colors(s.custom),
            layers=parse_layers(s.layers) if any(z.matrix for z in device.zones) else [],
        )
        # saídas com efeito próprio (só efeitos do app; modos do dispositivo valem para o dispositivo todo)
        for key, z in (s.zones or {}).items():
            try:
                zi = int(key)
            except ValueError:
                continue
            if not 0 <= zi < len(device.zones):
                continue
            zkind, _, zeff = str(z.get("mode", "sw:static")).partition(":")
            zeff = zeff or zkind
            if zeff not in EFFECTS_BY_ID:
                zeff = "static"
            job.zones[zi] = DeviceJob(
                effect=zeff,
                colors=_parse_colors(z.get("colors") or s.colors),
                speed=float(z.get("speed", s.speed)),
                brightness=float(z.get("brightness", s.brightness)),
            )
        self.engine.set_job(device, job)

    def store_memory(self, device: Device, choice: str) -> None:
        """Grava na memória do aparelho a luz que acende ao ligar o PC (só pelo botão) e volta ao efeito de agora.

        ``choice``: id de ``memory_effects`` ou "off". Cores, velocidade e brilho são os escolhidos na página."""
        s = self.settings(device)
        colors = _parse_colors(s.colors) or [RGB(255, 255, 255)]
        own = {}
        for key, z in (s.zones or {}).items():
            if key.isdigit() and str(z.get("mode", "sw:static")) in ("sw:static", "static"):
                own.update({int(key): c for c in _parse_colors(z.get("colors"))[:1]})
        if choice == "off":
            choice, colors, own = memory_light.solid(device.memory_effects()), [BLACK, BLACK], {}
        gains = device.calibration
        own = {k: calibrate([c], gains)[0] for k, c in own.items()}
        self.engine.set_job(device, None)
        try:
            device.store_memory(choice, calibrate(colors, gains), speed=round(s.speed * 2) or 1, direction=s.direction,
                                brightness=s.brightness, zone_colors=own)
            log.info("memória do aparelho: %s gravou %s", device.name, choice)
        finally:
            self.apply(device)

    def identify(self, device: Device, zone: int | None = None, seconds: float = 3.0) -> None:
        """Pisca o dispositivo (ou uma zona) em branco; depois reaplica o que estava."""
        def restore() -> None:
            if any(d is device for d in self.devices):  # uma nova busca pode ter trocado o aparelho
                self.apply(device)

        self.engine.blink(device, zone, seconds, on_done=restore)
        self.engine.start()

    def apply_all(self) -> None:
        for d in self.devices:
            try:
                self.apply(d)
            except Exception as exc:
                log.warning("falha ao aplicar em %s: %s", d.name, exc)
                self.errors.append(f"{d.name}: {exc}")

    def resize_zones(self, device: Device, sizes: dict[int, int]) -> None:
        self.engine.set_job(device, None)
        if commander_xt.is_xt(device.name):
            sizes = {i: n if i == 0 else commander_xt.port_size(n) for i, n in sizes.items()}
        device.resize_zones(sizes)
        if isinstance(device, openrgb.OpenRGBDevice):
            self.config.zone_sizes[device.id] = [z.leds_count for z in device.ctrl.zones]
        else:
            self.config.zone_sizes[device.id] = [z.led_count for z in device.zones]
        self.apply(device)

    def restore_zones(self, device: Device, saved: list[int]) -> None:
        """Volta aos LEDs guardados por saída (``zone_sizes`` segue a ordem do aparelho, não a da tela)."""
        order = getattr(device, "order", None) or list(range(len(saved)))
        movable = {zi for zi, _lo, _hi in device.resizable_zones()}
        self.resize_zones(device, {pos: saved[k] for pos, k in enumerate(order) if pos in movable and k < len(saved)})

    def move_zone(self, device: Device, i: int, j: int) -> None:
        """Troca a ordem de duas saídas (pentes, fans) e salva."""
        self.engine.set_job(device, None)
        self.config.zone_order[device.id] = device.move_zone(i, j)
        self.apply(device)

    def suspend(self) -> None:
        """O PC vai suspender: apaga tudo (memória RAM e placa-mãe continuam alimentadas e ficariam acesas)."""
        self.engine.pause()
        for d in self.devices:
            # Ucal Pro grava na memória a cada envio; liberado = o software do fabricante cuida
            if getattr(d, "kind", "") == "ucal" or d.static_only or getattr(self.settings(d), "released", False):
                continue
            try:
                d.on_software_mode()
                d.set_frame({zi: [BLACK] * z.led_count for zi, z in enumerate(d.zones)})
            except Exception as exc:
                log.warning("falha ao apagar %s para suspender: %s", d.name, exc)

    def resume(self) -> None:
        for d in self.devices:  # o aparelho pode ter voltado ao efeito próprio: manda modo e cores de novo
            d.invalidate()
        self.engine.resume()
        self.apply_all()

    def reapply(self) -> None:
        """Segunda tentativa depois de acordar (USB e SMBus podem demorar)."""
        for d in self.devices:
            d.invalidate()
        self.apply_all()

    def save(self) -> None:
        self.config.save(self.config_path)

    def start(self) -> None:
        self.engine.start()

    def shutdown(self) -> None:
        self.engine.stop()
        self._release()
        if getattr(self.config, "icue_enabled", False):
            from .devices import icue

            icue.shutdown()
        if self.openrgb is not None:
            self.openrgb.shutdown()
