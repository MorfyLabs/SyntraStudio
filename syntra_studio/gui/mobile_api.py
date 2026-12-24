"""O que o Syntra Mobile lê e manda fazer (sempre na thread da interface).

``state(win, visão)`` monta o que cada tela do celular mostra; ``action(win, nome, argumentos)`` executa um pedido
usando as mesmas funções dos botões do PC. Só existe o que está nesta lista: o celular não manda teclas, caminhos
nem nada livre, e nada aqui grava na memória de teclado ou mouse.
"""

from __future__ import annotations

import logging
import re
import socket
import threading
import time
from typing import TYPE_CHECKING

from .. import __version__, canvas_fx, optimizer
from .. import overlay as overlay_model
from .. import round5_model
from ..effects import EFFECTS_BY_ID
from ..fans import PRESETS, fan_settings
from ..games import GAMES
from ..isengard import selected_values
from ..keyboard_model import parse_combo
from ..mobile_server import ActionError
from . import mobile_panels
from .battery_watch import STALE
from .editor import APP_EFFECTS, STUDIO_EFFECTS, mode_info, norm_mode, slider_to_speed, speed_to_slider
from .fan_icons import default_icon
from .games_page import is_on, toggle_game

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)

_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
FAN_PRESETS = {"auto": None, "silent": "silent", "balanced": "balanced", "turbo": "performance"}
PAD_LIGHTS = ("sync", "color", "off")


# ===================================================================== leitura
def _light(win: "MainWindow", d) -> str:
    """Cor para a barrinha do aparelho: o que está indo para ele agora; sem quadro, a cor escolhida."""
    s = win.manager.settings(d)
    if norm_mode(s.mode) == "sw:off":
        return ""
    frame = win.frames.get(d.id)
    for zone in sorted(frame or {}):
        if frame[zone]:
            return frame[zone][0].to_hex()
    return s.colors[0] if s.colors else "#ffffff"


def _art_light(win: "MainWindow", d) -> str:
    """Cor do desenho de quem não tem foto: a escolhida, que não muda a cada quadro (a imagem não é refeita à toa)."""
    s = win.manager.settings(d)
    return "" if norm_mode(s.mode) == "sw:off" else s.colors[0] if s.colors else "#ffffff"


def _entries(win: "MainWindow") -> list[tuple[str, str, str, str]]:
    """Os mesmos aparelhos do Início do PC: (tela, nome, ícone, id). Controles registram a foto aqui também."""
    for pad in win.gamepads.pads():
        win.photos.register(pad.id, pad.name, "")
    return win.home_page._entries()


def _card_id(key: str, dev_id: str) -> str:
    """Aparelho com luz é escolhido pelo id dele; os outros, pela tela (``pad:``, ``periph:``, ``isengard``)."""
    return dev_id if key.startswith("dev:") else key


def _battery(win: "MainWindow", dev_id: str) -> dict | None:
    """A mesma última leitura do selo do PC (o celular não pergunta nada ao aparelho)."""
    watch = getattr(win, "battery_watch", None)
    found = watch.book.items.get(dev_id) if watch is not None else None
    if found is None:
        return None
    return {"level": found["level"], "charging": bool(found.get("charging", False)),
            "stale": time.time() - found.get("at", 0) > STALE}


def _devices(win: "MainWindow") -> list[dict]:
    lights = {d.id: d for d in win.devices}
    out = []
    for key, name, icon, dev_id in _entries(win):
        d = lights.get(dev_id)
        art_light = ""
        item = {"id": _card_id(key, dev_id), "name": name, "icon": icon, "light": "", "kind": "other",
                "off": False, "released": False, "memory": False}
        if d is not None:
            s = win.manager.settings(d)
            item.update(light=_light(win, d), off=norm_mode(s.mode) == "sw:off", released=bool(s.released),
                        memory=bool(getattr(d, "static_only", False)))
            art_light = _art_light(win, d)
            if key.startswith("dev:"):
                item["kind"] = "light"
        known = _battery(win, dev_id)
        if known is not None:
            item["battery"] = known
        photo = win.photos.image(dev_id)
        item["image"] = f"photo:{dev_id}:{photo.cacheKey() if photo is not None else art_light}"
        out.append(item)
    return out


