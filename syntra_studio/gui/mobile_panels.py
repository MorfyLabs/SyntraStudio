"""Ajustes de cada aparelho no Syntra Mobile: o que as páginas dos aparelhos fazem no PC, em forma de lista.

``build(win, alvo)`` devolve seções com campos (chave, barra, escolha, cor, texto, botão). O celular só desenha essa
lista e manda de volta ``campo`` + ``valor``; o PC monta a lista de novo e só executa o campo que existe nela, com o
valor conferido pelo tipo. Cada campo chama as mesmas funções dos botões do PC.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QTimer

from .. import gamepad as gp
from .. import jbl_proto
from .. import pad_vibe
from .. import keyboard_model as km
from .. import winmouse
from ..color import RGB
from ..isengard import fan_rpm_options, pump_rpm_options, selected_values, temperature_options
from ..mobile_server import ActionError
from .editor import APP_EFFECTS, mode_info, norm_mode, slider_to_speed, speed_to_slider
from ..devices import commander_xt
from . import outputs
from .device_photos import board_name
from .widgets import DEVICE_ICONS, ZONE_KINDS

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)

_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
TEST_COLORS = (("", "Desligada", None), ("white", "Branco", RGB(255, 255, 255)), ("red", "Vermelho", RGB(255, 0, 0)),
               ("green", "Verde", RGB(0, 255, 0)), ("blue", "Azul", RGB(0, 0, 255)))
CALIBRATION_MS = 2500


# ------------------------------------------------------------------------------------------------- campos
def _field(kind: str, fid: str, label: str, apply: Callable | None = None, **extra) -> dict:
    return {"type": kind, "id": fid, "label": label, "apply": apply, **extra}


def toggle(fid, label, value, apply):
    return _field("toggle", fid, label, apply, value=bool(value))


def slider(fid, label, value, lo, hi, apply, step=1, unit=""):
    return _field("slider", fid, label, apply, value=int(value), min=lo, max=hi, step=step, unit=unit)


def choice(fid, label, value, options, apply):
    return _field("choice", fid, label, apply, value=str(value), options=[[str(k), str(n)] for k, n in options])


def color(fid, label, value, apply):
    return _field("color", fid, label, apply, value=value if _COLOR.match(str(value or "")) else "#ffffff")


def text(fid, label, value, apply, maxlen=60, placeholder=""):
    return _field("text", fid, label, apply, value=str(value or ""), maxlen=maxlen, placeholder=placeholder)


def press(fid, label, apply, confirm="", primary=False):
    return _field("button", fid, label, apply, confirm=confirm, primary=primary)


def info(label):
    return _field("info", "", label)


def section(title: str, fields: list, icon: str = "settings") -> dict:
    return {"title": title, "icon": icon, "fields": [f for f in fields if f is not None]}


def public(sections: list[dict]) -> list[dict]:
    """A mesma lista sem as funções, para virar JSON."""
    return [{**s, "fields": [{k: v for k, v in f.items() if k != "apply"} for f in s["fields"]]} for s in sections]


def run(win: "MainWindow", target: str, fid: str, args: dict) -> str:
    field = next((f for s in build(win, target) for f in s["fields"] if f["id"] == fid and f["apply"]), None)
    if field is None:
        raise ActionError("Esse ajuste não está mais disponível no PC.")
    kind, value = field["type"], args.get("value")
    if kind == "button":
        if field["confirm"]:
            if args.get("confirm") is not True:
                raise ActionError("Este ajuste precisa ser confirmado.")
            if args.get("seen") != field["confirm"]:
                raise ActionError("Os valores mudaram no PC. Confira e toque de novo.")
        return field["apply"]() or ""
    if kind == "toggle":
        if not isinstance(value, bool):
            raise ActionError("Pedido inválido.")
    elif kind == "slider":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            raise ActionError("Pedido inválido.")
        value = int(max(field["min"], min(field["max"], value)))
    elif kind == "choice":
        if value not in {k for k, _ in field["options"]}:
            raise ActionError("Opção desconhecida.")
    elif kind == "color":
        if not isinstance(value, str) or not _COLOR.match(value):
            raise ActionError("Cor inválida.")
        value = value.lower()
    elif not isinstance(value, str) or len(value) > field["maxlen"]:
        raise ActionError("Texto inválido ou comprido demais.")
    return field["apply"](value) or ""


def _rebuild_if_open(win: "MainWindow", key: str) -> None:
    """A tela do PC aberta nesse aparelho relê os valores (as páginas são montadas de novo a cada visita)."""
    if win.current == key:
        win.go(key)


# ------------------------------------------------------------------------------------------------- montar
def build(win: "MainWindow", target: str) -> list[dict]:
    if target.startswith("pad:"):
        pad = win.gamepads.pad(target[4:])
        return _pad(win, pad) if pad is not None else []
    if target.startswith("periph:"):
        periph = next((p for p in win.peripherals if p.key == target[7:]), None)
        return _peripheral(win, periph) if periph is not None else []
    if target == "isengard":
        return _isengard(win) if win.isengard.status().detected else []
    if target == "round5":
        return _round5(win) if win.round5.status().detected else []
    d = next((x for x in win.devices if x.id == target), None)
    return _light(win, d) if d is not None else []


# ------------------------------------------------------------------------------------------------- aparelho com luz
def _light(win: "MainWindow", d) -> list[dict]:
    key = f"dev:{d.id}"
    ucal = getattr(d, "kind", "") == "ucal"

    def rename(value: str) -> str:
        name = value.strip()
        win.prefs.set_device(d.id, name=None if name in ("", d.name) else name)
        win.save_prefs()
        win.device_meta_changed()
        _rebuild_if_open(win, key)
        return "Nome salvo"

    def icon(value: str) -> str:
        win.prefs.set_device(d.id, icon=value or None)
        win.save_prefs()
        win.device_meta_changed()
        _rebuild_if_open(win, key)
        return "Ícone trocado"

    def control(on: bool) -> str:
        win.manager.settings(d).released = not on
        win.request_apply([d], f"ctl:{d.id}", True, quiet=True)
        win.device_meta_changed()
        _rebuild_if_open(win, key)
        return "Syntra Studio controlando de novo" if on else "Aparelho liberado para o software do fabricante"

    def identify() -> str:
        win.identify(d)
        return "Piscando o aparelho"

    device = [
        text("dev.name", "Nome", win.device_name(d), rename),
        choice("dev.icon", "Ícone", win.prefs.devices.get(d.id, {}).get("icon") or "",
               [("", "Automático"), *DEVICE_ICONS], icon),
        toggle("dev.control", "Controlar pelo Syntra Studio", not win.manager.settings(d).released, control),
        None if ucal or getattr(d, "static_only", False) else press("dev.identify", "Identificar (piscar)", identify),
    ]
    out = [section("Aparelho", device, "chip")]
    if ucal:
        out.append(_ucal_memory(win, d))
    out += _outputs(win, d)
    out += _stored_light(win, d)
    if not getattr(d, "static_only", False):
        out.append(_calibration(win, d))
    kind = getattr(d, "type_name", "")
    if kind == "Mouse":
        out += _windows_mouse()
    if kind == "Teclado" or ucal:
        out += _keyboard(win, key)
    return out


def _stored_light(win: "MainWindow", d) -> list[dict]:
    """Luz ao ligar o PC, na memória do aparelho (RAM, placa-mãe); um botão por efeito, com confirmação."""
    from .. import memory_light
    from . import memory_box

    fields = []
    for key, name in memory_light.options(d.memory_effects()):
        def save(key=key) -> str:
            memory_box.store(win, d, key)
            return "Gravando na memória do aparelho…"
        fields.append(press(f"mem.{key}", f"Gravar: {name}", save, confirm=memory_box.store_request(win, d, key)[1]))
    return [section("Luz ao ligar o PC", fields, "chip")] if fields else []


def _ucal_memory(win: "MainWindow", d) -> dict:
    sync = win.ucal_sync
    status, record = sync.info(d), sync.record(d)
    discard = record.edited and bool(record.drafts or sync.differs(d))

    def save() -> str:
        sync.save(d)
        return "Gravando na memória do teclado…"

    def read() -> str:
        sync.read(d, "celular", discard=discard)
        return "Lendo o teclado…"

    def live(on: bool) -> str:
        if not win.set_ucal_live(d, on):
            raise ActionError(f"Modo ao vivo: {d.live_error}")
        _rebuild_if_open(win, f"dev:{d.id}")
        return "Modo ao vivo ligado" if on else "Modo ao vivo desligado"

    fields = [info(f"{status.title}. {status.detail}"),
              toggle("ucal.live", "Modo ao vivo (segue os efeitos do Syntra)", getattr(d, "live", False), live)]
    if status.can_read:
        fields.append(press("ucal.read", "Ler do teclado", read,
                            confirm="Há alterações que ainda não foram gravadas. Ler o teclado descarta esse rascunho. "
                                    "Continuar?" if discard else ""))
    if status.can_save and not getattr(d, "live", False):   # ao vivo, o PC também só grava com o modo desligado
        fields.append(press("ucal.save", "Gravar na memória do teclado", save, primary=True,
                            confirm="Gravar na memória do teclado a luz escolhida aqui?"))
    return section("Memória do teclado", fields, "keyboard")


def _outputs(win: "MainWindow", d) -> list[dict]:
    """Uma seção por saída (canal da controladora, fan, pente): nome, tipo, LEDs e efeito próprio."""
    if not (len(d.zones) > 1 or d.resizable_zones()):
        return []
    key = f"dev:{d.id}"
    resizable = {z: (lo, hi) for z, lo, hi in d.resizable_zones()}
    hw = mode_info(d, win.manager.settings(d).mode)["hw"]
    out = []
    for zi, zone in enumerate(d.zones):
        if zone.matrix and zi == 0:
            continue
        meta = win.prefs.zone_meta(d.id, zi)
        zones = win.manager.settings(d).zones or {}
        own = zones.get(str(zi))
        off = bool(own) and norm_mode(own.get("mode")) == "sw:off"

        def apply_zone(zi=zi) -> None:
            win.request_apply([d], f"zone:{d.id}:{zi}", True, quiet=True)
            win._save_timer.start()
            _rebuild_if_open(win, key)

        def set_name(value: str, zi=zi) -> str:
            win.prefs.set_zone(d.id, zi, name=value.strip())
            win.save_prefs()
            win.canvas_page.refresh()
            _rebuild_if_open(win, key)
            return "Nome salvo"

        def set_kind(value: str, zi=zi) -> str:
            win.prefs.set_zone(d.id, zi, kind=value)
            win.save_prefs()
            _rebuild_if_open(win, key)
            return ""

        def set_leds(value: int, zi=zi) -> str:
            if value != d.zones[zi].led_count:
                win.resize_zones(d, {zi: value})
            return ""

        def set_on(on: bool, zi=zi, apply_zone=apply_zone) -> str:
            s = win.manager.settings(d)
            s.zones = s.zones or {}
            if on:
                s.zones.pop(str(zi), None)
            else:
                s.zones[str(zi)] = {"mode": "sw:off", "colors": list(s.colors[:2]), "speed": s.speed,
                                    "brightness": s.brightness}
            apply_zone()
            return "Saída ligada" if on else "Saída desligada"

        def set_own(on: bool, zi=zi, apply_zone=apply_zone) -> str:
            s = win.manager.settings(d)
            s.zones = s.zones or {}
            if on:
                base = s.mode if not mode_info(d, s.mode)["hw"] else "sw:static"
                s.zones[str(zi)] = {"mode": norm_mode(base), "colors": list(s.colors[:2]), "speed": s.speed,
                                    "brightness": s.brightness}
            else:
                s.zones.pop(str(zi), None)
            apply_zone()
            return ""

        def change(field: str, value, zi=zi, apply_zone=apply_zone) -> str:
            z = win.manager.settings(d).zones[str(zi)]
            if field == "mode":
                z["mode"] = f"sw:{value}"
            elif field == "color":
                z["colors"] = [value, *list(z.get("colors") or [])[1:]]
                win.remember_color(value)
            elif field == "speed":
                z["speed"] = slider_to_speed(value)
            else:
                z["brightness"] = value / 100
            apply_zone()
            return ""

        def identify(zi=zi) -> str:
            win.identify(d, zi)
            return "Piscando a saída"

        def move(to: int, zi=zi) -> str:
            win.move_zone(d, zi, to)
            return "Ordem trocada"

        p = f"zone.{zi}"
        kind = meta.get("kind") or outputs.default_kind(d, zi)
        kind = kind if kind in dict(ZONE_KINDS) else "generic"
        factory = outputs.output_name(d, zi, board_name())
        fields = [text(f"{p}.name", "Nome", meta.get("name", ""), set_name, placeholder=factory),
                  choice(f"{p}.kind", "Tipo", kind, ZONE_KINDS, set_kind)]
        if commander_xt.is_xt(d.name) and zi:
            fields.append(choice(f"{p}.fan", "Tipo de fan", str(commander_xt.port_size(zone.led_count)),
                                 [(str(n), t) for n, t in commander_xt.FAN_TYPES],
                                 lambda v, set_leds=set_leds: set_leds(int(v))))
        elif zi in resizable:
            lo, hi = resizable[zi]
            fields.append(slider(f"{p}.leds", "Quantidade de LEDs", zone.led_count, lo, hi, set_leds))
        else:
            fields.append(info(f"{zone.led_count} LEDs"))
        fields.append(toggle(f"{p}.on", "Saída ligada", not off, set_on))
        if not hw and not off:
            fields.append(toggle(f"{p}.own", "Efeito próprio", own is not None, set_own))
            if own is not None:
                mode = norm_mode(own.get("mode"))[3:]
                colors = own.get("colors") or win.manager.settings(d).colors
                fields += [
                    choice(f"{p}.mode", "Efeito", mode, [(k, n) for k, n in APP_EFFECTS if k not in ("custom", "canvas")],
                           lambda v, change=change: change("mode", v)),
                    color(f"{p}.color", "Cor", colors[0] if colors else "#ffffff", lambda v, change=change: change("color", v)),
                    slider(f"{p}.brightness", "Brilho", round(own.get("brightness", 1.0) * 100), 0, 100,
                           lambda v, change=change: change("brightness", v), unit="%"),
                    slider(f"{p}.speed", "Velocidade", speed_to_slider(own.get("speed", 1.0)), 1, 100,
                           lambda v, change=change: change("speed", v)),
                ]
        fields.append(press(f"{p}.identify", "Piscar só esta saída", identify))
        if hasattr(d, "move_zone") and len(d.zones) > 1:
            if outputs.can_move(d, zi, zi - 1):
                fields.append(press(f"{p}.up", "Subir esta saída", lambda move=move, to=zi - 1: move(to)))
            if outputs.can_move(d, zi, zi + 1):
                fields.append(press(f"{p}.down", "Descer esta saída", lambda move=move, to=zi + 1: move(to)))
        name = meta.get("name") or factory
        out.append(section(f"Saída {zi + 1}: {name} ({zone.led_count} LEDs)", fields, kind))
    return out


def _calibration(win: "MainWindow", d) -> dict:
    gains = win.manager.config.calibration.get(d.id) or [1.0, 1.0, 1.0]
    key = f"dev:{d.id}"

    def apply(values: list[float]) -> None:
        win.manager.set_calibration(d, values)
        if win.manager.settings(d).mode.startswith("hw:"):  # modos do próprio aparelho recebem a cor só ao aplicar
            win._submit_apply([d.id], "")
        win._save_timer.start()
        _rebuild_if_open(win, key)

    def channel(i: int, value: int) -> str:
        values = list(win.manager.config.calibration.get(d.id) or [1.0, 1.0, 1.0])
        values[i] = value / 100
        apply(values)
        return ""

    def reset() -> str:
        apply([1.0, 1.0, 1.0])
        return "Calibração zerada"

    def test(value: str) -> str:
        chosen = next((c for k, _, c in TEST_COLORS if k == value), None)
        win.manager.set_test_color(chosen)
        if chosen is not None:  # o celular pode ser fechado: a cor de teste não pode ficar para sempre
            QTimer.singleShot(60_000, win, lambda: win.manager.engine.test_color == chosen
                              and win.manager.set_test_color(None))
        return ""

    current = win.manager.engine.test_color
    fields = [info("Se o aparelho puxa para uma cor, baixe o canal dela até ficar no mesmo tom dos outros.")]
    fields += [slider(f"cal.{i}", name, round(gains[i] * 100), 10, 100, lambda v, i=i: channel(i, v), unit="%")
               for i, name in enumerate(("Vermelho", "Verde", "Azul"))]
    fields.append(choice("cal.test", "Cor de teste (todos os aparelhos, 1 min)",
                         next((k for k, _, c in TEST_COLORS if c == current), ""),
                         [(k, n) for k, n, _ in TEST_COLORS], test))
    fields.append(press("cal.reset", "Zerar calibração", reset))
    return section("Calibração de cor", fields, "palette")


# ------------------------------------------------------------------------------------------------- mouse e teclado
def _windows_mouse() -> list[dict]:
    if not winmouse.supported():
        return []
    wm = winmouse.WinMouse()
    cur = wm.read()

    def done(ok: bool) -> str:
        if not ok:
            raise ActionError("O Windows não aceitou a mudança.")
        return ""

    return [section("Ponteiro e rolagem (Windows, vale para todos os mouses)", [
        slider("win.speed", "Velocidade do ponteiro", cur.speed, *winmouse.SPEED_RANGE, lambda v: done(wm.set_speed(v))),
        slider("win.scroll", "Rolagem (linhas por clique)", cur.scroll, *winmouse.SCROLL_RANGE,
               lambda v: done(wm.set_scroll(v))),
        slider("win.double", "Duplo clique", cur.double_click, *winmouse.DOUBLE_CLICK_RANGE,
               lambda v: done(wm.set_double_click(v)), step=10, unit=" ms"),
        toggle("win.precision", "Aceleração do ponteiro", cur.precision, lambda on: done(wm.set_precision(on))),
        press("win.reset", "Restaurar padrão do Windows", lambda: done(wm.reset())),
    ], "mouse")]


def _peripheral(win: "MainWindow", periph) -> list[dict]:
    key = f"periph:{periph.key}"

    def rename(value: str) -> str:
        name = value.strip()
        win.prefs.set_device(periph.key, name=None if name in ("", periph.name) else name)
        win.save_prefs()
        win.home_page.rebuild()
        win._rebuild_periph_nav()
        _rebuild_if_open(win, key)
        return "Nome salvo"

    out = [section("Aparelho", [text("periph.name", "Nome", win.prefs.device_name(periph.key, periph.name), rename)], "chip")]
    if periph.kind == "mouse":
        if periph.controllable:
            out += _m686(win, periph)
        out += _windows_mouse()
        if not periph.controllable:
            out.append(section("Luz, DPI e botões", [info("O Syntra ainda não grava nada neste modelo de mouse.")], "info"))
    elif periph.kind == "keyboard":
        from .. import inventory

        if periph.name == inventory.K619_NAME:
            out += _k619(win, periph)
        out += _keyboard(win, key)
    elif jbl_proto.USB_ID in periph.ids:
        out += _jbl(win, periph)
    else:
        out.append(section("Fone", [info("O Syntra ainda não controla este fone: não há o que ajustar.")], "headset"))
    return out


def _jbl(win: "MainWindow", periph) -> list[dict]:
    """Luz do logo, tom lateral e desligamento do JBL Quantum 610: o envio é o mesmo da página do PC, que se abre."""
    key = f"periph:{periph.key}"
    light = jbl_proto.Light.from_dict(win.prefs.devices.get(periph.key, {}).get("jbl_light"))
    first = light.keys[0] if light.keys else jbl_proto.Key("#ff6a00", "solid", 0)

    def panel():
        return _pc_page(win, key).panel

    def change(**values) -> str:
        p = panel()
        p._change(**values)
        p.flush()
        return ""

    def block(method: str, value: str) -> str:
        p = panel()
        p.block = 0
        getattr(p, method)(value)
        p.flush()
        return ""

    def head(method: str, value: str, done: str) -> str:
        if not value:
            return ""
        p = panel()
        p._write(lambda h: getattr(h, method)(int(value)))
        return done

    presets = [(k, v[0]) for k, v in jbl_proto.PRESETS.items()] + [("custom", "Personalizado")]
    lights = [toggle("jbl.on", "Luz do logo", light.on, lambda v: change(on=v)),
              choice("jbl.preset", "Estilo", light.preset, presets, lambda v: change(preset=v))]
    if light.preset == "custom":
        lights += [color("jbl.color", "Cor", first.color, lambda v: block("_color", v)),
                   choice("jbl.effect", "Efeito", first.effect, [(k, n) for k, n, _v in jbl_proto.EFFECTS],
                          lambda v: block("_effect", v))]
    now = min((v for _n, v in jbl_proto.SPEEDS), key=lambda v: abs(v - light.frames()[0]))
    lights.append(choice("jbl.speed", "Velocidade", now, [(v, n) for n, v in jbl_proto.SPEEDS],
                         lambda v: block("_speed", v)))   # como no PC: o estilo pronto vira personalizado
    pick = [("", "Escolher…")]
    sound = [choice("jbl.sidetone", "Retorno do microfone", "", pick + list(jbl_proto.SIDETONE),
                    lambda v: head("set_sidetone", v, "Retorno do microfone enviado")),
             choice("jbl.autooff", "Desligar sozinho", "", pick + list(jbl_proto.AUTO_OFF_CHOICES),
                    lambda v: head("set_auto_off", v, "Tempo para desligar enviado"))]
    return [section("Iluminação", lights, "sparkles"), section("Fone", sound, "headset")]


def _pc_page(win: "MainWindow", key: str):
    """A página do aparelho no PC (abre se não for a atual): é nela que ficam a leitura e a gravação."""
    if win.current != key:
        win.go(key)
    if win.current != key or win.periph_page is None:
        raise ActionError("Esse aparelho não está mais disponível no PC.")
    return win.periph_page


def _m686(win: "MainWindow", periph) -> list[dict]:
    from .. import mouse_model as mm

    key = f"periph:{periph.key}"
    panel = getattr(win.periph_page, "panel", None) if win.current == key else None
    draft = panel.draft if panel is not None else mm.MouseDraft.from_dict(
        win.prefs.devices.get(periph.key, {}).get("mouse"))
    prof = draft.current

    def change(fn) -> str:
        p = _pc_page(win, key).panel
        fn(p)
        p.flush()
        return ""

    def stage_on(i: int, on: bool) -> str:
        return change(lambda p: p.dpi_rows[i]["on"].setChecked(on))

    fields = [info(panel.state_pill.text() if panel is not None else "Toque em Ler do mouse antes de gravar.")]
    for i, stage in enumerate(prof.dpi):
        fields.append(toggle(f"dpi.{i}.on", f"Estágio {i + 1}", stage.enabled, lambda on, i=i: stage_on(i, on)))
        if stage.enabled:
            fields.append(slider(f"dpi.{i}.value", f"DPI do estágio {i + 1}", stage.value, mm.DPI_MIN, mm.DPI_MAX,
                                 lambda v, i=i: change(lambda p: p.dpi_rows[i]["sl"].setValue(mm.snap_dpi(v))),
                                 step=mm.DPI_STEP))
            fields.append(color(f"dpi.{i}.color", f"Cor do estágio {i + 1}", stage.color,
                                lambda v, i=i: change(lambda p: p.set_dpi_color(i, v))))

    def request(name: str, confirm_of) -> None:
        """Botão que usa a mesma pergunta e a mesma ação da página do PC."""
        if confirm_of is None:
            return
        fields.append(press(f"mouse.{name}", confirm_of[0], lambda: confirm_of[2]() or "Enviado ao mouse: veja o estado",
                            confirm=confirm_of[1], primary=name == "write"))

    if panel is not None:
        request("read", panel.read_request())
        request("write", panel.write_request())
        request("restore", panel.restore_request())
    else:
        def open_page() -> str:
            _pc_page(win, key)
            return "Mouse aberto no PC: agora dá para ler e gravar"

        fields.append(press("mouse.open", "Preparar leitura e gravação", open_page, primary=True))
    return [section("DPI do mouse", fields, "pulse")]


def _k619(win: "MainWindow", periph) -> list[dict]:
    from .. import k619_model
    from .. import k619_proto

    key = f"periph:{periph.key}"
    box = getattr(win.periph_page, "k619_light", None) if win.current == key else None
    if box is None:
        def open_page() -> str:
            _pc_page(win, key)
            return "Teclado aberto no PC: agora dá para mudar a luz"

        return [section("Luz do K619", [press("k619.open", "Mudar a luz", open_page, primary=True)], "sparkles")]
    d = box.draft
    fields = [info(box.pill.text()),
              choice("k619.mode", "Modo", d.mode, k619_model.MODES, lambda v: box._set_mode(int(v)))]
    if d.mode not in k619_model.NO_COLOR:
        fields.append(color("k619.color", "Cor", d.color, box._color_committed))
        fields.append(choice("k619.multi", "Cores", "multi" if d.multicolor else "one",
                             [("one", "Uma cor"), ("multi", "Colorido")], lambda v: box.multi.changed.emit(v)))
    if d.mode not in (k619_model.OFF, k619_model.CUSTOM):
        fields.append(slider("k619.bright", "Brilho", k619_proto.bright_level(d.brightness), 0, k619_proto.MAX_BRIGHT,
                             box.bright.setValue))
    if d.mode not in k619_model.NO_SPEED:
        fields.append(slider("k619.speed", "Velocidade", k619_proto.speed_level(d.speed), 1, k619_proto.SPEED_LEVELS,
                             box.speed.setValue))
    for name, request in (("store", box.store_request()), ("restore", box.restore_request())):
        if request is not None:
            fields.append(press(f"k619.{name}", request[0], request[2], confirm=request[1], primary=name == "store"))
    if not box.busy:
        fields.append(press("k619.read", "Ler luz do teclado", box.read_from_keyboard))
    if box.result.text():
        fields.append(info(box.result.text()))
    return [section("Luz do K619", fields, "sparkles")]


def _keyboard(win: "MainWindow", key: str) -> list[dict]:
    """Teclas e travas do Windows, auto clique e macros (valem para o teclado inteiro, como no PC)."""
    tools, svc = win.kb_tools, win.keyboard_service

    def changed() -> dict[str, str]:
        errors = svc.changed()
        win._save_timer.start()
        _rebuild_if_open(win, key)
        return errors

    def lock(name: str, on: bool) -> str:
        ok = tools.set_sticky(on) if name == "sticky" else tools.set_lock(name, on)
        if not ok:
            raise ActionError("O Windows não aceitou a mudança.")
        return ""

    locks = []
    for name, label in (("sticky", "Tecla de Aderência"), ("num", "Num Lock"), ("scroll", "Scroll Lock"),
                        ("caps", "Caps Lock")):
        state = tools.sticky() if name == "sticky" else tools.lock(name)
        if state is not None:
            locks.append(toggle(f"lock.{name}", label, state, lambda on, name=name: lock(name, on)))

    def combo_of(value: str) -> str:
        combo = km.parse_combo(value)
        problem = km.validate_combo(combo)
        if problem:
            raise ActionError(problem)
        return combo.label

    ac = svc.cfg.autoclick

    def set_click(field: str, value) -> str:
        setattr(ac, field, combo_of(value) if field == "combo" else value)
        errors = changed()
        return errors.get("autoclick", "")

    def set_interval(value: str) -> str:
        if not value.strip().isdigit():
            raise ActionError("Digite o intervalo em milissegundos.")
        return set_click("interval_ms", km.clamp(value, km.INTERVAL_RANGE, 100))

    click = [toggle("click.enabled", "Ativar auto clique", ac.enabled, lambda on: set_click("enabled", on)),
             text("click.combo", "Combinação para começar e parar", ac.combo, lambda v: set_click("combo", v),
                  placeholder="F6 ou Ctrl+Shift+K"),
             choice("click.button", "Botão", ac.button, km.CLICK_BUTTONS, lambda v: set_click("button", v)),
             text("click.interval", "Intervalo entre cliques (ms)", ac.interval_ms, set_interval, maxlen=6)]
    if svc.errors.get("autoclick"):
        click.append(info(svc.errors["autoclick"]))

    out = []
    if locks:
        out.append(section("Teclas do Windows", locks, "keyboard"))
    out.append(section("Auto clique", click, "mouse"))
    for m in svc.cfg.macros:
        def set_macro(field: str, value, m=m) -> str:
            if field == "combo" and value.strip():
                value = combo_of(value)
            elif field == "name":
                value = value.strip()
            setattr(m, field, value)
            errors = changed()
            return errors.get(f"macro:{m.id}", "")

        def remove(m=m) -> str:
            svc.cfg.macros = [x for x in svc.cfg.macros if x.id != m.id]
            changed()
            return "Macro removido"

        def test(m=m) -> str:
            if m.problem():
                raise ActionError(m.problem())
            threading.Thread(target=svc.run_macro, args=(m,), name="macro-celular", daemon=True).start()
            return "Macro executado no PC"

        p = f"macro.{m.id}"
        fields = [toggle(f"{p}.enabled", "Ligado", m.enabled, lambda v, f=set_macro: f("enabled", v)),
                  text(f"{p}.name", "Nome", m.name, lambda v, f=set_macro: f("name", v)),
                  text(f"{p}.combo", "Combinação", m.combo, lambda v, f=set_macro: f("combo", v),
                       placeholder="Ctrl+Shift+K"),
                  choice(f"{p}.kind", "O que faz", m.kind, km.MACRO_KINDS, lambda v, f=set_macro: f("kind", v)),
                  text(f"{p}.value", {"text": "Texto a digitar", "keys": "Teclas (ex.: Ctrl+C Ctrl+V)",
                                      "open": "Programa, arquivo ou site"}[m.kind], m.value,
                       lambda v, f=set_macro: f("value", v), maxlen=km.TEXT_LIMIT)]
        if m.enabled and (svc.errors.get(f"macro:{m.id}") or m.problem()):
            fields.append(info(svc.errors.get(f"macro:{m.id}") or m.problem()))
        fields += [press(f"{p}.run", "Rodar agora", test),
                   press(f"{p}.remove", "Remover macro", remove, confirm=f"Remover o macro \"{m.name or m.id}\"?")]
        out.append(section(f"Macro: {m.name or m.combo or m.id}", fields, "play"))

    def add() -> str:
        if len(svc.cfg.macros) >= km.MACRO_LIMIT:
            raise ActionError("Limite de macros atingido.")
        svc.cfg.macros.append(km.Macro(km.new_id({x.id for x in svc.cfg.macros}), "", "", "text", ""))
        changed()
        return "Macro criado: abra para preencher"

    out.append(section("Novo macro", [press("macro.add", "Adicionar macro", add, primary=True)], "plus"))
    return out


# ------------------------------------------------------------------------------------------------- controle
def _pad(win: "MainWindow", pad) -> list[dict]:
    from .gamepad_page import save_pad_settings

    pads, pid, key = win.gamepads, pad.id, f"pad:{pad.id}"
    cfg = dict(win.prefs.devices.get(pid, {}).get("pad") or {})

    def save(**values) -> str:
        save_pad_settings(win, pid, values)
        _rebuild_if_open(win, key)
        return ""

    def keep(value):
        return None if value == "keep" else int(value)

    out = []
    if pad.has_light:
        players, mute = cfg.get("players"), cfg.get("mute")
        light = [choice("pad.light", "Barra de luz", cfg.get("light", "sync"),
                        [("sync", "Seguir efeitos"), ("color", "Cor fixa"), ("off", "Apagada")], lambda v: save(light=v)),
                 color("pad.color", "Cor fixa", cfg.get("color", "#5FE1FF"), lambda v: save(color=v, light="color")),
                 choice("pad.players", "LEDs de jogador", "keep" if players is None else players,
                        [("keep", "Não mexer"), ("0", "Apagados"), ("1", "1"), ("2", "2"), ("3", "3"), ("4", "4")],
                        lambda v: save(players=keep(v))),
                 choice("pad.mute", "LED do microfone", "keep" if mute is None else mute,
                        [("keep", "Não mexer"), ("0", "Apagado"), ("1", "Aceso"), ("2", "Piscando")],
                        lambda v: save(mute=keep(v)))]
        out.append(section("Luz", light, "sparkles"))
    if pad.has_triggers:
        fields = []
        for side, name in (("l", "L2"), ("r", "R2")):
            t = {"preset": "game", "strength": 5, "start": 3, "freq": 30, **(cfg.get(f"t{side}") or {})}

            def set_trigger(field: str, value, side=side, t=t) -> str:
                return save(**{f"t{side}": {**t, field: value}})

            fields.append(choice(f"t{side}.preset", f"{name}: efeito", t["preset"], gp.TRIGGER_PRESETS.items(),
                                 lambda v, f=set_trigger: f("preset", v)))
            if t["preset"] not in ("game", "off"):
                fields.append(slider(f"t{side}.strength", f"{name}: força", t["strength"], 1, 8,
                                     lambda v, f=set_trigger: f("strength", v)))
                fields.append(slider(f"t{side}.start", f"{name}: começa em", t["start"], 0, 9,
                                     lambda v, f=set_trigger: f("start", v)))
                if t["preset"] in ("vibrate", "gallop", "machine"):
                    fields.append(slider(f"t{side}.freq", f"{name}: frequência", t["freq"], 5, 80,
                                         lambda v, f=set_trigger: f("freq", v)))
        out.append(section("Gatilhos adaptativos", fields, "pad"))
    if pad.has_rumble:
        def buzz(left: float, right: float) -> str:
            pads.rumble(pid, left, right, 0.7)
            return "Vibrando"

        fields = [press(f"rumble.{i}", name, lambda a=a, b=b: buzz(a, b)) for i, (name, a, b) in enumerate(
            (("Motor esquerdo (forte)", 1.0, 0.0), ("Motor direito (fraco)", 0.0, 1.0),
             ("Os dois, fraco", .35, .35), ("Os dois, forte", 1.0, 1.0)))]
        for name, (label, _steps) in pads.PATTERNS.items():
            fields.append(press(f"pattern.{name}", f"Padrão: {label}",
                                lambda name=name: pads.rumble_pattern(pid, name) and ""))
        for name, label in (("rumble_l", "Força nos jogos: motor esquerdo"), ("rumble_r", "Força nos jogos: motor direito")):
            fields.append(slider(name, label, cfg.get(name, 100), 0, 100, lambda v, name=name: save(**{name: v}), unit="%"))
        out.append(section("Vibração", fields, "bolt"))
    if pad.family == "xbox":
        vibe = dict(cfg.get("vibe") or {})

        def set_vibe(field: str, value) -> str:
            return save(vibe={**vibe, field: value})

        def set_fx(effect: str, **values) -> str:
            fx = dict(vibe.get("fx") or {})
            fx[effect] = {**fx.get(effect, {}), **values}
            return set_vibe("fx", fx)

        fields = [toggle("vibe.triggers", "Vibrar os gatilhos conforme LT e RT", vibe.get("triggers"),
                         lambda v: set_vibe("triggers", v)),
                  toggle("vibe.sides", "Vibrar os lados (LT no direito, RT no esquerdo)", vibe.get("sides"),
                         lambda v: set_vibe("sides", v))]
        for name, (label, _steps) in pads.PATTERNS.items():
            on = (vibe.get("fx") or {}).get(name, {}).get("on")
            fields.append(toggle(f"vibe.{name}.on", f"{label} ao apertar um botão", on,
                                 lambda v, name=name: set_fx(name, on=v)))
            if on:
                fields.append(choice(f"vibe.{name}.button", f"{label}: botão", pad_vibe.effect_button(vibe, name),
                                     pad_vibe.BUTTONS.items(), lambda v, name=name: set_fx(name, button=v)))
        out.append(section("Vibração nos botões e gatilhos", fields, "bolt"))
    if pad.family == "ps5":
        h = dict(cfg.get("haptic") or {})

        def mic(on: bool) -> str:
            pads.set_mic(pid, on)
            return save(mic_mute=on)

        audio = [toggle("haptic.on", "Hápticos pelo som do jogo (cabo USB)", h.get("on"),
                        lambda on: save(haptic={**h, "on": on})),
                 slider("haptic.gain", "Intensidade dos hápticos", h.get("gain", 50), 5, 100,
                        lambda v: save(haptic={**h, "gain": v})),
                 toggle("mic.muted", "Microfone mudo", pads.mic_muted(pid), mic),
                 toggle("mic.button", "Botão de mudo liga/desliga o microfone", cfg.get("mute_button", True),
                        lambda on: save(mute_button=on)),
                 toggle("spk.pc", "Som do PC também no alto-falante do controle", cfg.get("spk_pc"),
                        lambda on: save(spk_pc=on))]
        for name, label, default in (("mic_vol", "Volume do microfone", 80), ("spk_vol", "Volume do alto-falante", 70),
                                     ("hp_vol", "Volume do fone", 80)):
            audio.append(slider(name, label, cfg.get(name, default), 0, 100, lambda v, name=name: save(**{name: v})))
        out.append(section("Vibração HD, som e microfone", audio, "speaker"))
    out.append(_drift(win, pad, cfg.get("drift") or {}, save))
    if pad.connection != "USB":
        def power_off() -> str:
            def job() -> None:
                ok, message = pads.power_off(pid)
                log.info("desligar controle pelo celular: %s %s", ok, message)

            threading.Thread(target=job, name="pad-off", daemon=True).start()
            return "Desligando o controle…"

        out.append(section("Energia", [press("pad.off", "Desligar controle", power_off,
                                             confirm="Desligar o controle sem fio?")], "power"))
    return out


def _drift(win: "MainWindow", pad, drift: dict, save) -> dict:
    d = dict(drift)

    def side_value(side: str, name: str, value: int) -> str:
        cal = dict(d.get(side) or {})
        cal[name] = value / 100
        return save(drift={**d, side: cal})

    def calibrate() -> str:
        """Mede os analógicos soltos por 2,5 s e ajusta a zona morta (o mesmo que "Calibrar" no PC)."""
        samples: dict[str, list] = {"l": [], "r": []}
        timer = QTimer(win)

        def sample() -> None:
            live = win.gamepads.pad(pad.id)
            if live is not None:
                samples["l"].append((live.state.lx, live.state.ly))
                samples["r"].append((live.state.rx, live.state.ry))

        def finish() -> None:
            timer.stop()
            timer.deleteLater()
            new = dict(win.prefs.devices.get(pad.id, {}).get("pad", {}).get("drift") or {})
            for side, values in samples.items():
                if values:
                    new[side] = {"outer": 1.0, **(new.get(side) or {}), **gp.suggest_calibration(values)}
            if samples["l"] or samples["r"]:
                new["on"] = True
                save(drift=new)
                win.toast("Controle calibrado: correção de drift ligada")

        timer.timeout.connect(sample)
        timer.start(20)
        QTimer.singleShot(CALIBRATION_MS, win, finish)
        return "Medindo por 3 segundos: não toque nos analógicos"

    fields = [toggle("drift.on", "Correção de drift", d.get("on"), lambda on: save(drift={**d, "on": on}))]
    for side, title in (("l", "Analógico esquerdo"), ("r", "Analógico direito")):
        cal = d.get(side) or {}
        fields.append(slider(f"drift.{side}.inner", f"{title}: zona morta", round(cal.get("inner", 0) * 100), 0, 40,
                             lambda v, side=side: side_value(side, "inner", v), unit="%"))
        fields.append(slider(f"drift.{side}.outer", f"{title}: alcance máximo", round(cal.get("outer", 1) * 100), 60, 100,
                             lambda v, side=side: side_value(side, "outer", v), unit="%"))
    for name, title in (("lt", "Zona morta do gatilho esquerdo"), ("rt", "Zona morta do gatilho direito")):
        fields.append(slider(f"drift.{name}", title, round(float(d.get(name, 0)) * 100), 0, 30,
                             lambda v, name=name: save(drift={**d, name: v / 100}), unit="%"))
    fields.append(press("drift.calibrate", "Calibrar (solte os analógicos)", calibrate, primary=True))
    fields.append(press("drift.reset", "Zerar correção", lambda: save(drift={"on": False})))
    status = win.gamepads.virtual_status(pad.id)
    if status:
        fields.append(info(status))
    return section("Correção de drift", fields, "gauge")


# ------------------------------------------------------------------------------------------------- telas
def _isengard(win: "MainWindow") -> list[dict]:
    settings = win.manager.config.isengard
    snap = win.fans.snapshot()
    values = selected_values(snap, settings)

    def saved() -> None:
        win.manager.save()
        win.isengard_page.refresh()

    def sensor(name: str, value: str) -> str:
        settings[name] = value
        saved()
        return "Sensor escolhido"

    def transmit(on: bool) -> str:
        win.isengard.set_transmission_enabled(on)
        saved()
        return "Display do Isengard " + ("ligado" if on else "pausado")

    def interval(value: str) -> str:
        win.isengard_page.display_refresh_interval.setValue(float(value))
        return ""

    def screen(action: str, done: str) -> str:
        win.isengard.request(action)
        saved()
        return done

    fields = [toggle("isen.screen", "Tela ligada", win.isengard.screen_on(),
                     lambda on: screen("on" if on else "off", "Tela " + ("ligada" if on else "desligada"))),
              press("isen.wake", "Acordar a tela", lambda: screen("pulse", "Acordando a tela")),
              toggle("isen.enabled", "Enviar dados para o display", win.isengard.transmission_enabled(), transmit)]
    for name, title, options, current in (
            ("temperature_sensor", "Temperatura", temperature_options(snap, win.manager.config.fans), values["temperature"]),
            ("pump_rpm_sensor", "Bomba (RPM)", pump_rpm_options(snap, win.manager.config.fans), values["pump_rpm"]),
            ("fan_rpm_sensor", "Fans (RPM)", fan_rpm_options(snap, win.manager.config.fans), values["fan_rpm"])):
        now = "" if current is None else f" (agora {current:.0f})"
        fields.append(choice(f"isen.{name}", title + now, settings.get(name) or "", [("", "Nenhum"), *options],
                             lambda v, name=name: sensor(name, v)))
    steps = [("0.5", "0,5 s"), ("1.0", "1 s"), ("2.0", "2 s"), ("3.0", "3 s"), ("5.0", "5 s"), ("10.0", "10 s")]
    fields.append(choice("isen.interval", "Atualizar a cada", f"{win.isengard.display_refresh_interval():.1f}",
                         steps, interval))
    return [section("Display do Isengard", fields, "monitor")]


def _round5(win: "MainWindow") -> list[dict]:
    from .. import round5_model

    page = win.round5_page
    cfg = page._round5_config()

    def theme(value: str) -> str:
        if not page.apply_theme(value):
            raise ActionError("Esse perfil da tela não existe mais.")
        return "Perfil enviado para a tela do water cooler"

    def brightness(value: int) -> str:
        page.brightness.setValue(value)
        page._brightness_changed()
        return ""

    def rotation(value: str) -> str:
        for i in range(page.rotation.count()):
            if str(page.rotation.itemData(i)) == value:
                page.rotation.setCurrentIndex(i)
        return "Giro aplicado"

    def media(value: str) -> str:
        page._user_media_selected(int(value))
        page._send_selected()
        return "Mídia enviada para a tela"

    def stop() -> str:
        page._user_stop()
        return "Tela parada"

    fields = []
    themes = round5_model.themes(cfg)
    if themes:
        fields.append(choice("lcd.theme", "Perfil da tela", page.active_theme_id(),
                             [(t["id"], t["name"]) for t in themes], theme))
    fields.append(slider("lcd.brightness", "Brilho", page.brightness.value(), 0, 100, brightness, unit="%"))
    fields.append(choice("lcd.rotation", "Giro da imagem na tela", page.rotation.currentData(),
                         [(page.rotation.itemData(i), page.rotation.itemText(i)) for i in range(page.rotation.count())],
                         rotation))
    library = [(str(i), page.media_list.item(i).text().split("\n")[0]) for i in range(page.media_list.count())]
    if library:
        fields.append(choice("lcd.media", "Mostrar da biblioteca", "", [("", "Escolha…"), *library],
                             lambda v: media(v) if v else ""))
    fields.append(toggle("lcd.games", "Funcionar com RGB ON GAME", cfg.get("game_media_enabled", False),
                         page.game_media_toggle.setChecked))
    fields.append(press("lcd.stop", "Parar de enviar", stop))
    return [section("Tela do water cooler", fields, "monitor")]
