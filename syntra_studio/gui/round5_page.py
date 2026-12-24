"""Página nativa ROUND5: biblioteca, prévia, monitoramento e transmissão de mídia.

Mapa dos componentes (0.8.9):

- ``syntra_studio/round5_model.py`` (sem Qt): migração de ``config.round5``, rotação só na tela
  (``rotation_preview``) e só no WC (``rotation_lcd``), playlists de mídia por jogo (RGB ON GAME), catálogo e
  formatação dos widgets de sensor.
- ``gui/lcd/frames.py``: recorte para o painel, rotação do quadro e JPEG adaptativo.
- ``gui/lcd/layout_canvas.py``: editor arrastável dos widgets e renderização do layout.
- ``gui/lcd/game_media.py``: mídia por jogo (RGB ON GAME): controlador que troca a mídia do LCD com o jogo
  aberto, reaproveitando ``_media_selected``/``_send_selected`` desta página, e o editor da playlist de cada jogo.
- ``gui/lcd/library_grid.py``: grade de miniaturas da biblioteca (cartões com selo do tipo, decodificação em
  segundo plano). ``gui/lcd/stage.py``: palco da prévia na proporção do painel e ``FlowLayout`` dos chips.
- Esta página: cabeçalho do controlador, abas, biblioteca e o caminho de reprodução/envio
  (GIF/vídeo/imagem → quadro → LCD). O estilo dela fica em ``theme._round5_rules`` (``objectName="round5Page"``).
"""
from __future__ import annotations

import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QImage, QImageReader, QMovie, QPixmap
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFontComboBox, QFrame, QGridLayout, QHBoxLayout, QListView, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QRadioButton, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QTabWidget, QToolButton,
    QLineEdit, QVBoxLayout, QWidget,
)

from . import dialogs
from .. import config as config_module
from .. import overlay as overlay_module
from .. import round5_model as model
from ..isengard import fan_rpm_options, pump_rpm_options, temperature_options
from ..round5 import Round5Status, normalize_render_mode, resolve_display_rotation
from ..round5_model import MEDIA_EXTENSIONS
from .lcd.frames import JpegEncoder, rotate_frame, rotate_preview
from .lcd.game_media import GameMediaController
from .lcd.layout_canvas import DraggableLayoutTextItem, LayoutCanvas
from .lcd.library_grid import (
    KIND_LABEL, KIND_ROLE, MISSING_ROLE, TILE_SIZE, MediaTileDelegate, ThumbnailLoader, display_name, media_kind,
)
from .lcd.stage import AspectStage, FlowLayout
from .pages import page_base, section
from .smooth_buttons import SoftToolButton
from .widgets import SegmentedTabs, pick_color, ToggleSwitch, button, label, repolish

if TYPE_CHECKING:
    from .app import MainWindow

log = logging.getLogger(__name__)

__all__ = ["Round5Page", "DraggableLayoutTextItem", "MEDIA_EXTENSIONS"]