def _sensors(win: "MainWindow") -> dict:
    snap = win.fans.snapshot()
    rd = overlay_model.readings(snap.metrics, overlay_model.system_ram())

    def whole(v):
        return None if v is None else round(v)
    disk = next((t.value for t in snap.temps
                 if t.value and re.search(r"ssd|nvme", f"{t.hardware} {t.name}", re.I)), None)
    return {"cpu": whole(rd.cpu.get("temp")), "gpu": whole(rd.gpu.get("temp")), "ssd": whole(disk),
            "ram": None if rd.ram is None else round(rd.ram, 1), "ramTotal": whole(rd.ram_total),
            "admin": bool(snap.admin), "error": "" if snap.available else str(snap.error or "Lendo os sensores…"),
            "failsafe": bool(snap.failsafe)}


def _visible_fans(win: "MainWindow"):
    return win.fans_page._visible_fans(win.fans.snapshot().fans)


def _fan_preset(win: "MainWindow", fans) -> str:
    """Qual dos quatro perfis descreve as fans agora ("" = cada uma de um jeito). A bomba não conta."""
    cfg = win.manager.config.fans
    found = set()
    for f in fans:
        s = fan_settings(cfg, f)
        if (s.get("icon") or default_icon(f.name)) == "pump":
            continue
        found.add("auto" if s["mode"] == "auto" else s["preset"] if s["mode"] == "curve" else "custom")
    if len(found) != 1:
        return ""
    only = found.pop()
    return next((k for k, v in FAN_PRESETS.items() if (v or k) == only), "")


def _fans(win: "MainWindow") -> dict:
    fans = _visible_fans(win)
    cfg = win.manager.config.fans
    rows = []
    for f in fans:
        s = fan_settings(cfg, f)
        rows.append({"id": f.id, "name": s.get("name") or f.name,
                     "icon": "pump" if (s.get("icon") or default_icon(f.name)) == "pump" else "fan",
                     "rpm": None if f.rpm is None else round(f.rpm),
                     "percent": None if f.percent is None else round(f.percent),
                     "mode": s["mode"], "fixed": round(s["fixed"])})
    return {"fans": rows, "preset": _fan_preset(win, fans)}


def _games(win: "MainWindow") -> dict:
    snap = win.games.snapshot()
    listed = [g for g in GAMES if g.id in snap.installed or g.id in snap.running or win.games.enabled(g.id)]
    current = win.games.current_game()
    return {"rgbOnGame": bool(win.games.rgb_on_game), "current": next((g.name for g in GAMES if g.id == current), ""),
            "games": [{"id": g.id, "name": g.name, "on": is_on(win, g), "running": g.id in snap.running}
                      for g in (listed or GAMES)]}


def _overlay(win: "MainWindow") -> dict:
    cfg = win.overlay.cfg
    rows, _times = win.overlay.data()
    preset = next((k for k, look in overlay_model.PRESETS.items()
                   if all(cfg.get(key) == value for key, value in look.items())), "")
    return {"enabled": bool(win.overlay.enabled), "hotkey": str(cfg.get("hotkey") or ""), "preset": preset,
            "presets": [{"id": k, "name": v} for k, v in overlay_model.PRESET_NAMES],
            "rows": [{"label": name, "color": color, "text": "  ".join(f"{v}{u}" for v, u, _c in values)}
                     for name, color, values in rows]}


