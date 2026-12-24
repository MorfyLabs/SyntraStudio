"""Configuração persistente (JSON na pasta de configuração do usuário)."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    new, old = base / "syntra-studio", base / "prisma-rgb"
    if not new.exists() and old.is_dir():  # versões até a 0.5.4 usavam o nome antigo: leva tudo junto
        try:
            old.rename(new)
        except OSError:
            import shutil

            shutil.copytree(old, new, dirs_exist_ok=True, ignore_dangling_symlinks=True)
    return new


log = logging.getLogger(__name__)


# ------------------------------------------------------------------- arquivos JSON (config, perfis, estado)
_write_lock = threading.RLock()  # duas threads salvando ao mesmo tempo davam PermissionError no .tmp
_protected: set[str] = set()     # existem mas não deu para ler nem copiar: não podem ser sobrescritos


def backup_bad(path: Path) -> bool:
    """Copia um arquivo estragado (sem apagar cópias anteriores) antes de o app seguir com o padrão."""
    try:
        content = path.read_bytes()
        if any(old.read_bytes() == content for old in path.parent.glob(f"{path.stem}.corrompido-*{path.suffix}")):
            return True  # o mesmo arquivo estragado já foi guardado numa abertura anterior
    except OSError as exc:
        log.warning("não copiou %s: %s", path, exc)
        return False
    base = f"{path.stem}.corrompido-{time.strftime('%Y%m%d-%H%M%S')}"
    target, n = path.with_name(base + path.suffix), 1
    while target.exists():
        n += 1
        target = path.with_name(f"{base}-{n}{path.suffix}")
    try:
        target.write_bytes(content)
    except OSError as exc:
        log.warning("não copiou %s: %s", path, exc)
        return False
    log.warning("%s com formato inválido: cópia guardada em %s", path.name, target.name)
    return True


def read_json(path: Path, expect: type = dict):
    """Conteúdo do arquivo, ou ``None`` se não existe ou está estragado (aí fica uma cópia)."""
    for attempt in range(3):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            break
        except FileNotFoundError:
            return None
        except ValueError as exc:
            log.warning("não foi possível ler %s: %s", path, exc)
            backup_bad(path)
            return None
        except OSError as exc:  # antivírus ou outro programa segurando o arquivo
            if attempt < 2:
                time.sleep(0.1)
                continue
            log.warning("não foi possível ler %s: %s", path, exc)
            if not backup_bad(path):
                _protected.add(str(path))
            return None
    if not isinstance(data, expect):
        backup_bad(path)
        return None
    return data


def write_json(path: Path, data, ensure_ascii: bool = True) -> None:
    """Grava inteiro ou nada: arquivo temporário, ``fsync`` e troca."""
    with _write_lock:
        if str(path) in _protected:
            log.warning("%s não foi salvo: não deu para ler o que está no disco", path.name)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=ensure_ascii))
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # o Windows recusa enquanto alguém está lendo o destino
                if attempt == 4:
                    raise
                time.sleep(0.05)


@dataclass
class DeviceSettings:
    mode: str = "static"           # id do efeito (software "sw:*" ou hardware "hw:*")
    colors: list[str] = field(default_factory=lambda: ["#00ffcc", "#ff00aa"])
    speed: float = 1.0
    brightness: float = 1.0
    direction: int = 1
    custom: list[str] = field(default_factory=list)  # cores por LED (modo "pintar")
    # Redragon Ucal: as 7 cores do efeito nativo (como no software do fabricante) e qual delas usar (7 = multicolor)
    palette: list[str] = field(default_factory=list)
    color_slot: int = 0
    # Saídas com efeito próprio: índice da zona -> {"mode", "colors", "speed", "brightness"}.
    # Zonas fora daqui seguem o efeito do dispositivo.
    zones: dict[str, dict] = field(default_factory=dict)
    # True: o Syntra Studio para de enviar cores; o dispositivo fica com o software do fabricante
    released: bool = False
    # Camadas por cima do efeito (teclado): [{"type": "reactive"|"ripple", "color": "#fff", "duration": 0.6}]
    layers: list[dict] = field(default_factory=list)


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _strings(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


_FIELD_CHECKS = {
    "mode": lambda v: isinstance(v, str), "colors": _strings, "speed": _number, "brightness": _number,
    "direction": lambda v: isinstance(v, int), "custom": _strings, "palette": _strings,
    "color_slot": lambda v: isinstance(v, int), "zones": lambda v: isinstance(v, dict),
    "released": lambda v: isinstance(v, (bool, int)),
    "layers": lambda v: isinstance(v, list) and all(isinstance(x, dict) for x in v),
}


def settings_from(d) -> tuple[DeviceSettings, bool]:
    """``DeviceSettings`` a partir do JSON; o segundo valor é falso se algo de formato errado foi descartado."""
    if not isinstance(d, dict):
        return DeviceSettings(), False
    ok, out = True, {}
    for key, value in d.items():
        check = _FIELD_CHECKS.get(key)
        if check is None:
            continue
        if check(value):
            out[key] = value
        else:
            ok = False
    if "zones" in out:
        zones = {}
        for key, zone in out["zones"].items():
            if not isinstance(zone, dict):
                ok = False
                continue
            zones[key] = {k: v for k, v in zone.items() if k not in _FIELD_CHECKS or _FIELD_CHECKS[k](v)}
            ok = ok and len(zones[key]) == len(zone)
        out["zones"] = zones
    return DeviceSettings(**out), ok


@dataclass
class Config:
    sync_all: bool = False
    check_updates: bool = True
    skipped_version: str = ""
    # LEDs por zona/porta de dispositivos configuráveis (portas da Nollie, headers ARGB)
    zone_sizes: dict[str, list[int]] = field(default_factory=dict)
    xt_ports: int = 0       # versão das portas da Commander Core XT em zone_sizes (commander_xt.PORTS_VERSION)
    # OpenRGB embutido: reconhece os dispositivos que o OpenRGB suporta
    openrgb_enabled: bool = True
    devices: dict[str, DeviceSettings] = field(default_factory=dict)
    global_settings: DeviceSettings = field(default_factory=DeviceSettings)
    # Fans: {"failsafe_temp": 85, "controls": {id do controle: {"mode", "fixed", "curve", "source", "name", "floor"}}}
    fans: dict = field(default_factory=dict)
    # Fontes selecionadas para os indicadores físicos do display Isengard.
    isengard: dict = field(default_factory=dict)
    # ROUND5: configurações locais do display, biblioteca de mídia e sensores.
    round5: dict = field(default_factory=dict)
    # Canvas: {"source": "wave|plasma|spin|ripple|media|screen|game", "media": arquivo, "layout": {dispositivo: {zona: retângulo}}}
    canvas: dict = field(default_factory=dict)
    # Jogos: {"enabled": {id do jogo: bool}, "profiles": {id do jogo: id do perfil}}
    games: dict = field(default_factory=dict)
    # Overlay de desempenho: {"enabled", "position", "scale", "background", "opacity", "items", "hotkey"}
    overlay: dict = field(default_factory=dict)
    # Aparelhos Corsair pelo iCUE SDK (o iCUE fica aberto e é quem fala com eles)
    icue_enabled: bool = False
    # Ordem das saídas trocada pela pessoa (ex.: pentes de memória): {dispositivo: [índices originais]}
    zone_order: dict[str, list[int]] = field(default_factory=dict)
    # Redragon Ucal Pro direto por USB (experimental) e o mapa tecla -> slot HID calibrado pela pessoa
    ucal_enabled: bool = False
    ucal_live: bool = False     # modo ao vivo (RGB na hora, sem gravar); só vale com o Syntra aberto
    ucal_map: dict[str, int] = field(default_factory=dict)
    # Calibração de cor de cada aparelho: {dispositivo: [vermelho, verde, azul]} de 0 a 1. É do hardware, não do
    # efeito: perfis, "Todos" e "Restaurar padrões" não mexem
    calibration: dict[str, list[float]] = field(default_factory=dict)
    # Teclado genérico: {"macros": [{"id", "name", "combo", "kind", "value", "delay_ms", "enabled"}],
    # "autoclick": {"enabled", "combo", "interval_ms", "button"}} (ver ``keyboard_model``)
    keyboard: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or config_dir() / "config.json"
        raw = read_json(path)
        if raw is None:
            return cls()
        bad: list[str] = []

        def section(key: str) -> dict:
            value = raw.get(key)
            if isinstance(value, dict):
                return value
            if value is not None:
                bad.append(key)
            return {}

        def entries(key: str, convert) -> dict:
            out = {}
            for k, v in section(key).items():
                try:
                    out[str(k)] = convert(v)
                except (TypeError, ValueError):
                    bad.append(key)
            return out

        def int_list(v) -> list[int]:
            if not isinstance(v, list):
                raise TypeError
            return [int(x) for x in v]

        def number(v) -> int:
            if not isinstance(v, int):
                raise TypeError
            return v

        def gains(v) -> list[float]:
            if not (isinstance(v, list) and len(v) == 3 and all(_number(x) for x in v)):
                raise TypeError
            return [max(0.0, min(1.0, float(x))) for x in v]

        def device(v) -> DeviceSettings:
            settings, ok = settings_from(v)
            if not ok:
                bad.append("devices")
            return settings

        global_settings, ok = settings_from(raw.get("global_settings", {}))
        if not ok:
            bad.append("global_settings")
        config = cls(
            sync_all=bool(raw.get("sync_all", False)),
            check_updates=bool(raw.get("check_updates", True)),
            skipped_version=str(raw.get("skipped_version", "")),
            zone_sizes={**entries("nollie_led_counts", int_list), **entries("zone_sizes", int_list)},
            xt_ports=1 if raw.get("xt_ports") == 1 else 0,
            openrgb_enabled=bool(raw.get("openrgb_enabled", True)),
            devices=entries("devices", device),
            global_settings=global_settings,
            fans=section("fans"),
            isengard=section("isengard"),
            round5=section("round5"),
            canvas=section("canvas"),
            games=section("games"),
            overlay=section("overlay"),
            keyboard=section("keyboard"),
            icue_enabled=bool(raw.get("icue_enabled", False)),
            zone_order=entries("zone_order", int_list),
            ucal_enabled=bool(raw.get("ucal_enabled", False)),
            ucal_live=bool(raw.get("ucal_live", False)),
            ucal_map=entries("ucal_map", number),
            calibration=entries("calibration", gains),
        )
        if bad:
            log.warning("config.json: partes inválidas descartadas (%s)", ", ".join(sorted(set(bad))))
            backup_bad(path)
        return config

    def save(self, path: Path | None = None) -> None:
        with _write_lock:
            write_json(path or config_dir() / "config.json", asdict(self))

    def settings_for(self, device_id: str) -> DeviceSettings:
        if self.sync_all:
            return self.global_settings
        return self.devices.setdefault(device_id, DeviceSettings())
