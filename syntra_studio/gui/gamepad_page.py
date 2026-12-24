"""Página de um controle: desenho ao vivo (botões, gatilhos e analógicos em %) e ajustes do DualSense."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from .. import gamepad as gp
from .. import pad_learn, pad_vibe
from ..config import config_dir
from .battery import BatteryGauge
from .vibe_card import MotorIcon, VibeCard, Wave
from .pad_view import MotionView, PadView, photo_model
from .pages import page_scroll, section
from .raw_mouse import GAMESIR_IDS, MouseKeys, key_event
from .widgets import SegmentedTabs, AdaptiveRow, ChipGroup, ColorButton, FlowLayout, ToggleSwitch, button, label


NAMES = {
    "ps": {"south": "✕", "east": "○", "west": "□", "north": "△", "l1": "L1", "r1": "R1", "l2b": "L2", "r2b": "R2",
           "select": "Create", "start": "Options", "l3": "L3", "r3": "R3", "home": "PS", "touch": "Touchpad",
           "mute": "Mudo", "up": "↑", "down": "↓", "left": "←", "right": "→", "fn_l": "Fn esq.", "fn_r": "Fn dir.",
           "paddle_l": "Pá esq.", "paddle_r": "Pá dir."},
    "xbox": {"south": "A", "east": "B", "west": "X", "north": "Y", "l1": "LB", "r1": "RB", "l2b": "LT", "r2b": "RT",
             "select": "View", "start": "Menu", "l3": "LS", "r3": "RS", "home": "Xbox", "up": "↑", "down": "↓",
             "left": "←", "right": "→"},
    "generic": {"up": "↑", "down": "↓", "left": "←", "right": "→"},
}


def _flow(widgets) -> QWidget:
    """Botões em fila que quebra de linha quando a coluna é estreita."""
    box = QWidget()
    box.setObjectName("clear")
    fl = FlowLayout(6)
    box.setLayout(fl)
    for w in widgets:
        fl.addWidget(w)
    return box


def style_of(pad) -> str:
    return "ps" if pad.family in ("ps5", "ps4") else "xbox" if pad.family == "xbox" else "generic"


def save_pad_settings(win, pad_id: str, values: dict, edit_game: str = "", save: bool = True) -> None:
    """Guarda e aplica ajustes de um controle (no padrão ou no perfil de um jogo). ``None`` apaga a chave."""
    cfg = dict(win.prefs.devices.get(pad_id, {}).get("pad", {}))
    games = {k: dict(v) for k, v in (cfg.get("games") or {}).items()}
    for k, v in values.items():
        target = games.setdefault(edit_game, {}) if edit_game and k in gp.PROFILE_KEYS else cfg
        if v is None:
            target.pop(k, None)
        else:
            target[k] = v
    if games:
        cfg["games"] = games
    win.prefs.set_device(pad_id, pad=cfg)
    win.gamepads.apply(pad_id)
    if save:
        win.prefs.save()


class GamepadPage(QWidget):
    """Uma página por controle conectado (recriada ao trocar de controle, como a página de dispositivo)."""

    _power_done = Signal(bool, str)

    def __init__(self, win, pad_id: str) -> None:
        super().__init__()
        self.win = win
        self.pad_id = pad_id
        self._power_done.connect(self._power_finished)
        self._seen = -1.0
        self.edit_game = getattr(win, "pad_edit_game", {}).get(pad_id, "")
        self.motion = None
        pad = win.gamepads.pad(pad_id)
        self.title = label(pad.name if pad else "Controle", "devTitle")
        self.sub = label("", "muted")
        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        frame.addWidget(page_scroll(content))  # a página inteira rola: o cartão ao vivo nunca é cortado
        outer = QVBoxLayout(content)
        outer.setContentsMargins(28, 12, 22, 14)
        outer.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(0)
        head.addWidget(self.title)
        head.addWidget(self.sub)
        outer.addLayout(head)
        cfg = self._cfg()

        # -- as abas: cada uma é uma lista de blocos que aparece do lado direito --------------------
        tabs: list[tuple[str, str, list[QWidget]]] = []
        if pad is not None and pad.has_light:
            tabs.append(("luz", "Luz", [self._light_section(cfg)]))
        if pad is not None and pad.has_triggers:
            box, tl = section("Gatilhos adaptativos",
                              "\"O jogo controla\" deixa o jogo mandar nos gatilhos. Os outros ficam valendo em tudo, "
                              "inclusive fora dos jogos, até você trocar.")
            for side, name in (("l", "L2"), ("r", "R2")):
                tl.addWidget(self._trigger_row(side, name, cfg.get(f"t{side}") or {}))
            tabs.append(("gatilhos", "Gatilhos", [box]))
        vib: list[QWidget] = []
        if pad is not None and pad.has_rumble:
            vib.append(self._rumble_section(pad, cfg))
        if pad is not None and pad.family == "ps5":
            vib += [self._haptic_section(cfg), self._audio_section(cfg)]
        if vib:
            tabs.append(("vibracao", "Vibração e som" if pad.family == "ps5" else "Vibração", vib))
        if pad is not None and pad.family in ("ps5", "ps4"):
            box, ml = section("Movimento", "Giroscópio e acelerômetro: incline e gire o controle para ver os eixos.")
            self.motion = MotionView()
            ml.addWidget(self.motion)
            tabs.append(("movimento", "Movimento", [box]))
        if pad is not None and pad.edge:
            tabs.append(("extras", "Botões extras", [self._edge_section(cfg)]))
        real = pad is not None and photo_model(pad) is not None
        self.link = win.gamepads.gamesir if real else None
        self.pad_keys = MouseKeys(None, GAMESIR_IDS, self._pad_key) if real else None
        self._learner: pad_learn.Learner | None = None
        self._learn_queue: list[str] = []
        if real:
            tabs.append(("extras", "Botões extras", [self._learn_section()]))
        if pad is not None:
            tabs.append(("drift", "Correção de drift", [self._drift_section(cfg.get("drift") or {})]))
        if pad is not None and pad.family == "ps5":
            tabs.append(("perfis", "Perfis por jogo", [self._profiles_section()]))
        if pad is not None and pad.connection != "USB":
            tabs.append(("energia", "Energia", [self._power_section()]))
        tabs.append(("dicas", "Dicas", [self._tips_section(pad)]))

        icons = {"luz": "sparkles", "gatilhos": "pulse", "vibracao": "speaker", "movimento": "cycle", "extras": "puzzle",
                 "drift": "settings", "perfis": "profiles", "energia": "power", "dicas": "info"}
        self.tab_bar = SegmentedTabs([(k, t, icons[k]) for k, t, _w in tabs], "")
        outer.addWidget(self.tab_bar, 0, Qt.AlignLeft)

        # -- esquerda: o controle, sempre à vista -----------------------------------------------
        hint = ("Os botões acendem na foto de frente, inclusive LB e RB; LT e RT na de costas. L4, R4, L5, R5, M, "
                "Share e a bateria dependem do modo do controle: veja a aba Botões extras." if real else
                "Aperte qualquer botão: ele acende no desenho. Gatilhos e analógicos mostram quanto estão "
                "apertados/inclinados.")
        stage, sl = section("Ao vivo", hint)
        self.battery = BatteryGauge(self.win, width=160, low=35, middle=70)
        self.battery.setVisible(False)
        sl.addWidget(self.battery, 0, Qt.AlignHCenter)
        self.view = PadView()
        self.view.setMinimumHeight(350 if real else 430)
        sl.addWidget(self.view, 1)
        self.diag = label("", "muted", wrap=True)
        self.diag.setVisible(self.link is not None)
        self.diag.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.diag_copy = button("Copiar diagnóstico", "quiet")
        self.diag_copy.setVisible(self.link is not None)
        self.diag_copy.clicked.connect(self._copy_diag)
        self.pressed = label("Nenhum botão apertado", "muted")
        self.pressed.setAlignment(Qt.AlignHCenter)
        sl.addWidget(self.pressed)
        sl.addWidget(self.diag)
        sl.addWidget(self.diag_copy, 0, Qt.AlignHCenter)
        self.editing = label("", "muted", wrap=True)
        self.editing.setVisible(bool(self.edit_game))
        if self.edit_game:
            from ..games import GAMES_BY_ID

            self.editing.setText(f"Editando o perfil de {GAMES_BY_ID[self.edit_game].name if self.edit_game in GAMES_BY_ID else self.edit_game}: "
                                 "Luz, Gatilhos e Vibração HD valem só para este jogo.")
        sl.addWidget(self.editing)

        # -- direita: as opções da aba escolhida --------------------------------------------------
        # sem QStackedWidget (ele reserva a altura da maior aba): as abas escondidas não ocupam espaço
        self.tab_widgets: list[QWidget] = []
        self._tab_keys = [k for k, _t, _w in tabs]
        for _k, _t, widgets in tabs:
            content = QWidget()
            col = QVBoxLayout(content)
            col.setContentsMargins(0, 0, 6, 0)
            col.setSpacing(14)
            for w in widgets:
                col.addWidget(w)
            col.addStretch()
            content.setVisible(False)
            self.tab_widgets.append(content)
        right = QWidget()
        right.setObjectName("clear")
        right.setMinimumWidth(420)
        right.setMaximumWidth(760)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        for content in self.tab_widgets:
            rl.addWidget(content)
        rl.addStretch()

        body = AdaptiveRow(18)
        body.add(stage, 5)
        if real:
            body.box.setAlignment(stage, Qt.AlignTop)     # sem esticar até o fim das opções
        body.add(right, 4)
        outer.addWidget(body, 1)

        wanted = getattr(win, "pad_tab", {}).get(pad_id)
        first = wanted if wanted in self._tab_keys else (self._tab_keys[0] if self._tab_keys else "")
        self.tab_bar.changed.connect(self._show_tab)
        self.tab_bar.set_value(first)
        self._show_tab(first)

        self.view.set_theme(win.palette)
        if self.motion is not None:
            self.motion.set_theme(win.palette)
        self.refresh()

    # -- abas ------------------------------------------------------------------------------------
    def _show_tab(self, key: str) -> None:
        if key in self._tab_keys:
            for i, page in enumerate(self.tab_widgets):
                page.setVisible(i == self._tab_keys.index(key))
            if not hasattr(self.win, "pad_tab"):
                self.win.pad_tab = {}
            self.win.pad_tab[self.pad_id] = key

    def _light_section(self, cfg: dict) -> QWidget:
        box, bl = section("Luz", "A barra de luz pode seguir os efeitos do Syntra (\"Todos os dispositivos\") "
                                 "ou ficar numa cor fixa.")
        self.light = ChipGroup([("sync", "Seguir efeitos do Syntra"), ("color", "Cor fixa"), ("off", "Apagada")],
                               cfg.get("light", "sync"))
        self.light.changed.connect(lambda v: self._set(light=v))
        bl.addWidget(self.light)
        row = QHBoxLayout()
        row.addWidget(label("Cor fixa", "field"))
        self.color = ColorButton(cfg.get("color", "#5FE1FF"), "Cor da barra de luz",
                                 lambda: self.win.prefs.recent_colors, lambda: self.win.palette)
        self.color.committed.connect(lambda c: self._set(color=c, light="color"))
        self.color.changing.connect(lambda c: self._set(color=c, light="color", save=False))
        row.addWidget(self.color)
        row.addStretch()
        bl.addLayout(row)
        bl.addWidget(label("LEDs de jogador", "field"))
        players = cfg.get("players")
        self.players = ChipGroup([("keep", "Não mexer"), ("0", "Apagados"), ("1", "1"), ("2", "2"), ("3", "3"),
                                  ("4", "4")], "keep" if players is None else str(players))
        self.players.changed.connect(lambda v: self._set(players=None if v == "keep" else int(v)))
        bl.addWidget(self.players)
        bl.addWidget(label("LED do microfone", "field"))
        mute = cfg.get("mute")
        self.mute = ChipGroup([("keep", "Não mexer"), ("0", "Apagado"), ("1", "Aceso"), ("2", "Piscando")],
                              "keep" if mute is None else str(mute))
        self.mute.changed.connect(lambda v: self._set(mute=None if v == "keep" else int(v)))
        bl.addWidget(self.mute)
        return box

    def _power_section(self) -> QWidget:
        box, wl = section("Energia", "Desliga o controle sem fio (o pareamento continua; para ligar de novo, aperte o "
                                      "botão dele). Útil para ele não gastar bateria quando você sai do jogo.")
        row = QHBoxLayout()
        self.off_btn = button("Desligar controle")
        self.off_btn.clicked.connect(self._power_off)
        row.addWidget(self.off_btn)
        row.addStretch()
        wl.addLayout(row)
        return box

    def _tips_section(self, pad) -> QWidget:
        note, nl = section("Bom saber")
        text = ("Se o Steam (Steam Input) ou o DS4Windows estiverem abertos, eles também mandam no controle e podem "
                "trocar a luz e os gatilhos. ")
        if pad is not None and pad.family == "xbox":
            text = ("Controles no modo Xbox (inclusive GameSir, 8BitDo e outros) usam o desenho do Xbox. Botões extras "
                    "(pás traseiras, M1/M2) são resolvidos pelo próprio controle e não aparecem aqui.")
        elif pad is not None and pad.family == "generic":
            text = ("Este controle não está no modo Xbox: os botões aparecem numerados, na ordem que ele informa. "
                    "Se ele tiver modo Xbox/XInput (geralmente segurando um botão ao ligar), o desenho fica completo.")
        nl.addWidget(label(text, "muted", wrap=True))
        return note

    # -- ajustes -----------------------------------------------------------------------------
    def _root(self) -> dict:
        return self.win.prefs.devices.get(self.pad_id, {}).get("pad", {})

    def _cfg(self) -> dict:
        """Ajustes mostrados: os do padrão ou, editando um perfil de jogo, o perfil por cima do padrão."""
        return gp.effective_cfg(self._root(), self.edit_game)

    def _vibe_rows(self, rl: QVBoxLayout, vibe: dict) -> None:
        """Um cartão por opção: LT/RT conforme a pressão e um efeito por botão."""
        rl.addWidget(label("Conforme a pressão de LT e RT", "h2"))
        self.vibe_checks: dict[str, ToggleSwitch] = {}
        for key, title, hint, spots in (
                ("triggers", "Vibrar os gatilhos", "LT no gatilho esquerdo, RT no direito.", ((14, 8), (40, 8))),
                ("sides", "Vibrar os lados do controle", "LT vibra o lado direito, RT o esquerdo.", ((12, 27), (42, 27)))):
            card = VibeCard(title, hint, bool(vibe.get(key)), MotorIcon(self.win, spots))
            card.toggled.connect(lambda on, k=key: self._set_vibe(k, on))
            self.vibe_checks[key] = card.switch
            rl.addWidget(card)
        rl.addWidget(label("Efeitos ao apertar um botão", "h2"))
        self.vibe_buttons: dict[str, QComboBox] = {}
        for key, (title, steps) in self.win.gamepads.PATTERNS.items():
            card = VibeCard(title, "", bool((vibe.get("fx") or {}).get(key, {}).get("on")), Wave(self.win, steps))
            card.toggled.connect(lambda on, k=key: self._set_fx(k, on=on))
            combo, test = card.add_effect_row(pad_vibe.BUTTONS, pad_vibe.effect_button(vibe, key))
            combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self._set_fx(k, button=c.currentData()))
            test.clicked.connect(lambda _=False, k=key: self.win.gamepads.rumble_pattern(self.pad_id, k))
            self.vibe_checks[key], self.vibe_buttons[key] = card.switch, combo
            rl.addWidget(card)
        rl.addWidget(label("Funciona com o Syntra aberto. Os motores costumam só começar a girar com uns 10 a 20% "
                           "de pressão.", "muted", wrap=True))

    def _set_vibe(self, key: str, value) -> None:
        vibe = dict(self._cfg().get("vibe") or {})
        vibe[key] = value
        self._set(vibe=vibe)

    def _set_fx(self, key: str, **values) -> None:
        fx = dict((self._cfg().get("vibe") or {}).get("fx") or {})
        fx[key] = {**fx.get(key, {}), **values}
        self._set_vibe("fx", fx)

    def _rumble_section(self, pad, cfg: dict) -> QWidget:
        box, rl = section("Vibração", "Teste os motores e ajuste a força da vibração que os jogos mandam.")
        tests = []
        for text, lv, rv in (("Motor esquerdo (forte)", 1.0, 0.0), ("Motor direito (fraco)", 0.0, 1.0),
                             ("Os dois, fraco", .35, .35), ("Os dois, forte", 1.0, 1.0)):
            b = button(text)
            b.clicked.connect(lambda _=False, a=lv, c=rv: self.win.gamepads.rumble(self.pad_id, a, c, 0.7))
            tests.append(b)
        rl.addWidget(_flow(tests))
        if pad.family == "xbox":
            self._vibe_rows(rl, cfg.get("vibe") or {})
        else:
            rl.addWidget(label("Padrões", "field"))
            patterns = []
            for key, (text, _steps) in self.win.gamepads.PATTERNS.items():
                b = button(text)
                b.clicked.connect(lambda _=False, k=key: self.win.gamepads.rumble_pattern(self.pad_id, k))
                patterns.append(b)
            rl.addWidget(_flow(patterns))
        rl.addWidget(label("Força da vibração dos jogos", "h2"))
        for key, text in (("rumble_l", "Motor esquerdo (forte)"), ("rumble_r", "Motor direito (fraco)")):
            r = QHBoxLayout()
            r.addWidget(label(text, "field"))
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(int(cfg.get(key, 100)))
            val = label(f"{sl.value()}%", "value")
            sl.valueChanged.connect(lambda v, val=val: val.setText(f"{v}%"))
            sl.sliderReleased.connect(lambda sl=sl, key=key: self._set(**{key: sl.value()}))
            sl.valueChanged.connect(lambda v, sl=sl, key=key: None if sl.isSliderDown() else self._set(**{key: v}))
            r.addWidget(sl, 1)
            r.addWidget(val)
            rl.addLayout(r)
        rl.addWidget(label("Vale para a vibração que o jogo manda ao controle virtual (precisa da correção de drift "
                           "ligada). 0% deixa o jogo sem vibrar.", "muted", wrap=True))
        return box

    def _power_off(self) -> None:
        """Desliga o controle numa thread (listar o Bluetooth pode levar alguns segundos)."""
        self.off_btn.setEnabled(False)
        self.off_btn.setText("Desligando…")
        gamepads, pad_id = self.win.gamepads, self.pad_id

        def job() -> None:
            try:
                ok, msg = gamepads.power_off(pad_id)
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, f"Não foi possível desligar: {exc}"
            self._power_done.emit(ok, msg)

        threading.Thread(target=job, name="desligar-controle", daemon=True).start()

    def _power_finished(self, ok: bool, msg: str) -> None:
        self.off_btn.setEnabled(True)
        self.off_btn.setText("Desligar controle")
        self.win.toast(msg, "info" if ok else "error")

    def _set(self, save: bool = True, **values) -> None:
        save_pad_settings(self.win, self.pad_id, values, self.edit_game, save)
        if "light" in values and hasattr(self, "light"):
            self.light.set_value(self._cfg().get("light", "sync"))

    def _trigger_row(self, side: str, name: str, t: dict) -> QWidget:
        w = QWidget()
        w.setObjectName("clear")
        col = QVBoxLayout(w)
        col.setContentsMargins(0, 0, 0, 6)
        col.setSpacing(8)
        col.addWidget(label(name, "h2"))
        chips = ChipGroup(list(gp.TRIGGER_PRESETS.items()), t.get("preset", "game"))
        col.addWidget(chips)
        sliders = {}
        for key, text, lo, hi, val in (("strength", "Força", 1, 8, t.get("strength", 5)),
                                       ("start", "Começa em", 0, 9, t.get("start", 3)),
                                       ("freq", "Frequência", 5, 80, t.get("freq", 30))):
            row = QHBoxLayout()
            name = label(text, "field")
            name.setFixedWidth(100)
            row.addWidget(name)
            s = QSlider(Qt.Horizontal)
            s.setRange(lo, hi)
            s.setValue(int(val))
            s.setMinimumWidth(120)
            row.addWidget(s, 1)
            sliders[key] = s
            col.addLayout(row)

        def sync(_=None) -> None:
            preset = chips.value() or "game"
            for k, s in sliders.items():
                s.setEnabled(preset not in ("game", "off") and (k != "freq" or preset in ("vibrate", "gallop", "machine")))
            self._set(**{f"t{side}": {"preset": preset, **{k: s.value() for k, s in sliders.items()}}})

        chips.changed.connect(sync)
        for s in sliders.values():
            s.sliderReleased.connect(sync)
            s.valueChanged.connect(lambda _v, s=s: None if s.isSliderDown() else sync())
        preset = t.get("preset", "game")
        for k, s in sliders.items():
            s.setEnabled(preset not in ("game", "off") and (k != "freq" or preset in ("vibrate", "gallop", "machine")))
        return w

    # -- perfis por jogo ---------------------------------------------------------------------
    def _profiles_section(self) -> QWidget:
        from ..games import GAMES, GAMES_BY_ID

        box, pl = section("Perfis por jogo", "Com um jogo aberto, a luz, os LEDs, os gatilhos e os hápticos usam o "
                                             "perfil dele; ao fechar o jogo volta o padrão. Escolha o que editar:")
        games = (self._root().get("games") or {})
        opts = [("", "Padrão")] + [(g, GAMES_BY_ID[g].name if g in GAMES_BY_ID else g) for g in sorted(games)]
        chips = ChipGroup(opts, self.edit_game if self.edit_game in games else "")
        chips.changed.connect(self._edit_profile)
        pl.addWidget(chips)
        row = QHBoxLayout()
        self.game_combo = QComboBox()
        for g in GAMES:
            if g.kind != "chroma" and g.id not in games:
                self.game_combo.addItem(g.name, g.id)
        row.addWidget(self.game_combo, 1)
        add = button("Criar perfil para este jogo", "primary")
        add.clicked.connect(self._new_profile)
        row.addWidget(add)
        if self.edit_game in games:
            rm = button("Excluir este perfil")
            rm.clicked.connect(self._delete_profile)
            row.addWidget(rm)
        pl.addLayout(row)
        self.profile_now = label("", "muted", wrap=True)
        pl.addWidget(self.profile_now)
        if self.edit_game in games:
            pl.addWidget(label(f"Editando o perfil de {dict(opts).get(self.edit_game)}: Luz, Gatilhos adaptativos e "
                               "Vibração HD abaixo valem só para este jogo.", "muted", wrap=True))
        return box

    def _reload(self, game: str) -> None:
        if not hasattr(self.win, "pad_edit_game"):
            self.win.pad_edit_game = {}
        self.win.pad_edit_game[self.pad_id] = game
        QTimer.singleShot(0, lambda: self.win.go(f"pad:{self.pad_id}"))

    def _edit_profile(self, game: str) -> None:
        self._reload(game or "")

    def _new_profile(self) -> None:
        gid = self.game_combo.currentData()
        if not gid:
            return
        cfg = dict(self._root())
        games = {k: dict(v) for k, v in (cfg.get("games") or {}).items()}
        games[gid] = {k: cfg[k] for k in gp.PROFILE_KEYS if k in cfg}  # começa como cópia do padrão
        cfg["games"] = games
        self.win.prefs.set_device(self.pad_id, pad=cfg)
        self.win.prefs.save()
        self._reload(gid)

    def _delete_profile(self) -> None:
        cfg = dict(self._root())
        games = {k: dict(v) for k, v in (cfg.get("games") or {}).items() if k != self.edit_game}
        cfg["games"] = games
        self.win.prefs.set_device(self.pad_id, pad=cfg)
        self.win.prefs.save()
        self.win.gamepads.apply(self.pad_id)
        self._reload("")

    def _update_profile_now(self) -> None:
        if not hasattr(self, "profile_now"):
            return
        from ..games import GAMES_BY_ID

        g = self.win.gamepads.active_game(self.pad_id)
        self.profile_now.setText(f"Agora: perfil de {GAMES_BY_ID[g].name if g in GAMES_BY_ID else g} (jogo aberto)."
                                 if g else "Agora: padrão (nenhum jogo com perfil aberto).")

    # -- vibração HD e áudio ---------------------------------------------------------------------
    def _slider(self, lo: int, hi: int, val: int, on_change) -> tuple[QSlider, object]:
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(int(val))
        sl.setMinimumWidth(70)
        val_lbl = label(f"{sl.value()}%", "value")
        sl.valueChanged.connect(lambda v: val_lbl.setText(f"{v}%"))
        sl.sliderReleased.connect(lambda: on_change(sl.value()))
        sl.valueChanged.connect(lambda v: None if sl.isSliderDown() else on_change(v))
        return sl, val_lbl

    def _haptic_section(self, cfg: dict) -> QWidget:
        box, hl = section("Vibração HD (hápticos)",
                          "Os dois atuadores do DualSense tocam como alto-falantes de graves. Com o cabo USB, o Syntra "
                          "pode transformar o som do jogo em vibração HD, em qualquer jogo.")
        h = cfg.get("haptic") or {}
        tog = ToggleSwitch("Hápticos pelo som do jogo", bool(h.get("on")))
        tog.toggled.connect(lambda on: self._set(haptic={**(self._cfg().get("haptic") or {}), "on": on}))
        hl.addWidget(tog)
        row = QHBoxLayout()
        row.addWidget(label("Intensidade", "field"))
        sl, vl = self._slider(5, 100, h.get("gain", 50),
                              lambda v: self._set(haptic={**(self._cfg().get("haptic") or {}), "gain": v}))
        row.addWidget(sl, 1)
        row.addWidget(vl)
        hl.addLayout(row)
        hl.addWidget(label("Testar", "field"))
        row = FlowLayout(spacing=8)
        from ..pad_audio import PATTERNS

        for key, text in PATTERNS.items():
            b = button(text)
            b.clicked.connect(lambda _=False, k=key: self.win.gamepads.haptic_test(k))
            row.addWidget(b)
        hl.addLayout(row)
        self.haptic_status = label("", "muted", wrap=True)
        hl.addWidget(self.haptic_status)
        hl.addWidget(label("Só pelo cabo USB (no Bluetooth o Windows não dá acesso ao áudio do controle). A saída de "
                           "som padrão do Windows precisa ser outra (fone, monitor, caixas): o Syntra ouve o som dela.",
                           "muted", wrap=True))
        return box

    def _audio_section(self, cfg: dict) -> QWidget:
        box, al = section("Som e microfone", "Microfone, alto-falante e fone do próprio controle.")
        al.addWidget(label("Microfone", "h2"))
        self.mic_tog = ToggleSwitch("Microfone mudo", self.win.gamepads.mic_muted(self.pad_id))
        self.mic_tog.toggled.connect(self._mic_toggled)
        al.addWidget(self.mic_tog)
        btn = ToggleSwitch("O botão de mudo do controle liga/desliga o microfone", bool(cfg.get("mute_button", True)))
        btn.toggled.connect(lambda on: self._set(mute_button=on))
        al.addWidget(btn)
        for key, title, default in (("mic_vol", "Volume do microfone", 80), ("spk_vol", "Volume do alto-falante", 70),
                                    ("hp_vol", "Volume do fone (P2 do controle)", 80)):
            if key == "spk_vol":
                al.addWidget(label("Alto-falante", "h2"))
                spk = ToggleSwitch("Som do PC também no alto-falante do controle", bool(cfg.get("spk_pc")))
                spk.toggled.connect(lambda on: self._set(spk_pc=on))
                al.addWidget(spk)
            if key == "hp_vol":
                al.addWidget(label("Fone", "h2"))
            row = QHBoxLayout()
            row.addWidget(label(title, "field"))
            sl, vl = self._slider(0, 100, cfg.get(key, default), lambda v, k=key: self._set(**{k: v}))
            row.addWidget(sl, 1)
            row.addWidget(vl)
            al.addLayout(row)
            if key == "spk_vol":
                row = QHBoxLayout()
                t = button("Testar alto-falante")
                t.clicked.connect(lambda: self.win.gamepads.speaker_test(self.pad_id))
                row.addWidget(t)
                row.addStretch()
                al.addLayout(row)
        al.addWidget(label("O microfone e o fone aparecem no Windows como \"DualSense Wireless Controller\" (só no "
                           "cabo USB). Mudo e volumes valem nos dois modos de conexão.", "muted", wrap=True))
        return box

    def _mic_toggled(self, on: bool) -> None:
        self.win.gamepads.set_mic(self.pad_id, on)
        self._set(mic_mute=on)

    # -- botões traseiros do Edge ----------------------------------------------------------------
    def _edge_section(self, cfg: dict) -> QWidget:
        box, el = section("Botões extras (DualSense Edge)",
                          "Pás traseiras e botões Fn: escolha uma tecla do teclado (funciona sempre) ou um botão de "
                          "controle (funciona com a correção de drift ligada, pelo controle virtual).")
        remap = dict(cfg.get("remap") or {})
        for src, title in gp.EXTRA_BUTTONS.items():
            row = QHBoxLayout()
            name = label(title, "field")
            name.setFixedWidth(170)
            row.addWidget(name)
            combo = QComboBox()
            combo.addItem("Nada", "")
            for k, name in gp.PAD_TARGETS.items():
                combo.addItem(f"Controle: {name}", f"pad:{k}")
            for k in gp.KEYS:
                combo.addItem(f"Tecla {k}", f"key:{k}")
            i = combo.findData(remap.get(src, ""))
            combo.setCurrentIndex(max(0, i))
            combo.currentIndexChanged.connect(lambda _i, c=combo, s=src: self._set_remap(s, c.currentData()))
            row.addWidget(combo, 1)
            el.addLayout(row)
        return box

    # -- GameSir: ensinar os botões extras ----------------------------------------------------
    def _learn_section(self) -> QWidget:
        box, el = section("Botões extras",
                          "O Windows não diz qual é L4, R4, L5, R5, M ou Share. L4 e R4 já vêm reconhecidos pelas teclas de "
                          "trocar de música que mandam; nos outros, clique em ensinar e aperte o botão: o "
                          "Syntra guarda o que ele manda e passa a acender na foto com esta página aberta.")
        self.learn_rows: dict[str, tuple] = {}
        for name, title in pad_learn.BUTTONS.items():
            row = QHBoxLayout()
            lab = label(title)
            lab.setMinimumWidth(56)
            info = label("", "muted", wrap=True)
            teach = button("Ensinar", "quiet")
            teach.clicked.connect(lambda _=False, n=name: self._learn([n]))
            row.addWidget(lab)
            row.addWidget(info, 1)
            row.addWidget(teach)
            el.addLayout(row)
            self.learn_rows[name] = (info, teach)
        row = QHBoxLayout()
        self.learn_all = button("Ensinar todos", "primary")
        self.learn_all.clicked.connect(self._learn_all_clicked)
        forget = button("Esquecer", "quiet")
        forget.clicked.connect(lambda: self._set(extras=None) or self._show_learned())
        row.addWidget(self.learn_all)
        row.addWidget(forget)
        row.addStretch()
        el.addLayout(row)
        self.mode_note = label("", "muted", wrap=True)
        self.mode_note.setVisible(False)
        el.addWidget(self.mode_note)
        self._show_learned()
        return box

    def _show_learned(self) -> None:
        taught = self._cfg().get("extras") or {}
        saved = pad_learn.with_paddles(taught)
        waiting = self._learner.target if self._learner else ""
        names = NAMES["xbox"]
        for name, (info, teach) in self.learn_rows.items():
            signal = saved.get(name)
            text = "ainda não ensinado" if signal is None else pad_learn.describe(signal, names)
            if signal and signal != taught.get(name):
                text += " (reconhecido sozinho; se os lados estiverem trocados, ensine de novo)"
            if signal and pad_learn.usable(signal) and list(saved.values()).count(signal) > 1:
                text += " (o mesmo de outro botão: não dá para separar)"
            info.setText(f"Aperte {pad_learn.BUTTONS[name]} agora…" if name == waiting else text)
            teach.setEnabled(not waiting)
        self.learn_all.setText("Parar" if waiting else "Ensinar todos")

    def _learn_all_clicked(self) -> None:
        if self._learner:
            self._stop_learning()
        else:
            self._learn(list(pad_learn.BUTTONS))

    def _learn(self, names: list[str]) -> None:
        self._learn_queue = list(names)
        self._next_lesson()

    def _next_lesson(self) -> None:
        now = time.monotonic()
        self._learner = (pad_learn.Learner(self._learn_queue.pop(0), self._down_now(now), now)
                         if self._learn_queue else None)
        self._show_learned()

    def _stop_learning(self) -> None:
        self._learner, self._learn_queue = None, []
        self._show_learned()

    def _down_now(self, now: float) -> frozenset:
        pad = self.win.gamepads.pad(self.pad_id)
        common = {f"pad:{b}" for b in pad.state.buttons if b not in pad_learn.BUTTONS} if pad else set()
        return self.link.signals(now) | common

    def _learn_tick(self, now: float) -> None:
        if self._learner is None:
            return
        signal = self._learner.feed(self._down_now(now), now)
        if signal is not None:
            self._set(extras={**(self._cfg().get("extras") or {}), self._learner.target: signal})
            self._next_lesson()

    def _pad_key(self, packet: bytes) -> None:
        event = key_event(packet)
        if event is not None:
            self.link.hold(f"tecla:{event[0]}", event[1], time.monotonic())

    def _set_remap(self, src: str, action: str) -> None:
        remap = dict(self._cfg().get("remap") or {})
        if action:
            remap[src] = action
        else:
            remap.pop(src, None)
        self._set(remap=remap)

    # -- correção de drift -------------------------------------------------------------------
    def _drift_section(self, d: dict) -> QWidget:
        box, dl = section("Correção de drift",
                          "Zona morta e centro calibrado para analógicos que mexem sozinhos. Solte os analógicos e "
                          "clique em Calibrar: o Syntra mede o drift e ajusta a zona morta.")
        self._cal_until = 0.0
        self._cal = {"l": [], "r": []}
        self.drift_on = ToggleSwitch("Correção de drift", bool(d.get("on")))
        self.drift_on.toggled.connect(lambda on: self._set_drift(on=on))
        dl.addWidget(self.drift_on)
        self.drift_sliders: dict[str, QSlider] = {}
        self.drift_live: dict[str, object] = {}
        for side, title in (("l", "Analógico esquerdo"), ("r", "Analógico direito")):
            cal = d.get(side) or {}
            head = QHBoxLayout()
            head.addWidget(label(title, "h2"))
            head.addStretch()
            self.drift_live[side] = label("", "muted")
            head.addWidget(self.drift_live[side])
            dl.addLayout(head)
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            for r, (key, text, lo, hi, val) in enumerate((("inner", "Zona morta", 0, 40, round(cal.get("inner", 0) * 100)),
                                           ("outer", "Alcance máximo", 60, 100, round(cal.get("outer", 1) * 100)))):
                grid.addWidget(label(text, "field"), r, 0)
                sl = QSlider(Qt.Horizontal)
                sl.setRange(lo, hi)
                sl.setValue(int(val))
                sl.setMinimumWidth(70)
                sl.valueChanged.connect(lambda _v, sd=side: self._drift_sliders_changed(sd))
                grid.addWidget(sl, r, 1)
                val_lbl = label(f"{sl.value()}%", "value")
                sl.valueChanged.connect(lambda v, lb=val_lbl: lb.setText(f"{v}%"))
                grid.addWidget(val_lbl, r, 2)
                self.drift_sliders[f"{side}.{key}"] = sl
            dl.addLayout(grid)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        for r, (side, text) in enumerate((("lt", "Zona morta do gatilho E"), ("rt", "Zona morta do gatilho D"))):
            grid.addWidget(label(text, "field"), r, 0)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 30)
            sl.setValue(round(float(d.get(side, 0)) * 100))
            sl.valueChanged.connect(lambda _v: self._drift_sliders_changed(None))
            grid.addWidget(sl, r, 1)
            val_lbl = label(f"{sl.value()}%", "value")
            sl.valueChanged.connect(lambda v, lb=val_lbl: lb.setText(f"{v}%"))
            grid.addWidget(val_lbl, r, 2)
            self.drift_sliders[side] = sl
        dl.addLayout(grid)
        row = QHBoxLayout()
        self.cal_btn = button("Calibrar (solte os analógicos)", "primary")
        self.cal_btn.clicked.connect(self._start_calibration)
        row.addWidget(self.cal_btn)
        reset = button("Zerar")
        reset.clicked.connect(self._reset_drift)
        row.addWidget(reset)
        row.addStretch()
        dl.addLayout(row)
        self.cal_result = label("", "muted", wrap=True)
        dl.addWidget(self.cal_result)
        self.virtual_info = label("", "muted", wrap=True)
        dl.addWidget(self.virtual_info)
        row = QHBoxLayout()
        self.drivers_btn = button("Instalar drivers (Ajustes)")
        self.drivers_btn.clicked.connect(self._open_drivers)
        row.addWidget(self.drivers_btn)
        row.addStretch()
        dl.addLayout(row)
        dl.addWidget(label("Com a correção ligada, o Syntra cria um controle de Xbox virtual já corrigido para os "
                           "jogos e esconde o real com o HidHide (precisa do ViGEmBus e do HidHide, em Ajustes > "
                           "Drivers e programas). Desligada, não existe controle virtual. Recursos próprios do "
                           "DualSense (gatilhos adaptativos e vibração HD no jogo) não passam pelo controle virtual; "
                           "anti-cheats podem implicar com controle virtual.", "muted", wrap=True))
        self._update_virtual_info()
        return box

    def _update_virtual_info(self) -> None:
        if not hasattr(self, "virtual_info"):
            return
        from .. import drivers

        self.virtual_info.setText(self.win.gamepads.virtual_status(self.pad_id))
        missing = not (drivers.vigembus_installed() and drivers.hidhide_installed())
        self.drivers_btn.setVisible(missing and self.drift_on.isChecked())

    def _open_drivers(self) -> None:
        self.win.go("settings")
        self.win.settings_page.show_tab("integrations")

    def _drift_cfg(self) -> dict:
        return dict(self._cfg().get("drift") or {})

    def _set_drift(self, **values) -> None:
        d = self._drift_cfg()
        d.update(values)
        self._set(drift=d)
        self._seen = -1

    def _drift_sliders_changed(self, _side) -> None:
        d = self._drift_cfg()
        for side in ("l", "r"):
            cal = dict(d.get(side) or {})
            cal["inner"] = self.drift_sliders[f"{side}.inner"].value() / 100
            cal["outer"] = self.drift_sliders[f"{side}.outer"].value() / 100
            d[side] = cal
        d["lt"] = self.drift_sliders["lt"].value() / 100
        d["rt"] = self.drift_sliders["rt"].value() / 100
        self._set(drift=d, save=False)
        self.win.prefs.save()
        self._seen = -1

    def _start_calibration(self) -> None:
        self._cal = {"l": [], "r": []}
        self._cal_until = time.monotonic() + 2.5
        self.cal_btn.setEnabled(False)
        self.cal_result.setText("Medindo… não toque nos analógicos.")

    def _finish_calibration(self) -> None:
        self._cal_until = 0.0
        self.cal_btn.setEnabled(True)
        d = self._drift_cfg()
        parts, sugg = [], []
        for side, name in (("l", "esquerdo"), ("r", "direito")):
            samples = self._cal[side]
            if not samples:
                continue
            res = gp.suggest_calibration(samples)
            cal = dict(d.get(side) or {})
            cal.update(res)
            cal.setdefault("outer", 1.0)
            d[side] = cal
            parts.append(f"{name} {round(gp.drift_amount(samples) * 100)}%")
            sugg.append(f"{name} {round(res['inner'] * 100)}%")
            for key in ("inner", "outer"):
                sl = self.drift_sliders[f"{side}.{key}"]
                sl.blockSignals(True)
                sl.setValue(round(cal[key] * 100))
                sl.blockSignals(False)
        if not parts:
            self.cal_result.setText("Não chegou leitura do controle. Confira se ele está conectado.")
            return
        d["on"] = True
        self.drift_on.blockSignals(True)
        self.drift_on.setChecked(True)
        self.drift_on.blockSignals(False)
        self._set(drift=d)
        self._seen = -1
        self.cal_result.setText(f"Drift medido (analógico solto): {', '.join(parts)}. Zona morta ajustada: "
                                f"{', '.join(sugg)}. Correção ligada.")

    def _reset_drift(self) -> None:
        self._set(drift={"on": False})
        for key, sl in self.drift_sliders.items():
            sl.blockSignals(True)
            sl.setValue(100 if key.endswith("outer") else 0)
            sl.blockSignals(False)
        self.drift_on.blockSignals(True)
        self.drift_on.setChecked(False)
        self.drift_on.blockSignals(False)
        self.cal_result.setText("Correção zerada.")
        self._seen = -1

    def corrected(self, pad):
        d = self._cfg().get("drift") or {}
        return gp.apply_drift(pad.state, d) if d.get("on") else pad.state

    # -- ao vivo (chamado pelo relógio de 40 ms da janela) ------------------------------------
    def _diag_text(self) -> str:
        saved = self._cfg().get("extras") or {}
        taught = ", ".join(f"{pad_learn.BUTTONS[n]}={saved[n]}" for n in pad_learn.BUTTONS if n in saved) or "nenhum"
        return f"{self.link.status()}\n{self.win.gamepads.xinput_battery_note()}\nbotões ensinados: {taught}"

    def _copy_diag(self) -> None:
        text = self._diag_text()
        QGuiApplication.clipboard().setText(text)
        try:
            (config_dir() / "gamesir-diagnostico.txt").write_text(text, encoding="utf-8")
        except OSError:
            pass   # a cópia na área de transferência já basta
        self.win.toast("Diagnóstico copiado: é só colar na conversa.", "success")

    def tick(self) -> None:
        self._tick()

    def _tick(self) -> None:
        if not self.isVisible():
            return
        pad = self.win.gamepads.pad(self.pad_id)
        if pad is None:
            self.sub.setText("Controle desconectado")
            self.view.set_pad(None)
            return
        if self._cal_until:
            st = pad.state
            self._cal["l"].append((st.lx, st.ly))
            self._cal["r"].append((st.rx, st.ry))
            if time.monotonic() >= self._cal_until:
                self._finish_calibration()
        now = time.monotonic()
        self._learn_tick(now)
        # 1x por segundo e nunca por cima de um texto selecionado (senão não dá para copiar à mão)
        if self.link is not None and now - getattr(self, "_diag_at", 0) > 1.0 and not self.diag.hasSelectedText():
            self._diag_at = now
            self.diag.setText(self._diag_text())
            self.mode_note.setVisible(self.link.silent)
            if self.link.silent and not self.mode_note.text():
                self.mode_note.setText(
                    "O controle está no modo PC, e nele não informa a bateria. Para trocar para o modo Xbox, segure os "
                    "botões Xbox + Share por 3 segundos (instrução da GameSir) e deixe esta página aberta: a porcentagem "
                    "aparece aqui. A mesma combinação volta ao modo PC.")
        if now - getattr(self, "_vinfo_at", 0) > 1.0:
            self._vinfo_at = now
            self._update_virtual_info()
            self._update_profile_now()
            if hasattr(self, "haptic_status"):
                self.haptic_status.setText(self.win.gamepads.audio_status())
            if hasattr(self, "mic_tog"):
                m = self.win.gamepads.mic_muted(self.pad_id)
                if m != self.mic_tog.isChecked():
                    self.mic_tog.blockSignals(True)
                    self.mic_tog.setChecked(m)
                    self.mic_tog.blockSignals(False)
        vib = self.win.gamepads.vibration(self.pad_id)
        if vib != (0.0, 0.0) or self.view.vib != (0.0, 0.0):
            self.view.vib = vib
            self.view.update()
        if pad.updated != self._seen:
            self._seen = pad.updated
            self._draw(pad)
            names = NAMES.get(style_of(pad), {})
            s = pad.state
            parts = [names.get(b, b) for b in sorted(s.buttons)] + [f"Botão {n}" for n in s.raw_buttons]
            self.pressed.setText("Apertado: " + ", ".join(parts) if parts else "Nenhum botão apertado")
            self._update_sub(pad)

    def _draw(self, pad) -> None:
        cfg = self._cfg()
        state = self.corrected(pad)
        raw = pad.state if state is not pad.state else None
        light = None
        if pad.has_light:
            rgb = self.win.gamepads.output_for(self.pad_id).lightbar
            light = QColor(*rgb) if rgb else None
        mute = cfg.get("mute")
        if mute is None and pad.family == "ps5" and self.win.gamepads.mic_muted(self.pad_id):
            mute = 1
        self.view.set_pad(pad, state, raw, light, cfg.get("players"), mute)
        if self.motion is not None:
            self.motion.set_motion(pad.state.gyro, pad.state.accel)
        for side in ("l", "r"):
            lab = self.drift_live.get(side) if hasattr(self, "drift_live") else None
            if lab is None:
                continue
            rx, ry = (pad.state.lx, pad.state.ly) if side == "l" else (pad.state.rx, pad.state.ry)
            cx, cy = (state.lx, state.ly) if side == "l" else (state.rx, state.ry)
            r_mag, c_mag = round(min(1, (rx * rx + ry * ry) ** .5) * 100), round(min(1, (cx * cx + cy * cy) ** .5) * 100)
            lab.setText(f"agora: {r_mag}% cru → {c_mag}% corrigido" if raw is not None else f"agora: {r_mag}%")

    def _update_sub(self, pad) -> None:
        bits = [{"ps5": "PlayStation 5", "ps4": "PlayStation 4", "xbox": "Modo Xbox", "generic": "Genérico"}[pad.family],
                pad.connection]
        s = pad.state
        self.sub.setText(" · ".join(bits))
        self._update_battery(pad)

    def _update_battery(self, pad) -> None:
        """Só o desenho e a porcentagem (pedido do usuário). No XInput o Windows informa degraus: 5, 30, 65 ou 100;
        quando não informa o nível, aparece "Sem leitura"."""
        s = pad.state
        self.battery.set_level(s.battery, s.charging, "Com fio" if s.battery is None and s.charging else "")
        known = pad.family == "xbox" or s.battery is not None or s.charging
        if photo_model(pad):                     # no G7 Pro a bateria vai no desenho, em cima dos dois controles
            self.view.set_battery(self.battery)
            self.battery.setVisible(False)
        else:
            self.battery.setVisible(known)

    def refresh(self, source=None) -> None:
        pad = self.win.gamepads.pad(self.pad_id)
        if pad is not None:
            self.title.setText(self.win.prefs.device_name(self.pad_id, pad.name))
            self._draw(pad)
            self._update_sub(pad)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.link is not None:
            self.link.start()
            self.pad_keys.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self.link is not None:
            self.link.stop()
            self.pad_keys.stop()
            self._stop_learning()

    def set_theme(self, p) -> None:
        self.view.set_theme(p)
        if self.motion is not None:
            self.motion.set_theme(p)