def _optimize(win: "MainWindow") -> dict:
    page = win.optimize_page
    total, free = optimizer.memory_status()
    cfg = optimizer.settings(win.prefs.optimizer)
    rep = page.scan_report
    cats = []
    for c in optimizer.CATEGORIES:
        item = rep.items.get(c.id) if rep is not None else None
        cats.append({"id": c.id, "title": c.title, "checked": c.id in cfg["clean"],
                     "size": optimizer.format_bytes(item.bytes) if item else ""})
    gb = 1024 ** 3
    last = win.boost.booster.last
    return {"used": round((total - free) / gb, 1), "total": round(total / gb, 1), "gameMode": bool(cfg["game_mode"]),
            "busy": page.busy, "categories": cats, "status": page.total.text(),
            "last": page.last.text() if last is not None else ""}


def _profiles(win: "MainWindow") -> dict:
    return {"profiles": [{"id": p.id, "name": p.name, "colors": p.colors()[:5], "count": len(p.devices),
                          "current": p.id == win.current_profile} for p in win.profiles.profiles]}


def _pad(win: "MainWindow", pad) -> dict:
    cfg = win.prefs.devices.get(pad.id, {}).get("pad") or {}
    return {"id": pad.id, "name": win.prefs.device_name(pad.id, pad.name), "hasLight": pad.family in ("ps4", "ps5"),
            "light": cfg.get("light", "sync"), "color": cfg.get("color", "#5FE1FF")}


def _isengard(win: "MainWindow") -> dict:
    isen = {"detected": bool(win.isengard.status().detected)}
    if isen["detected"]:
        values = selected_values(win.fans.snapshot(), win.manager.config.isengard)
        isen.update(enabled=win.isengard.transmission_enabled(),
                    temp=None if values["temperature"] is None else round(values["temperature"]))
    return isen


def _lcd(win: "MainWindow") -> dict:
    lcd = {"detected": bool(win.round5.status().detected)}
    if lcd["detected"]:
        active = win.round5_page.active_theme_id()
        lcd["themes"] = [{"id": t["id"], "name": t["name"], "active": t["id"] == active}
                         for t in round5_model.themes(win.round5_page._round5_config())]
    return lcd


def _extras(win: "MainWindow") -> dict:
    svc = win.keyboard_service
    ac = svc.cfg.autoclick
    return {"pads": [_pad(win, p) for p in win.gamepads.pads()], "isengard": _isengard(win), "lcd": _lcd(win),
            "autoclick": {"enabled": ac.enabled, "combo": ac.combo, "running": bool(svc.clicker.running),
                          "error": svc.errors.get("autoclick", "")},
            "macros": [{"id": m.id, "name": m.name or m.combo or m.id, "combo": m.combo}
                       for m in svc.cfg.macros if m.enabled and not m.problem()]}


def effect_key(win: "MainWindow", mode: str) -> str:
    mode = norm_mode(mode)
    if mode == "sw:canvas":
        return f"fx:{win.manager.canvas.source}"
    return mode[3:] if mode.startswith("sw:") else mode


def _lighting(win: "MainWindow", target: str) -> dict:
    d = next((x for x in win.devices if x.id == target), None)
    if d is None and target != "all":
        name = next((n for key, n, _i, dev_id in _entries(win) if _card_id(key, dev_id) == target), None)
        if name is not None:  # controle, mouse, teclado, display: só os ajustes dele
            return {"target": target, "other": {"name": name},
                    "panels": mobile_panels.public(mobile_panels.build(win, target))}
    s = win.manager.config.global_settings if d is None else win.manager.settings(d)
    info = mode_info(d, s.mode)
    static = d is not None and getattr(d, "static_only", False)
    native = getattr(d, "native_for_app_effect", None)
    effects = [{"key": k, "name": n} for k, n in STUDIO_EFFECTS
               if not static or (native is not None and native(k))]  # no Ucal só o que o teclado guarda
    modes = [{"key": f"hw:{e.id}", "name": e.name} for e in d.hardware_effects()] if d is not None else []
    locked = "Este aparelho está com o software do fabricante. Ligue o controle pelo Syntra abaixo." \
        if d is not None and s.released else ""
    colors = list(s.colors) + ["#ffffff", "#ff3fae"]
    return {"target": d.id if d is not None else "all", "locked": locked, "effect": effect_key(win, s.mode),
            "effects": effects, "modes": modes,
            "dynamic": [] if static else [{"key": f"fx:{e.id}", "name": e.name} for e in canvas_fx.EFFECTS],
            "colors": colors[:max(1, min(2, info["colors"]))], "colorCount": min(2, info["colors"]),
            "brightness": round(s.brightness * 100), "speed": speed_to_slider(s.speed),
            "hasSpeed": bool(info["speed"]), "hasBrightness": bool(info["brightness"]),
            "panels": mobile_panels.public(mobile_panels.build(win, d.id)) if d is not None else []}


