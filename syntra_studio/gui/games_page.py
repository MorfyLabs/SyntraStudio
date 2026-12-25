"""Tela RGB ON GAME: grade de jogos com capa; clicar num card abre as opções dele logo abaixo, animado."""

from __future__ import annotations

import unicodedata
import zlib
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from ..color import RGB
from ..games import (GAMES, gsi_installed, install_gsi, install_rl, installed_games, key_id, key_selected, key_set,
                     uninstall_gsi)
from . import glass
from .covers import Covers
from .game_actions_box import GameActionsBox
from .home_page import CoverView
from .pages import page_base, section
from .widgets import (ColorButton, KeyMap, Section, SegmentedTabs, ThemedWidget, ToggleSwitch, button,
                      icon_pixmap, label, make_icon, paint_switch)

if TYPE_CHECKING:
    from .app import MainWindow

def _fold(text: str) -> str:
    """Minúsculas e sem acento, para a busca achar "pokemon" em "Pokémon"."""
    return "".join(ch for ch in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(ch)).strip()


PRESETS = [("WASD", ["W", "A", "S", "D"]),
           ("Setas", ["Up Arrow", "Down Arrow", "Left Arrow", "Right Arrow"]), ("Limpar", [])]
CARD_MIN_W, CARD_H, GAP = 196, 218, 10
ART_H = 134
MAX_H = 16777215
OVERSCAN = 1.08  # a capa guardada é um pouco maior que o card, para o zoom ao passar o mouse
BADGES = (("ambiente", "Ambiente", "pulse"), ("acao", "Ação", "swords"), ("vida", "Vida", "heart"),
          ("perigo", "Perigo", "alert"))


def game_badges(info, marked: bool = False) -> set[str]:
    """O que a luz de fato acompanha em cada jogo (ver ``games.py`` e ``game_fx.py``)."""
    if info.kind in ("gsi", "riot"):
        return {"ambiente", "acao", "vida", "perigo"}
    if info.id == "overwatch":
        return {"ambiente", "acao", "vida", "perigo"}
    if info.id in ("forza5", "rocketleague"):
        return {"ambiente", "acao", "perigo"}
    if info.id in ("chroma", "eafc"):
        return {"ambiente", "acao"}
    # lidos da tela; a vida só depois que a pessoa marca a barra
    return {"ambiente", "acao", "perigo", "vida"} if marked else {"ambiente", "acao", "perigo"}


def is_on(win: "MainWindow", info) -> bool:
    if not win.games.enabled(info.id):
        return False
    return gsi_installed(info.id) if info.kind == "gsi" else True


def toggle_game(win: "MainWindow", info) -> None:
    """Liga ou desliga um jogo (os de GSI instalam/removem o arquivo de configuração na pasta do jogo)."""
    svc = win.games
    on = is_on(win, info)
    if info.kind == "rlstats" and not on:
        ok, msg = install_rl()
        svc.set_enabled(info.id, True)
        win.toast(f"{info.name}: {msg}" if ok else f"{info.name}: ativado só com as teclas. {msg}")
    elif info.kind != "gsi":
        svc.set_enabled(info.id, not on)
        win.toast(f"{info.name}: {'desativado' if on else 'ativado'}")
    elif on:
        ok, msg = uninstall_gsi(info.id)
        svc.set_enabled(info.id, False)
        win.toast(msg if ok else f"Não deu para remover: {msg}")
    else:
        ok, msg = install_gsi(info.id)
        svc.set_enabled(info.id, ok)
        win.toast(f"{info.name}: {msg}")
    win._save_timer.start()


def keyboard_zone(win: "MainWindow"):
    for d in win.devices:
        for z in d.zones:
            if z.matrix and z.labels:
                return z
    return None


