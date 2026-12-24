"""Armazenamento da interface: preferências visuais e perfis do Syntra Studio.

Fica separado da tela (testável sem Qt) e da configuração dos dispositivos
(``config.json``, que continua sendo do ``Manager``). Arquivos em
``%APPDATA%\\syntra-studio``: ``ui.json`` e ``profiles.json``.
"""

from __future__ import annotations

import copy
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import DeviceSettings, backup_bad, config_dir, read_json, settings_from, write_json

log = logging.getLogger(__name__)

THEMES = ("syntra", "black", "light")  # "black" é o Dark
MAX_RECENT = 8


def _is_off(mode: str | None) -> bool:
    return mode in ("sw:off", "off")


def _write_json(path: Path, data) -> None:
    write_json(path, data, ensure_ascii=False)


def _hex(value) -> str | None:
    s = str(value).strip().lower()
    if not s.startswith("#"):
        s = "#" + s
    if len(s) == 7 and all(ch in "0123456789abcdef" for ch in s[1:]):
        return s
    return None


# ---------------------------------------------------------------- preferências
@dataclass
class UiPrefs:
    theme: str = "syntra"              # "syntra", "black" ou "light"
    reduce_motion: bool | None = None  # None = seguir o Windows
    recent_colors: list[str] = field(default_factory=list)
    # Personalização: id do dispositivo -> {"name", "icon", "zones": {"0": {"name", "kind"}}}
    devices: dict[str, dict] = field(default_factory=dict)
    # Dispositivos que ficam de fora do controle "Todos os dispositivos"
    all_excluded: list[str] = field(default_factory=list)
    # Perfil em uso (lembrado entre sessões) e se as luzes foram mexidas depois de aplicá-lo
    active_profile: str = ""
    profile_dirty: bool = False
    # Otimização (modo jogo): ver ``optimizer.DEFAULTS``
    optimizer: dict = field(default_factory=dict)
    # Syntra Mobile: a ponte na rede local só liga se a pessoa pedir
    mobile: bool = False
    # Aviso de bateria fraca (%); 0 = sem aviso
    battery_low: int = 20
    # Luzes apagadas pelo botão (Todos ou um aparelho) e o que cada aparelho mostrava antes:
    # {id: {"mode", "zones"}}. Em disco, para "Acender" devolver tudo mesmo depois de reabrir o app
    lights_off: bool = False
    lights_before: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> "UiPrefs":
        path = path or config_dir() / "ui.json"
        raw = read_json(path) or {}
        wrong = [k for k, kind in (("recent_colors", list), ("all_excluded", list), ("devices", dict),
                                   ("optimizer", dict), ("lights_before", dict)) if raw.get(k) is not None and not isinstance(raw[k], kind)]
        if wrong:
            backup_bad(path)
            raw = {k: v for k, v in raw.items() if k not in wrong}
        theme = raw.get("theme", "syntra")
        rm = raw.get("reduce_motion")
        recent = [c for c in (_hex(v) for v in raw.get("recent_colors", []) or []) if c]
        devices = raw.get("devices") if isinstance(raw.get("devices"), dict) else {}
        return cls(
            theme=theme if theme in THEMES else "syntra",  # "system"/"dark" antigos
            reduce_motion=rm if isinstance(rm, bool) else None,
            recent_colors=recent[:MAX_RECENT],
            devices={str(k): v for k, v in devices.items() if isinstance(v, dict)},
            all_excluded=[str(x) for x in raw.get("all_excluded", []) or []],
            optimizer=raw.get("optimizer") if isinstance(raw.get("optimizer"), dict) else {},
            active_profile=str(raw.get("active_profile") or ""),
            profile_dirty=bool(raw.get("profile_dirty", False)),
            mobile=raw.get("mobile") is True,
            battery_low=low if (low := raw.get("battery_low")) in (0, 10, 15, 20, 30) else 20,
            lights_off=raw.get("lights_off") is True,
            lights_before={str(k): v for k, v in (raw.get("lights_before") or {}).items() if isinstance(v, dict)},
        )

    # -- personalização de dispositivos e saídas ---------------------------------
    def _dev(self, dev_id: str) -> dict:
        return self.devices.setdefault(dev_id, {})

    def device_name(self, dev_id: str, default: str) -> str:
        return str(self.devices.get(dev_id, {}).get("name") or default)

    def device_icon(self, dev_id: str, default: str) -> str:
        return str(self.devices.get(dev_id, {}).get("icon") or default)

    def set_device(self, dev_id: str, **values) -> None:
        d = self._dev(dev_id)
        for k, v in values.items():
            if v in (None, ""):
                d.pop(k, None)
            else:
                d[k] = v

    def zone_meta(self, dev_id: str, zone_idx: int) -> dict:
        return dict(self.devices.get(dev_id, {}).get("zones", {}).get(str(zone_idx), {}))

    def set_zone(self, dev_id: str, zone_idx: int, **values) -> None:
        z = self._dev(dev_id).setdefault("zones", {}).setdefault(str(zone_idx), {})
        for k, v in values.items():
            if v in (None, ""):
                z.pop(k, None)
            else:
                z[k] = v

    def swap_zones(self, dev_id: str, i: int, j: int) -> None:
        zones = self.devices.get(dev_id, {}).get("zones", {})
        a, b = zones.pop(str(i), None), zones.pop(str(j), None)
        if a:
            zones[str(j)] = a
        if b:
            zones[str(i)] = b

    def save(self, path: Path | None = None) -> None:
        _write_json(path or config_dir() / "ui.json", asdict(self))

    # -- apagar e acender --------------------------------------------------------
    def put_out(self, dev_id: str, settings) -> None:
        """Apaga nos ajustes o aparelho inteiro, inclusive as saídas com efeito próprio, guardando o que havia."""
        off = _is_off(settings.mode)
        if off and not settings.zones:
            return  # já apagado: o que está guardado continua valendo
        before = self.lights_before.get(dev_id, {})
        self.lights_before[dev_id] = {
            "mode": (before.get("mode") if off else None) or settings.mode,
            "zones": {**self._saved_zones(before), **copy.deepcopy(settings.zones)}}
        settings.mode, settings.zones = "sw:off", {}

    def light_up(self, dev_id: str, settings) -> None:
        """Devolve o que ``put_out`` guardou. Efeito escolhido enquanto estava apagado vale mais que o guardado."""
        before = self.lights_before.pop(dev_id, {})
        mode = before.get("mode")
        if _is_off(settings.mode):
            settings.mode = mode if isinstance(mode, str) and mode else "sw:static"
        settings.zones = {**self._saved_zones(before), **settings.zones}

    @staticmethod
    def _saved_zones(before: dict) -> dict[str, dict]:
        zones = before.get("zones")
        return {str(k): dict(z) for k, z in zones.items() if isinstance(z, dict)} if isinstance(zones, dict) else {}

    def add_recent(self, color: str) -> None:
        c = _hex(color)
        if not c:
            return
        self.recent_colors = [c] + [x for x in self.recent_colors if x != c]
        del self.recent_colors[MAX_RECENT:]