def state(win: "MainWindow", view: str) -> dict:
    """Dados da tela ``view`` do celular. Sempre leva o cabeçalho (perfil, tema, aparelhos)."""
    name, _, arg = str(view).partition(":")
    profile = win.profiles.get(win.current_profile) if win.current_profile else None
    out = {"pc": socket.gethostname(), "version": __version__, "theme": win.prefs.theme,
           "scanning": bool(win.scanning),
           "profile": profile.name if profile else "", "profileDirty": bool(win.profile_dirty),
           "lightsOn": bool(win.lights_on), "deviceCount": len(_entries(win))}
    if name in ("home", "devices"):
        out["devices"] = _devices(win)
    if name in ("home", "fans"):
        out["sensors"] = _sensors(win)
    if name == "home":
        out["games"] = _games(win)
        out["fanPreset"] = _fan_preset(win, _visible_fans(win))
    elif name == "devices":
        out["lighting"] = _lighting(win, arg or "all")
    elif name == "fans":
        out.update(_fans(win))
    elif name == "games":
        out["games"] = _games(win)
    elif name == "overlay":
        out["overlay"] = _overlay(win)
    elif name == "optimize":
        out["optimize"] = _optimize(win)
    elif name == "profiles":
        out.update(_profiles(win))
    elif name == "extras":
        out["extras"] = _extras(win)
    return out


# ====================================================================== ações
def _find(items, value, key="id", what="item"):
    found = next((i for i in items if getattr(i, key) == value), None)
    if found is None:
        raise ActionError(f"Esse {what} não está mais disponível no PC.")
    return found


def _flag(args: dict, name: str = "on") -> bool:
    value = args.get(name)
    if not isinstance(value, bool):
        raise ActionError("Pedido inválido.")
    return value


def _number(args: dict, name: str, lo: int, hi: int) -> int:
    value = args.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise ActionError("Pedido inválido.")
    return int(max(lo, min(hi, value)))


def _color(value) -> str:
    if not isinstance(value, str) or not _COLOR.match(value):
        raise ActionError("Cor inválida.")
    return value.lower()


def _light_target(win: "MainWindow", args: dict):
    """(configuração que vai mudar, aparelho ou ``None`` para "Todos")."""
    target = args.get("target", "all")
    if target == "all":
        return win.manager.config.global_settings, None
    d = _find(win.devices, target, what="aparelho")
    s = win.manager.settings(d)
    if s.released:
        raise ActionError("Este aparelho está com o software do fabricante.")
    return s, d


def _commit_light(win: "MainWindow", d) -> None:
    if d is None:
        if not win.included_devices():
            raise ActionError("Nenhum aparelho segue \"Todos\" agora.")
        win.apply_to_all(True)
    elif getattr(d, "kind", "") == "ucal" and d.static_only:  # só rascunho: gravar é o botão "Gravar na memória"
        win._save_timer.start()
        win.ucal_sync.edited(d)
    else:
        win.request_apply([d], f"dev:{d.id}", True, quiet=True)
    win.pages_changed()