# ======================================================================= card
class GameCard(QAbstractButton):
    """Capa deitada, nome, estado e a chave; o jogo em destaque fica aceso em roxo."""

    def __init__(self, page: "GamesPage", info) -> None:
        super().__init__()
        self.page = page
        self.info = info
        self.setFixedSize(CARD_MIN_W, CARD_H + GAP)  # o espaço até a fileira de baixo fica dentro do card: nada salta
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setAccessibleName(info.name)
        self.setToolTip(info.name)
        self._h = 0.0
        self._pix: QPixmap | None = None
        self._pix_key = None
        self._hover = QVariantAnimation(self, duration=160, easingCurve=QEasingCurve.OutCubic)
        self._hover.valueChanged.connect(self._set_h)

    def set_width(self, w: int) -> None:
        if w != self.width():
            self.setFixedSize(w, CARD_H + GAP)

    def body(self) -> QRectF:
        return QRectF(0, 0, self.width(), CARD_H).adjusted(6, 6, -6, -4)

    def _cover_pix(self, r: QRectF) -> QPixmap | None:
        """Capa já reduzida ao tamanho do card (com folga para o zoom): reescalar a imagem grande a cada quadro travava."""
        img = self.page.art.image(self.info.id)
        if img is None:
            return None
        dpr = self.devicePixelRatioF()
        w, h = round(r.width() * OVERSCAN * dpr), round(r.height() * OVERSCAN * dpr)
        key = (img.cacheKey(), w, h)
        if key != self._pix_key:
            scaled = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._pix = QPixmap.fromImage(scaled.copy((scaled.width() - w) // 2, (scaled.height() - h) // 2, w, h))
            self._pix_key = key
        return self._pix

    def switch_rect(self) -> QRectF:
        r = self.body()
        return QRectF(r.right() - 56, r.bottom() - 35, 44, 23)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._on_switch = ev.button() == Qt.LeftButton and self.switch_rect().contains(ev.position())
        if not self._on_switch:
            super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if not getattr(self, "_on_switch", False):
            super().mouseReleaseEvent(ev)
            return
        self._on_switch = False
        if self.switch_rect().contains(ev.position()):  # a chave não abre o jogo, só liga/desliga
            toggle_game(self.page.win, self.info)
            self.page.refresh()

    def _set_h(self, v) -> None:
        self._h = float(v)
        self.update()

    def _animate(self, to: float) -> None:
        self._hover.stop()
        self._hover.setStartValue(self._h)
        self._hover.setEndValue(to)
        self._hover.start()

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._animate(1.0)
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._animate(0.0)
        super().leaveEvent(ev)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.page.win.palette
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.body()
        featured = self.isChecked() or self.page.featured_id() == self.info.id
        glass.panel(g, r, p, 13, selected=featured)

        art = QRectF(r.left() + 4, r.top() + 4, r.width() - 8, ART_H)
        clip = QPainterPath()
        clip.addRoundedRect(art, 10, 10)
        g.save()
        g.setClipPath(clip)
        pix = self._cover_pix(art)
        zoom = 1.0 + 0.06 * self._h
        if pix is not None:
            dpr = self.devicePixelRatioF()
            sw, sh = art.width() * OVERSCAN / zoom * dpr, art.height() * OVERSCAN / zoom * dpr
            g.drawPixmap(art, pix, QRectF((pix.width() - sw) / 2, (pix.height() - sh) / 2, sw, sh))
        else:  # sem capa: degradê com o nome do jogo
            hue = (zlib.crc32(self.info.id.encode()) % 360) / 360
            grad = QLinearGradient(art.topLeft(), art.bottomRight())
            grad.setColorAt(0, QColor.fromHsvF(hue, .8, .75))
            grad.setColorAt(1, QColor.fromHsvF((hue + .18) % 1, .9, .28))
            g.fillRect(art, grad)
            f = QFont(self.font())
            f.setPixelSize(int(19 * zoom))
            f.setWeight(QFont.Black)
            g.setFont(f)
            g.setPen(QColor(255, 255, 255, 230))
            g.drawText(art.adjusted(12, 8, -12, -8), Qt.AlignCenter | Qt.TextWordWrap, self.info.name.upper())
        g.fillRect(art, QColor(255, 255, 255, int(18 * self._h)))
        g.restore()

        f = QFont(self.font())
        f.setPixelSize(14)
        f.setWeight(QFont.Bold)
        g.setFont(f)
        g.setPen(QColor(p.text))
        name_box = QRectF(r.left() + 14, art.bottom() + 8, r.width() - 24, 22)
        g.drawText(name_box, Qt.AlignVCenter | Qt.AlignLeft,
                   g.fontMetrics().elidedText(self.info.name, Qt.ElideRight, int(name_box.width())))

        snap = self.page.snap
        live = snap.active == self.info.id or self.info.id in snap.running
        on = self.page.on.get(self.info.id, False)
        sw = self.switch_rect()
        text, color = (("Aberto agora", p.ok) if live else ("Ativo", p.ok) if on else ("Inativo", p.muted))
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(color))
        g.drawEllipse(QRectF(r.left() + 15, sw.center().y() - 4.5, 9, 9))
        f.setPixelSize(13)
        f.setWeight(QFont.Normal)
        g.setFont(f)
        g.setPen(QColor(color))
        g.drawText(QRectF(r.left() + 32, sw.top(), sw.left() - r.left() - 36, sw.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, text)
        paint_switch(g, sw, on, p)
        if self.hasFocus():
            g.setBrush(Qt.NoBrush)
            g.setPen(QPen(QColor(p.accent), 1.5, Qt.DashLine))
            g.drawRoundedRect(r.adjusted(3, 3, -3, -3), 11, 11)
        g.end()


# ==================================================================== detalhe
class KeyPicker(KeyMap):
    """O teclado da pessoa: cada clique liga ou desliga a tecla."""

    def __init__(self, zone) -> None:
        super().__init__(zone)
        self.drag_paint = False
        self.paint_enabled = True


def _card(title: str | None = None, hint: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    """Card de uma parte do detalhe do jogo (mesmo visual das seções das páginas, mais compacto)."""
    f, lay = section(title, hint)
    lay.setContentsMargins(18, 14, 18, 16)
    lay.setSpacing(10)
    return f, lay


def _line() -> QWidget:
    sep = QWidget()
    sep.setFixedHeight(1)
    sep.setObjectName("line")
    return sep


class GameDetail(QWidget):
    """Opções de um jogo: estado, instalar/ativar, capa e as teclas destacadas no teclado da pessoa."""

    closed = Signal()

    def __init__(self, page: "GamesPage", info) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.page = page
        self.win = page.win
        self.info = info
        self._zone = None
        self.picker: KeyPicker | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 14, 6, 18)
        root.setSpacing(14)

        # cabeçalho: nome, estado e ações num card só
        top, tl = _card()
        head = QHBoxLayout()
        head.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(label(info.name, "h2"))
        col.addWidget(label(info.note, "muted", wrap=True))
        self.status = label("", "small", wrap=True)
        col.addWidget(self.status)
        head.addLayout(col, 1)
        self.action = button("", "primary")
        self.action.setMinimumWidth(130)
        self.action.clicked.connect(self._toggle)
        head.addWidget(self.action, 0, Qt.AlignVCenter)
        self.cover_btn = button("Trocar capa")
        self.cover_btn.clicked.connect(self._cover)
        head.addWidget(self.cover_btn, 0, Qt.AlignVCenter)
        close = button("✕", "square", tip="Fechar (Esc)")
        close.setFixedSize(34, 34)
        close.clicked.connect(self.closed.emit)
        head.addWidget(close, 0, Qt.AlignTop)
        tl.addLayout(head)
        root.addWidget(top)

        # cards de recursos lado a lado (2 por linha)
        cards: list[QFrame] = []

        self.dll_status = None
        if info.kind == "chroma" and info.processes:  # luz que o jogo manda ao Razer Chroma
            from ..chroma_wrapper import RISK

            card, cl = _card("Luz do próprio jogo", "Este jogo não tem integração própria: o Syntra recebe a luz que ele "
                                                    "manda ao Razer Chroma por uma DLL na pasta do jogo.")
            dll_head = QHBoxLayout()
            dll_head.addWidget(label("DLL do Syntra na pasta do jogo", "field"))
            info_dot = label("ⓘ", "muted")
            info_dot.setToolTip(RISK)
            dll_head.addWidget(info_dot)
            dll_head.addStretch()
            cl.addLayout(dll_head)
            self.dll_status = label("", "small", wrap=True)
            cl.addWidget(self.dll_status)
            drow = QHBoxLayout()
            self.dll_install = button("Instalar a DLL no jogo…")
            self.dll_install.setToolTip(RISK)
            self.dll_install.clicked.connect(self._dll_install)
            drow.addWidget(self.dll_install)
            self.dll_remove = button("Remover (desfazer)", "quiet")
            self.dll_remove.clicked.connect(self._dll_remove)
            drow.addWidget(self.dll_remove)
            drow.addStretch()
            cl.addLayout(drow)
            cl.addStretch()
            cards.append(card)

        # Mídia do LCD ROUND5 enquanto este jogo está aberto (só aparece com o LCD conectado ou já configurado).
        self.media_card, ml = _card("WC ROUND5", "Com o jogo aberto, o WC mostra o perfil ligado a ele; ao fechar, "
                                                 "volta ao de antes.")
        self.lcd_status = label("", "small", wrap=True)
        ml.addWidget(self.lcd_status)
        lrow = QHBoxLayout()
        self.lcd_btn = button("Escolher perfil do WC…")
        self.lcd_btn.clicked.connect(self._pick_wc_profile)
        lrow.addWidget(self.lcd_btn)
        lrow.addStretch()
        ml.addLayout(lrow)
        ml.addStretch()
        cards.append(self.media_card)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        for i, card in enumerate(cards):
            grid.addWidget(card, i // 2, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        self.actions_box = GameActionsBox(self.win, info) if self.win.games.actions_for(info.id) else None
        if self.actions_box is not None:
            root.addWidget(self.actions_box)

        keys, kl = _card("Teclas destacadas", "Clique nas teclas que ficam na cor escolhida enquanto o jogo está "
                                              "aberto.")
        bar = QHBoxLayout()
        bar.setSpacing(8)
        cfg = self.win.games.keys_for(info.id)
        self.color = ColorButton(cfg.get("color", "#ffffff"), "Cor das teclas destacadas",
                                 lambda: self.win.prefs.recent_colors, lambda: self.win.palette)
        self.color.committed.connect(self._color_changed)
        bar.addWidget(self.color)
        bar.addStretch()
        for name, keys_preset in PRESETS:
            b = button(name, "quiet")
            b.clicked.connect(lambda _=False, k=keys_preset: self._set(k))
            bar.addWidget(b)
        kl.addLayout(bar)
        self.picker_host = QVBoxLayout()
        kl.addLayout(self.picker_host)
        self.no_kb = label("Nenhum teclado encontrado. Conecte o teclado e procure os dispositivos de novo.", "muted",
                           wrap=True)
        kl.addWidget(self.no_kb)
        root.addWidget(keys)
        root.addStretch()
        self.refresh()

    # -- teclas ---------------------------------------------------------------
    def _raw_keys(self) -> list[str]:
        raw = self.win.games.keys_for(self.info.id).get("keys")
        return [str(k) for k in raw] if isinstance(raw, list) else sorted(key_set(raw))

    def _sync_picker(self) -> None:
        zone = keyboard_zone(self.win)
        if zone is not self._zone:
            self._zone = zone
            if self.picker is not None:
                self.picker.setParent(None)
                self.picker.deleteLater()
                self.picker = None
            if zone is not None:
                self.picker = KeyPicker(zone)
                self.picker.painted.connect(self._clicked)
                self.win.theme_widget(self.picker)
                self.picker_host.addWidget(self.picker)
        self.no_kb.setVisible(zone is None)
        if self.picker is not None:
            sel = {k.lower() for k in self._raw_keys()}
            try:
                c = RGB.from_hex(self.win.games.keys_for(self.info.id).get("color") or "#ffffff")
            except ValueError:
                c = RGB(255, 255, 255)
            self.picker.colors = [c if key_selected(zone, i, sel) else None for i in range(zone.led_count)]
            self.picker.update()

    def _clicked(self, i: int) -> None:
        if self._zone is None:
            return
        kid = key_id(self._zone, i)
        if not kid:
            return
        short = self._zone.labels[i].lower() if i < len(self._zone.labels) else ""
        keys = self._raw_keys()
        low = {k.lower() for k in keys}
        if kid.lower() in low or (short and short in low):
            # desliga só esta tecla; um rótulo antigo ("Ctrl") é trocado pelos nomes completos dos outros lados
            keys = [k for k in keys if k.lower() not in (kid.lower(), short)]
            if short and short in low:
                keys += [key_id(self._zone, j) for j in range(self._zone.led_count)
                         if j != i and j < len(self._zone.labels) and self._zone.labels[j].lower() == short]
        else:
            keys.append(kid)
        self._set(keys)

    def _set(self, keys: list[str]) -> None:
        self.win.games.set_keys(self.info.id, keys=keys)
        self.win._save_timer.start()
        self._sync_picker()

    def _color_changed(self, color: str) -> None:
        self.win.games.set_keys(self.info.id, color=color)
        self.win.remember_color(color)
        self.win._save_timer.start()
        self._sync_picker()

    def _pick_wc_profile(self) -> None:
        from .. import round5_model
        from .lcd.game_media import ProfilePickDialog

        page = self.win.round5_page
        dialog = ProfilePickDialog(self, page, self.info.id, self.info.name)
        self.win.theme_widget(dialog)
        if not dialog.exec():
            return
        cfg = page._round5_config()
        round5_model.set_theme_game(cfg, dialog.chosen(), self.info.id)
        self.win._save_timer.start()
        page._refresh_themes()
        page._update_theme_header()
        theme = round5_model.theme_for_game(cfg, self.info.id)
        self.win.toast(f"{self.info.name}: perfil do WC \"{theme['name']}\"" if theme else
                       f"{self.info.name}: sem perfil do WC")
        self.refresh()

    # -- capa -----------------------------------------------------------------
    def _cover(self) -> None:
        covers = self.page.covers
        if self.info.id in covers.custom:
            covers.set_custom(self.info.id, None)
            self.page.art.loaded.emit(self.info.id)
        else:
            path, _ = QFileDialog.getOpenFileName(self, f"Capa de {self.info.name}", str(Path.home()),
                                                  "Imagens (*.png *.jpg *.jpeg *.webp *.bmp)")
            if not path:
                return
            covers.set_custom(self.info.id, path)
            self.page.art.loaded.emit(self.info.id)
        self.win._save_timer.start()
        self.refresh()

    # -- estado ---------------------------------------------------------------
    def refresh(self) -> None:
        on = is_on(self.win, self.info)
        snap = self.page.snap
        self._sync_picker()
        show_media = self.page.media_available(self.info.id)
        self.media_card.setVisible(show_media)
        if show_media:
            from .. import round5_model

            cfg = self.win.manager.config.round5 or {}
            theme = round5_model.theme_for_game(cfg, self.info.id)
            if theme is None:
                text = "Nenhum perfil do WC ligado a este jogo."
            else:
                text = f"Perfil do WC: {theme['name']}."
                if not cfg.get("game_media_enabled", False):
                    text += " Ligue \"Funcionar com RGB ON GAME\" na página do ROUND5 para ele aparecer no jogo."
            self.lcd_status.setText(text)
        self.cover_btn.setText("Capa original" if self.info.id in self.page.covers.custom else "Trocar capa")
        self.action.setText(("Remover" if self.info.kind == "gsi" else "Desativar") if on
                            else ("Instalar" if self.info.kind == "gsi" else "Ativar"))
        if not on:
            self.status.setText(self.info.install_hint)
        elif snap.active == self.info.id:
            extra = f" ({snap.chroma_app})" if self.info.kind == "chroma" and snap.chroma_app else ""
            self.status.setText("Recebendo dados do jogo agora" + extra)
        elif self.info.id in snap.running:
            self.status.setText("Jogo aberto, esperando a partida começar." if self.info.kind in ("gsi", "riot", "forza", "rlstats")
                                else "Jogo aberto. As teclas destacadas já valem.")
            if self.info.kind == "forza":
                self.status.setText(f"Sem dados ainda. {self.info.install_hint}")
        elif self.info.kind == "chroma" and not snap.chroma_ok:
            self.status.setText(snap.error or "A porta do Chroma está ocupada.")
        else:
            self.status.setText("Ativo. Abra o jogo para a luz reagir." +
                                (f" {self.info.install_hint}" if self.info.kind in ("forza", "rlstats") else ""))
        self._dll_refresh()
    def _dll_refresh(self) -> None:
        if self.dll_status is None:
            return
        from .. import chroma_wrapper as cw

        entry = self.win.games.dll_installs().get(self.info.id)
        where = entry.get("dir") if isinstance(entry, dict) else entry
        at = entry.get("at", 0.0) if isinstance(entry, dict) else 0.0
        ok = bool(where) and cw.installed_in(Path(where))
        if where and not ok:  # o jogo atualizou e apagou a DLL, ou alguém removeu
            self.win.games.dll_installs().pop(self.info.id, None)
            where = None
        reader = self.win.games._dll
        if ok and reader.app:
            live = f" Recebendo luz de {reader.app} ✓"
        elif ok and at and not cw.loaded_since(at):
            live = (" O jogo ainda não carregou a DLL (abra ou reinicie o jogo). Se continuar assim, o jogo só aceita "
                    "a DLL oficial da Razer: remova esta e use o Synapse.")
        elif ok:
            live = " O jogo carregou a DLL, esperando ele mandar luz."
        else:
            live = ""
        self.dll_status.setText((f"DLL instalada em {where}.{live}" if ok else "DLL não instalada.") +
                                ("" if cw.bundled_dll() else " (Este build não tem a DLL.)"))
        self.dll_install.setVisible(not ok)
        self.dll_remove.setVisible(ok)

    def _dll_install(self) -> None:
        from .. import chroma_wrapper as cw

        from .dialogs import ask

        if not ask(self, "Luz do próprio jogo", f"Instalar no {self.info.name}?\n\n{cw.RISK}", "Instalar"):
            return
        folder = cw.process_dir(self.info.processes)
        if folder is None:
            exe, _ = QFileDialog.getOpenFileName(self, f"Onde está o executável do {self.info.name}?",
                                                 str(Path.home()), f"Jogo ({' '.join(self.info.processes)});;*.exe")
            if not exe:
                return
            folder = Path(exe).parent
        try:
            msg = cw.install(folder)
        except OSError as exc:
            self.win.toast(f"Não foi possível instalar: {exc}", "error")
            return
        import time as _time

        self.win.games.dll_installs()[self.info.id] = {"dir": str(folder), "at": _time.time()}
        self.win.games.sync()
        self.win._save_timer.start()
        self.win.toast(msg + ". Reinicie o jogo para valer.")
        self._dll_refresh()

    def _dll_remove(self) -> None:
        from .. import chroma_wrapper as cw

        entry = self.win.games.dll_installs().pop(self.info.id, None)
        where = entry.get("dir") if isinstance(entry, dict) else entry
        if where:
            try:
                self.win.toast(cw.uninstall(Path(where)) + ". Reinicie o jogo para valer.")
            except OSError as exc:
                self.win.toast(f"Não foi possível remover (feche o jogo e tente de novo): {exc}", "error")
                self.win.games.dll_installs()[self.info.id] = entry
        self.win.games.sync()
        self.win._save_timer.start()
        self._dll_refresh()

    def _toggle(self) -> None:
        toggle_game(self.win, self.info)
        self.page.refresh()


# ================================================================== expansão
class Expander(QWidget):
    """Caixa abaixo da fileira do card que abre e fecha animando só a altura.

    Sem efeito de transparência (forçava redesenhar tudo fora da tela a cada quadro) e com a altura final
    calculada pela largura real, para a animação não dar um pulo no fim.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setAlignment(Qt.AlignTop)
        self.content: QWidget | None = None
        self.setMaximumHeight(0)
        self.h = QPropertyAnimation(self, b"maximumHeight", self)
        self.h.setDuration(300)
        self.h.setEasingCurve(QEasingCurve.OutCubic)
        self._after = None
        self._lock = None  # (área de rolagem, página, altura mínima original) enquanto fecha
        self._scroll = None  # (barra, valor inicial, valor final, altura inicial) enquanto fecha
        self.h.valueChanged.connect(self._follow)
        self.h.finished.connect(self._done)

    def set_content(self, w: QWidget | None) -> None:
        if self.content is not None:
            self.content.setParent(None)
            self.content.deleteLater()
        self.content = w
        if w is not None:
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # cabe na largura da grade
            self.lay.addWidget(w)

    def _target(self) -> int:
        if self.content is None:
            return 0
        w = self.width() or (self.parentWidget().width() if self.parentWidget() else 900)
        lay = self.content.layout()
        if lay is not None and lay.hasHeightForWidth():
            h = lay.totalHeightForWidth(w)
            if h > 0:
                return h
        return max(self.content.sizeHint().height(), self.content.minimumSizeHint().height())

    # a grade perguntava a altura pela largura e recebia 0; a altura vem direto do conteúdo
    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return False

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, min(self.maximumHeight(), self._target()))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, min(self.maximumHeight(), self._target()))

    def _freeze(self) -> int:
        """Durante a animação o conteúdo fica no tamanho cheio e a caixa só corta a parte de baixo.

        Sem isso o Qt reorganiza o conteúdo a cada quadro num espaço menor e os itens pulam (glitch ao fechar).
        """
        h = self._target()
        if self.content is not None:
            self.content.setFixedHeight(h)
        return h

    def _unfreeze(self) -> None:
        if self.content is not None:
            self.content.setMinimumHeight(0)
            self.content.setMaximumHeight(MAX_H)

    def open(self) -> None:
        self.h.stop()
        start = self.maximumHeight() if self.maximumHeight() < MAX_H else self.height()
        end = self._freeze()
        sa = self._scroll_area()
        if sa is not None and sa.widget() is not None and self._lock is None and end > start:
            c = sa.widget()  # a página já cresce até o tamanho final: a área de rolagem não muda a cada quadro
            self._lock = (sa, c, c.minimumHeight())
            c.setMinimumHeight(max(c.height(), c.sizeHint().height()) + end - start)
        self.h.setStartValue(start)
        self.h.setEndValue(end)
        self._after = "open"
        self._scroll = None
        self.h.start()

    def _scroll_area(self) -> QScrollArea | None:
        w = self.parentWidget()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parentWidget()
        return w

    def close(self, after=None) -> None:
        self.h.stop()
        start = self.height()
        self._freeze()
        # a página não encolhe durante a animação: senão a rolagem é corrigida a cada quadro e tudo treme
        sa = self._scroll_area()
        if sa is not None and sa.widget() is not None and self._lock is None:
            c = sa.widget()
            self._lock = (sa, c, c.minimumHeight())
            c.setMinimumHeight(c.height())
            # rolagem que vai sobrar quando o painel sumir: ela acompanha o painel no mesmo movimento
            vp = sa.viewport().height()
            natural_after = max(vp, c.sizeHint().height() - start)
            bar = sa.verticalScrollBar()
            follow = (bar, bar.value(), min(bar.value(), max(0, natural_after - vp)), start)
        else:
            follow = None
        self.setMaximumHeight(start)
        self.h.setStartValue(start)
        self.h.setEndValue(0)
        self._after = after or "closed"
        self._scroll = None  # o start() emite um valor antigo: só segue a partir do primeiro quadro de verdade
        self.h.start()
        self._scroll = follow

    def _follow(self, v) -> None:
        """Fechando perto do fim da página: a rolagem anda junto com o painel (um movimento só, sem pulo)."""
        # aplica a altura nova em todos os níveis (grade -> seção -> página) no mesmo quadro: sem um nível
        # atrasado em relação ao outro (era isso que fazia os cards tremerem ao abrir e fechar)
        sa = self._scroll_area()
        top = sa.widget() if sa is not None else None
        w = self.parentWidget()
        while w is not None:
            if w.layout() is not None:
                w.layout().activate()
            if w is top:
                break
            w = w.parentWidget()
        if self._scroll is None:
            return
        bar, s0, s1, h0 = self._scroll
        if s0 != s1 and h0 > 0:
            k = 1 - max(0, min(h0, int(v))) / h0
            bar.setValue(round(s0 + (s1 - s0) * k))

    def _release(self) -> None:
        self._scroll = None
        """Solta a altura da página; se a rolagem passaria do fim, desliza até lá em vez de pular."""
        if self._lock is None:
            return
        sa, c, old = self._lock
        self._lock = None
        if c.layout() is not None:
            c.layout().activate()
        natural = max(sa.viewport().height(), c.sizeHint().height())
        bar = sa.verticalScrollBar()
        target = max(0, natural - sa.viewport().height())
        if bar.value() <= target:
            c.setMinimumHeight(old)
            return
        self._scroll_anim = QPropertyAnimation(bar, b"value", self)
        self._scroll_anim.setDuration(220)
        self._scroll_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._scroll_anim.setStartValue(bar.value())
        self._scroll_anim.setEndValue(target)
        self._scroll_anim.finished.connect(lambda: c.setMinimumHeight(old))
        self._scroll_anim.start()

    def _done(self) -> None:
        if self._after == "open":
            self._unfreeze()
            self.setMaximumHeight(MAX_H)  # depois de aberto, acompanha o tamanho do conteúdo
            if self._lock is not None:
                self._lock[1].setMinimumHeight(self._lock[2])
                self._lock = None
        elif callable(self._after):
            self._after()
            self._release()


# =================================================================== destaque
class StatePill(QWidget, ThemedWidget):
    """"● Ativo" ao lado do nome do jogo."""

    def __init__(self) -> None:
        super().__init__()
        self.text = ""
        self.color = "#4DFFA6"
        self.setFixedSize(0, 26)

    def set(self, text: str, color: str) -> None:
        if (text, color) == (self.text, self.color):
            return
        self.text, self.color = text, color
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Bold)
        self.setFixedWidth(QFontMetrics(f).horizontalAdvance(text) + 34)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        g.setPen(QPen(glass.alpha(self.color, .45), 1))
        g.setBrush(glass.alpha(self.color, .14))
        g.drawRoundedRect(r, 12, 12)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(self.color))
        g.drawEllipse(QRectF(10, r.center().y() - 3.5, 7, 7))
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Bold)
        g.setFont(f)
        g.setPen(QColor(self.color))
        g.drawText(r.adjusted(23, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        g.end()


class Badge(QWidget, ThemedWidget):
    """O que a luz acompanha no jogo (só informa; apagado = o jogo não manda isso)."""

    def __init__(self, text: str, icon: str) -> None:
        super().__init__()
        self.text = text
        self.icon_name = icon
        self.on = False
        self.setFixedSize(94, 74)

    def set_on(self, on: bool) -> None:
        self.on = on
        self.setToolTip(f"{self.text}: a luz acompanha" if on else f"{self.text}: este jogo não manda isso")
        self.setAccessibleName(self.toolTip())
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        glass.panel(g, QRectF(self.rect()).adjusted(1, 1, -1, -1), p, 12)
        if not self.on:
            g.setOpacity(.34)
        color = {"heart": "#E45CFF", "alert": "#E45CFF"}.get(self.icon_name, p.text) if self.on else p.muted
        g.drawPixmap(QPointF(self.width() / 2 - 13, 13), icon_pixmap(self.icon_name, color, 26))
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        g.setFont(f)
        g.setPen(QColor(p.text))
        g.drawText(QRectF(0, 45, self.width(), 20), Qt.AlignCenter, self.text)
        g.end()


class SyncBox(QFrame, ThemedWidget):
    """Caixa roxa de "Sincronizar com o jogo"."""

    def __init__(self, switch: ToggleSwitch) -> None:
        super().__init__()
        self.setFixedHeight(54)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 0, 12, 0)
        row.setSpacing(8)
        text = label("Sincronizar com o jogo")
        text.setStyleSheet("font-weight: 700;")
        row.addWidget(text, 1)
        row.addWidget(switch)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        fill = QLinearGradient(r.topLeft(), r.topRight())
        fill.setColorAt(0, glass.alpha("#5A28C8", .42 if self.palette_.dark else .12))
        fill.setColorAt(1, glass.alpha("#8A2EDC", .34 if self.palette_.dark else .16))
        g.setBrush(fill)
        g.setPen(QPen(QColor("#9C58EE"), 1.4))
        g.drawRoundedRect(r, 12, 12)
        g.end()


class GameHero(QWidget):
    """O jogo em destaque no topo: o último clicado, o que está aberto ou o primeiro ligado."""

    HEIGHT = 258

    def __init__(self, page: "GamesPage") -> None:
        super().__init__()
        self.setObjectName("clear")
        self.page = page
        self.win = page.win
        self.info = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card, cl = section()
        cl.setContentsMargins(13, 13, 20, 13)
        card.setMinimumHeight(self.HEIGHT)  # "Editar efeitos" abre as opções aqui dentro, animando a altura do card
        outer.addWidget(card)
        row = QHBoxLayout()
        row.setSpacing(0)
        cl.addLayout(row)
        self.expander = Expander()  # as opções do jogo abrem no próprio card
        cl.addWidget(self.expander)
        cl.setAlignment(self.expander, Qt.AlignTop)
        self.cover = CoverView(page.art, 463, 232)
        row.addWidget(self.cover, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(16, 8, 8, 6)
        col.setSpacing(9)
        self.title = label("")
        self.title.setStyleSheet("font-size: 26px; font-weight: 700;")
        self.pill = StatePill()
        col.addWidget(self.pill, 0, Qt.AlignLeft)  # acima do nome: do lado, cortava "Counter-Strike 2"
        col.addWidget(self.title)
        self.note = label("", "lead", wrap=True)
        self.note.setMaximumWidth(470)
        col.addWidget(self.note)
        badges = QHBoxLayout()
        badges.setSpacing(12)
        self.badges = {}
        for key, text, icon in BADGES:
            self.badges[key] = Badge(text, icon)
            badges.addWidget(self.badges[key])
        badges.addStretch()
        col.addLayout(badges)
        col.addStretch()
        row.addLayout(col, 1)

        line = QFrame()
        line.setFixedWidth(1)
        line.setStyleSheet("background: rgba(130,140,225,80);")
        row.addWidget(line)

        side = QVBoxLayout()
        side.setContentsMargins(14, 8, 0, 8)
        side.setSpacing(8)
        self.sync = ToggleSwitch()
        self.sync.setAccessibleName("Sincronizar com o jogo")
        self.sync.clicked.connect(self._sync)
        side.addWidget(SyncBox(self.sync))
        side.addSpacing(6)
        self.edit = button("Editar efeitos")
        self.edit.setMinimumHeight(48)
        self.edit.clicked.connect(self._edit)
        side.addWidget(self.edit)
        side.addStretch()
        self.side = QWidget()
        self.side.setObjectName("clear")
        self.side.setLayout(side)
        self.side.setFixedWidth(342)
        row.addWidget(self.side)
        self._icons = ""
        self.title_room = 420

    def fit(self, width: int) -> None:
        """Capa, selos e coluna da direita encolhem junto com a janela."""
        cover, badge, side = ((463, 94, 342) if width >= 1380 else (360, 82, 310) if width >= 1180
                              else (250, 70, 274) if width >= 940 else (0, 62, 262))
        self.cover.setVisible(cover > 0)
        if cover:
            self.cover.setFixedSize(cover, 232)
        for b in self.badges.values():
            b.setFixedWidth(badge)
            b.setVisible(width >= 800)
        self.side.setFixedWidth(side)
        self.title_room = max(140, min(560, width - cover - side - 70))
        if self.info is not None:
            self.show_game(self.info)

    def show_game(self, info) -> None:
        self.info = info
        win, svc = self.win, self.win.games
        p = win.palette
        snap = self.page.snap
        on = self.page.on.get(info.id, False)
        self.cover.set_game(info.id)
        self.title.ensurePolished()
        self.title.setText(self.title.fontMetrics().elidedText(info.name, Qt.ElideRight, self.title_room))
        self.title.setToolTip(info.name)
        if snap.active == info.id or info.id in snap.running:
            self.pill.set("Aberto agora", p.ok)
        elif on:
            self.pill.set("Ativo", p.ok)
        elif info.id in snap.installed:
            self.pill.set("Inativo", p.muted)
        else:
            self.pill.set("Não instalado", p.muted)
        self.note.setText(info.note)
        active = game_badges(info, self.win.games.health_mark(info.id) is not None)
        for key, b in self.badges.items():
            b.set_on(key in active)
        if self.sync.isChecked() != on:
            self.sync.setChecked(on)
            self.sync.update()
        if self._icons != p.name:
            self._icons = p.name
            self.edit.setIcon(make_icon("edit", p.text, 18))

    def _sync(self) -> None:
        if self.info is not None:
            toggle_game(self.win, self.info)
            self.page.refresh()

    def _edit(self) -> None:
        if self.info is None:
            return
        page = self.page
        page.search.clear()
        if page.selected == self.info.id and page.expander.content is not None:
            page.close_detail()  # o mesmo botão recolhe as opções
            return
        page.select(self.info.id)
        QTimer.singleShot(120, page.reveal_detail)


# ====================================================================== página
class GridHost(QWidget):
    resized = Signal()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self.resized.emit()


HOW_IT_REACTS = (
    ("Counter-Strike 2",
     "• Todos os dispositivos: cor do seu time (azul CT, laranja TR); pulsa em vermelho com a vida baixa.\n"
     "• Bomba plantada: vermelho no ritmo do bipe; a partir de 10 s alterna com rosa, nos últimos 5 s com amarelo.\n"
     "• Fim de round: verde se você ganhou, vermelho se perdeu, até o próximo round começar.\n"
     "• Flashbang: tudo fica branco e volta junto com a sua visão no jogo.\n"
     "• Fogo e fumaça aparecem por cima (na fumaça a bomba continua piscando)."),
    ("Dota 2 e League of Legends",
     "• Onda na cor do time, barras de vida e mana no teclado e batimento com a vida baixa.\n"
     "• Dano, cura, abate, nível, morte e volta à vida atravessam os LEDs."),
    ("Os outros jogos",
     "• Com o jogo aberto, a luz mostra o tema animado dele; jogos com Razer Chroma mandam a própria luz.\n"
     "• As teclas destacadas de cada jogo ficam sempre na cor escolhida.\n"
     "• Nada aqui lê a memória do jogo nem injeta código sem você pedir."),
)


class GamesPage(QWidget):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        custom = win.manager.config.games.setdefault("covers", {})
        self.covers = Covers(custom, (360, 540))  # vertical (Início)
        self.art = Covers(custom, (960, 560), wide=True)  # deitada (cards e destaque)
        # só o card daquela capa redesenha (antes eram todos, a cada capa que chegava)
        self.art.loaded.connect(self._art_loaded)  # método do widget: desliga sozinho quando a página some
        self.snap = win.games.snapshot()
        self.on: dict[str, bool] = {}
        self.selected: str | None = None
        self.featured = ""  # último jogo clicado (mostrado no destaque)
        self.filter = "mine"
        self._cols = 0
        self._card_w = 0
        self._running: frozenset = frozenset()
        self._icons = ""
        self.cards: list[GameCard] = []
        self.hero = None

        self.master = ToggleSwitch("", win.games.rgb_on_game)
        self.master.setAccessibleName("Ativar RGB on Game")
        self.master.toggled.connect(self._master)
        box = Section()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(22, 10, 16, 10)
        bl.setSpacing(18)
        text = label("Ativar RGB on Game")
        text.setStyleSheet("font-size: 15px; font-weight: 600;")
        bl.addWidget(text)
        bl.addWidget(self.master)
        page, lay = page_base(label("RGB ON GAME", "h1"), "As luzes reagem ao jogo aberto.", [box])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        self.tabs = SegmentedTabs([("mine", "Meus Jogos", "grid"), ("all", "Compatíveis", "star"),
                                   ("config", "Configurações", "gear")], self.filter)
        self.tabs.changed.connect(self._filter)
        lay.addWidget(self.tabs, 0, Qt.AlignLeft)

        self.hero = GameHero(self)
        lay.addWidget(self.hero)

        self.list_head = QWidget()
        self.list_head.setObjectName("clear")
        self.list_head.setFixedHeight(56)
        head = QHBoxLayout(self.list_head)
        head.setContentsMargins(0, 6, 0, 0)
        head.setSpacing(14)
        tcol = QVBoxLayout()
        tcol.setSpacing(0)
        self.list_title = label("Jogos detectados", "h2")
        self.list_title.setStyleSheet("font-size: 21px;")
        tcol.addWidget(self.list_title)
        self.list_hint = label("", "muted")
        tcol.addWidget(self.list_hint)
        head.addLayout(tcol, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar jogo...")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedSize(320, 46)
        self.search.textChanged.connect(lambda _t: self._relayout(force=True))
        self.search_icon = self.search.addAction(make_icon("search", win.palette.muted, 18), QLineEdit.LeadingPosition)
        head.addWidget(self.search, 0, Qt.AlignVCenter)
        self.rescan_btn = button("", "square", tip="Procurar os jogos instalados de novo")
        self.rescan_btn.setFixedSize(46, 46)
        self.rescan_btn.clicked.connect(self._rescan)
        head.addWidget(self.rescan_btn, 0, Qt.AlignVCenter)
        lay.addWidget(self.list_head)

        self.empty = label("Nenhum jogo com esse nome.", "muted")
        self.empty.setVisible(False)
        lay.addWidget(self.empty)
        self._order_key = None
        self.host = GridHost()
        self.host.setObjectName("clear")
        self.host.setMinimumWidth(CARD_MIN_W)  # senão os cards de largura fixa não deixam a janela encolher
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(0)
        self.grid.setVerticalSpacing(0)
        self.cards = [GameCard(self, info) for info in GAMES]
        for c in self.cards:
            c.clicked.connect(lambda _=False, c=c: self.feature(c.info.id))
        self.expander = self.hero.expander
        self.host.resized.connect(self._relayout)
        lay.addWidget(self.host)
        self.config_box = self._build_config()
        self.config_box.setVisible(False)
        lay.addWidget(self.config_box)
        lay.addStretch()
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.close_detail)
        self._relayout(force=True)
        self.refresh()

    def _art_loaded(self, gid: str) -> None:
        for c in self.cards:
            if c.info.id == gid:
                c.update()

    def _build_config(self) -> QWidget:
        box = QWidget()
        box.setObjectName("clear")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(16)
        card, cl = section("Estado", None, icon="pulse")
        self.state = label("", None, wrap=True)
        cl.addWidget(self.state)
        self.services = label("", "muted", wrap=True)
        cl.addWidget(self.services)
        cl.addWidget(label("Com o modo ativado, a luz do jogo vale só enquanto ele está aberto. Ao fechar, "
                           "cada dispositivo volta ao efeito de sempre.", "muted", wrap=True))
        bl.addWidget(card)
        card, cl = section("Como a luz reage no jogo", None, icon="info")
        for name, text in HOW_IT_REACTS:
            cl.addWidget(label(name, "field"))
            cl.addWidget(label(text, "muted", wrap=True))
        bl.addWidget(card)
        return box

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self.hero.fit(self.width())
        self.search.setFixedWidth(320 if self.width() >= 940 else 220)

    # -- grade ----------------------------------------------------------------
    def shown(self) -> list:
        """Cards na ordem da grade: abertos, instalados e o resto (cada grupo na ordem de sempre), com a busca."""
        q = _fold(self.search.text())
        snap = self.snap
        mine = set(snap.installed) | set(snap.running) | {g for g, on in self.on.items() if on}
        only_mine = self.filter == "mine" and not q and bool(mine)  # a busca procura em todos
        rank = {c.info.id: (0 if (c.info.id in snap.running or snap.active == c.info.id) else
                            1 if c.info.id in snap.installed else 2, i) for i, c in enumerate(self.cards)}
        return sorted((c for c in self.cards if (not q or q in _fold(c.info.name) or q in c.info.id)
                       and (not only_mine or c.info.id in mine or c.info.id == self.selected)),
                      key=lambda c: rank[c.info.id])

    def _row_of(self, gid: str | None) -> int | None:
        if gid is None or not self._cols:
            return None
        i = next((n for n, c in enumerate(self.shown()) if c.info.id == gid), None)
        return None if i is None else i // self._cols

    def _relayout(self, force: bool = False) -> None:
        width = self.host.width()
        cols = max(1, width // CARD_MIN_W) if width > 0 else 5
        card_w = min(280, width // cols) if width > 0 else CARD_MIN_W
        if cols == self._cols and card_w == self._card_w and not force:
            return
        self._cols, self._card_w = cols, card_w
        shown = self.shown()
        while self.grid.count():
            self.grid.takeAt(0)
        for card in self.cards:
            card.set_width(card_w)
            card.setVisible(card in shown)
        self.empty.setVisible(not shown and self.tabs.value != "config")
        for i, card in enumerate(shown):
            r = i // cols
            grid_row = r
            self.grid.addWidget(card, grid_row, i % cols, Qt.AlignLeft | Qt.AlignTop)
        for c in range(max(cols + 1, self.grid.columnCount())):  # sobra de largura vai para a coluna vazia no fim
            self.grid.setColumnStretch(c, 1 if c == cols else 0)

    def _filter(self, value: str) -> None:
        config = value == "config"
        self.tabs.set_value(value)
        if not config:
            self.filter = value
        for w in (self.hero, self.list_head, self.host):
            w.setVisible(not config)
        self.config_box.setVisible(config)
        self._list_texts()
        self._relayout(force=True)

    def _list_texts(self) -> None:
        mine = self.filter == "mine"
        self.list_title.setText("Jogos detectados" if mine else "Jogos compatíveis")
        self.list_hint.setText("Jogos instalados e compatíveis com sincronização RGB." if mine
                               else "Tudo o que o Syntra reconhece, instalado ou não.")

    def _rescan(self) -> None:
        self.rescan_btn.setEnabled(False)

        def done(found, exc) -> None:
            self.rescan_btn.setEnabled(True)
            if exc is not None:
                self.win.toast(f"Não deu para procurar os jogos: {exc}", "error")
                return
            svc = self.win.games
            with svc._lock:  # o serviço refaz essa lista sozinho a cada 2 minutos
                svc._snap.installed = set(found)
            self.refresh()
            self.win.toast(f"{len(found)} jogo(s) instalado(s) encontrado(s)")

        self.win.worker.submit(installed_games, done)

    def reveal_detail(self) -> None:
        """Rola a página até as opções do jogo que acabaram de abrir."""
        area = self.expander._scroll_area()
        if area is None or self.expander.content is None:
            return
        full = self.hero.height() - self.expander.height() + self.expander._target()  # altura já aberto
        if full + 24 <= area.viewport().height():
            area.ensureWidgetVisible(self.hero, 0, 12)
            return
        # opções mais altas que a janela: só sobe até o topo do card (rolar para baixo no meio da animação tremia)
        top = self.hero.mapTo(area.widget(), QPoint(0, 0)).y() - 12
        bar = area.verticalScrollBar()
        if top < bar.value():
            bar.setValue(max(0, top))

    def featured_game(self):
        snap = self.snap
        running = next((g.id for g in GAMES if g.id == snap.active or g.id in snap.running), "")
        gid = (self.selected or self.featured or running
               or next((g.id for g in GAMES if self.on.get(g.id)), "")
               or next((g.id for g in GAMES if g.id in snap.installed), "") or GAMES[0].id)
        return next(g for g in GAMES if g.id == gid)

    def featured_id(self) -> str:
        return self.hero.info.id if self.hero is not None and self.hero.info is not None else ""

    def feature(self, gid: str) -> None:
        """Clique num card: vai para o destaque (com o painel aberto, o painel troca junto)."""
        if self.expander.content is not None:
            self.select(gid)
            return
        self.featured = gid
        self.hero.show_game(self.featured_game())
        for c in self.cards:
            c.setChecked(False)
            c.update()

    def select(self, gid: str) -> None:
        self.featured = gid
        if gid == self.selected and self.expander.content is not None:  # clicar de novo fecha
            self.close_detail()
            return
        same_row = self.expander.content is not None  # troca o jogo dentro do mesmo card, sem fechar
        self._open(gid, keep_height=same_row)

    def _open(self, gid: str, keep_height: bool = False) -> None:
        self.expander.h.setDuration(300)
        self.selected = gid
        info = next(g for g in GAMES if g.id == gid)
        self.hero.show_game(info)
        for c in self.cards:
            c.setChecked(c.info.id == gid)
            c.update()
        detail = GameDetail(self, info)
        self.win.theme_widget(detail)
        detail.closed.connect(self.close_detail)
        start = self.expander.height() if keep_height else 0
        self.expander.setMaximumHeight(start)
        self.expander.set_content(detail)
        self.expander.open()

    def close_detail(self) -> None:
        if self.expander.content is None:
            return
        for c in self.cards:
            c.setChecked(False)
        self.expander.h.setDuration(240)
        self.expander.close(after=self._closed)

    def _closed(self) -> None:
        self.expander.set_content(None)
        self.selected = None
        self._relayout(force=True)

    # -- estado ---------------------------------------------------------------
    def tick(self) -> None:
        pass  # nada animado por quadro aqui; o estado atualiza em refresh()

    def media_available(self, game_id: str) -> bool:
        """A mídia do LCD só é oferecida com a ROUND5 conectada ou quando já há playlist configurada."""
        from .. import round5_model

        cfg = self.win.manager.config.round5 or {}
        return self.win.round5.status().detected or round5_model.theme_for_game(cfg, game_id) is not None

    def _master(self, on: bool) -> None:
        self.win.games.set_rgb_on_game(on)
        self.win._save_timer.start()
        self.win.toast("RGB ON GAME " + ("ativado" if on else "desativado"))
        if on:
            self.win.ucal_live_for_games()
        self.refresh()

    def refresh(self, source=None) -> None:
        svc = self.win.games
        self.snap = svc.snapshot()
        self.on = {g.id: is_on(self.win, g) for g in GAMES}
        running = frozenset(self.snap.running)
        if running - self._running:
            self.featured = ""  # um jogo acabou de abrir: ele assume o destaque
        self._running = running
        if self.master.isChecked() != svc.rgb_on_game:
            self.master.blockSignals(True)
            self.master.setChecked(svc.rgb_on_game)
            self.master.blockSignals(False)
            self.master.update()
        p = self.win.palette
        if self._icons != p.name:
            self._icons = p.name
            self.search_icon.setIcon(make_icon("search", p.muted, 18))
            self.rescan_btn.setIcon(make_icon("refresh", p.text, 20))
        self._list_texts()
        key = (frozenset(self.snap.running), frozenset(self.snap.installed), self.snap.active,
               frozenset(g for g, on in self.on.items() if on))
        if key != self._order_key:
            self._order_key = key
            if self.expander.h.state() != QAbstractAnimation.Running:
                self._relayout(force=True)
        self.hero.show_game(self.featured_game())
        for c in self.cards:
            c.update()
        if isinstance(self.expander.content, GameDetail):
            self.expander.content.refresh()
        gid = svc.current_game()
        name = next((g.name for g in GAMES if g.id == gid), "")
        if not svc.rgb_on_game:
            self.state.setText("Desativado: os jogos não mudam a luz.")
        elif name:
            self.state.setText(f"{name} aberto: a luz está seguindo o jogo.")
        else:
            self.state.setText("Ativado. Esperando um jogo vinculado abrir.")
        lines = ["Receptor do CS2 e do Dota 2: " + ("pronto" if self.snap.gsi_ok else "desligado (nenhum ligado)"),
                 "Porta do Razer Chroma: " + ("pronta" if self.snap.chroma_ok else "desligada ou ocupada")]
        if self.snap.error:
            lines.append(self.snap.error)
        self.services.setText("\n".join(lines))
