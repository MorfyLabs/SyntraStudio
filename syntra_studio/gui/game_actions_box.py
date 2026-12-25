"""Cartão "Ações do jogo": cada ação com a sua cor e tecla (dá para trocar apertando a nova)."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from .. import game_actions
from .health_marker import HealthMarker
from .widgets import ColorButton, Section, ToggleSwitch, button, label

WAIT_TEXT = "Aperte a tecla… (Esc cancela)"
EFFECT_NAMES = {"move": "tecla acesa", "hold": "tecla acesa enquanto segura", "ult": "explosão em todos os aparelhos",
                "skill": "onda colorida", "dodge": "risco rápido", "jump": "toque de luz", "attack": "faísca",
                "heal": "brilho de cura", "reload": "barra enchendo", "use": "toque de luz", "swap": "troca de cor",
                "boost": "turbo"}


NO_HEALTH = {"eafc", "rocketleague", "forza5"}  # jogos sem vida


class GameActionsBox(Section):
    def __init__(self, win, info) -> None:
        super().__init__()
        self.win = win
        self.info = info
        self.key_buttons: dict[str, object] = {}
        self._capture: str | None = None
        self._armed = False  # só vale tecla apertada depois que o clique no botão foi solto
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Ações do jogo", "h2"))
        head.addStretch()
        self.switch = ToggleSwitch("", win.games.actions_on(info.id))
        self.switch.setAccessibleName("Reagir às ações")
        self.switch.toggled.connect(self._toggled)
        head.addWidget(self.switch)
        root.addLayout(head)
        note = ("Cada tecla fica na cor da ação e, ao apertar com o jogo na frente, os aparelhos fazem o efeito. "
                "Trocou a tecla no jogo? Troque aqui também.")
        if info.id == "dota2":
            note += " As habilidades só acendem quando o jogo diz que estão prontas."
        elif info.kind == "process" or info.kind == "chroma":
            note += " O jogo não informa a recarga: o efeito sai quando você aperta."
        root.addWidget(label(note, "muted", wrap=True))

        self.screen_switch = None
        if info.kind in ("process", "chroma") and info.processes and info.id != "dota2":
            row = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label("Reagir à tela em todo o RGB", "field"))
            col.addWidget(label("Cores do jogo na placa, fans, memória e periféricos, e efeito de dano, explosão e "
                                "morte. É um palpite pela imagem: pode errar em cena muito vermelha ou escura.",
                                "muted", wrap=True))
            row.addLayout(col, 1)
            self.screen_switch = ToggleSwitch("", win.games.screen_on(info.id))
            self.screen_switch.setAccessibleName("Reagir à tela")
            self.screen_switch.toggled.connect(self._screen_toggled)
            row.addWidget(self.screen_switch)
            root.addLayout(row)
            if info.id not in NO_HEALTH:
                self.health = HealthMarker(win, info, self._save)
                root.addWidget(self.health)

        self.rows = QWidget()  # fechado de fábrica: o cartão fica baixo
        self.rows.setObjectName("clear")
        grid = QGridLayout(self.rows)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        for i, action in enumerate(win.games.actions_for(info.id)):
            col = ColorButton(action.color.to_hex(), f"Cor de {action.name}", lambda: win.prefs.recent_colors,
                              lambda: win.palette)
            col.committed.connect(lambda c, a=action.id: self._color(a, c))
            name = label(action.name)
            name.setToolTip("Efeito: " + EFFECT_NAMES.get(action.kind, action.kind))
            key = button(game_actions.keys_text(action.keys), "quiet", tip="Trocar a tecla")
            key.setMinimumWidth(110)
            key.clicked.connect(lambda _=False, a=action.id: self.capture(a))
            self.key_buttons[action.id] = key
            row, column = i // 2, (i % 2) * 3
            grid.addWidget(col, row, column)
            grid.addWidget(name, row, column + 1)
            grid.addWidget(key, row, column + 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(4, 1)
        root.addWidget(self.rows)
        self.rows.hide()

        foot = QHBoxLayout()
        self.more = button("Ver teclas e cores")
        self.more.clicked.connect(lambda: self.show_rows(self.rows.isHidden()))
        foot.addWidget(self.more)
        if info.id == "rocketleague":
            foot.addWidget(label("Seu nome no jogo", "field"))
            self.name_edit = QLineEdit(str(win.games.config.get("rl_name") or ""))
            self.name_edit.setPlaceholderText("para mostrar o seu turbo e o seu time")
            self.name_edit.setMaxLength(64)
            self.name_edit.editingFinished.connect(self._rl_name)
            foot.addWidget(self.name_edit, 1)
        foot.addStretch()
        self.reset = button("Teclas de fábrica", "quiet")
        self.reset.clicked.connect(self._reset)
        self.reset.hide()
        foot.addWidget(self.reset)
        root.addLayout(foot)

    def show_rows(self, on: bool) -> None:
        if not on:
            self.stop_capture()
        self.rows.setVisible(on)
        self.reset.setVisible(on)
        self.more.setText("Esconder teclas" if on else "Ver teclas e cores")

    def _save(self) -> None:
        self.win._save_timer.start()

    def _toggled(self, on: bool) -> None:
        self.win.games.set_actions_on(self.info.id, on)
        self._save()

    def _screen_toggled(self, on: bool) -> None:
        self.win.games.set_screen_on(self.info.id, on)
        self._save()

    def _color(self, action_id: str, color: str) -> None:
        self.win.games.set_action(self.info.id, action_id, color=color)
        self.win.remember_color(color)
        self._save()

    def _rl_name(self) -> None:
        self.win.games.config["rl_name"] = self.name_edit.text().strip()
        self._save()

    def _refresh_keys(self) -> None:
        for action in self.win.games.actions_for(self.info.id):
            btn = self.key_buttons.get(action.id)
            if btn is not None:
                btn.setText(game_actions.keys_text(action.keys))

    def _reset(self) -> None:
        self.stop_capture()
        self.win.games.reset_actions(self.info.id)
        self._save()
        self._refresh_keys()

    # -- troca de tecla --------------------------------------------------------
    def capture(self, action_id: str) -> None:
        self.stop_capture()
        self._capture, self._armed = action_id, False
        self.key_buttons[action_id].setText(WAIT_TEXT)
        self._timer.start()

    def stop_capture(self) -> None:
        self._timer.stop()
        if self._capture is not None:
            self._capture = None
            self._refresh_keys()

    def _poll(self) -> None:
        if not self.isVisible():
            self.stop_capture()
            return
        down = self.win.games.inputs.down([vk for _label, vk in game_actions.KEYS.values()])
        if not self._armed:
            self._armed = not down
        elif down:
            self.assign([game_actions.VK_TOKEN[v] for v in sorted(down) if v in game_actions.VK_TOKEN][:1])

    def assign(self, keys: list[str]) -> None:
        """Grava a tecla escolhida na ação que está esperando (Esc cancela)."""
        action_id = self._capture
        if action_id is None or not keys:
            return
        if keys != ["esc"]:
            self.win.games.set_action(self.info.id, action_id, keys=keys)
            self._save()
        self.stop_capture()