def _a_effect(win: "MainWindow", args: dict) -> str:
    s, d = _light_target(win, args)
    key = str(args.get("effect", ""))
    if key.startswith("fx:"):
        source = key[3:]
        if source not in canvas_fx.BY_ID and source != "screen":
            raise ActionError("Efeito desconhecido.")
        canvas = win.manager.canvas
        if source in canvas_fx.BY_ID:
            canvas.config["last_fx"] = source
        canvas.config["source"] = source
        win.canvas_feed.apply()
        s.mode = "sw:canvas"
    elif key.startswith("hw:"):
        if d is None or key[3:] not in {e.id for e in d.hardware_effects()}:
            raise ActionError("Este modo não existe no aparelho.")
        s.mode = key
    else:
        if key not in EFFECTS_BY_ID or key in ("custom", "canvas") or key not in {k for k, _ in APP_EFFECTS}:
            raise ActionError("Efeito desconhecido.")
        native = getattr(d, "native_for_app_effect", None)
        hw_id = native(key) if (native is not None and d is not None) else None
        s.mode = f"hw:{hw_id}" if hw_id else f"sw:{key}"
        slot = d.app_effect_color_slot(key) if hw_id and hasattr(d, "app_effect_color_slot") else None
        if slot is not None:
            _commit_light(win, d)      # a troca de efeito traz a cor guardada no teclado; a escolha vem depois
            s.color_slot = slot
    _commit_light(win, d)
    return "Efeito enviado ao PC"


def _a_color(win: "MainWindow", args: dict) -> str:
    s, d = _light_target(win, args)
    color = _color(args.get("color"))
    index = _number(args, "index", 0, 1) if "index" in args else 0
    colors = (list(s.colors) + ["#ffffff", "#ff3fae"])[:2]
    colors[index] = color
    s.colors = colors
    if mode_info(d, s.mode)["effect"] == "off":
        s.mode = "sw:static"  # escolher cor com a luz apagada acende
    win.remember_color(color)
    _commit_light(win, d)
    return "Cor enviada ao PC"


def _a_level(win: "MainWindow", args: dict) -> str:
    s, d = _light_target(win, args)
    if "brightness" in args:
        s.brightness = _number(args, "brightness", 0, 100) / 100
    if "speed" in args:
        s.speed = slider_to_speed(_number(args, "speed", 1, 100))
    _commit_light(win, d)
    return ""


def _a_lights(win: "MainWindow", _args: dict) -> str:
    if not win.devices:
        raise ActionError("Nenhum aparelho com luz foi encontrado.")
    win.toggle_lights()
    return "Luzes acesas" if win.lights_on else "Luzes apagadas"


def _a_set(win: "MainWindow", args: dict) -> str:
    return mobile_panels.run(win, str(args.get("target", "")), str(args.get("field", "")), args)


def _a_power(win: "MainWindow", args: dict) -> str:
    _s, d = _light_target(win, args)
    if d is None:
        return _a_lights(win, args)
    win.toggle_device_power(d)
    win.pages_changed()
    return ""


def _a_fan_preset(win: "MainWindow", args: dict) -> str:
    key = args.get("preset")
    if key not in FAN_PRESETS:
        raise ActionError("Perfil de fans desconhecido.")
    if not _visible_fans(win):
        raise ActionError("Nenhuma fan controlável foi encontrada.")
    _fill_temps(win)
    win.fans_page._apply_profile(key)
    return "Perfil das fans aplicado"


def _a_fan_rescan(win: "MainWindow", _args: dict) -> str:
    win.fans_page._look_again()
    return "Procurando as fans de novo…"


def _fill_temps(win: "MainWindow") -> None:
    """A escolha do sensor de uma curva usa as temperaturas da página Fans (que pode nem ter sido aberta)."""
    win.fans_page.temps = [t for t in win.fans.snapshot().temps if t.value is not None and t.value > 0]


