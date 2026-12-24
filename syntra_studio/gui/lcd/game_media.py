"""Mídia por jogo no LCD ROUND5 (RGB ON GAME): execução e editor da playlist de cada jogo.

- ``GameMediaController`` observa o jogo vinculado que está aberto (``GameService.current_game()``). Enquanto
  ele roda, troca a mídia do LCD pela playlist do jogo (``round5_model.game_playlist``), passando de item em
  item conforme a duração de cada um. Quando o jogo fecha, devolve o LCD ao que estava antes (mídia padrão).
  A reprodução em si é toda da ``Round5Page`` (GIF, vídeo, imagem): o controlador só chama as mesmas funções
  que o clique do usuário usa (``_media_selected`` e ``_send_selected``), sem duplicar o caminho de envio.
- ``GameMediaEditor`` é o bloco "Mídia no LCD ROUND5" das opções de cada jogo (``games_page.GameDetail``).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QListWidget, QListWidgetItem,
    QSpinBox, QVBoxLayout, QWidget,
)

from ... import round5_model as model
from ..dialogs import Dialog
from ..widgets import ToggleSwitch, button, label

if TYPE_CHECKING:
    from ..round5_page import Round5Page

__all__ = ["GameMediaController", "GameMediaEditor", "GameMediaState", "ProfilePickDialog", "friendly_name"]

TICK_MS = 500
_PREFIX = re.compile(r"^[0-9a-f]{10}_")
KIND_NAMES = {"image": "Imagem", "gif": "GIF", "video": "Vídeo"}
RESTORE_KEY = "last_media_before_game"   # só existe enquanto uma mídia de jogo está no LCD (recuperação de queda)


def friendly_name(path) -> str:
    """Nome para mostrar: sem o prefixo aleatório que a biblioteca acrescenta ao copiar o arquivo."""
    return _PREFIX.sub("", Path(str(path)).stem)


@dataclass(frozen=True)
class GameMediaState:
    active: bool = False        # uma mídia de jogo está no LCD (ou o usuário assumiu o controle durante o jogo)
    game_id: str = ""
    path: str = ""              # item que está na tela agora
    override: bool = False      # o usuário mexeu na reprodução: a playlist para até o jogo fechar


class GameMediaController:
    """Troca a mídia do LCD conforme o jogo aberto (ver o docstring do módulo)."""

    def __init__(self, page: "Round5Page", interval_ms: int = TICK_MS, start: bool = True) -> None:
        self.page = page
        self.cursor = model.PlaylistCursor()
        self.active = False
        self.override = False
        self.game_id = ""
        self.current_path = ""
        self._saved: dict | None = None
        self._recover()
        self.timer = QTimer(page)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.tick)
        if start:
            self.timer.start()

    # -- estado para a interface ------------------------------------------------
    def state(self) -> GameMediaState:
        return GameMediaState(self.active, self.game_id, self.current_path, self.override)

    # -- laço -------------------------------------------------------------------
    def tick(self, now: float | None = None) -> None:
        try:
            self._tick(time.monotonic() if now is None else now)
        except Exception:  # um erro aqui nunca pode derrubar a janela; o próximo ciclo tenta de novo
            import logging

            logging.getLogger(__name__).exception("mídia por jogo (ROUND5) falhou")

    def _tick(self, now: float) -> None:
        win = self.page.win
        cfg = self.page._round5_config()
        status = win.round5.status()
        game_id = ""
        if cfg.get("game_media_enabled", False) and status.detected:
            game_id = win.games.current_game()
        theme = model.theme_for_game(cfg, game_id) if game_id else None
        if theme is not None:   # perfil do editor do WC ligado a este jogo
            self._tick_theme(cfg, game_id, theme)
            return
        gid, items = model.resolve_playlist(cfg, game_id) if game_id else ("", [])
        items = self._available(items) if gid else []
        if not gid or not items:
            if self.active:
                self._leave(cfg, status.detected)
            return
        if not self.active:
            self._enter(cfg, gid)
        if self.override:
            self.cursor.update(gid, items, now)  # só acompanha, sem tocar nada
            self.game_id = gid
            return
        if self.current_path and self._taken_over():
            self.override = True
            return
        self.cursor.shuffle = model.game_shuffle(cfg, gid)
        item = self.cursor.update(gid, items, now)
        self.game_id = gid
        if item is not None:
            self._play(cfg, item.path)

    def _tick_theme(self, cfg: dict, game_id: str, theme: dict) -> None:
        key = "theme:" + theme["id"]
        if not self.active:
            self._enter(cfg, game_id)
        self.game_id = game_id
        if self.override:
            return
        if self.current_path == key:
            page = self.page
            if page.active_theme_id() != theme["id"] or (not page._sending and not page._paused):
                self.override = True   # o usuário trocou de perfil ou parou durante o jogo
            return
        self.page.apply_theme(theme["id"], send=True)
        self.current_path = key

    # -- entrada e saída do modo jogo --------------------------------------------
    def _snapshot(self, cfg: dict) -> dict:
        page = self.page
        layout = cfg.get("layout") if isinstance(cfg.get("layout"), dict) else {}
        return {
            "selected": str(page._selected_path) if page._selected_path else "",
            "sending": bool(page._sending), "paused": bool(page._paused),
            "layout_only": bool(page._layout_only), "last_media": str(cfg.get("last_media") or ""),
            "theme": str(cfg.get("active_theme") or ""),
            "backgrounds": [dict(b) for b in getattr(page, "_editor_bgs", [])],
            "bg_color": str(cfg.get("editor_bg_color") or ""),
            "rotating": bool(getattr(page, "_rot_items", None)),
            "items": [dict(i) for i in layout.get("items") or []],
        }

    def _enter(self, cfg: dict, game_id: str) -> None:
        self._saved = self._snapshot(cfg)
        self.active = True
        self.override = False
        self.current_path = ""
        self.game_id = game_id
        cfg[RESTORE_KEY] = self._saved["last_media"]
        self.page.win.manager.save()

    def _leave(self, cfg: dict, detected: bool) -> None:
        saved, override = self._saved or {}, self.override
        self.active = self.override = False
        self.game_id = self.current_path = ""
        self._saved = None
        self.cursor.update("", [], time.monotonic())
        cfg["last_media"] = saved.get("last_media", cfg.get("last_media", ""))
        cfg.pop(RESTORE_KEY, None)
        if override:
            self.page.win.manager.save()
            return  # o usuário assumiu a reprodução durante o jogo: não mexe no que ele escolheu
        page = self.page
        if hasattr(page, "_stop_rotation"):
            page._stop_rotation()
        page._stop()
        prev_theme = model.get_theme(cfg, saved.get("theme", "")) if saved.get("theme") else None
        if prev_theme is not None and saved.get("rotating") and detected:
            page.apply_theme(prev_theme["id"], send=True)   # o perfil de antes volta a tocar com a rotação dele
            cfg["last_media"] = saved.get("last_media", "")
            page.win.manager.save()
            return
        if "items" in saved:   # devolve o quadro e o perfil de antes do jogo
            cfg["active_theme"] = saved.get("theme", "")
            page._layout_config()["items"] = saved["items"]
            page._load_layout_items()
            if saved.get("bg_color"):
                page.canvas.bg_color = cfg["editor_bg_color"] = saved["bg_color"]
            if hasattr(page, "_set_editor_backgrounds"):
                page._set_editor_backgrounds(saved.get("backgrounds", []))
            if hasattr(page, "_update_theme_header"):
                page._update_theme_header()
        previous = saved.get("selected") or ""
        row = self._row_for(previous) if previous else -1
        if detected and row >= 0 and Path(previous).is_file():
            self._select(row)
            if saved.get("sending") and not saved.get("layout_only"):
                page._send_selected()
                if saved.get("paused"):
                    page._pause()
        elif detected and saved.get("sending") and saved.get("layout_only"):
            page._send_layout_only()
        cfg["last_media"] = saved.get("last_media", "")   # _media_selected grava a mídia escolhida como padrão
        page.win.manager.save()

    def _recover(self) -> None:
        """Se o app caiu com uma mídia de jogo no LCD, a mídia padrão salva ficou em ``RESTORE_KEY``."""
        cfg = self.page._round5_config()
        if RESTORE_KEY in cfg:
            cfg["last_media"] = str(cfg.pop(RESTORE_KEY) or "")
            self.page.win.manager.save()

    # -- reprodução --------------------------------------------------------------
    def _library_paths(self) -> list[str]:
        return self.page._library()

    def _available(self, items: list[model.PlaylistItem]) -> list[model.PlaylistItem]:
        library = set(self._library_paths())
        return [i for i in items if i.path in library and Path(i.path).is_file()]

    def _row_for(self, path: str) -> int:
        media_list = self.page.media_list
        for row in range(media_list.count()):
            if str(media_list.item(row).data(Qt.UserRole)) == str(path):
                return row
        return -1

    def _select(self, row: int) -> None:
        media_list = self.page.media_list
        media_list.blockSignals(True)
        media_list.setCurrentRow(row)
        media_list.blockSignals(False)
        self.page._media_selected(row)

    def _play(self, cfg: dict, path: str) -> None:
        page = self.page
        row = self._row_for(path)
        if row < 0:
            self.current_path = ""
            return
        page._stop()
        self._select(row)          # grava last_media = item do jogo (a mídia padrão foi guardada em RESTORE_KEY)
        page._send_selected()
        self.current_path = path if page._sending else ""

    def _taken_over(self) -> bool:
        """O usuário trocou de mídia, parou ou pausou durante o jogo (a playlist deixa de mexer)."""
        page = self.page
        if str(page._selected_path or "") != self.current_path:
            return True
        return not page._sending and not page._paused


# ============================================================ perfil do WC para um jogo
class ProfilePickDialog(Dialog):
    """Escolhe qual perfil do editor do WC aparece enquanto um jogo está aberto (ou nenhum)."""

    def __init__(self, parent: QWidget, page, game_id: str, game_name: str) -> None:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtWidgets import QListView

        super().__init__(parent)
        self.setMinimumSize(620, 420)
        cfg = page._round5_config()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(label(f"Perfil do WC para {game_name}", "h2", wrap=True))
        lay.addWidget(label(f"Escolha o perfil que o WC mostra enquanto {game_name} estiver aberto. "
                            "Os perfis são criados na aba Editor do ROUND5.", "muted", wrap=True))
        self.list = QListWidget()
        self.list.setObjectName("pickList")
        self.list.setViewMode(QListView.IconMode)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setMovement(QListView.Static)
        self.list.setIconSize(QSize(120, 120))
        self.list.setGridSize(QSize(146, 172))
        self.list.setWordWrap(True)
        none = QListWidgetItem("Nenhum")
        none.setData(Qt.UserRole, "")
        none.setIcon(QIcon(page._plus_tile("∅")))
        self.list.addItem(none)
        current = model.theme_for_game(cfg, game_id)
        self.list.setCurrentItem(none)
        for theme in model.themes(cfg):
            item = QListWidgetItem(theme["name"])
            item.setData(Qt.UserRole, theme["id"])
            thumb = page._theme_thumb_path(theme["id"])
            item.setIcon(QIcon(QPixmap(str(thumb)) if thumb.is_file() else page._plus_tile("")))
            self.list.addItem(item)
            if current is not None and theme["id"] == current["id"]:
                self.list.setCurrentItem(item)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        lay.addWidget(self.list, 1)
        if not model.themes(cfg):
            lay.addWidget(label("Nenhum perfil criado ainda.", "small"))
        self.primary = button("Usar este perfil", "primary")
        self.primary.clicked.connect(self.accept)
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        lay.addLayout(self.buttons_row(cancel, self.primary))

    def chosen(self) -> str:
        item = self.list.currentItem()
        return str(item.data(Qt.UserRole) or "") if item is not None else ""


# ======================================================================= editor
class _PickDialog(Dialog):
    """Escolhe itens da biblioteca para somar à playlist do jogo."""

    def __init__(self, parent: QWidget, paths: list[str]) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.title = label("Adicionar mídia da biblioteca", "h2", wrap=True)
        lay.addWidget(self.title)
        lay.addWidget(label("Selecione uma ou mais mídias (Ctrl/Shift para várias).", "muted", wrap=True))
        self.list = QListWidget()
        self.list.setObjectName("pickList")
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for path in paths:
            kind = KIND_NAMES.get(model.media_kind(path), "")
            item = QListWidgetItem(f"{friendly_name(path)}  ·  {kind}")
            item.setData(Qt.UserRole, path)
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        lay.addWidget(self.list, 1)
        self.primary = button("Adicionar", "primary")
        self.primary.clicked.connect(self.accept)
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        lay.addLayout(self.buttons_row(cancel, self.primary))

    def chosen(self) -> list[str]:
        return [str(i.data(Qt.UserRole)) for i in self.list.selectedItems()]


class GameMediaEditor(QWidget):
    """Playlist de mídias de um jogo: adicionar da biblioteca, ordenar, duração por item e aleatório."""

    def __init__(self, win, game_id: str, titled: bool = True) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win = win
        self.game_id = game_id
        self._signature = None
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        if titled:
            lay.addWidget(label("Mídia no LCD ROUND5", "h2"))
            lay.addWidget(label(
                "Enquanto este jogo estiver aberto, o LCD do water cooler mostra estas mídias da Biblioteca, uma "
                "depois da outra, cada uma pelo tempo escolhido. Ao fechar o jogo, volta à mídia de antes.",
                "muted", wrap=True))
        self.status = label("", "small", wrap=True)
        lay.addWidget(self.status)

        self.list = QListWidget()
        self.list.setMinimumHeight(110)
        self.list.setMaximumHeight(210)
        self.list.setAccessibleName("Mídias deste jogo no LCD")
        self.list.currentRowChanged.connect(self._row_changed)
        lay.addWidget(self.list)
        self.empty = label("Nenhuma mídia: o LCD continua na mídia padrão quando este jogo abrir.", "muted", wrap=True)
        lay.addWidget(self.empty)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.add_btn = button("Adicionar da biblioteca…", "primary")
        self.add_btn.clicked.connect(self._add)
        row.addWidget(self.add_btn)
        self.remove_btn = button("Remover")
        self.remove_btn.clicked.connect(self._remove)
        row.addWidget(self.remove_btn)
        self.up_btn = button("▲", "square", tip="Subir")
        self.up_btn.clicked.connect(lambda: self._move(-1))
        row.addWidget(self.up_btn)
        self.down_btn = button("▼", "square", tip="Descer")
        self.down_btn.clicked.connect(lambda: self._move(1))
        row.addWidget(self.down_btn)
        row.addSpacing(10)
        row.addWidget(label("Tempo na tela", "field"))
        self.duration = QSpinBox()
        lo, hi = model.ITEM_DURATION_RANGE
        self.duration.setRange(int(lo), int(hi))
        self.duration.setSuffix(" s")
        self.duration.setAccessibleName("Segundos do item selecionado na tela do LCD")
        self.duration.valueChanged.connect(self._duration_changed)
        row.addWidget(self.duration)
        row.addStretch()
        lay.addLayout(row)

        self.shuffle = ToggleSwitch("Ordem aleatória")
        self.shuffle.toggled.connect(self._shuffle_changed)
        lay.addWidget(self.shuffle)
        self.refresh()

    # -- dados ------------------------------------------------------------------
    def _cfg(self) -> dict:
        return self.win.round5_page._round5_config()

    def _items(self) -> list[model.PlaylistItem]:
        return model.game_playlist(self._cfg(), self.game_id)

    def _write(self, items: list[model.PlaylistItem], shuffle: bool | None = None) -> None:
        cfg = self._cfg()
        if shuffle is None:
            shuffle = model.game_shuffle(cfg, self.game_id)
        model.set_game_playlist(cfg, self.game_id, items, shuffle)
        self.win._save_timer.start()

    def _available(self, path: str) -> bool:
        return path in set(self.win.round5_page._library()) and Path(path).is_file()

    # -- lista ------------------------------------------------------------------
    def _reload(self, select: int | None = None) -> None:
        items = self._items()
        self._loading = True
        self.list.clear()
        for n, item in enumerate(items, 1):
            ok = self._available(item.path)
            kind = KIND_NAMES.get(item.kind, "")
            text = f"{n}.  {friendly_name(item.path)}  ·  {kind}  ·  {item.duration:g} s"
            entry = QListWidgetItem(text if ok else f"{text}  ·  indisponível")
            entry.setData(Qt.UserRole, item.path)
            if not ok:
                entry.setToolTip("O arquivo saiu da Biblioteca ou foi movido; este item é ignorado até voltar.")
            self.list.addItem(entry)
        if items:
            self.list.setCurrentRow(max(0, min(len(items) - 1, 0 if select is None else select)))
        self.shuffle.blockSignals(True)
        self.shuffle.setChecked(model.game_shuffle(self._cfg(), self.game_id))
        self.shuffle.blockSignals(False)
        self._loading = False
        self._row_changed(self.list.currentRow())
        self.empty.setVisible(not items)
        self.list.setVisible(bool(items))

    def _row_changed(self, row: int) -> None:
        items = self._items()
        has = 0 <= row < len(items)
        if has:
            self._set_duration(items[row].duration)
        for widget in (self.remove_btn, self.duration):
            widget.setEnabled(has)
        self.up_btn.setEnabled(has and row > 0)
        self.down_btn.setEnabled(has and row < len(items) - 1)
        self.shuffle.setEnabled(len(items) > 1)

    def _set_duration(self, seconds: float) -> None:
        self.duration.blockSignals(True)
        self.duration.setValue(int(round(seconds)))
        self.duration.blockSignals(False)

    # -- ações ------------------------------------------------------------------
    def _add(self) -> None:
        library = self.win.round5_page._library()
        if not library:
            self.status.setText("A Biblioteca está vazia. Adicione imagens, GIFs ou vídeos na aba Biblioteca da ROUND5.")
            return
        dialog = _PickDialog(self, library)
        self.win.theme_widget(dialog)
        if not dialog.exec():
            return
        chosen = dialog.chosen()
        if not chosen:
            return
        items = self._items()
        first_new = len(items)
        items += [model.PlaylistItem(path, model.DEFAULT_ITEM_DURATION) for path in chosen]
        self._write(items)
        self._reload(select=first_new)
        self.refresh()

    def _remove(self) -> None:
        row = self.list.currentRow()
        items = self._items()
        if not 0 <= row < len(items):
            return
        del items[row]
        self._write(items)
        self._reload(select=row)
        self.refresh()

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        items = self._items()
        target = row + step
        if not (0 <= row < len(items) and 0 <= target < len(items)):
            return
        items[row], items[target] = items[target], items[row]
        self._write(items)
        self._reload(select=target)

    def _duration_changed(self, value: int) -> None:
        row = self.list.currentRow()
        items = self._items()
        if self._loading or not 0 <= row < len(items):
            return
        items[row] = model.PlaylistItem(items[row].path, float(value))
        self._write(items)
        self._reload(select=row)

    def _shuffle_changed(self, on: bool) -> None:
        if self._loading:
            return
        self._write(self._items(), shuffle=bool(on))

    # -- estado -----------------------------------------------------------------
    def refresh(self) -> None:
        """Chamado a cada segundo pela página: só refaz a lista se a configuração mudou por fora."""
        cfg = self._cfg()
        signature = (repr(model.game_playlist(cfg, self.game_id)), model.game_shuffle(cfg, self.game_id),
                     tuple(self.win.round5_page._library()))
        if signature != self._signature:
            self._signature = signature
            self._reload(select=self.list.currentRow() if self.list.currentRow() >= 0 else 0)
        state = self.win.round5_page.game_media.state()
        if state.active and state.game_id == self.game_id:
            if state.override:
                self.status.setText("Você assumiu a reprodução do LCD: a playlist volta no próximo jogo.")
            elif state.path:
                self.status.setText(f"Tocando agora no LCD: {friendly_name(state.path)}")
            else:
                self.status.setText("Jogo aberto: preparando a mídia no LCD…")
        elif not self._cfg().get("game_media_enabled", False):
            self.status.setText("Desligado: ligue \"Funcionar com RGB ON GAME\" na página do ROUND5.")
        elif not self.win.round5.status().detected:
            self.status.setText("O LCD ROUND5 não está conectado agora.")
        else:
            self.status.setText("")