# ---------------------------------------------------------------------- perfis
@dataclass
class SavedDevice:
    name: str
    type_name: str
    settings: dict
    zones: list[int] | None = None  # LEDs por zona configurável (Nollie, headers ARGB)


@dataclass
class Profile:
    id: str
    name: str
    created: float
    updated: float
    sync_all: bool
    global_settings: dict
    devices: dict[str, SavedDevice]
    fans: dict = field(default_factory=dict)  # modos/curvas das fans (vazio = perfil antigo, não mexe)

    def colors(self) -> list[str]:
        """Cores principais guardadas, para a miniatura do perfil."""
        out: list[str] = []
        sources = [self.global_settings] if self.sync_all else [d.settings for d in self.devices.values()]
        for s in sources:
            mode = str(s.get("mode", ""))
            if mode.endswith(":off"):
                continue
            for c in (s.get("colors") or [])[:2]:
                h = _hex(c)
                if h and h not in out:
                    out.append(h)
        return out[:6]


@dataclass
class ApplyReport:
    applied: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)


def _settings_dict(s: DeviceSettings) -> dict:
    return asdict(s)


def _settings_from(d: dict) -> DeviceSettings:
    return settings_from(d or {})[0]


def _current_zones(manager, device) -> list[int] | None:
    if not device.resizable_zones():
        return None
    saved = manager.config.zone_sizes.get(device.id)
    if saved:
        return list(saved)
    ctrl = getattr(device, "ctrl", None)
    if ctrl is not None:
        return [z.leds_count for z in ctrl.zones]
    return [z.led_count for z in device.zones]


class ProfileStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "profiles.json"
        self.profiles: list[Profile] = []
        self.load()

    # -- persistência --------------------------------------------------------
    def load(self) -> None:
        raw = read_json(self.path)
        items = raw.get("profiles", []) if raw is not None else []
        bad = not isinstance(items, list)
        if bad:
            items = []
        self.profiles = []
        def clean(raw) -> dict:
            nonlocal bad
            data = dict(raw)
            settings, ok = settings_from(data)
            if ok:
                return data
            bad = True
            return _settings_dict(settings)  # o que veio com formato errado não fica no perfil

        for p in items:
            try:
                devices = {
                    k: SavedDevice(str(v.get("name", k)), str(v.get("type_name", "")), clean(v.get("settings", {})),
                                   [int(x) for x in v["zones"]] if v.get("zones") is not None else None)
                    for k, v in (p.get("devices") or {}).items()
                }
                self.profiles.append(Profile(
                    id=str(p["id"]), name=str(p["name"]), created=float(p.get("created", 0)),
                    updated=float(p.get("updated", p.get("created", 0))), sync_all=bool(p.get("sync_all", False)),
                    global_settings=clean(p.get("global_settings", {})), devices=devices,
                    fans=dict(p.get("fans") or {}),
                ))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                log.warning("perfil ignorado (formato inválido): %s", exc)
                bad = True
        if bad:  # o próximo salvamento apagaria o que foi ignorado
            backup_bad(self.path)

    def save(self) -> None:
        _write_json(self.path, {"version": 1, "profiles": [asdict(p) for p in self.profiles]})

    # -- operações -----------------------------------------------------------
    def get(self, profile_id: str) -> Profile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)

    def unique_name(self, base: str) -> str:
        names = {p.name.casefold() for p in self.profiles}
        if base.casefold() not in names:
            return base
        n = 2
        while f"{base} ({n})".casefold() in names:
            n += 1
        return f"{base} ({n})"

    @staticmethod
    def snapshot(manager) -> tuple[bool, dict, dict[str, SavedDevice]]:
        cfg = manager.config
        devices = {}
        for d in manager.devices:
            s = cfg.devices.get(d.id) or DeviceSettings()
            devices[d.id] = SavedDevice(d.name, d.type_name, _settings_dict(s), _current_zones(manager, d))
        return cfg.sync_all, _settings_dict(cfg.global_settings), devices

    def create(self, name: str, manager) -> Profile:
        sync, glob, devices = self.snapshot(manager)
        now = time.time()
        p = Profile(uuid.uuid4().hex[:12], self.unique_name(name.strip() or "Perfil"), now, now, sync, glob, devices,
                    copy.deepcopy(manager.config.fans or {}))
        self.profiles.append(p)
        self.save()
        return p

    def overwrite(self, profile_id: str, manager) -> Profile | None:
        p = self.get(profile_id)
        if p:
            p.sync_all, p.global_settings, now = self.snapshot(manager)
            p.devices = {**p.devices, **now}  # aparelho desligado agora continua no perfil como estava salvo
            p.fans = copy.deepcopy(manager.config.fans or {})
            p.updated = time.time()
            self.save()
        return p

    def rename(self, profile_id: str, name: str) -> Profile | None:
        p = self.get(profile_id)
        name = name.strip()
        if p and name and name != p.name:
            others = {x.name.casefold() for x in self.profiles if x.id != profile_id}
            p.name = name if name.casefold() not in others else self.unique_name(name)
            p.updated = time.time()
            self.save()
        return p

    def duplicate(self, profile_id: str) -> Profile | None:
        p = self.get(profile_id)
        if not p:
            return None
        now = time.time()
        dup = Profile(uuid.uuid4().hex[:12], self.unique_name(f"{p.name} (cópia)"), now, now, p.sync_all,
                       dict(p.global_settings),
                       {k: SavedDevice(v.name, v.type_name, dict(v.settings), list(v.zones) if v.zones else v.zones)
                        for k, v in p.devices.items()},
                      copy.deepcopy(p.fans))
        self.profiles.insert(self.profiles.index(p) + 1, dup)
        self.save()
        return dup

    def delete(self, profile_id: str) -> bool:
        p = self.get(profile_id)
        if not p:
            return False
        self.profiles.remove(p)
        self.save()
        return True

    @staticmethod
    def apply(profile: Profile, manager) -> ApplyReport:
        """Reaplica o perfil. Dispositivos ausentes são pulados sem impedir os demais.

        Roda fora da thread da interface (acessa o USB)."""
        cfg = manager.config
        report = ApplyReport()
        cfg.sync_all = profile.sync_all
        cfg.global_settings = _settings_from(profile.global_settings)
        if profile.fans:  # o serviço das fans lê config.fans a cada segundo
            # Preferências da interface do painel de sensores não pertencem a perfis de iluminação.
            persistent = {
                key: copy.deepcopy(cfg.fans[key])
                for key in ("components", "sensor_dashboard", "fan_dashboard")
                if key in cfg.fans
            }
            cfg.fans.clear()
            cfg.fans.update(copy.deepcopy(profile.fans))
            cfg.fans.update(persistent)
        present = {d.id: d for d in manager.devices}
        for dev_id, saved in profile.devices.items():
            d = present.get(dev_id)
            if d is None:
                report.missing.append(saved.name)
                continue
            cfg.devices[dev_id] = _settings_from(saved.settings)
            try:
                zones = d.resizable_zones()
                if saved.zones is not None and zones and saved.zones != _current_zones(manager, d):
                    # zone_sizes guarda todas as zonas, na ordem do dispositivo
                    manager.restore_zones(d, saved.zones)
                else:
                    manager.apply(d)
                report.applied.append(d.name)
            except Exception as exc:  # falha parcial: segue com os outros
                report.failed.append((d.name, str(exc)))
        if profile.sync_all:  # quem não estava no perfil também segue o modo sincronizado
            for dev_id, d in present.items():
                if dev_id not in profile.devices:
                    try:
                        manager.apply(d)
                    except Exception as exc:
                        report.failed.append((d.name, str(exc)))
        return report