def _change_fan(win: "MainWindow", args: dict, **values) -> None:
    fan = _find(_visible_fans(win), args.get("id"), what="fan")
    cfg = win.manager.config.fans
    cur = fan_settings(cfg, fan)
    cur.update(values)
    if cur["mode"] == "curve" and not cur["source"]:
        _fill_temps(win)
        cur["source"] = win.fans_page.default_source(fan)
        if not cur.get("curve"):
            cur["curve"] = [list(p) for p in PRESETS["balanced"]]
    cfg.setdefault("controls", {})[fan.id] = cur
    win._save_timer.start()
    page = win.fans_page
    if page.selected in page.cards:
        page._open(page.selected)  # o painel do PC relê os valores
    for card in page.cards.values():
        card.update()


def _a_fan_mode(win: "MainWindow", args: dict) -> str:
    mode = args.get("mode")
    if mode not in ("auto", "fixed", "curve"):
        raise ActionError("Modo de fan desconhecido.")
    _change_fan(win, args, mode=mode)
    return {"auto": "Fan no automático", "fixed": "Fan em velocidade fixa", "curve": "Fan seguindo a curva"}[mode]


def _a_fan_fixed(win: "MainWindow", args: dict) -> str:
    _change_fan(win, args, mode="fixed", fixed=_number(args, "value", 0, 100))
    return ""


def _a_game(win: "MainWindow", args: dict) -> str:
    info = _find(GAMES, args.get("id"), what="jogo")
    toggle_game(win, info)
    win._save_timer.start()
    win.games_page.refresh()
    return f"{info.name}: {'ligado' if is_on(win, info) else 'desligado'}"


def _a_rgb_on_game(win: "MainWindow", args: dict) -> str:
    on = _flag(args)
    win.games.set_rgb_on_game(on)
    if on:
        win.ucal_live_for_games()
    win._save_timer.start()
    win.games_page.refresh()
    return "RGB ON GAME " + ("ativado" if on else "desativado")


def _a_overlay(win: "MainWindow", args: dict) -> str:
    on = _flag(args)
    win.overlay.set_enabled(on)
    win.overlay_page.refresh()
    return "Overlay " + ("ligado" if on else "desligado")


def _a_overlay_preset(win: "MainWindow", args: dict) -> str:
    key = args.get("preset")
    if key not in overlay_model.PRESETS:
        raise ActionError("Tema de overlay desconhecido.")
    win.overlay_page._preset(key)
    return "Tema do overlay trocado"


def _a_optimize(win: "MainWindow", _args: dict) -> str:
    if win.optimize_page.busy:
        raise ActionError("O PC ainda está terminando a tarefa anterior.")
    win.optimize_page._optimize_now()
    return "Otimizando o PC…"


def _a_scan(win: "MainWindow", _args: dict) -> str:
    if win.optimize_page.busy:
        raise ActionError("O PC ainda está terminando a tarefa anterior.")
    win.optimize_page._scan()
    return "Analisando…"


def _a_clean(win: "MainWindow", args: dict) -> str:
    if args.get("confirm") is not True:
        raise ActionError("A limpeza precisa ser confirmada.")
    wanted = args.get("ids")
    if not isinstance(wanted, list) or not wanted or any(i not in optimizer.CATEGORY_IDS for i in wanted):
        raise ActionError("Marque pelo menos um item para limpar.")
    if win.optimize_page.busy:
        raise ActionError("O PC ainda está terminando a tarefa anterior.")
    win.optimize_page.start_clean([c for c in optimizer.CATEGORY_IDS if c in wanted])
    return "Limpando…"


def _a_game_mode(win: "MainWindow", args: dict) -> str:
    on = _flag(args)
    win.optimize_page.game_mode.setChecked(on)
    return "Modo jogo " + ("ligado" if on else "desligado")


def _a_profile_apply(win: "MainWindow", args: dict) -> str:
    p = _find(win.profiles.profiles, args.get("id"), what="perfil")
    win.apply_profile(p)
    return f"Aplicando o perfil {p.name}"