class Round5Page(QWidget):
    """Editor de conteúdo do LCD ROUND5, sem abrir ou depender do R5ync."""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        if model.normalize_config(self._round5_config()):
            # Migra a rotação única antiga para rotation_lcd/rotation_preview e completa o layout.
            self.win.manager.save()
        self._last_tick = 0.0
        self._last_sensor_sync = 0.0
        self._last_video_frame_at = 0.0
        self._encoder = JpegEncoder(82)
        self._sending = False
        self._layout_only = False
        self._media_background = QImage()
        self._paused = False
        self._movie: QMovie | None = None
        self._source_image = QImage()
        self._preview_frame = QImage()
        self._selected_path: Path | None = None
        self._video_problem = ""

        page, lay = page_base(
            label("ROUND5 Zephyro", "devTitle"),
            "Painel LCD · mídia, monitoramento e personalização",
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        self.setObjectName("round5Page")   # escopo do estilo desta página (theme.py)
        self._thumbs = ThumbnailLoader(self)
        self._thumbs.loaded.connect(self._thumb_loaded)

        lay.addWidget(self._build_header())

        self.tabs = QTabWidget()
        self.tabs.setObjectName("r5Tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()  # quem aparece são as abas do app (``tab_bar``)
        self.display_tab = QWidget()
        self.library_tab = QWidget()
        self.monitor_tab = QWidget()
        self.layout_tab = QWidget()
        self.themes_tab = QWidget()
        self._build_display_tab()
        self._build_library_tab()
        self._build_monitor_tab()
        self._build_layout_tab()
        self._build_themes_tab()
        named = ((self.display_tab, "Tela", "monitor"), (self.themes_tab, "Perfis", "profiles"),
                 (self.layout_tab, "Editor", "palette"), (self.library_tab, "Biblioteca", "image"),
                 (self.monitor_tab, "Monitoramento", "pulse"))
        for tab, name, _icon in named:
            self.tabs.addTab(tab, name)
        self.tab_bar = SegmentedTabs([(str(i), name, icon) for i, (_t, name, icon) in enumerate(named)], "0")
        self.tab_bar.changed.connect(lambda key: self.tabs.setCurrentIndex(int(key)))
        self.tabs.currentChanged.connect(lambda i: self.tab_bar.set_value(str(i)))
        lay.addWidget(self.tab_bar, 0, Qt.AlignLeft)
        lay.addWidget(self.tabs, 1)
        lay.addStretch(0)

        # Sem QAudioOutput: o LCD não tem som. A saída com volume 0 ainda
        # decodificava o áudio e abria o dispositivo de som do Windows à toa,
        # mais um ponto que depende de driver no caminho do vídeo.
        self.player = QMediaPlayer(self)
        self.video_sink = QVideoSink(self)
        self.player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._video_frame)
        self.player.errorOccurred.connect(self._player_error)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self._layout_refresh_timer = QTimer(self)
        self._layout_refresh_timer.setInterval(500)
        self._layout_refresh_timer.timeout.connect(self._layout_timer_tick)
        # RGB ON GAME: troca a mídia do LCD enquanto um jogo vinculado está aberto (gui/lcd/game_media.py).
        self.game_media = GameMediaController(self)
        self.refresh()

    def _build_header(self) -> QFrame:
        """Cartão de estado do controlador: ponto de status, modelo, mensagem e dados do LCD em chips."""
        card = QFrame()
        card.setObjectName("r5Header")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(14)
        self.status_dot = label("", "r5Dot")
        self.status_dot.setFixedSize(12, 12)
        self.status_dot.setProperty("state", "warn")
        self._dot_state = "warn"
        top.addWidget(self.status_dot, 0, Qt.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.device_model = label("ROUND5 Zephyro", "h2")
        titles.addWidget(self.device_model)
        self.connection = label("Aguardando identificação do LCD…", "muted", wrap=True)
        titles.addWidget(self.connection)
        top.addLayout(titles, 1)
        self.game_media_toggle = ToggleSwitch("Funcionar com RGB ON GAME",
                                              bool(self._round5_config().get("game_media_enabled", False)))
        self.game_media_toggle.setMaximumWidth(280)
        self.game_media_toggle.setToolTip("Com um jogo aberto, o LCD mostra as mídias escolhidas nas opções do jogo "
                                          "(página RGB ON GAME). Ao fechar o jogo, volta à mídia de antes.")
        self.game_media_toggle.toggled.connect(self._game_media_toggled)
        if hasattr(self.win, "theme_widget"):
            self.win.theme_widget(self.game_media_toggle)
        top.addWidget(self.game_media_toggle, 0, Qt.AlignVCenter)
        self.scan_btn = button("Procurar novamente")
        self.scan_btn.clicked.connect(self._scan)
        top.addWidget(self.scan_btn, 0, Qt.AlignVCenter)
        outer.addLayout(top)

        chips = FlowLayout(spacing=8)
        self._device_chips = [label("", "r5Chip") for _ in range(5)]
        for chip in self._device_chips:
            chip.hide()
            chips.addWidget(chip)
        outer.addLayout(chips)

        # Só aparece com texto: motivo da falha quando o controlador não é encontrado.
        self.device_details = label("", "small", wrap=True)
        self.device_details.hide()
        outer.addWidget(self.device_details)
        return card

    def _game_media_toggled(self, on: bool) -> None:
        self._round5_config()["game_media_enabled"] = bool(on)
        self.win.manager.save()
        self.win.toast("ROUND5 com RGB ON GAME " + ("ligado" if on else "desligado"))
        games = getattr(self.win, "games_page", None)
        if games is not None:
            games.refresh()

    def _sync_game_media_toggle(self) -> None:
        on = bool(self._round5_config().get("game_media_enabled", False))
        if self.game_media_toggle.isChecked() != on:
            self.game_media_toggle.blockSignals(True)
            self.game_media_toggle.setChecked(on)
            self.game_media_toggle.blockSignals(False)

    def _update_device_header(self, status: Round5Status) -> None:
        """Atualiza ponto de status, modelo, chips e motivo da falha a partir do estado do controlador."""
        detected = bool(status.detected)
        state = "ok" if detected else ("error" if status.error else "warn")
        if state != self._dot_state:
            self._dot_state = state
            self.status_dot.setProperty("state", state)
            repolish(self.status_dot)
        self.device_model.setText(status.model if detected and status.model else "ROUND5 Zephyro")
        if detected:
            texts = [
                f"Porta {status.port}",
                f"{status.width} × {status.height}",
                f"Firmware {status.firmware}",
                f"{status.max_frame_kb} KiB · {status.live_rate} FPS",
                f"Giro no WC {self._lcd_rotation_angle()}°",
            ]
            detail = ""
        else:
            texts = []
            detail = status.error or ""
        for index, chip in enumerate(self._device_chips):
            text = texts[index] if index < len(texts) else ""
            if chip.text() != text:
                chip.setText(text)
            chip.setVisible(bool(text))
        if self.device_details.text() != detail:
            self.device_details.setText(detail)
        self.device_details.setVisible(bool(detail))
        self.stage.relayout()   # o formato do painel pode ter mudado

    def _build_display_tab(self) -> None:
        self._display_box = QBoxLayout(QBoxLayout.LeftToRight, self.display_tab)
        self._display_box.setContentsMargins(0, 4, 0, 4)
        self._display_box.setSpacing(18)

        # -- esquerda: palco com a pré-visualização na proporção real do LCD --------------
        self.stream_pill = label("Parado", "r5Pill")
        self.stream_pill.setProperty("state", "idle")
        preview_box, preview_layout = section(
            "Pré-visualização",
            "O conteúdo é redimensionado para a resolução informada pelo próprio LCD.",
            action=self.stream_pill,
        )
        self.preview = label("Nenhuma mídia selecionada", "r5Screen", wrap=True)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(160, 160)
        # QLabel inclui o tamanho do pixmap no sizeHint por padrão. Ignorá-lo
        # impede que a prévia aumente a cada atualização de frame.
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.preview.setScaledContents(False)
        self.stage = AspectStage(self.preview, self._preview_aspect)
        preview_layout.addWidget(self.stage, 1)

        info = QHBoxLayout()
        info.setSpacing(10)
        self.media_badge = label("", "r5Badge")
        self.media_badge.hide()
        info.addWidget(self.media_badge)
        self.now_playing = label("Nenhuma mídia selecionada", "muted")
        self.now_playing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # nome longo não alarga o palco
        info.addWidget(self.now_playing, 1)
        preview_layout.addLayout(info)
        self._display_box.addWidget(preview_box, 5)

        # -- direita: reprodução, imagem e rotações em blocos separados ------------------
        self.side_panel = QWidget()
        self.side_panel.setObjectName("clear")
        self.side_panel.setMinimumWidth(330)
        self.side_panel.setMaximumWidth(440)
        side = QVBoxLayout(self.side_panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(14)

        controls, controls_layout = section("Reprodução")
        controls_layout.setContentsMargins(20, 14, 20, 16)
        controls_layout.setSpacing(10)
        self.send_btn = button("Enviar para o LCD", "primary")
        self.send_btn.setMinimumHeight(40)
        self.send_btn.clicked.connect(self._send_selected)
        controls_layout.addWidget(self.send_btn)
        media_row = QHBoxLayout()
        media_row.setSpacing(8)
        self.pause_btn = button("Pausar")
        self.pause_btn.clicked.connect(self._pause)
        self.stop_btn = button("Parar")
        self.stop_btn.clicked.connect(self._user_stop)
        media_row.addWidget(self.pause_btn, 1)
        media_row.addWidget(self.stop_btn, 1)
        controls_layout.addLayout(media_row)
        side.addWidget(controls)

        image, image_layout = section("Imagem")
        image_layout.setContentsMargins(20, 14, 20, 16)
        image_layout.setSpacing(8)
        brightness_head = QHBoxLayout()
        brightness_head.addWidget(label("Brilho", "r5Field"))
        brightness_head.addStretch()
        self.brightness = QSlider(Qt.Horizontal)
        self.brightness.setRange(0, 100)
        self.brightness.setValue(int((self.win.manager.config.round5 or {}).get("brightness", 100)))
        self.brightness.setAccessibleName("Brilho do LCD ROUND5")
        self.brightness_value = label(f"{self.brightness.value()}%", "value")
        brightness_head.addWidget(self.brightness_value)
        self.brightness.valueChanged.connect(lambda value: self.brightness_value.setText(f"{value}%"))
        self.brightness.sliderReleased.connect(self._brightness_changed)
        image_layout.addLayout(brightness_head)
        image_layout.addWidget(self.brightness)
        image_layout.addSpacing(4)
        image_layout.addWidget(label("FPS / qualidade", "r5Field"))
        self.render_mode_combo = QComboBox()
        self.render_mode_combo.addItem("Desempenho · 25 FPS", "highPerformance")
        self.render_mode_combo.addItem("Equilibrado · 30 FPS", "balanced")
        self.render_mode_combo.addItem("Qualidade · até 60 FPS", "highQuality")
        mode_index = self.render_mode_combo.findData(self.win.round5.render_mode())
        self.render_mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 1)
        self.render_mode_combo.currentIndexChanged.connect(self._render_mode_changed)
        image_layout.addWidget(self.render_mode_combo)
        side.addWidget(image)

        # Dois giros independentes: um só para a prévia do app, outro só para o LCD do WC.
        rotation, rotation_layout = section("Rotação")
        rotation_layout.setContentsMargins(20, 14, 20, 16)
        rotation_layout.setSpacing(8)
        self.preview_rotation = QComboBox()
        self.preview_rotation.setAccessibleName("Girar só a pré-visualização na tela do app")
        self.preview_rotation.setToolTip(
            "Gira apenas a pré-visualização mostrada aqui no app. Não muda o que é enviado ao LCD do WC."
        )
        for angle in model.ROTATION_ANGLES:
            self.preview_rotation.addItem("Sem giro" if angle == 0 else f"{angle}°", angle)
        index = self.preview_rotation.findData(model.preview_rotation(self._round5_config()))
        self.preview_rotation.setCurrentIndex(index if index >= 0 else 0)
        self.preview_rotation.currentIndexChanged.connect(self._preview_rotation_changed)
        self._rotation_block(
            rotation_layout, "APP", "app", "Girar só na tela", self.preview_rotation,
            "Só a pré-visualização aqui no app.",
        )
        rotation_layout.addWidget(self._divider())

        self.rotation = QComboBox()
        self.rotation.setAccessibleName("Girar só o quadro enviado ao LCD do WC")
        self.rotation.setToolTip(
            "Gira apenas o quadro enviado ao LCD do WC. A pré-visualização do app não é afetada."
        )
        self.rotation.addItem("Automática (hardware)", "auto")
        for angle in model.ROTATION_ANGLES:
            self.rotation.addItem(f"{angle}° manual", angle)
        saved_rotation = model.lcd_rotation(self._round5_config())
        rotation_index = self.rotation.findData(saved_rotation)
        self.rotation.setCurrentIndex(rotation_index if rotation_index >= 0 else 0)
        self.rotation.currentIndexChanged.connect(self._rotation_changed)
        self._rotation_block(
            rotation_layout, "LCD", "lcd", "Girar só no WC", self.rotation,
            "Só o quadro enviado ao LCD do WC.",
        )
        side.addWidget(rotation)
        side.addStretch(1)
        self._display_box.addWidget(self.side_panel, 2)

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("line")
        return line

    @staticmethod
    def _rotation_block(parent_layout, badge: str, kind: str, title: str, combo: QComboBox, caption: str) -> None:
        head = QHBoxLayout()
        head.setSpacing(8)
        tag = label(badge, "r5Badge")
        tag.setProperty("kind", kind)
        head.addWidget(tag)
        head.addWidget(label(title, "r5Field"), 1)
        parent_layout.addLayout(head)
        parent_layout.addWidget(combo)
        parent_layout.addWidget(label(caption, "small", wrap=True))

    def _preview_aspect(self) -> tuple[int, int]:
        """Proporção do painel; com giro de 90°/270° na prévia a largura e a altura trocam."""
        width, height = self._panel_size()
        angle = self._preview_rotation_angle() if hasattr(self, "preview_rotation") else 0
        return (height, width) if angle in (90, 270) else (width, height)

    def _reflow_display(self) -> None:
        """Duas colunas em janela larga; empilha o palco sobre os controles quando estreita."""
        if not hasattr(self, "_layout_body"):   # a página ainda está sendo montada
            return
        narrow = self.width() < 900
        direction = QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        if self._display_box.direction() != direction:
            self._display_box.setDirection(direction)
            self.side_panel.setMaximumWidth(16777215 if narrow else 440)
        # Editor de widgets: a lista passa para cima das propriedades quando falta largura.
        body_narrow = self.width() < 1150
        body_direction = QBoxLayout.TopToBottom if body_narrow else QBoxLayout.LeftToRight
        if self._layout_body.direction() != body_direction:
            self._layout_body.setDirection(body_direction)
            if body_narrow:
                self.layout_side.setMinimumWidth(0)
                self.layout_side.setMaximumWidth(16777215)
            else:
                self.layout_side.setFixedWidth(430)

    def _build_library_tab(self) -> None:
        layout = QVBoxLayout(self.library_tab)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(12)

        actions = QWidget()
        actions.setObjectName("clear")
        actions_row = QHBoxLayout(actions)
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(8)
        self.add_media_btn = button("Adicionar arquivos", "primary")
        self.add_media_btn.clicked.connect(self._add_media)
        self.remove_media_btn = button("Remover da biblioteca")
        self.remove_media_btn.clicked.connect(self._remove_media)
        actions_row.addWidget(self.add_media_btn)
        actions_row.addWidget(self.remove_media_btn)
        library, library_layout = section(
            "Sua biblioteca de mídia",
            "Imagens, GIFs e vídeos importados ficam salvos localmente para reutilização.",
            action=actions,
        )

        self.media_list = QListWidget()
        self.media_list.setObjectName("r5Library")
        self.media_list.setAccessibleName("Biblioteca de mídia do ROUND5")
        self.media_list.setViewMode(QListView.IconMode)
        self.media_list.setResizeMode(QListView.Adjust)
        self.media_list.setMovement(QListView.Static)
        self.media_list.setWrapping(True)
        self.media_list.setUniformItemSizes(True)
        self.media_list.setSpacing(0)
        self.media_list.setGridSize(TILE_SIZE)
        self.media_list.setItemDelegate(MediaTileDelegate(self.media_list))
        self.media_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.media_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.media_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.media_list.setFrameShape(QFrame.NoFrame)
        self.media_list.setMouseTracking(True)
        self.media_list.setMinimumHeight(300)
        self.media_list.currentRowChanged.connect(self._user_media_selected)
        self.media_list.currentRowChanged.connect(lambda *_: self._update_library_selection())

        empty = QFrame()
        empty.setObjectName("r5Empty")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(24, 40, 24, 40)
        empty_layout.setSpacing(8)
        empty_layout.addStretch(1)
        for widget in (
            label("Nenhuma mídia na biblioteca", "h2"),
            label("Adicione imagens, GIFs ou vídeos para exibir no LCD do WC.", "muted"),
        ):
            widget.setAlignment(Qt.AlignCenter)
            empty_layout.addWidget(widget)
        empty_add = button("Adicionar arquivos", "primary")
        empty_add.clicked.connect(self._add_media)
        empty_layout.addSpacing(6)
        empty_layout.addWidget(empty_add, 0, Qt.AlignCenter)
        empty_layout.addStretch(1)

        self.library_stack = QStackedWidget()
        self.library_stack.addWidget(self.media_list)
        self.library_stack.addWidget(empty)
        self.library_stack.setCurrentIndex(1)
        library_layout.addWidget(self.library_stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.library_selection = label("", "muted")
        self.library_selection.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.library_selection, 1)
        self.open_display_btn = button("Abrir na aba Tela")
        self.open_display_btn.clicked.connect(lambda: self.tabs.setCurrentWidget(self.display_tab))
        footer.addWidget(self.open_display_btn)
        library_layout.addLayout(footer)
        layout.addWidget(library, 1)

        note = label(
            "Vídeo usa o mecanismo multimídia do Windows. A reprodução depende dos codecs disponíveis no sistema; "
            "MP4/H.264 é o formato mais compatível.",
            "small", wrap=True,
        )
        layout.addWidget(note)

    def _build_monitor_tab(self) -> None:
        layout = QVBoxLayout(self.monitor_tab)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(14)
        sensors, sensors_layout = section(
            "Fontes de hardware",
            "As leituras vêm do FanService existente no Syntra. Não é iniciado outro leitor de sensores.",
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        grid.setColumnMinimumWidth(0, 130)
        grid.setColumnStretch(1, 1)
        sensors_layout.addLayout(grid)
        self.temperature = self._sensor_row(grid, "Temperatura CPU")
        self.gpu_temperature = self._sensor_row(grid, "Temperatura GPU")
        self.pump_rpm = self._sensor_row(grid, "RPM da bomba")
        self.fan_rpm = self._sensor_row(grid, "RPM das fans")
        self.temperature.currentIndexChanged.connect(
            lambda *_: self._save_sensor(self.temperature, "temperature_sensor"))
        self.gpu_temperature.currentIndexChanged.connect(
            lambda *_: self._save_sensor(self.gpu_temperature, "gpu_temperature_sensor"))
        self.pump_rpm.currentIndexChanged.connect(
            lambda *_: self._save_sensor(self.pump_rpm, "pump_rpm_sensor"))
        self.fan_rpm.currentIndexChanged.connect(
            lambda *_: self._save_sensor(self.fan_rpm, "fan_rpm_sensor"))
        sensors_layout.addWidget(self._divider())
        self.show_overlay = QCheckBox("Exibir layout personalizado sobre a mídia")
        self.show_overlay.setChecked(bool((self.win.manager.config.round5 or {}).get("show_overlay", False)))
        self.show_overlay.toggled.connect(self._overlay_changed)
        sensors_layout.addWidget(self.show_overlay)
        layout.addWidget(sensors)

        current, current_layout = section("Leituras atuais", "Atualizadas a cada segundo com os sensores escolhidos acima.")
        self.temperature_value = label("— °C", "tempValue")
        self.gpu_temperature_value = label("— °C", "tempValue")
        self.pump_value = label("— RPM", "tempValue")
        self.fan_value = label("— RPM", "tempValue")
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(12)
        for column, (caption, value) in enumerate((
            ("CPU", self.temperature_value), ("GPU", self.gpu_temperature_value),
            ("Bomba", self.pump_value), ("Fans", self.fan_value),
        )):
            tiles.addWidget(self._metric_tile(caption, value), 0, column)
            tiles.setColumnStretch(column, 1)
        current_layout.addLayout(tiles)
        layout.addWidget(current)
        layout.addStretch()

    # Elementos e propriedades de cada tipo (round5_model.ELEMENTS / SHAPES).
    PROP_ROWS = {
        "text": ("text", "font", "size", "color", "bold", "pos", "rotate"),
        "data": ("source", "text", "font", "size", "color", "bold", "flags", "decimals", "pos", "rotate"),
        "progress": ("source", "pos", "size_wh", "rotate", "range", "track", "fill", "mode", "radius", "opacity"),
        "arc": ("source", "text", "font", "color", "bold", "flags", "decimals", "pos", "size_wh", "keep", "rotate",
                "range", "stroke", "gap", "track", "fill", "mode", "opacity"),
        "block": ("color", "pos", "size_wh", "rotate", "radius", "opacity"),
        "image": ("path", "pos", "size_wh", "keep", "rotate", "opacity"),
        "chart": ("source", "text", "color", "flags", "decimals", "pos", "size_wh", "rotate", "range", "stroke",
                  "track", "fill", "mode", "radius", "opacity"),
    }

    def _build_layout_tab(self) -> None:
        outer = QVBoxLayout(self.layout_tab)
        outer.setContentsMargins(0, 4, 0, 4)
        outer.setSpacing(12)
        self._layout_body = QBoxLayout(QBoxLayout.LeftToRight)   # editor | painel lateral (empilha se estreito)
        self._layout_body.setSpacing(14)
        outer.addLayout(self._layout_body, 1)

        # ---------- coluna do quadro
        left, ll = section()
        bar = QHBoxLayout()
        bar.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Quadro de exibição", "h2"))
        self.theme_name = label("", "muted")
        titles.addWidget(self.theme_name)
        bar.addLayout(titles, 1)
        self.layout_save_btn = button("Salvar perfil", "primary")
        self.layout_save_btn.setToolTip("Grava o quadro no perfil aberto (ou cria um perfil novo)")
        self.layout_save_btn.clicked.connect(self._save_theme)
        bar.addWidget(self.layout_save_btn)
        self.layout_save_new_btn = button("Salvar como novo")
        self.layout_save_new_btn.clicked.connect(lambda: self._save_theme(as_new=True))
        bar.addWidget(self.layout_save_new_btn)
        self.layout_send_btn = button("Enviar ao WC")
        self.layout_send_btn.setToolTip("Mostra este quadro no LCD agora")
        self.layout_send_btn.clicked.connect(self._send_editor)
        bar.addWidget(self.layout_send_btn)
        ll.addLayout(bar)

        self.canvas = LayoutCanvas(self, self._panel_size, self._sensor_values, self._save_layout_specs)
        self.canvas.set_view_rotation(model.preview_rotation(self._round5_config()))
        self.canvas.view.setFixedHeight(560)
        ll.addWidget(self.canvas.view, 1)

        elems_head = QHBoxLayout()
        elems_head.addWidget(label("Elementos", "h2"), 1)
        self.layout_select_all = QCheckBox("Selecionar tudo")
        self.layout_select_all.toggled.connect(self._select_all_elements)
        elems_head.addWidget(self.layout_select_all)
        self.layout_front_btn = button("▲ Frente", tip="Uma camada para a frente (com Shift: por cima de todos)")
        self.layout_front_btn.clicked.connect(lambda: self._move_layer("up"))
        elems_head.addWidget(self.layout_front_btn)
        self.layout_back_btn = button("▼ Trás", tip="Uma camada para trás (com Shift: atrás de todos)")
        self.layout_back_btn.clicked.connect(lambda: self._move_layer("down"))
        elems_head.addWidget(self.layout_back_btn)
        self.layout_duplicate_btn = button("Duplicar")
        self.layout_duplicate_btn.clicked.connect(self._duplicate_layout_widget)
        elems_head.addWidget(self.layout_duplicate_btn)
        self.layout_remove_btn = button("Excluir")
        self.layout_remove_btn.clicked.connect(self._remove_layout_widget)
        elems_head.addWidget(self.layout_remove_btn)
        ll.addLayout(elems_head)
        self.layout_list = QListWidget()
        self.layout_list.setMinimumHeight(120)
        self.layout_list.setMaximumHeight(200)
        self.layout_list.setAccessibleName("Elementos do quadro (marque para exibir)")
        self.layout_list.setToolTip("Marque para exibir ou ocultar. Clique para editar o elemento.")
        self.layout_list.currentRowChanged.connect(self._layout_row_changed)
        self.layout_list.itemChanged.connect(self._layout_list_item_changed)
        ll.addWidget(self.layout_list)
        ll.addWidget(label("Camadas: o primeiro da lista fica por cima dos outros no quadro.", "muted"))
        self.layout_overlay_check = QCheckBox("Elementos por cima da mídia que estiver tocando")
        self.layout_overlay_check.setChecked(self.show_overlay.isChecked())
        self.layout_overlay_check.toggled.connect(self.show_overlay.setChecked)
        self.show_overlay.toggled.connect(self._sync_overlay_check)
        ll.addWidget(self.layout_overlay_check)
        self._layout_body.addWidget(left, 1)

        # ---------- painel lateral
        self.layout_side = QWidget()
        self.layout_side.setObjectName("clear")
        self.layout_side.setFixedWidth(430)
        side = QVBoxLayout(self.layout_side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(12)

        bg, bl = section("Plano de fundo", "Imagens, GIFs e vídeos da Biblioteca. Com mais de um, eles se revezam "
                                           "no WC, cada um pelo tempo escolhido.")
        crow = QHBoxLayout()
        crow.addWidget(label("Cor da tela", "field"))
        self.bg_color_btn = button("Alterar")
        self.bg_color_btn.setMinimumWidth(110)
        self.bg_color_btn.setToolTip("Cor de fundo da tela (aparece onde não há mídia)")
        self.bg_color_btn.clicked.connect(self._choose_bg_color)
        crow.addWidget(self.bg_color_btn)
        crow.addStretch()
        bl.addLayout(crow)
        self.bg_list = QListWidget()
        self.bg_list.setObjectName("r5Themes")
        self.bg_list.setViewMode(QListView.IconMode)
        self.bg_list.setFlow(QListView.LeftToRight)
        self.bg_list.setWrapping(False)
        self.bg_list.setMovement(QListView.Static)
        self.bg_list.setIconSize(QSize(64, 64))
        self.bg_list.setGridSize(QSize(84, 98))
        self.bg_list.setFixedHeight(116)
        self.bg_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.bg_list.setAccessibleName("Fundos do perfil, em rotação")
        self.bg_list.currentRowChanged.connect(self._bg_row_changed)
        bl.addWidget(self.bg_list)
        self.bg_empty = label("Sem fundo: a tela fica na cor escolhida.", "muted", wrap=True)
        bl.addWidget(self.bg_empty)
        brow = QHBoxLayout()
        brow.setSpacing(6)
        self.bg_add_btn = button("Adicionar…", "primary")
        self.bg_add_btn.clicked.connect(self._add_backgrounds)
        brow.addWidget(self.bg_add_btn)
        self.bg_remove_btn = button("Remover", "quiet")
        self.bg_remove_btn.clicked.connect(self._remove_background)
        brow.addWidget(self.bg_remove_btn)
        self.bg_left_btn = button("◀", "square", tip="Antes na rotação")
        self.bg_left_btn.clicked.connect(lambda: self._move_background(-1))
        brow.addWidget(self.bg_left_btn)
        self.bg_right_btn = button("▶", "square", tip="Depois na rotação")
        self.bg_right_btn.clicked.connect(lambda: self._move_background(1))
        brow.addWidget(self.bg_right_btn)
        brow.addStretch()
        bl.addLayout(brow)
        drow = QHBoxLayout()
        drow.addWidget(label("Tempo na tela", "field"))
        self.bg_duration = QSpinBox()
        lo, hi = model.ITEM_DURATION_RANGE
        self.bg_duration.setRange(int(lo), int(hi))
        self.bg_duration.setValue(int(model.DEFAULT_ITEM_DURATION))
        self.bg_duration.setSuffix(" s")
        self.bg_duration.setAccessibleName("Segundos do fundo selecionado na tela")
        self.bg_duration.valueChanged.connect(self._bg_duration_changed)
        drow.addWidget(self.bg_duration)
        drow.addStretch()
        bl.addLayout(drow)
        game_row = QHBoxLayout()
        game_row.addWidget(label("Mostrar só no jogo", "field"))
        self.theme_game = QComboBox()
        self.theme_game.setAccessibleName("Jogo em que este perfil aparece no WC")
        self.theme_game.setToolTip("Com \"Funcionar com RGB ON GAME\" ligado, o WC troca para este perfil enquanto "
                                   "o jogo estiver aberto e volta ao anterior quando ele fechar.")
        self.theme_game.addItem("Nenhum (perfil comum)", "")
        from ..games import GAMES

        for g in sorted(GAMES, key=lambda g: g.name.casefold()):
            self.theme_game.addItem(g.name, g.id)
        self.theme_game.currentIndexChanged.connect(self._theme_game_changed)
        game_row.addWidget(self.theme_game, 1)
        bl.addLayout(game_row)
        side.addWidget(bg)

        tools, tl = section("Adicionar elemento")
        grid = QGridLayout()
        grid.setSpacing(8)
        self.element_btns: dict[str, QToolButton] = {}
        for i, (key, name, glyph) in enumerate(model.ELEMENTS):
            b = SoftToolButton()
            b.setObjectName("r5Tool")
            b.setText(f"{glyph}  {name}")
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            b.setMinimumSize(0, 40)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._add_element(k))
            grid.addWidget(b, i // 3, i % 3)
            self.element_btns[key] = b
        tl.addLayout(grid)
        side.addWidget(tools)

        props, pl = section("Propriedades")
        self.props_empty = label("Clique num elemento do quadro para editar.", "muted", wrap=True)
        pl.addWidget(self.props_empty)
        self.props_grid = QGridLayout()
        self.props_grid.setHorizontalSpacing(10)
        self.props_grid.setVerticalSpacing(8)
        self.props_grid.setColumnStretch(1, 1)
        self._prop_rows: dict[str, tuple[QWidget, QWidget]] = {}

        self.layout_source = QComboBox()
        self.layout_source.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.layout_source.setMinimumContentsLength(10)
        self.layout_source.setAccessibleName("Fonte de dados")
        for group, kinds in model.catalog():
            for kind in kinds:
                if kind.id != "text":
                    self.layout_source.addItem(f"{group} · {kind.name}", kind.id)
        self.layout_source.currentIndexChanged.connect(self._source_changed)
        self._prop_row("source", "Fonte de dados", self.layout_source)

        self.layout_label_edit = QLineEdit()
        self.layout_label_edit.editingFinished.connect(self._apply_layout_properties)
        self._prop_row("text", "Texto", self.layout_label_edit)

        self.layout_font_combo = QFontComboBox()
        self.layout_font_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.layout_font_combo.setMinimumContentsLength(8)
        self.layout_font_combo.currentFontChanged.connect(self._layout_prop_changed)
        self._prop_row("font", "Fonte", self.layout_font_combo)

        self.layout_font_size = QSpinBox()
        self.layout_font_size.setRange(*model.FONT_SIZE_RANGE)
        self.layout_font_size.setValue(22)
        self.layout_font_size.setSuffix(" px")
        self.layout_font_size.valueChanged.connect(self._layout_prop_changed)
        self._prop_row("size", "Tamanho", self.layout_font_size)

        self.layout_color_btn = button("Cor")
        self.layout_color_btn.clicked.connect(self._choose_layout_color)
        self._prop_row("color", "Cor", self.layout_color_btn)

        self.layout_bold = QCheckBox("Negrito")
        self.layout_bold.toggled.connect(self._layout_prop_changed)
        self._prop_row("bold", "", self.layout_bold)

        flags = QWidget()
        flags.setObjectName("clear")
        fl = QHBoxLayout(flags)
        fl.setContentsMargins(0, 0, 0, 0)
        self.layout_show_label = QCheckBox("Rótulo")
        self.layout_show_unit = QCheckBox("Unidade")
        for box in (self.layout_show_label, self.layout_show_unit):
            box.toggled.connect(self._layout_prop_changed)
            fl.addWidget(box)
        fl.addStretch()
        self._prop_row("flags", "Mostrar", flags)

        self.layout_decimals = QSpinBox()
        self.layout_decimals.setRange(0, 3)
        self.layout_decimals.valueChanged.connect(self._layout_prop_changed)
        self._prop_row("decimals", "Casas decimais", self.layout_decimals)

        self.layout_x, self.layout_y = QSpinBox(), QSpinBox()
        for spin, name in ((self.layout_x, "Posição X"), (self.layout_y, "Posição Y")):
            spin.setRange(-2000, 4000)
            spin.setAccessibleName(name)
            spin.valueChanged.connect(self._layout_position_changed)
        self._prop_row("pos", "Posição X / Y", self._pair(self.layout_x, self.layout_y))

        self.layout_w, self.layout_h = QSpinBox(), QSpinBox()
        for spin, key in ((self.layout_w, "w"), (self.layout_h, "h")):
            spin.setRange(8, 4000)
            spin.valueChanged.connect(lambda v, k=key: self._shape_size_changed(k, v))
        self._prop_row("size_wh", "Largura / Altura", self._pair(self.layout_w, self.layout_h))

        self.layout_keep = ToggleSwitch("Manter proporção")
        self.layout_keep.setMaximumWidth(220)
        self.layout_keep.toggled.connect(lambda on: self._set_spec("keep_ratio", bool(on)))
        self._prop_row("keep", "", self.layout_keep)

        self.layout_rotate = self._slider(0, 359, lambda v: self._set_spec("rotation", float(v)))
        self._prop_row("rotate", "Girar", self.layout_rotate)

        self.layout_min, self.layout_max = QDoubleSpinBox(), QDoubleSpinBox()
        for spin, key in ((self.layout_min, "min"), (self.layout_max, "max")):
            spin.setRange(-100000, 100000)
            spin.setDecimals(1)
            spin.valueChanged.connect(lambda v, k=key: self._set_spec(k, float(v)))
        self._prop_row("range", "Intervalo de dados", self._pair(self.layout_min, self.layout_max, "~"))

        self.layout_stroke = QSpinBox()
        self.layout_stroke.setRange(1, 200)
        self.layout_stroke.valueChanged.connect(lambda v: self._set_spec("stroke", float(v)))
        self._prop_row("stroke", "Largura do traço", self.layout_stroke)

        self.layout_gap = self._slider(0, 300, lambda v: self._set_spec("gap", float(v)))
        self._prop_row("gap", "Ângulo de abertura", self.layout_gap)

        self.layout_track_btn = self._color_button("track", "Cor da trilha")
        self._prop_row("track", "Cor da trilha", self.layout_track_btn)
        self.layout_fill_btn = self._color_button("fill", "Cor inicial do preenchimento")
        self.layout_fill2_btn = self._color_button("fill2", "Cor final do preenchimento")
        self._prop_row("fill", "Preenchimento", self._pair(self.layout_fill_btn, self.layout_fill2_btn, "→"))

        mode = QWidget()
        mode.setObjectName("clear")
        ml = QHBoxLayout(mode)
        ml.setContentsMargins(0, 0, 0, 0)
        self.layout_modes = QButtonGroup(self)
        for i, (key, name) in enumerate((("gradient", "Gradiente"), ("segmented", "Segmentado"),
                                         ("mono", "Uma cor"))):
            r = QRadioButton(name)
            r.setProperty("mode", key)
            self.layout_modes.addButton(r, i)
            ml.addWidget(r)
        ml.addStretch()
        self.layout_modes.buttonClicked.connect(lambda b: self._set_spec("fill_mode", b.property("mode")))
        self._prop_row("mode", "Tipo", mode)

        self.layout_radius = QSpinBox()
        self.layout_radius.setRange(0, 200)
        self.layout_radius.valueChanged.connect(lambda v: self._set_spec("radius", float(v)))
        self._prop_row("radius", "Cantos arredondados", self.layout_radius)

        self.layout_opacity = self._slider(5, 100, lambda v: self._set_spec("opacity", v / 100))
        self._prop_row("opacity", "Opacidade", self.layout_opacity)

        self.layout_path_btn = button("Escolher na Biblioteca…")
        self.layout_path_btn.clicked.connect(self._choose_element_media)
        self._prop_row("path", "Mídia", self.layout_path_btn)

        pl.addLayout(self.props_grid)
        pl.addStretch()
        side.addWidget(props, 1)
        self._layout_body.addWidget(self.layout_side)

        self.layout_hint = label(
            "Arraste os elementos no quadro e use as bolinhas para mudar o tamanho. Os dados usam as mesmas leituras "
            "do Overlay; o FPS só tem valor com o Overlay ligado.", "muted", wrap=True)
        outer.addWidget(self.layout_hint)

        self._updating_props = False
        cfg = self._round5_config()
        self._editor_bgs = model.normalize_backgrounds(
            cfg.get("editor_backgrounds") or ([cfg["editor_background"]] if cfg.get("editor_background") else []))
        self.canvas.bg_color = str(cfg.get("editor_bg_color") or model.DEFAULT_BG_COLOR)
        self._rot_items: list = []
        self._rot_cursor = model.PlaylistCursor()
        self._rot_timer = QTimer(self)
        self._rot_timer.setInterval(500)
        self._rot_timer.timeout.connect(self._rotation_tick)
        self.canvas.structureChanged.connect(self._refresh_layout_list)
        self.canvas.itemMoved.connect(self._layout_item_moved)
        self.layout_scene.selectionChanged.connect(self._layout_selection_changed)
        self.tabs.currentChanged.connect(self._tab_changed)
        self._load_layout_items()
        self._set_layout_background(QImage())
        self._load_layout_props(None)
        self._fill_bg_list()
        self._update_theme_header()

    # -- pequenos construtores do painel ----------------------------------------------------
    def _prop_row(self, key: str, title: str, widget: QWidget) -> None:
        row = self.props_grid.rowCount()
        cap = label(title, "field")
        self.props_grid.addWidget(cap, row, 0)
        self.props_grid.addWidget(widget, row, 1)
        self._prop_rows[key] = (cap, widget)

    @staticmethod
    def _pair(a: QWidget, b: QWidget, sep: str = "") -> QWidget:
        w = QWidget()
        w.setObjectName("clear")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(a, 1)
        if sep:
            lay.addWidget(label(sep, "muted"))
        lay.addWidget(b, 1)
        return w

    def _slider(self, lo: int, hi: int, on_change) -> QSlider:
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.valueChanged.connect(lambda v: None if self._updating_props else on_change(v))
        return s

    def _color_button(self, key: str, title: str) -> QPushButton:
        b = button("")
        b.setFixedWidth(56)
        b.setToolTip(title)
        b.clicked.connect(lambda: self._choose_spec_color(key, title))
        return b

    @staticmethod
    def _swatch(btn, color_text: str) -> None:
        pixmap = QPixmap(14, 14)
        color = QColor(color_text)
        pixmap.fill(color if color.isValid() else Qt.transparent)
        btn.setIcon(QIcon(pixmap))

    # -- acesso ao canvas (nomes mantidos para o caminho de envio e os testes) --------------
    @property
    def layout_scene(self):
        return self.canvas.scene

    @property
    def layout_view(self):
        return self.canvas.view

    @property
    def layout_bg_item(self):
        return self.canvas.bg_item

    @property
    def _layout_text_items(self) -> list:
        return self.canvas.items

    def _panel_size(self) -> tuple[int, int]:
        status = self.win.round5.status()
        return status.width or 480, status.height or 480

    def _sensor_values(self) -> dict:
        # Mesmas fontes do Overlay: leituras do FanService, RAM do Windows e o medidor de FPS dele.
        fps_stats = None
        monitor = getattr(getattr(self.win, "overlay", None), "fps", None)
        if monitor is not None and getattr(monitor, "running", False):
            try:
                fps_stats = monitor.current()[1]
            except Exception:  # medidor de FPS nunca derruba o desenho dos sensores
                fps_stats = None
        return model.sensor_values(
            self.win.fans.snapshot(), self._round5_config(), fps_stats=fps_stats, ram=overlay_module.system_ram(),
        )

    def _layout_config(self) -> dict:
        cfg = self._round5_config()
        if not isinstance(cfg.get("layout"), dict) or not isinstance(cfg["layout"].get("items"), list):
            model.normalize_config(cfg)
        return cfg["layout"]

    def _save_layout_specs(self, specs: list[dict]) -> None:
        self._layout_config()["items"] = specs
        self.win.manager.save()

    def _load_layout_items(self) -> None:
        self.canvas.load(self._layout_config()["items"])

    def _persist_layout(self) -> None:
        self.canvas.persist()

    def _add_element(self, element: str) -> None:
        source = "cpu_temp"
        current = self._editing_item()
        if current is not None and current.spec.get("type") in model.SENSOR_TYPES:
            source = current.spec["type"]   # novo elemento de dados herda a fonte do selecionado
        path = ""
        if element == "media":
            path = self._pick_library_media("Mídia do elemento")
            if path is None:
                return
        self.canvas.add_element(element, source, path)
        self._layout_selection_changed()

    def _add_layout_widget(self, widget_type: str = "text") -> None:
        self.canvas.add(widget_type)
        self._layout_selection_changed()

    def _duplicate_layout_widget(self) -> None:
        item = self._editing_item()
        if item is not None:
            self.canvas.duplicate(item)
            self._layout_selection_changed()

    def _remove_layout_widget(self) -> None:
        chosen = [i for i in self.canvas.items if i.isSelected()]
        item = self._editing_item()
        if item is not None and item not in chosen:
            chosen.append(item)   # também remove elemento oculto (o Qt não seleciona oculto na cena)
        if chosen:
            self.canvas.remove(chosen)
        self.layout_select_all.blockSignals(True)
        self.layout_select_all.setChecked(False)
        self.layout_select_all.blockSignals(False)
        self._layout_selection_changed()

    def _select_all_elements(self, on: bool) -> None:
        self.layout_scene.clearSelection()
        if on:
            for item in self.canvas.items:
                if item.isVisible():
                    item.setSelected(True)

    def _sync_overlay_check(self, enabled: bool) -> None:
        self.layout_overlay_check.blockSignals(True)
        self.layout_overlay_check.setChecked(bool(enabled))
        self.layout_overlay_check.blockSignals(False)

    # -- lista de elementos e painel de propriedades ---------------------------------------
    @staticmethod
    def _element_kind(spec: dict) -> str:
        shape = spec.get("shape", "text")
        if shape == "text":
            return "text" if spec.get("type") == "text" else "data"
        return shape

    @classmethod
    def _layout_item_title(cls, spec: dict) -> str:
        kind = model.SENSOR_KINDS.get(str(spec.get("type")))
        element = cls._element_kind(spec)
        names = {"progress": "Barra", "arc": "Arco", "block": "Bloco de cor", "image": "Mídia", "chart": "Gráfico"}
        if element == "text":
            return f"Texto · {spec.get('text')}"
        if element == "block":
            return "Bloco de cor"
        if element == "image":
            return f"Mídia · {Path(str(spec.get('path') or '')).stem or 'sem arquivo'}"
        name = kind.name if kind else str(spec.get("type"))
        if element == "data":
            detail = spec.get("label")
            return f"{name} · {detail}" if detail and detail != name else name
        return f"{names[element]} · {name}"

    # A lista mostra as camadas de cima para baixo: linha 0 = elemento da frente (o último de canvas.items).
    def _item_at(self, row: int):
        n = len(self.canvas.items)
        return self.canvas.items[n - 1 - row] if 0 <= row < n else None

    def _row_of(self, item) -> int:
        return len(self.canvas.items) - 1 - self.canvas.items.index(item) if item in self.canvas.items else -1

    def _editing_item(self):
        """Elemento em edição: o da lista (inclui os ocultos) ou, sem lista, o selecionado na cena."""
        row = self.layout_list.currentRow() if hasattr(self, "layout_list") else -1
        item = self._item_at(row)
        return item if item is not None else self.canvas.selected()

    def _refresh_layout_list(self) -> None:
        keep = self._editing_item()
        self.layout_list.blockSignals(True)
        self.layout_list.clear()
        for item in reversed(self.canvas.items):
            row = QListWidgetItem(self._layout_item_title(item.spec))
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
            row.setCheckState(Qt.Checked if item.spec.get("visible", True) else Qt.Unchecked)
            self.layout_list.addItem(row)
        selected = self.canvas.selected() or keep
        self.layout_list.setCurrentRow(self._row_of(selected) if selected is not None else -1)
        self.layout_list.blockSignals(False)
        self._load_layout_props(self._editing_item())

    def _layout_row_changed(self, row: int) -> None:
        item = self._item_at(row)
        self.canvas.select(item)
        self._load_layout_props(item)

    def _layout_list_item_changed(self, row_item: QListWidgetItem) -> None:
        item = self._item_at(self.layout_list.row(row_item))
        if item is None:
            return
        item.spec["visible"] = row_item.checkState() == Qt.Checked
        self.canvas.restyle(item, defer=True)
        if item is self._editing_item():
            self._load_layout_props(item)

    def _layout_selection_changed(self) -> None:
        selected = self.canvas.selected()
        if selected is not None:
            index = self._row_of(selected)
            if self.layout_list.currentRow() != index:
                self.layout_list.blockSignals(True)
                self.layout_list.setCurrentRow(index)
                self.layout_list.blockSignals(False)
        else:
            current = self._editing_item()
            if current is None or current.spec.get("visible", True):
                self.layout_list.blockSignals(True)
                self.layout_list.setCurrentRow(-1)   # clicou no fundo: nada em edição (oculto continua)
                self.layout_list.blockSignals(False)
        self._load_layout_props(self._editing_item())

    def _load_layout_props(self, item) -> None:
        self._updating_props = True
        try:
            element = self._element_kind(item.spec) if item is not None else ""
            rows = set(self.PROP_ROWS.get(element, ()))
            for key, (cap, widget) in self._prop_rows.items():
                cap.setVisible(key in rows)
                widget.setVisible(key in rows)
            self.props_empty.setVisible(item is None)
            for control in (self.layout_duplicate_btn, self.layout_remove_btn):
                control.setEnabled(item is not None)
            if item is None:
                self.layout_label_edit.clear()
                return
            spec = item.spec
            kind = model.SENSOR_KINDS.get(str(spec.get("type")))
            is_text = element == "text"
            self._prop_rows["text"][0].setText("Texto" if is_text else "Rótulo")
            text_value = spec.get("text") if is_text else spec.get("label", "")
            self.layout_label_edit.setText(str(text_value or ""))
            self.layout_label_edit.setPlaceholderText("Texto exibido" if is_text else "Rótulo do sensor")
            index = self.layout_source.findData(spec.get("type"))
            if index >= 0:
                self.layout_source.setCurrentIndex(index)
            self.layout_font_combo.setCurrentFont(QFont(str(spec.get("font") or model.DEFAULT_FONT)))
            self.layout_font_size.setValue(max(8, min(72, int(spec.get("font_size", 22)))))
            self.layout_bold.setChecked(bool(spec.get("bold", True)))
            self.layout_show_label.setChecked(bool(spec.get("show_label", True)))
            self.layout_show_unit.setChecked(bool(spec.get("show_unit", True)))
            self.layout_decimals.setValue(int(spec.get("decimals", kind.decimals if kind else 0)))
            self.layout_x.setValue(int(round(item.pos().x())))
            self.layout_y.setValue(int(round(item.pos().y())))
            self.layout_rotate.setValue(int(spec.get("rotation", 0)))
            self._swatch(self.layout_color_btn, str(spec.get("color") or "#FFFFFF"))
            if element not in ("text", "data"):
                self.layout_w.setValue(int(spec.get("w", 100)))
                self.layout_h.setValue(int(spec.get("h", 100)))
                self.layout_keep.setChecked(bool(spec.get("keep_ratio", False)))
                self.layout_min.setValue(float(spec.get("min", 0)))
                self.layout_max.setValue(float(spec.get("max", 100)))
                self.layout_stroke.setValue(int(spec.get("stroke", 3)))
                self.layout_gap.setValue(int(spec.get("gap", 90)))
                self.layout_radius.setValue(int(spec.get("radius", 0)))
                self.layout_opacity.setValue(int(round(float(spec.get("opacity", 1)) * 100)))
                for key, btn in (("track", self.layout_track_btn), ("fill", self.layout_fill_btn),
                                 ("fill2", self.layout_fill2_btn)):
                    self._swatch(btn, str(spec.get(key) or ""))
                for b in self.layout_modes.buttons():
                    b.setChecked(b.property("mode") == spec.get("fill_mode", "gradient"))
                name = Path(str(spec.get("path") or "")).name
                self.layout_path_btn.setText(name[:28] or "Escolher na Biblioteca…")
        finally:
            self._updating_props = False

    def _set_color_swatch(self, color_text: str) -> None:
        self._swatch(self.layout_color_btn, color_text)

    def _layout_item_moved(self, item) -> None:
        if item is self._editing_item() and not self._updating_props:
            self._updating_props = True
            self.layout_x.setValue(int(round(item.pos().x())))
            self.layout_y.setValue(int(round(item.pos().y())))
            if "w" in item.spec:
                self.layout_w.setValue(int(item.spec["w"]))
                self.layout_h.setValue(int(item.spec["h"]))
            self._updating_props = False

    def _layout_position_changed(self, *_args) -> None:
        item = self._editing_item()
        if item is None or self._updating_props:
            return
        self.canvas.move_item(item, self.layout_x.value(), self.layout_y.value())

    def _set_spec(self, key: str, value) -> None:
        item = self._editing_item()
        if item is None or self._updating_props:
            return
        item.spec[key] = value
        self.canvas.restyle(item, defer=True)

    def _shape_size_changed(self, key: str, value: int) -> None:
        item = self._editing_item()
        if item is None or self._updating_props or "w" not in item.spec:
            return
        spec = item.spec
        if spec.get("keep_ratio") and spec.get("w") and spec.get("h"):
            ratio = float(spec["h"]) / float(spec["w"])
            if key == "w":
                spec["h"] = round(value * ratio, 1)
            else:
                spec["w"] = round(value / ratio, 1)
        spec[key] = float(value)
        self.canvas.restyle(item, defer=True)
        self._layout_item_moved(item)

    def _source_changed(self, *_args) -> None:
        item = self._editing_item()
        if item is None or self._updating_props:
            return
        kind_id = str(self.layout_source.currentData() or "cpu_temp")
        kind = model.SENSOR_KINDS[kind_id]
        spec = item.spec
        spec["type"] = kind_id
        spec["label"] = kind.label
        spec["decimals"] = kind.decimals
        if "min" in spec:
            spec["min"], spec["max"] = model.default_range(kind_id)
        if hasattr(item, "history"):
            item.history.clear()
        self.canvas.restyle(item)
        self._load_layout_props(item)
        self._retitle(item)

    def _retitle(self, item) -> None:
        row = self._row_of(item)
        if 0 <= row < self.layout_list.count():
            self.layout_list.blockSignals(True)
            self.layout_list.item(row).setText(self._layout_item_title(item.spec))
            self.layout_list.blockSignals(False)

    def _layout_prop_changed(self, *_args) -> None:
        if not self._updating_props:
            self._apply_layout_properties(live=True)

    def _apply_layout_properties(self, *_args, live: bool = False) -> None:
        selected = self._editing_item()
        if selected is None or self._updating_props:
            return
        spec = selected.spec
        text_value = self.layout_label_edit.text().strip()
        if spec.get("type") == "text" and spec.get("shape", "text") == "text":
            spec["text"] = text_value or "TEXTO"
        elif spec.get("type") != "text":
            kind = model.SENSOR_KINDS.get(str(spec.get("type")))
            spec["label"] = text_value or (kind.label if kind else "SENSOR")   # sem rótulo: desmarque "Rótulo"
        spec["font"] = self.layout_font_combo.currentFont().family() or model.DEFAULT_FONT
        spec["font_size"] = int(self.layout_font_size.value())
        spec["bold"] = self.layout_bold.isChecked()
        if spec.get("type") not in ("text", "clock"):
            spec["show_label"] = self.layout_show_label.isChecked()
            spec["show_unit"] = self.layout_show_unit.isChecked()
            spec["decimals"] = int(self.layout_decimals.value())
        self.canvas.restyle(selected, defer=live)
        self._retitle(selected)

    def _choose_layout_color(self) -> None:
        self._choose_spec_color("color", "Cor do elemento")

    def _choose_spec_color(self, key: str, title: str) -> None:
        selected = self._editing_item()
        if selected is None:
            return

        def picked(color: str) -> None:
            if self._editing_item() is not selected:
                return  # o elemento foi trocado ou apagado
            selected.spec[key] = color
            self.canvas.restyle(selected)
            self._load_layout_props(selected)

        pick_color(self.win, self, QColor(str(selected.spec.get(key) or "#FFFFFF")).name(), picked, at=QCursor.pos())

    # -- mídia do elemento e plano de fundo ------------------------------------------------
    def _pick_library_media(self, title: str, kinds: tuple = ("image", "gif"), multi: bool = False):
        """Escolhe mídia(s) da Biblioteca: o caminho (ou a lista, com ``multi``); ``None`` se cancelou."""
        from .lcd.game_media import _PickDialog

        paths = [p for p in self._library() if model.media_kind(p) in kinds and Path(p).is_file()]
        if not paths:
            dialogs.information(self, title, "A Biblioteca não tem mídias desse tipo. Adicione na aba Biblioteca.")
            return None
        dialog = _PickDialog(self, paths)
        dialog.title.setText(title)
        if not multi:
            dialog.list.setSelectionMode(QAbstractItemView.SingleSelection)
        if not dialog.exec():
            return None
        chosen = dialog.chosen()
        if multi:
            return chosen
        return chosen[0] if chosen else None

    def _choose_element_media(self) -> None:
        item = self._editing_item()
        if item is None:
            return
        path = self._pick_library_media("Mídia do elemento")
        if path is not None:
            item.spec["path"] = path
            self.canvas.restyle(item)
            self._load_layout_props(item)
            self._retitle(item)

    @property
    def _editor_bg(self) -> str:
        """Fundo mostrado no editor (o selecionado na lista ou o primeiro)."""
        row = self.bg_list.currentRow() if hasattr(self, "bg_list") else -1
        if 0 <= row < len(self._editor_bgs):
            return self._editor_bgs[row]["path"]
        return self._editor_bgs[0]["path"] if self._editor_bgs else ""

    @staticmethod
    def _background_image(path: str) -> QImage:
        """Primeiro quadro de uma imagem/GIF (vídeo: o quadro fica na cor de fundo no editor até tocar)."""
        if not path or not Path(path).is_file() or model.media_kind(path) == "video":
            return QImage()
        reader = QImageReader(path)
        image = reader.read()
        return image if not image.isNull() else QImage()

    def _store_editor_backgrounds(self) -> None:
        cfg = self._round5_config()
        cfg["editor_backgrounds"] = [dict(b) for b in self._editor_bgs]
        cfg.pop("editor_background", None)
        self.win.manager.save()

    def _set_editor_backgrounds(self, backgrounds: list[dict], keep_row: int = 0) -> None:
        self._editor_bgs = [dict(b) for b in backgrounds]
        self._store_editor_backgrounds()
        self._fill_bg_list(keep_row)

    def _set_editor_background(self, path: str) -> None:
        self._set_editor_backgrounds(model.normalize_backgrounds([path] if path else []))

    def _bg_caption(self, bg: dict) -> str:
        return f"{display_name(bg['path'])[:10]}\n{int(bg['duration'])} s"

    def _fill_bg_list(self, keep_row: int = 0) -> None:
        self.bg_list.blockSignals(True)
        self.bg_list.clear()
        for bg in self._editor_bgs:
            item = QListWidgetItem(self._bg_caption(bg))
            image = self._background_image(bg["path"])
            if not image.isNull():
                item.setIcon(QIcon(QPixmap.fromImage(
                    image.scaled(64, 64, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))))
            else:
                item.setIcon(QIcon(self._plus_tile("▶")))
            item.setToolTip(bg["path"])
            self.bg_list.addItem(item)
        if self._editor_bgs:
            self.bg_list.setCurrentRow(max(0, min(keep_row, len(self._editor_bgs) - 1)))
        self.bg_list.blockSignals(False)
        has = bool(self._editor_bgs)
        self.bg_list.setVisible(has)
        self.bg_empty.setVisible(not has)
        for b in (self.bg_remove_btn, self.bg_left_btn, self.bg_right_btn, self.bg_duration):
            b.setEnabled(has)
        self._bg_row_changed(self.bg_list.currentRow())

    def _bg_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._editor_bgs):
            self.bg_duration.blockSignals(True)
            self.bg_duration.setValue(int(self._editor_bgs[row]["duration"]))
            self.bg_duration.blockSignals(False)
        self._show_editor_background()

    def _add_backgrounds(self) -> None:
        paths = self._pick_library_media("Fundos do perfil", ("image", "gif", "video"), multi=True)
        if not paths:
            return
        dur = float(self.bg_duration.value() or model.DEFAULT_ITEM_DURATION)
        added = model.normalize_backgrounds([{"path": p, "duration": dur} for p in paths])
        self._set_editor_backgrounds(self._editor_bgs + added, len(self._editor_bgs))

    def _remove_background(self) -> None:
        row = self.bg_list.currentRow()
        if 0 <= row < len(self._editor_bgs):
            self._set_editor_backgrounds(self._editor_bgs[:row] + self._editor_bgs[row + 1:], row)

    def _move_background(self, step: int) -> None:
        row = self.bg_list.currentRow()
        new = row + step
        if 0 <= row < len(self._editor_bgs) and 0 <= new < len(self._editor_bgs):
            bgs = list(self._editor_bgs)
            bgs[row], bgs[new] = bgs[new], bgs[row]
            self._set_editor_backgrounds(bgs, new)

    def _bg_duration_changed(self, value: int) -> None:
        row = self.bg_list.currentRow()
        if 0 <= row < len(self._editor_bgs):
            self._editor_bgs[row]["duration"] = float(value)
            self._store_editor_backgrounds()
            self.bg_list.item(row).setText(self._bg_caption(self._editor_bgs[row]))

    def _choose_bg_color(self) -> None:
        pick_color(self.win, self.bg_color_btn, QColor(self.canvas.bg_color).name(), self._set_bg_color)

    def _set_bg_color(self, color: str) -> None:
        self.canvas.bg_color = color
        self._round5_config()["editor_bg_color"] = color
        self.win.manager.save()
        self._show_editor_background()
        if self._sending and self._layout_only:
            self._render_and_send_layout()

    def _show_editor_background(self) -> None:
        path = self._editor_bg
        image = self._background_image(path)
        if image.isNull() and path and str(self._selected_path or "") == path:
            image = self._media_background
        self._set_layout_background(image)
        self._swatch(self.bg_color_btn, self.canvas.bg_color)
        # com foto/GIF/vídeo no fundo a cor da tela não aparece: a opção fica desligada
        has_media = bool(self._editor_bgs)
        self.bg_color_btn.setEnabled(not has_media)
        self.bg_color_btn.setText("Coberta pela mídia" if has_media else "Alterar")
        self.bg_color_btn.setToolTip("Com mídia no fundo, a cor da tela não aparece. Remova os fundos para usar uma cor."
                                     if has_media else "Cor de fundo da tela (sem mídia)")

    # -- camadas ---------------------------------------------------------------------------
    def _move_layer(self, where: str) -> None:
        from PySide6.QtWidgets import QApplication

        item = self._editing_item()
        if item is None:
            return
        if QApplication.keyboardModifiers() & Qt.ShiftModifier:
            where = {"up": "front", "down": "back"}[where]
        self.canvas.move_layer(item, where)
        self.canvas.select(item)
        self._layout_selection_changed()

    # -- rotação dos fundos do perfil no WC -----------------------------------------------
    def _play_backgrounds(self, backgrounds: list[dict]) -> None:
        """Mostra o quadro no WC: os fundos se revezam (cada um pelo seu tempo) com os elementos por cima."""
        self._stop_rotation()
        library = set(self._library())
        items = [model.PlaylistItem(b["path"], b["duration"]) for b in backgrounds
                 if b["path"] in library and Path(b["path"]).is_file()]
        if not items or not self.win.round5.status().detected:
            self._send_layout_only()
            return
        self.show_overlay.setChecked(True)
        self._rot_items = items
        self._rot_cursor = model.PlaylistCursor()
        self._rotation_tick()
        if len(items) > 1:
            self._rot_timer.start()

    def _rotation_tick(self, now: float | None = None) -> None:
        if not self._rot_items:
            self._rot_timer.stop()
            return
        item = self._rot_cursor.update("perfil", self._rot_items, now)
        if item is None:
            return
        row = self._library_row(item.path)
        if row < 0:
            return
        self.media_list.blockSignals(True)
        self.media_list.setCurrentRow(row)
        self.media_list.blockSignals(False)
        self._media_selected(row)
        self._send_selected()

    def _stop_rotation(self) -> None:
        self._rot_items = []
        self._rot_timer.stop()

    def _user_media_selected(self, row: int) -> None:
        """Clique na Biblioteca: o usuário assume (a rotação do perfil para)."""
        self._stop_rotation()
        self._media_selected(row)

    def _user_stop(self) -> None:
        self._stop_rotation()
        self._stop()

    # -- perfis (temas) ---------------------------------------------------------------------
    def active_theme_id(self) -> str:
        return str(self._round5_config().get("active_theme") or "")

    def _update_theme_header(self) -> None:
        theme = model.get_theme(self._round5_config(), self.active_theme_id())
        if theme is None:
            self.theme_name.setText("Perfil novo (ainda não salvo)")
        else:
            game = self.theme_game.itemText(max(0, self.theme_game.findData(theme["game"])))
            self.theme_name.setText(f"Perfil: {theme['name']}" + (f" · só em {game}" if theme["game"] else ""))
        self.theme_game.blockSignals(True)
        index = self.theme_game.findData(theme["game"] if theme else "")
        self.theme_game.setCurrentIndex(max(0, index))
        self.theme_game.blockSignals(False)
        self._show_editor_background()

    def _theme_game_changed(self, *_args) -> None:
        theme = model.get_theme(self._round5_config(), self.active_theme_id())
        if theme is None:
            return   # o jogo vai junto quando o perfil for salvo
        self._save_theme()

    def _save_theme(self, as_new: bool = False, name: str | None = None) -> dict | None:
        cfg = self._round5_config()
        current = None if as_new else model.get_theme(cfg, self.active_theme_id())
        if current is None and name is None:

            name, ok = dialogs.get_text(self, "Salvar perfil do WC", "Nome do perfil:",
                                            f"Perfil {len(model.themes(cfg)) + 1}")
            if not ok:
                return None
        self.canvas.persist()
        theme = model.save_theme(cfg, name or (current["name"] if current else "Perfil"), self.canvas.specs(),
                                 self._editor_bgs, str(self.theme_game.currentData() or ""),
                                 current["id"] if current else "", self.canvas.bg_color)
        cfg["active_theme"] = theme["id"]
        self._write_theme_thumb(theme)
        self.win.manager.save()
        self._update_theme_header()
        self._refresh_themes()
        self.win.toast(f"Perfil \"{theme['name']}\" salvo")
        return theme

    def _themes_dir(self) -> Path:
        path = self._media_root() / "themes"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _theme_thumb_path(self, theme_id: str) -> Path:
        return self._themes_dir() / f"{theme_id}.png"

    def _write_theme_thumb(self, theme: dict) -> None:
        image = self.canvas.render(self._background_image(theme["background"]))
        self._show_editor_background()   # o render troca o fundo do quadro; volta ao do editor
        image.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(
            str(self._theme_thumb_path(theme["id"])), "PNG")

    def apply_theme(self, theme_id: str, send: bool = True) -> bool:
        """Abre um perfil no editor e, com ``send``, mostra no WC (fundo + elementos por cima)."""
        cfg = self._round5_config()
        theme = model.get_theme(cfg, theme_id)
        if theme is None:
            return False
        cfg["active_theme"] = theme["id"]
        self._layout_config()["items"] = [dict(i) for i in theme["items"]]
        self._load_layout_items()
        self.canvas.bg_color = theme["bg_color"]
        cfg["editor_bg_color"] = theme["bg_color"]
        self._set_editor_backgrounds(theme["backgrounds"])
        self._update_theme_header()
        if send and self.win.round5.status().detected:
            self._play_backgrounds(theme["backgrounds"])
        self.win.manager.save()
        self._refresh_themes()
        return True

    def _library_row(self, path: str) -> int:
        for row in range(self.media_list.count()):
            if str(self.media_list.item(row).data(Qt.UserRole)) == str(path):
                return row
        return -1

    def _send_editor(self) -> None:
        """Mostra o quadro do editor no WC: com fundo da Biblioteca, toca a mídia com os elementos por cima."""
        self.canvas.persist()
        self._play_backgrounds(self._editor_bgs)

    # -- galeria de perfis --------------------------------------------------------------------
    def _build_themes_tab(self) -> None:
        layout = QVBoxLayout(self.themes_tab)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(12)
        box, bl = section("Perfis do WC", "Clique num perfil para mostrar no WC. Um perfil ligado a um jogo aparece "
                                          "sozinho enquanto o jogo estiver aberto (com \"Funcionar com RGB ON GAME\").")
        self.themes_list = QListWidget()
        self.themes_list.setObjectName("r5Themes")
        self.themes_list.setViewMode(QListView.IconMode)
        self.themes_list.setResizeMode(QListView.Adjust)
        self.themes_list.setMovement(QListView.Static)
        self.themes_list.setIconSize(QSize(150, 150))
        self.themes_list.setGridSize(QSize(176, 206))
        self.themes_list.setSpacing(8)
        self.themes_list.setWordWrap(True)
        self.themes_list.setUniformItemSizes(True)
        self.themes_list.setMinimumHeight(250)
        self.themes_list.setAccessibleName("Perfis do WC")
        self.themes_list.itemClicked.connect(self._theme_clicked)
        self.themes_list.itemDoubleClicked.connect(lambda _i: self._edit_selected_theme())
        row = QHBoxLayout()
        row.setSpacing(8)
        self.theme_edit_btn = button("Editar", "primary")
        self.theme_edit_btn.clicked.connect(self._edit_selected_theme)
        self.theme_rename_btn = button("Renomear")
        self.theme_rename_btn.clicked.connect(self._rename_selected_theme)
        self.theme_dup_btn = button("Duplicar")
        self.theme_dup_btn.clicked.connect(self._duplicate_selected_theme)
        self.theme_del_btn = button("Excluir", "quiet")
        self.theme_del_btn.clicked.connect(self._delete_selected_theme)
        for b in (self.theme_edit_btn, self.theme_rename_btn, self.theme_dup_btn, self.theme_del_btn):
            row.addWidget(b)
        row.addStretch()
        bl.addLayout(row)
        bl.addWidget(self.themes_list, 1)
        layout.addWidget(box, 1)
        self._refresh_themes()

    def _refresh_themes(self) -> None:
        if not hasattr(self, "themes_list"):
            return
        cfg = self._round5_config()
        games = {self.theme_game.itemData(i): self.theme_game.itemText(i) for i in range(self.theme_game.count())}
        keep = self._selected_theme_id() or self.active_theme_id()
        self.themes_list.blockSignals(True)
        self.themes_list.clear()
        tile = QSize(166, 196)
        new = QListWidgetItem("Novo perfil")
        new.setData(Qt.UserRole, "")
        new.setIcon(QIcon(self._plus_tile()))
        new.setSizeHint(tile)
        self.themes_list.addItem(new)
        for theme in model.themes(cfg):
            text = theme["name"] + (f"\n🎮 {games.get(theme['game'], theme['game'])}" if theme["game"] else "")
            if theme["id"] == self.active_theme_id():
                text = "● " + text
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, theme["id"])
            item.setSizeHint(tile)
            item.setIcon(QIcon(self._plus_tile("")))
            thumb = self._theme_thumb_path(theme["id"])
            if thumb.is_file():
                item.setIcon(QIcon(QPixmap(str(thumb))))
            self.themes_list.addItem(item)
            if theme["id"] == keep:
                self.themes_list.setCurrentItem(item)
        self.themes_list.blockSignals(False)
        has = bool(self._selected_theme_id())
        for b in (self.theme_edit_btn, self.theme_rename_btn, self.theme_dup_btn, self.theme_del_btn):
            b.setEnabled(has)

    @staticmethod
    def _plus_tile(glyph: str = "+") -> QPixmap:
        from PySide6.QtGui import QPainter

        pix = QPixmap(150, 150)
        pix.fill(QColor("#05080D"))
        if glyph:
            p = QPainter(pix)
            p.setPen(QColor("#7C8799"))
            font = QFont()
            font.setPixelSize(54)
            p.setFont(font)
            p.drawText(pix.rect(), Qt.AlignCenter, glyph)
            p.end()
        return pix

    def _selected_theme_id(self) -> str:
        item = self.themes_list.currentItem() if hasattr(self, "themes_list") else None
        return str(item.data(Qt.UserRole) or "") if item is not None else ""

    def _theme_clicked(self, item: QListWidgetItem) -> None:
        theme_id = str(item.data(Qt.UserRole) or "")
        if not theme_id:   # "Novo perfil": editor vazio
            self._round5_config()["active_theme"] = ""
            self._layout_config()["items"] = []
            self._load_layout_items()
            self._set_bg_color(model.DEFAULT_BG_COLOR)
            self._set_editor_background("")
            self._update_theme_header()
            self.tabs.setCurrentWidget(self.layout_tab)
            return
        self.apply_theme(theme_id, send=True)

    def _edit_selected_theme(self) -> None:
        theme_id = self._selected_theme_id()
        if theme_id:
            self.apply_theme(theme_id, send=False)
            self.tabs.setCurrentWidget(self.layout_tab)

    def _rename_selected_theme(self) -> None:

        cfg = self._round5_config()
        theme = model.get_theme(cfg, self._selected_theme_id())
        if theme is None:
            return
        name, ok = dialogs.get_text(self, "Renomear perfil", "Nome do perfil:", theme["name"])
        if ok and name.strip():
            theme["name"] = name.strip()
            self.win.manager.save()
            self._refresh_themes()
            self._update_theme_header()

    def _duplicate_selected_theme(self) -> None:
        cfg = self._round5_config()
        src = self._selected_theme_id()
        theme = model.duplicate_theme(cfg, src)
        if theme is None:
            return
        old = self._theme_thumb_path(src)
        if old.is_file():
            shutil.copyfile(old, self._theme_thumb_path(theme["id"]))
        self.win.manager.save()
        self._refresh_themes()

    def _delete_selected_theme(self) -> None:
        cfg = self._round5_config()
        theme = model.get_theme(cfg, self._selected_theme_id())
        if theme is None:
            return
        answer = dialogs.question(self, "Excluir perfil", f"Excluir o perfil \"{theme['name']}\"?")
        if answer != QMessageBox.Yes:
            return
        model.delete_theme(cfg, theme["id"])
        self._theme_thumb_path(theme["id"]).unlink(missing_ok=True)
        self.win.manager.save()
        self._refresh_themes()
        self._update_theme_header()

    def _update_layout_values(self, force: bool = False) -> None:
        if hasattr(self, "canvas"):
            self.canvas.update_values(force)

    def _set_layout_background(self, image: QImage) -> None:
        self.canvas.set_background(image)

    def _layout_view_fit(self) -> None:
        if hasattr(self, "canvas"):
            self.canvas.fit()

    def _render_layout_image(self) -> QImage:
        return self.canvas.render(self._media_background)

    def _lcd_rotation_angle(self) -> int:
        """Ângulo efetivo do quadro enviado ao LCD (manual ou compensação automática do hardware)."""
        status = self.win.round5.status()
        default_rotate = (status.region_profile or {}).get("defaultRotate")
        return resolve_display_rotation(status.angle, self.rotation.currentData(), default_rotate)

    def _apply_display_rotation(self, image: QImage) -> QImage:
        if image.isNull():
            return image
        status = self.win.round5.status()
        return rotate_frame(image, self._lcd_rotation_angle(), status.width or None, status.height or None)

    def _layout_timer_tick(self) -> None:
        if not self._sending or self._paused:
            return
        if self._layout_only:
            self._render_and_send_layout()
            return
        if not self.show_overlay.isChecked() or self._source_image.isNull():
            return
        suffix = self._selected_path.suffix.lower() if self._selected_path else ""
        if suffix not in {".gif", ".mp4", ".mkv", ".mov", ".m2v", ".avi", ".webm"}:
            # Imagem estática com sensores sobrepostos: redesenha os valores
            # sem depender de um frame novo do decoder.
            self._display_image(self._source_image, send=True)

    def _render_and_send_layout(self) -> None:
        status = self.win.round5.status()
        if not status.detected:
            return
        composed = self._render_layout_image()
        self._preview_frame = composed
        self._render_preview()
        wire_image = self._apply_display_rotation(composed)
        jpeg = self._encode_jpeg(wire_image, status.max_frame_kb * 1024)
        if jpeg:
            self.win.round5.set_frame(jpeg)

    def _send_layout_only(self) -> None:
        if not self.win.round5.status().detected:
            self.connection.setText("O controlador ROUND5 não está conectado.")
            return
        self._stop()
        self._media_background = QImage()
        self._set_layout_background(QImage())
        self._layout_only = True
        self._sending = True
        self._paused = False
        self.pause_btn.setText("Pausar")
        self.win.round5.set_streaming(True)
        self._layout_refresh_timer.start()
        self._update_stream_state()
        self._render_and_send_layout()

    def _tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.layout_tab:
            self._show_editor_background()
            self._update_layout_values(force=True)

    @staticmethod
    def _sensor_row(grid: QGridLayout, title: str) -> QComboBox:
        row = grid.rowCount()
        grid.addWidget(label(title, "r5Field"), row, 0, Qt.AlignVCenter)
        combo = QComboBox()
        combo.setMinimumWidth(240)
        combo.setAccessibleName(title)
        grid.addWidget(combo, row, 1)
        return combo

    @staticmethod
    def _metric_tile(caption: str, value_widget: QWidget) -> QFrame:
        """Cartão com o nome da leitura (CPU, GPU…) em cima e o valor atual em destaque."""
        tile = QFrame()
        tile.setObjectName("r5Tile")
        box = QVBoxLayout(tile)
        box.setContentsMargins(16, 12, 16, 14)
        box.setSpacing(4)
        box.addWidget(label(caption.upper(), "navGroup"))
        box.addWidget(value_widget)
        return tile

    def _round5_config(self) -> dict:
        cfg = self.win.manager.config.round5
        if not isinstance(cfg, dict):
            cfg = {}
            self.win.manager.config.round5 = cfg
        return cfg

    def _media_root(self) -> Path:
        path = config_module.config_dir() / "round5" / "media"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _library(self) -> list[str]:
        cfg = self._round5_config()
        entries = cfg.get("media")
        if not isinstance(entries, list):
            entries = []
            cfg["media"] = entries
        return [str(item) for item in entries if str(item).strip()]

    def _library_refresh(self, select_path: str | None = None) -> None:
        # Não reinicie GIF/vídeo só porque outra página pediu refresh().
        current_item = self.media_list.currentItem()
        current_path = str(current_item.data(Qt.UserRole)) if current_item else None
        preferred = select_path or current_path or (
            str(self._selected_path) if self._selected_path else self._round5_config().get("last_media")
        )
        self.media_list.blockSignals(True)
        self.media_list.clear()
        selected_row = -1
        for path_text in self._library():
            path = Path(path_text)
            kind = media_kind(path)
            item = QListWidgetItem(display_name(path))
            item.setData(Qt.UserRole, str(path))
            item.setData(KIND_ROLE, kind)
            item.setToolTip(f"{path.name}\n{KIND_LABEL[kind].capitalize()}")
            if preferred and str(path) == str(preferred):
                selected_row = self.media_list.count()
            if not path.is_file():
                item.setData(MISSING_ROLE, True)
                item.setToolTip(f"{path.name}\nO arquivo foi removido ou movido.")
            elif kind != "video":   # vídeo não tem miniatura: o cartão mostra o ícone de reprodução
                cached = self._thumbs.get(str(path))
                if cached is not None:
                    item.setData(Qt.DecorationRole, cached)
                else:
                    self._thumbs.request(str(path))
            self.media_list.addItem(item)
        if selected_row < 0 and self.media_list.count() and self._selected_path is None:
            selected_row = 0
        self.media_list.setCurrentRow(selected_row)
        self.media_list.blockSignals(False)

        if selected_row >= 0:
            selected_text = str(self.media_list.item(selected_row).data(Qt.UserRole))
            if selected_text != str(self._selected_path or ""):
                self._media_selected(selected_row)
        elif self._selected_path is not None:
            self._stop()
            self._selected_path = None
            self._source_image = QImage()
            self._preview_frame = QImage()
            self.preview.setText("Nenhuma mídia selecionada")
        self._update_library_selection()
        self._update_stream_state()

    def _thumb_loaded(self, path: str, pixmap: QPixmap) -> None:
        for row in range(self.media_list.count()):
            item = self.media_list.item(row)
            if str(item.data(Qt.UserRole)) == path:
                item.setData(Qt.DecorationRole, pixmap)

    def _update_library_selection(self) -> None:
        """Contador, rodapé "selecionado" e botões da biblioteca (e o estado vazio, sem nenhum arquivo)."""
        count = self.media_list.count()
        self.library_stack.setCurrentIndex(0 if count else 1)
        item = self.media_list.currentItem()
        self.remove_media_btn.setEnabled(item is not None)
        self.open_display_btn.setEnabled(item is not None)
        total = f"{count} arquivo" + ("" if count == 1 else "s")
        if item is None:
            self.library_selection.setText(f"{total} · nenhum selecionado" if count else "")
        else:
            self.library_selection.setText(f"{total} · selecionado: {item.text()}")

    def _update_stream_state(self) -> None:
        """Etiqueta de estado (parado, transmitindo, pausado) e legenda da mídia sob a pré-visualização."""
        if not hasattr(self, "stream_pill"):
            return
        if self._sending and self._paused:
            state, text = "paused", "Pausado"
        elif self._sending:
            state, text = "live", "Layout no LCD" if self._layout_only else "Transmitindo"
        else:
            state, text = "idle", "Parado"
        if self.stream_pill.property("state") != state:
            self.stream_pill.setProperty("state", state)
            repolish(self.stream_pill)
        self.stream_pill.setText(text)
        self.pause_btn.setEnabled(self._sending)
        self.stop_btn.setEnabled(self._sending)

        kind = ""
        if self._layout_only:
            name = "Layout personalizado dos sensores"
        elif self._selected_path is not None:
            name, kind = display_name(self._selected_path), media_kind(self._selected_path)
        else:
            name = "Nenhuma mídia selecionada"
        self.now_playing.setText(name)
        self.now_playing.setToolTip(name)
        if self.media_badge.property("kind") != kind:
            self.media_badge.setProperty("kind", kind)
            repolish(self.media_badge)
        self.media_badge.setText(KIND_LABEL.get(kind, ""))
        self.media_badge.setVisible(bool(kind))

    def _add_media(self) -> None:
        filters = (
            "Mídias suportadas (*.png *.jpg *.jpeg *.bmp *.webp *.gif "
            "*.mp4 *.mkv *.mov *.m2v *.avi *.webm);;Todos os arquivos (*)"
        )
        files, _ = QFileDialog.getOpenFileNames(self, "Adicionar mídia ao ROUND5", "", filters)
        if not files:
            return
        library = self._library()
        imported = None
        root = self._media_root()
        for source_text in files:
            source = Path(source_text)
            if source.suffix.lower() not in MEDIA_EXTENSIONS or not source.is_file():
                continue
            target = root / f"{uuid.uuid4().hex[:10]}_{source.name}"
            try:
                shutil.copy2(source, target)
            except OSError as exc:
                dialogs.warning(self, "Importação de mídia", f"Não foi possível copiar {source.name}:\n{exc}")
                continue
            library.append(str(target))
            imported = str(target)
        self._round5_config()["media"] = library
        self.win.manager.save()
        self._library_refresh(imported)

    def _remove_media(self) -> None:
        row = self.media_list.currentRow()
        if row < 0:
            return
        path_text = self.media_list.currentItem().data(Qt.UserRole)
        library = self._library()
        library = [entry for entry in library if entry != path_text]
        self._round5_config()["media"] = library
        try:
            path = Path(path_text).resolve()
            root = self._media_root().resolve()
            if path.is_relative_to(root) and path.is_file():
                path.unlink()
        except (OSError, ValueError):
            pass
        if self._selected_path and str(self._selected_path) == str(path_text):
            self._stop()
            self._selected_path = None
            self._source_image = QImage()
            self._preview_frame = QImage()
            self.preview.setText("Nenhuma mídia selecionada")
        self._thumbs.forget(str(path_text))
        self.win.manager.save()
        self._library_refresh()

    def _media_selected(self, row: int) -> None:
        if row < 0 or row >= self.media_list.count():
            return
        item = self.media_list.item(row)
        path = Path(item.data(Qt.UserRole))
        if not path.is_file():
            self.preview.setText("Arquivo indisponível")
            return

        self._stop()
        self._selected_path = path
        self._video_problem = ""
        self._update_stream_state()
        self._source_image = QImage()
        self._preview_frame = QImage()
        self._media_background = QImage()
        self._set_layout_background(QImage())
        suffix = path.suffix.lower()

        if suffix == ".gif":
            self._movie = QMovie(str(path), parent=self)
            self._movie.setCacheMode(QMovie.CacheAll)
            if not self._movie.isValid():
                self._movie.deleteLater()
                self._movie = None
                self.preview.setText("Não foi possível decodificar este GIF.")
                return
            self._movie.frameChanged.connect(self._gif_frame)
            self._movie.finished.connect(self._gif_finished)
            self._movie.jumpToFrame(0)
            self._gif_frame(self._movie.currentFrameNumber())
        elif suffix in {".mp4", ".mkv", ".mov", ".m2v", ".avi", ".webm"}:
            self.preview.setText("Vídeo carregado. Clique em Enviar para reproduzir em loop.")
            self.player.setSource(QUrl.fromLocalFile(str(path)))
        else:
            image = QImage(str(path))
            if image.isNull():
                self.preview.setText("Não foi possível abrir esta imagem.")
                return
            self._source_image = image.copy()
            self._display_image(image, send=False)

        self._round5_config()["last_media"] = str(path)
        self.win.manager.save()

    def _send_selected(self) -> None:
        if not self._selected_path or not self._selected_path.is_file():
            dialogs.information(self, "ROUND5", "Selecione uma imagem, GIF ou vídeo na Biblioteca.")
            return
        status = self.win.round5.status()
        if not status.detected:
            dialogs.warning(self, "ROUND5", "O controlador ainda não foi identificado.")
            return

        if self._sending:
            if self._paused:
                self._pause()
            return

        self._layout_only = False
        self._layout_refresh_timer.stop()
        self._sending = True
        self._paused = False
        self._last_video_frame_at = 0.0
        self.pause_btn.setText("Pausar")
        self.win.round5.set_streaming(True)
        self._update_stream_state()
        suffix = self._selected_path.suffix.lower()

        if suffix == ".gif":
            if self._movie is None:
                self._media_selected(self.media_list.currentRow())
                # _media_selected chama _stop() ao reconstruir o decoder.
                self._sending = True
                self._paused = False
                self.win.round5.set_streaming(True)
            self._last_video_frame_at = 0.0
            if self._movie is not None:
                self._movie.jumpToFrame(0)
                self._movie.start()
        elif suffix in {".mp4", ".mkv", ".mov", ".m2v", ".avi", ".webm"}:
            self.player.setLoops(QMediaPlayer.Loops.Infinite)
            if self.player.source().toLocalFile() != str(self._selected_path):
                self.player.setSource(QUrl.fromLocalFile(str(self._selected_path)))
            self.player.setPosition(0)
            self.player.play()
        elif not self._source_image.isNull():
            self._display_image(self._source_image, send=True)
            if self.show_overlay.isChecked():
                self._layout_refresh_timer.start()

    def _pause(self) -> None:
        if not self._sending:
            return
        self._paused = not self._paused
        if self._paused:
            if self._movie is not None:
                self._movie.setPaused(True)
            if self.player.playbackState() == QMediaPlayer.PlayingState:
                self.player.pause()
            self._layout_refresh_timer.stop()
            # A tela do LCD mantém o último quadro; não manda comando para apagar.
            self.pause_btn.setText("Retomar")
        else:
            if self._movie is not None:
                self._movie.setPaused(False)
                if self._movie.state() != QMovie.Running:
                    self._movie.start()
            if self._layout_only:
                self._layout_refresh_timer.start()
                self._render_and_send_layout()
            elif self._selected_path and self._selected_path.suffix.lower() in {
                ".mp4", ".mkv", ".mov", ".m2v", ".avi", ".webm"
            }:
                self.player.play()
            self.pause_btn.setText("Pausar")
        self._update_stream_state()

    def _stop(self) -> None:
        self._sending = False
        self._paused = False
        self._layout_only = False
        self._layout_refresh_timer.stop()
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self.player.stop()
        self.pause_btn.setText("Pausar")
        self.win.round5.set_streaming(False)
        self._update_stream_state()

    def _gif_frame(self, _frame_number: int) -> None:
        if self._movie is None:
            return
        now = time.monotonic()
        status = self.win.round5.status()
        if self._sending and now - self._last_video_frame_at < 1.0 / max(1, status.live_rate):
            return
        if self._sending:
            self._last_video_frame_at = now
        image = self._movie.currentImage()
        if not image.isNull():
            self._display_image(image, send=self._sending and not self._paused)

    def _gif_finished(self) -> None:
        # Alguns GIFs têm loopCount finito ou nenhum metadado de repetição.
        if self._sending and not self._paused and self._movie is not None:
            QTimer.singleShot(0, self._restart_gif)

    def _restart_gif(self) -> None:
        if self._sending and not self._paused and self._movie is not None:
            self._movie.jumpToFrame(0)
            self._movie.start()

    def _video_frame(self, frame) -> None:
        try:
            if not frame.isValid():
                return
            now = time.monotonic()
            status = self.win.round5.status()
            if self._sending and now - self._last_video_frame_at < 1.0 / max(1, status.live_rate):
                return
            if self._sending:
                self._last_video_frame_at = now
            image = frame.toImage()
            if image.isNull():
                # O conversor de CPU do Qt 6.12 não converte vídeo de 10 bits
                # (HEVC/HDR de celular) e devolvia imagem nula em silêncio.
                self._report_video_problem(
                    "Este vídeo usa um formato de cor que o Qt não consegue converter "
                    f"({self._frame_format_name(frame)}). Converta para H.264 de 8 bits."
                )
                return
            # QVideoFrame pode reciclar o buffer ao sair do callback.
            self._display_image(image.copy(), send=self._sending and not self._paused)
        except Exception:
            # Um erro por quadro não pode derrubar a reprodução nem passar em branco.
            log.exception("ROUND5: falha ao processar quadro de vídeo de %s", self._selected_path)
            self._report_video_problem("Falha ao processar o vídeo. Detalhes no log do Syntra.")

    @staticmethod
    def _frame_format_name(frame) -> str:
        try:
            return str(frame.pixelFormat()).rsplit(".", 1)[-1]
        except Exception:
            return "formato desconhecido"

    def _report_video_problem(self, message: str) -> None:
        if self._video_problem == message:
            return
        self._video_problem = message
        log.warning("ROUND5: %s (%s)", message, self._selected_path)
        self.connection.setText(message)
        if self._preview_frame.isNull():
            self.preview.setText(message)

    def _player_error(self, *_args) -> None:
        detail = self.player.errorString().strip()
        if detail:
            log.warning("ROUND5: QMediaPlayer falhou com %s: %s", self._selected_path, detail)
            self.connection.setText(f"Falha ao reproduzir vídeo: {detail}")

    def _display_image(self, source: QImage, send: bool) -> None:
        status = self.win.round5.status()
        if not status.detected or source.isNull():
            return

        # O canvas e a prévia permanecem na orientação lógica de edição.
        # A rotação é aplicada depois de compor fundo + widgets, somente no quadro enviado.
        raw = source.copy()
        self._source_image = raw
        image = raw

        target_w, target_h = status.width, status.height
        if target_w <= 0 or target_h <= 0:
            return
        scaled = image.scaled(
            target_w, target_h, Qt.KeepAspectRatioByExpanding, Qt.FastTransformation
        )
        left = max(0, (scaled.width() - target_w) // 2)
        top = max(0, (scaled.height() - target_h) // 2)
        image = scaled.copy(left, top, target_w, target_h)
        self._media_background = image
        if self.show_overlay.isChecked():
            self._set_layout_background(image)

        output = self._render_layout_image() if self.show_overlay.isChecked() else image
        if self._layout_only:
            output = self._render_layout_image()
        # A prévia permanece legível/normal; só o framebuffer transmitido recebe a rotação física.
        self._preview_frame = output
        self._render_preview()

        if send:
            wire_image = self._apply_display_rotation(output)
            jpeg = self._encode_jpeg(wire_image, status.max_frame_kb * 1024)
            if jpeg is None:
                self.connection.setText(
                    f"Não foi possível comprimir o quadro para {status.max_frame_kb} KiB."
                )
            else:
                self.win.round5.set_frame(jpeg)

    def _render_preview(self) -> None:
        self.stage.relayout()   # acompanha a proporção do painel e o giro só da prévia
        if self._preview_frame.isNull():
            return
        bounds = self.preview.contentsRect().size()
        if bounds.width() <= 0 or bounds.height() <= 0:
            return
        # Giro só da prévia (rotation_preview): o quadro enviado ao LCD usa _apply_display_rotation.
        shown = rotate_preview(self._preview_frame, self._preview_rotation_angle())
        pixmap = QPixmap.fromImage(shown).scaled(
            bounds, Qt.KeepAspectRatio, Qt.FastTransformation
        )
        self.preview.setPixmap(pixmap)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow_display()
        self._render_preview()

    def _encode_jpeg(self, image: QImage, max_bytes: int) -> bytes | None:
        """Compressão adaptativa (ver ``lcd.frames.JpegEncoder``) no modo de renderização atual."""
        return self._encoder.encode(image, max_bytes, self.win.round5.render_mode())

    def _brightness_changed(self) -> None:
        value = self.brightness.value()
        self._round5_config()["brightness"] = value
        self.win.round5.set_brightness(value)
        self.win.manager.save()

    def _preview_rotation_angle(self) -> int:
        """Ângulo atual do controle "Girar só na tela" (não afeta o que vai ao LCD)."""
        return model.preview_rotation({"rotation_preview": self.preview_rotation.currentData()})

    def _preview_rotation_changed(self, *_args) -> None:
        # Só redesenha a prévia: nada é reenviado ao LCD e a reprodução em curso não é tocada.
        model.set_preview_rotation(self._round5_config(), self.preview_rotation.currentData())
        self.win.manager.save()
        self.canvas.set_view_rotation(self._preview_rotation_angle())   # o editor acompanha a prévia
        self._render_preview()

    def _rotation_changed(self, *_args) -> None:
        # Só o quadro do LCD do WC (rotation_lcd); a prévia continua como está.
        model.set_lcd_rotation(self._round5_config(), self.rotation.currentData())
        self.win.manager.save()
        if not self._source_image.isNull():
            self._display_image(self._source_image, send=self._sending and not self._paused)
        elif self._layout_only and self._sending and not self._paused:
            self._render_and_send_layout()

    def _render_mode_changed(self, *_args) -> None:
        mode = normalize_render_mode(self.render_mode_combo.currentData())
        self.win.round5.set_render_mode(mode)
        self._round5_config()["render_mode"] = mode
        self._encoder.reset(mode)
        self.win.manager.save()
        self._update_device_header(self.win.round5.status())
        if not self._source_image.isNull() and self._sending and not self._paused:
            self._display_image(self._source_image, send=True)
        elif self._layout_only and self._sending and not self._paused:
            self._render_and_send_layout()

    def _overlay_changed(self, enabled: bool) -> None:
        self._round5_config()["show_overlay"] = bool(enabled)
        self.win.manager.save()
        self._update_layout_values(force=True)
        if self._layout_only:
            return
        if enabled and self._sending and self._source_image is not None and not self._source_image.isNull():
            suffix = self._selected_path.suffix.lower() if self._selected_path else ""
            if suffix not in {".gif", ".mp4", ".mkv", ".mov", ".m2v", ".avi", ".webm"}:
                self._layout_refresh_timer.start()
        else:
            self._layout_refresh_timer.stop()
        if not self._source_image.isNull():
            self._display_image(self._source_image, send=self._sending and not self._paused)

    def _save_sensor(self, combo: QComboBox, key: str) -> None:
        self._round5_config()[key] = str(combo.currentData() or "")
        self.win.manager.save()
        self._update_layout_values(force=True)
        if not self._source_image.isNull():
            self._display_image(self._source_image, send=self._sending and not self._paused)
        elif self._layout_only and not self._paused:
            self._render_and_send_layout()

    def _sync_combo(self, combo: QComboBox, options: list[tuple[str, str]], key: str, placeholder: str) -> None:
        selected = str(self._round5_config().get(key) or "")
        signature = (tuple(options), selected)
        attr = f"_signature_{key}"
        if getattr(self, attr, None) == signature:
            return
        setattr(self, attr, signature)
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(placeholder, "")
        ids = {sensor_id for sensor_id, _name in options}
        if selected and selected not in ids:
            combo.addItem("Sensor salvo indisponível", selected)
        for sensor_id, name in options:
            combo.addItem(name, sensor_id)
        index = combo.findData(selected)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _scan(self) -> None:
        self.connection.setText("Procurando o controlador e validando o modelo do LCD…")
        self.win.round5.request_scan()

    def refresh(self, source=None) -> None:
        status: Round5Status = self.win.round5.status()
        if status.detected:
            self.connection.setText(
                f"Conectado em {status.port} · identidade confirmada pelo comando 0x06."
            )
        else:
            self.connection.setText(status.state)
        self._update_device_header(status)
        self._sync_game_media_toggle()
        snap = self.win.fans.snapshot()
        cfg = self.win.manager.config.fans
        self._sync_combo(self.temperature, temperature_options(snap, cfg),
                         "temperature_sensor", "Selecione temperatura da CPU…")
        self._sync_combo(self.gpu_temperature, temperature_options(snap, cfg),
                         "gpu_temperature_sensor", "Selecione temperatura da GPU…")
        self._sync_combo(self.pump_rpm, pump_rpm_options(snap, cfg),
                         "pump_rpm_sensor", "Selecione o RPM da bomba…")
        self._sync_combo(self.fan_rpm, fan_rpm_options(snap, cfg),
                         "fan_rpm_sensor", "Selecione o RPM das fans…")
        self._library_refresh(self._round5_config().get("last_media"))

    def _update_metrics(self) -> None:
        values = self._sensor_values()
        temp, gpu_temp = values.get("cpu_temp"), values.get("gpu_temp")
        pump, fan = values.get("pump_rpm"), values.get("fan_rpm")
        self.temperature_value.setText("— °C" if temp is None else f"{temp:.1f} °C")
        self.gpu_temperature_value.setText("— °C" if gpu_temp is None else f"{gpu_temp:.1f} °C")
        self.pump_value.setText("— RPM" if pump is None else f"{pump:.0f} RPM")
        self.fan_value.setText("— RPM" if fan is None else f"{fan:.0f} RPM")

    def shutdown(self) -> None:
        """Encerra a reprodução antes de a janela fechar.

        Sem isso o ``QMediaPlayer`` (threads do FFmpeg) era destruído junto com a janela, durante o
        encerramento do Qt, que é um dos pontos onde o vídeo derrubava o app ao sair.
        """
        self._layout_refresh_timer.stop()
        self.game_media.timer.stop()
        try:
            self._stop()
            self.player.setSource(QUrl())
        except Exception:
            log.exception("ROUND5: falha ao encerrar a reprodução")
        self._thumbs.wait(1500)

    def tick(self) -> None:
        now = time.monotonic()
        if now - self._last_tick < 1.0:
            return
        self._last_tick = now
        status = self.win.round5.status()
        if status.detected:
            self.connection.setText(f"{status.state} · {status.port}")
        elif self.win.current == "round5":
            self.connection.setText(status.state)
        self._update_device_header(status)
        self._update_metrics()
        self._update_layout_values()
