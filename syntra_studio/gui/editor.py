"""Editor de iluminação (efeito, cores, brilho, velocidade, direção) e a prévia das cores.

O mesmo editor serve para "Todos os dispositivos", para um dispositivo e para
cada saída com efeito próprio; muda só o alvo (``Target``).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from .. import canvas_fx
from ..color import RGB
from ..devices.base import Device
from ..effects import EFFECTS_BY_ID, EffectState, render
from ..layers import apply_layers, key_input, parse_layers
from .effect_tiles import SWATCHES, EffectTiles, HueStrip, Swatch
from .ucal_preview import DEFAULT_PALETTE, native_preview
from .widgets import ChipGroup, ColorButton, Section, button, icon_pixmap, label

if TYPE_CHECKING:
    from .app import MainWindow

APP_EFFECTS = [("off", "Desligado"), ("static", "Estático"), ("gradient", "Gradiente"), ("breathing", "Respiração"),
               ("rainbow", "Arco-íris"), ("spectrum", "Ciclo de cores"), ("color_wave", "Onda de cor"),
               ("starlight", "Estrelas"), ("canvas", "Canvas"), ("custom", "Pintar teclas")]


def norm_mode(mode: str | None) -> str:
    """A configuração aceita "static" (sem prefixo) como "sw:static"."""
    mode = mode or "sw:static"
    return mode if ":" in mode else f"sw:{mode}"


def mode_info(device: Device | None, mode: str) -> dict:
    """O que o modo aceita: nº de cores, velocidade, direção, brilho; e se é do dispositivo."""
    mode = norm_mode(mode)
    kind, _, eff = mode.partition(":")
    hw = {e.id: e for e in device.hardware_effects()}.get(eff) if (kind == "hw" and device) else None
    if hw:
        return {"hw": True, "effect": eff, "name": hw.name, "colors": hw.colors, "speed": hw.has_speed,
                "direction": hw.has_direction, "brightness": hw.has_brightness}
    info = EFFECTS_BY_ID.get(eff) or EFFECTS_BY_ID["static"]
    return {"hw": False, "effect": info.id, "name": dict(APP_EFFECTS).get(info.id, info.name), "colors": info.colors,
            "speed": info.animated, "direction": False, "brightness": info.id != "off"}


def _approx(name: str, has_colors: bool) -> str:
    n = name.lower()
    for keys, eff in ((("off", "deslig"), "off"), (("breath", "respira", "pulse"), "breathing"),
                      (("star", "twinkle", "sparkle"), "starlight"), (("spectrum", "cycle", "ciclo"), "spectrum"),
                      (("wave", "onda", "rainbow", "marquee", "chase"), "rainbow"), (("static", "direct"), "static")):
        if any(k in n for k in keys):
            return eff
    return "static" if has_colors else "rainbow"


def _rgb(values) -> list[RGB]:
    out = []
    for v in values or []:
        try:
            out.append(RGB.from_hex(v))
        except ValueError:
            pass
    return out


def _ucal_native_preview(settings, device: Device, info: dict, t: float) -> dict[int, list[RGB]] | None:
    """Efeito nativo do Ucal Pro: desenha com a paleta de 7 cores e a cor escolhida (aproximação do firmware)."""
    if getattr(device, "kind", "") != "ucal" or not info["hw"] or not device.zones:
        return None
    effect = str(info["effect"])
    zone = device.zones[0]
    brightness = max(0.12, float(settings.brightness))
    if effect == "global":  # modo legado: uma cor só
        colors = _rgb(settings.colors) or [RGB(255, 255, 255)]
        return {0: [colors[0].scaled(brightness)] * zone.led_count}
    if not effect.startswith("native_"):
        return None
    palette = _rgb(getattr(settings, "palette", None))
    if len(palette) != 7:  # ainda sem a leitura do teclado: a cor principal no 1º lugar, as de fábrica no resto
        main = _rgb(settings.colors)[:1]
        palette = (main + DEFAULT_PALETTE[1:]) if main else list(DEFAULT_PALETTE)
    slot = int(getattr(settings, "color_slot", 0) or 0)
    return {0: native_preview(int(effect.removeprefix("native_")), zone, t, palette, slot,
                              float(settings.speed), brightness)}


def preview_time(settings, device: Device, t: float) -> float:
    """Instante da prévia na tela.

    Aparelho que grava a luz na memória mostra a mesma "foto" parada que recebe (t = 0). O efeito nativo do Ucal
    Pro, porém, roda no firmware do teclado: a prévia dele anima, senão a barra e o mapa de teclas ficariam
    congelados num único quadro."""
    if not getattr(device, "static_only", False):
        return t
    if getattr(device, "kind", "") == "ucal":
        info = mode_info(device, settings.mode)
        if info["hw"] and str(info["effect"]).startswith("native_"):
            return t
    return 0.0


def preview_frame(settings, device: Device, t: float, state: EffectState, canvas=None) -> dict[int, list[RGB]]:
    """Cores para as faixas de luz, igual ao que o motor envia (modos do dispositivo: aproximação)."""
    info = mode_info(device, settings.mode)
    native = _ucal_native_preview(settings, device, info, t)
    if native is not None:
        return native
    eff = _approx(info["name"], bool(info["colors"])) if info["hw"] else info["effect"]
    colors = _rgb(settings.colors)
    custom = _rgb(settings.custom) if eff == "custom" else None
    out = {}
    for zi, z in enumerate(device.zones):
        zs = None if info["hw"] else (settings.zones or {}).get(str(zi))
        if zs:
            zinfo = mode_info(None, zs.get("mode", "sw:static"))
            if zinfo["effect"] == "canvas" and canvas is not None:
                zc = _rgb(zs.get("colors")) or colors
                out[zi] = canvas.sample(device.id, zi, z, t, zc[0] if zc else RGB(255, 255, 255),
                                        zc[1] if len(zc) > 1 else RGB(0, 0, 0), float(zs.get("speed", settings.speed)),
                                        max(0.12, float(zs.get("brightness", settings.brightness))))
                continue
            out[zi] = render(zinfo["effect"], zi, z, t, _rgb(zs.get("colors")) or colors, float(zs.get("speed", settings.speed)),
                             max(0.12, float(zs.get("brightness", settings.brightness))), None, state)
        else:
            if eff == "canvas" and canvas is not None:
                out[zi] = canvas.sample(device.id, zi, z, t, colors[0] if colors else RGB(255, 255, 255),
                                        colors[1] if len(colors) > 1 else RGB(0, 0, 0), settings.speed,
                                        max(0.12, settings.brightness))
                continue
            out[zi] = render(eff, zi, z, t, colors, settings.speed, max(0.12, settings.brightness), custom, state)
    lay = parse_layers(getattr(settings, "layers", None)) if not info["hw"] else []
    if lay:  # a prévia mostra as camadas também (a tecla acende na tela enquanto você digita)
        inp = key_input()
        now = time.monotonic()
        inp.poll(now)
        for zi, z in enumerate(device.zones):
            if z.matrix and zi in out:
                out[zi] = apply_layers(z, out[zi], lay, now, inp)
    return out


class Target:
    """Onde o editor lê e grava: um objeto com mode, colors, speed, brightness, direction."""

    def __init__(self, get: Callable[[], dict], put: Callable[[dict], None]) -> None:
        self.get = get
        self.put = put


def settings_target(s) -> Target:
    def get():
        return {"mode": s.mode, "colors": list(s.colors), "speed": s.speed, "brightness": s.brightness,
                "direction": s.direction, "palette": list(getattr(s, "palette", [])),
                "color_slot": getattr(s, "color_slot", 0)}

    def put(changes: dict):
        for k, v in changes.items():
            setattr(s, k, v)
    return Target(get, put)


def speed_to_slider(speed: float) -> int:
    return max(1, min(100, round(1 + (float(speed) - 0.1) * 99 / 3.9)))


def slider_to_speed(v: int) -> float:
    return round(0.1 + (v - 1) * 3.9 / 99, 2)


# blocos da tela de Iluminação: os do app mais alguns efeitos do Canvas que combinam com a mesa inteira
STUDIO_EFFECTS = [("static", "Estático"), ("breathing", "Respiração"), ("gradient", "Gradiente"),
                  ("rainbow", "Arco-íris"), ("spectrum", "Ciclo de cores"), ("color_wave", "Onda"),
                  ("starlight", "Estrelas"), ("fx:screen", "Tela"), ("fx:cyber_rain", "Chuva"),
                  ("fx:hyperspace", "Meteoros"), ("fx:matrix", "Matrix"), ("fx:fireplace", "Fogo"),
                  ("fx:arctic", "Gelo"), ("fx:aurora", "Aurora"), ("off", "Desligado")]


class ColorPad(QWidget):
    """Barra de matiz e cores prontas para a cor principal."""

    def __init__(self, pick: Callable[[str, bool], None]) -> None:
        super().__init__()
        self.setObjectName("clear")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        self.hue = HueStrip()
        self.hue.picking.connect(lambda c: pick(c, False))
        self.hue.picked.connect(lambda c: pick(c, True))
        col.addWidget(self.hue)
        row = QHBoxLayout()
        row.setSpacing(4)
        for color in SWATCHES:
            s = Swatch(color)
            s.clicked.connect(lambda _=False, c=color: pick(c, True))
            row.addWidget(s)
        row.addStretch()
        col.addLayout(row)


class LightingEditor(QWidget):
    """Com ``loose`` a tela monta as peças (efeitos, cores, controles) onde quiser; ``studio`` é a de "Todos"."""

    def __init__(self, win: "MainWindow", target: Target, on_change: Callable[[bool], None],
                 device: Device | None = None, allow_hw: bool = False, allow_custom: bool = False,
                 studio: bool = False, loose: bool = False) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win = win
        self.target = target
        self.on_change = on_change
        self.device = device
        self.studio = studio
        loose = loose or studio
        self._block = False
        self.galleries: list[EffectTiles] = []
        hw = device.hardware_effects() if (device and allow_hw) else []

        if studio:
            self.chips = EffectTiles(STUDIO_EFFECTS, 5)
        else:
            self.chips = EffectTiles([(k, t) for k, t in APP_EFFECTS if allow_custom or k != "custom"], 5 if loose else 0)
        self.chips.changed.connect(self._pick)
        self.hw = None
        if hw:
            self.hw = QComboBox()
            self.hw.setAccessibleName("Modos do próprio dispositivo")
            self.hw.addItem("Escolher um modo do dispositivo…", "")
            for e in hw:
                self.hw.addItem(e.name, f"hw:{e.id}")
            self.hw.currentIndexChanged.connect(lambda *_: self.hw.currentData() and self._set_mode(self.hw.currentData()))
            self.hw_note = label("Modos do dispositivo rodam no próprio firmware e continuam com o app fechado.", "small",
                                 wrap=True)

        self.colors_label = label("Cores", "field")
        colors = QHBoxLayout()
        colors.setSpacing(8)
        recent = lambda: win.prefs.recent_colors
        pal = lambda: win.palette
        self.c1 = ColorButton("#a98bff", "Cor principal", recent, pal)
        self.c2 = ColorButton("#ff3fae", "Segunda cor", recent, pal)
        for i, b in enumerate((self.c1, self.c2)):
            b.changing.connect(lambda c, i=i: self._set_color(i, c, final=False))
            b.committed.connect(lambda c, i=i: self._set_color(i, c, final=True))
            colors.addWidget(b)
        colors.addStretch()
        self.colors_box = QWidget()
        self.colors_box.setObjectName("clear")
        self.colors_box.setLayout(colors)
        colors.setContentsMargins(0, 0, 0, 0)

        # Paleta de 7 cores do efeito nativo do teclado (Ucal): editar cada cor e escolher qual o efeito usa
        self.palette_box = None
        self.pal_buttons: list[ColorButton] = []
        self.slot_chips = None
        slots = int(getattr(device, "palette_slots", 0) or 0) if hw else 0
        if slots:
            self.palette_box = QWidget()
            self.palette_box.setObjectName("clear")
            pv = QVBoxLayout(self.palette_box)
            pv.setContentsMargins(0, 0, 0, 0)
            pv.setSpacing(8)
            pv.addWidget(label("Cores do teclado", "field"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(8)
            for i in range(slots):
                b = ColorButton("#ffffff", f"Cor {i + 1} do teclado", recent, pal, keep_color_when_disabled=True)
                b.changing.connect(lambda c, i=i: self._set_palette(i, c, final=False))
                b.committed.connect(lambda c, i=i: self._set_palette(i, c, final=True))
                self.pal_buttons.append(b)
                grid.addWidget(b, i // 2, i % 2)
            pv.addLayout(grid)
            pv.addWidget(label("Cor que o efeito usa", "field"))
            self.slot_chips = ChipGroup([(str(i), f"Cor {i + 1}") for i in range(slots)] + [(str(slots), "Multicolor")])
            self.slot_chips.changed.connect(lambda k: self._set_slot(int(k)))
            pv.addWidget(self.slot_chips)
            pv.addWidget(label("As 7 cores são gravadas no teclado junto com o efeito, como no software do fabricante.",
                               "small", wrap=True))
            # o teclado pode não ter cores gravadas para um efeito: aviso e atalho para as cores padrão (nada é inventado)
            self.palette_note = label("", "warn", wrap=True)
            self.palette_note.setVisible(False)
            pv.addWidget(self.palette_note)
            self.palette_defaults = button("Usar cores padrão", "quiet")
            self.palette_defaults.setVisible(False)
            self.palette_defaults.clicked.connect(self._use_default_palette)
            pv.addWidget(self.palette_defaults, 0, Qt.AlignLeft)

        self.bright_label = label("Brilho", "field")
        self.bright, self.bright_value, bright_row = self._slider("Brilho", 0, 100)
        self.speed_label = label("Velocidade", "field")
        self.speed, self.speed_value, speed_row = self._slider("Velocidade", 1, 100)
        self.dir_label = label("Direção", "field")
        self.direction = ChipGroup([("1", "←  Esquerda para direita"), ("2", "→  Direita para esquerda")])
        self.direction.changed.connect(lambda k: self._put({"direction": int(k)}, True))
        self.note = label("", "small", wrap=True)
        self.speed_row, self.bright_row = speed_row, bright_row

        self.sliders = Section()  # brilho, velocidade e direção num painel
        grid = QGridLayout(self.sliders)
        grid.setContentsMargins(18, 12, 18, 12)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnMinimumWidth(1, 86)
        grid.setColumnStretch(2, 1)
        self.slider_icons = []
        for row, (icon, text, widget) in enumerate((("sun", self.bright_label, bright_row),
                                                    ("gauge", self.speed_label, speed_row),
                                                    ("cycle", self.dir_label, self.direction))):
            mark = label()
            self.slider_icons.append((mark, icon))
            grid.addWidget(mark, row, 0)
            grid.addWidget(text, row, 1)
            grid.addWidget(widget, row, 2)

        self.pad = None
        if loose:
            self.pad = ColorPad(lambda c, final: self._set_color(0, c, final))
            self.no_colors = label("", "small", wrap=True)
            # filhos do editor até a tela posicionar: peça sem pai vira janela solta ao ficar visível
            for piece in (self.chips, self.hw, getattr(self, "hw_note", None), self.colors_label, self.colors_box,
                          self.pad, self.no_colors, self.sliders, self.note, self.palette_box):
                if piece is not None:
                    piece.setParent(self)
        else:
            col = QVBoxLayout(self)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(12)
            col.addWidget(self.chips)
            if self.hw is not None:
                row = QHBoxLayout()
                row.addWidget(label("Do dispositivo", "field"))
                row.addWidget(self.hw, 1)
                col.addLayout(row)
                col.addWidget(self.hw_note)
            row = QHBoxLayout()
            row.setSpacing(14)
            row.addWidget(self.colors_label)
            row.addWidget(self.colors_box, 1)
            col.addLayout(row)
            col.addWidget(self.sliders)
            col.addWidget(self.note)
        self.refresh()

    def add_gallery(self, tiles: EffectTiles) -> None:
        """Outra grade de efeitos que segue a mesma escolha (aba Dinâmico)."""
        self.galleries.append(tiles)
        tiles.changed.connect(self._pick)

    def _pick(self, key: str) -> None:
        if not key.startswith("fx:"):
            native = getattr(self.device, "native_for_app_effect", None)
            hw_id = native(key) if (native is not None and self.hw is not None) else None
            self._set_mode(f"hw:{hw_id}" if hw_id else f"sw:{key}")  # o teclado roda sozinho o que ele sabe rodar
            slot = self.device.app_effect_color_slot(key) if hw_id and hasattr(self.device, "app_effect_color_slot") else None
            if slot is not None:
                self._put({"color_slot": slot}, True)  # depois da troca: a troca traz a cor guardada no teclado
            return
        source = key[3:]
        canvas = self.win.manager.canvas
        if source in canvas_fx.BY_ID:
            canvas.config["last_fx"] = source
        canvas.config["source"] = source
        self.win.canvas_feed.apply()
        self.win._save_timer.start()
        self._set_mode("sw:canvas")

    def _slider(self, name: str, lo: int, hi: int):
        box = QWidget()
        box.setObjectName("clear")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setAccessibleName(name)
        v = label("", "value")
        v.setMinimumWidth(44)
        v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(s, 1)
        lay.addWidget(v)
        s.valueChanged.connect(lambda *_: self._slid(final=not s.isSliderDown()))
        s.sliderReleased.connect(lambda: self._slid(final=True))
        return s, v, box

    # -- estado -------------------------------------------------------------
    def refresh(self, mixed_colors: bool = False) -> None:
        d = self.target.get()
        info = mode_info(self.device, d["mode"])
        self._block = True
        value = None if info["hw"] else info["effect"]
        app_for = getattr(self.device, "app_effect_for_native", None)
        if info["hw"] and app_for is not None:
            value = app_for(str(info["effect"]))  # modo do teclado com bloco equivalente: o bloco acende
        if value == "canvas":
            source = f"fx:{self.win.manager.canvas.source}"
            if any(source in t.buttons for t in [self.chips, *self.galleries]):
                value = source
        for tiles in [self.chips, *self.galleries]:
            tiles.set_value(value)
        for mark, icon in self.slider_icons:
            mark.setPixmap(icon_pixmap(icon, self.win.palette.text, 20))
        if self.hw is not None:
            self.hw.setCurrentIndex(max(0, self.hw.findData(norm_mode(d["mode"]))) if info["hw"] else 0)
        cs = list(d["colors"]) + ["#ffffff", "#ff3fae"]
        self.c1.set_color(cs[0], mixed=mixed_colors)
        self.c2.set_color(cs[1])
        if not self.bright.isSliderDown():
            self.bright.setValue(round(float(d["brightness"]) * 100))
        if not self.speed.isSliderDown():
            self.speed.setValue(speed_to_slider(d["speed"]))
        self.direction.set_value(str(d.get("direction", 1) if d.get("direction") in (1, 2) else 1))
        self._block = False
        n = info["colors"]
        use_palette = self.palette_box is not None and info["hw"] and n > 0
        if self.palette_box is not None:
            self.palette_box.setVisible(use_palette)
            if use_palette:
                self._block = True
                pal = (list(d.get("palette") or []) + ["#ffffff"] * len(self.pal_buttons))[:len(self.pal_buttons)]
                for b, c in zip(self.pal_buttons, pal):
                    b.set_color(c)
                self.slot_chips.set_value(str(min(int(d.get("color_slot", 0) or 0), len(self.pal_buttons))))
                self._block = False
        self.colors_label.setVisible(n > 0 and not use_palette)
        self.colors_box.setVisible(n > 0 and not use_palette)
        self.c2.setVisible(n > 1)
        if self.pad is not None:
            self.pad.setVisible(n > 0 and not use_palette)
            self.pad.hue.set_color(cs[0])
            self.no_colors.setText("A luz está desligada." if info["effect"] in ("off", "native_0") else
                                   "Este modo já traz as próprias cores.")
            self.no_colors.setVisible(n == 0)
        for (mark, _), pair, shown in zip(self.slider_icons, ((self.bright_label, self.bright_row),
                                          (self.speed_label, self.speed_row), (self.dir_label, self.direction)),
                                          (info["brightness"], info["speed"], info["direction"])):
            for w in (mark, *pair):
                w.setVisible(shown)
        self.sliders.setVisible(info["brightness"] or info["speed"] or info["direction"])
        missing = [n for n, ok in (("brilho", info["brightness"]), ("velocidade", info["speed"])) if not ok and info["hw"]]
        notes = []
        if missing:
            notes.append(f"Este modo do dispositivo não permite ajustar {' nem '.join(missing)}.")
        if not info["hw"] and getattr(self.device, "static_only", False):
            # aparelho que guarda a luz na memória (Ucal): o que não tem modo equivalente vira imagem parada
            notes.append("Cada tecla é gravada com a cor pintada (imagem por tecla)." if info["effect"] == "custom" else
                         "Este efeito é do app: no teclado ele é gravado como uma imagem por tecla, sem animação. "
                         "Para um efeito que roda no próprio teclado, escolha Desligado, Estático, Respiração, "
                         "Arco-íris, Estrelas ou um modo do dispositivo.")
        elif not info["hw"] and info["speed"]:
            notes.append("Efeito animado pelo app: mantenha o Syntra Studio aberto (pode ficar na bandeja).")
        self.note.setText(" ".join(notes))
        self.note.setVisible(bool(notes))
        self.bright_value.setText(f"{self.bright.value()}%")
        self.speed_value.setText(f"{self.speed.value()}%")

    # -- alterações ---------------------------------------------------------
    def _put(self, changes: dict, final: bool) -> None:
        if self._block:
            return
        self.target.put(changes)
        self.refresh()
        self.on_change(final)

    def _set_mode(self, mode: str) -> None:
        self._put({"mode": mode}, True)

    def _set_color(self, i: int, color: str, final: bool) -> None:
        d = self.target.get()
        cs = (list(d["colors"]) + ["#ffffff", "#ff3fae"])[:2]
        cs[i] = color
        changes = {"colors": cs}
        if mode_info(self.device, d["mode"])["effect"] == "off":
            changes["mode"] = "sw:static"  # escolher cor com a luz apagada acende
        if final:
            self.win.remember_color(color)
        self._put(changes, final)

    def _palette_changes(self, palette: list[str], slot: int) -> dict:
        active = palette[slot] if 0 <= slot < len(palette) else palette[0]
        return {"palette": palette, "color_slot": slot, "colors": [active, *self.target.get()["colors"][1:2]]}

    def _set_palette(self, i: int, color: str, final: bool) -> None:
        d = self.target.get()
        n = len(self.pal_buttons)
        pal = (list(d.get("palette") or []) + ["#ffffff"] * n)[:n]
        pal[i] = color
        if final:
            self.win.remember_color(color)
        self._put(self._palette_changes(pal, min(int(d.get("color_slot", 0) or 0), n)), final)

    def _set_slot(self, slot: int) -> None:
        d = self.target.get()
        n = len(self.pal_buttons)
        pal = (list(d.get("palette") or []) + ["#ffffff"] * n)[:n]
        self._put(self._palette_changes(pal, slot), True)

    def set_palette_note(self, text: str) -> None:
        """Aviso sob as 7 cores (ex.: o teclado não tem cores gravadas para este efeito)."""
        if self.palette_box is None:
            return
        self.palette_note.setText(text)
        self.palette_note.setVisible(bool(text))
        self.palette_defaults.setVisible(bool(text))

    def _use_default_palette(self) -> None:
        d = self.target.get()
        self._put(self._palette_changes([c.to_hex() for c in DEFAULT_PALETTE], int(d.get("color_slot", 0) or 0)), True)

    def _slid(self, final: bool) -> None:
        self.bright_value.setText(f"{self.bright.value()}%")
        self.speed_value.setText(f"{self.speed.value()}%")
        self._put({"brightness": self.bright.value() / 100, "speed": slider_to_speed(self.speed.value())}, final)