def _a_profile_save(win: "MainWindow", args: dict) -> str:
    if not win.devices:
        raise ActionError("Conecte um aparelho antes de salvar um perfil.")
    name = str(args.get("name") or "").strip()[:60] or win.profiles.unique_name("Meu perfil")
    p = win.profiles.create(name, win.manager)
    win.current_profile = p.id
    win.profiles_changed(f"Perfil {p.name} salvo")
    return f"Perfil {p.name} salvo"


def _a_pad_light(win: "MainWindow", args: dict) -> str:
    pad = _find(win.gamepads.pads(), args.get("id"), what="controle")
    if pad.family not in ("ps4", "ps5"):
        raise ActionError("Este controle não tem barra de luz.")
    light = args.get("light")
    if light not in PAD_LIGHTS:
        raise ActionError("Opção de luz desconhecida.")
    cfg = dict(win.prefs.devices.get(pad.id, {}).get("pad") or {})
    cfg["light"] = light
    if args.get("color") is not None:
        cfg["color"] = _color(args.get("color"))
    win.prefs.set_device(pad.id, pad=cfg)
    win.gamepads.apply(pad.id)
    win.save_prefs()
    return "Luz do controle mudada"


def _a_isengard(win: "MainWindow", args: dict) -> str:
    on = _flag(args)
    win.isengard.set_transmission_enabled(on)
    win.manager.save()
    win.isengard_page.refresh()
    return "Display do Isengard " + ("ligado" if on else "pausado")


def _a_lcd_theme(win: "MainWindow", args: dict) -> str:
    if not win.round5.status().detected:
        raise ActionError("A tela do water cooler não foi encontrada.")
    if not win.round5_page.apply_theme(str(args.get("id", ""))):
        raise ActionError("Esse perfil da tela não existe mais.")
    return "Perfil enviado para a tela do water cooler"


def _a_autoclick(win: "MainWindow", args: dict) -> str:
    on = _flag(args)
    svc = win.keyboard_service
    svc.cfg.autoclick.enabled = on
    errors = svc.changed()
    win._save_timer.start()
    if on and errors.get("autoclick"):
        raise ActionError(errors["autoclick"])
    return f"Auto clique {'ligado: aperte ' + svc.cfg.autoclick.combo + ' no PC' if on else 'desligado'}"


def _a_macro(win: "MainWindow", args: dict) -> str:
    svc = win.keyboard_service
    macro = _find([m for m in svc.cfg.macros if m.enabled], args.get("id"), what="macro")
    if macro.problem() or (macro.kind != "open" and parse_combo(macro.combo) is None):
        raise ActionError(macro.problem() or "Este macro está incompleto.")
    threading.Thread(target=svc.run_macro, args=(macro,), name="macro-celular", daemon=True).start()
    return "Macro executado no PC"


ACTIONS = {
    "effect": _a_effect, "color": _a_color, "level": _a_level, "lights": _a_lights, "power": _a_power,
    "fan_preset": _a_fan_preset, "fan_mode": _a_fan_mode, "fan_rescan": _a_fan_rescan, "fan_fixed": _a_fan_fixed,
    "game": _a_game, "rgb_on_game": _a_rgb_on_game, "overlay": _a_overlay, "overlay_preset": _a_overlay_preset,
    "optimize": _a_optimize, "scan": _a_scan, "clean": _a_clean, "game_mode": _a_game_mode,
    "profile_apply": _a_profile_apply, "profile_save": _a_profile_save, "pad_light": _a_pad_light,
    "isengard": _a_isengard, "lcd_theme": _a_lcd_theme, "autoclick": _a_autoclick, "macro": _a_macro, "set": _a_set,
}


def action(win: "MainWindow", name: str, args: dict) -> str:
    fn = ACTIONS.get(name)
    if fn is None:
        raise ActionError("Comando desconhecido.")
    return fn(win, args)
