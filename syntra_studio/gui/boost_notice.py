"""Aviso do modo jogo no canto inferior direito ("Otimizando…" e o que foi limpo) e o controle que o aciona."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

from .. import optimizer
from ..config import config_dir
from ..games import GAMES_BY_ID
from .overlay_window import OverlayWindow

if TYPE_CHECKING:
    from .app import MainWindow

WIDTH, MARGIN, SHOW_FOR_MS = 340, 24, 7000


class BoostNotice(OverlayWindow):
    """Cartão transparente a clique, por cima do jogo. Reaproveita a escolha de monitor e o "sempre no topo" do overlay."""

    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        self.working = False
        self.title = ""
        self.sub = ""
        self.rows: list[tuple[str, str]] = []
        self.angle = 0
        self._spin = QTimer(self, interval=40)
        self._spin.timeout.connect(self._turn)
        self._hide = QTimer(self, singleShot=True, interval=SHOW_FOR_MS)
        self._hide.timeout.connect(self.hide)

    # -- conteúdo ------------------------------------------------------------
    def show_working(self, game: str) -> None:
        self.working, self.title, self.sub, self.rows = True, "Otimizando…", game, []
        self._hide.stop()
        self._spin.start()
        self._place()

    def show_result(self, rep: "optimizer.BoostReport") -> None:
        self.working, self.title, self.sub = False, "Pronto para jogar", rep.game
        self._spin.stop()
        self.rows = result_rows(rep)
        self._place()
        self._hide.start()

    def _turn(self) -> None:
        self.angle = (self.angle + 24) % 360
        self.update()

    def _place(self) -> None:
        self.resize(WIDTH, self._height())
        geo = self._screen().geometry()
        self.move(geo.right() - WIDTH - MARGIN, geo.bottom() - self.height() - MARGIN - 40)  # 40: acima da barra de tarefas
        if not self.isVisible():
            self.show()
        self._keep_on_top()
        self.update()

    def _height(self) -> int:
        return 20 + 40 + (len(self.rows) * 26 + 6 if self.rows else 0) + 14

    # -- desenho -------------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = self.win.palette
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        card = QRectF(1, 1, self.width() - 2, self.height() - 2)
        bg = QColor(p.surface if p.dark else "#FFFFFF")
        bg.setAlpha(238)
        g.setBrush(bg)
        g.setPen(QPen(QColor(p.line), 1))
        g.drawRoundedRect(card, 14, 14)

        cx, cy = 38.0, 20 + 18.0
        accent = QColor(p.accent)
        if self.working:
            ring = QRectF(cx - 11, cy - 11, 22, 22)
            g.setPen(QPen(QColor(p.line), 3))
            g.setBrush(Qt.NoBrush)
            g.drawEllipse(ring)
            g.setPen(QPen(accent, 3, Qt.SolidLine, Qt.RoundCap))
            g.drawArc(ring, -self.angle * 16, 100 * 16)
        else:
            ok = QColor(p.ok)
            g.setPen(Qt.NoPen)
            fill = QColor(ok)
            fill.setAlpha(46)
            g.setBrush(fill)
            g.drawEllipse(QRectF(cx - 13, cy - 13, 26, 26))
            tick = QPainterPath()
            tick.moveTo(cx - 6, cy + 0.5)
            tick.lineTo(cx - 1.5, cy + 5)
            tick.lineTo(cx + 6.5, cy - 4.5)
            g.setPen(QPen(ok, 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.setBrush(Qt.NoBrush)
            g.drawPath(tick)

        title_font, small, value = QFont(), QFont(), QFont()
        title_font.setPixelSize(16)
        title_font.setBold(True)
        small.setPixelSize(12)
        value.setPixelSize(13)
        value.setBold(True)
        left = 66.0
        g.setFont(title_font)
        g.setPen(QColor(p.text))
        g.drawText(QRectF(left, 14, WIDTH - left - 16, 22), Qt.AlignLeft | Qt.AlignVCenter, self.title)
        g.setFont(small)
        g.setPen(QColor(p.muted))
        sub = QFontMetricsF(small).elidedText(self.sub or "Syntra Studio", Qt.ElideRight, WIDTH - left - 16)
        g.drawText(QRectF(left, 36, WIDTH - left - 16, 18), Qt.AlignLeft | Qt.AlignVCenter, sub)

        y = 66.0
        if self.rows:
            g.setPen(QPen(QColor(p.line), 1))
            g.drawLine(16, int(y - 4), WIDTH - 16, int(y - 4))
        for name, val in self.rows:
            g.setFont(small)
            g.setPen(QColor(p.muted))
            g.drawText(QRectF(18, y, 150, 24), Qt.AlignLeft | Qt.AlignVCenter, name)
            g.setFont(value)
            g.setPen(QColor(p.text))
            g.drawText(QRectF(150, y, WIDTH - 150 - 18, 24), Qt.AlignRight | Qt.AlignVCenter, val)
            y += 26
        g.end()


def result_rows(rep: "optimizer.BoostReport") -> list[tuple[str, str]]:
    """As linhas do que foi feito, no estilo do Razer Cortex ("RAM liberada: 1,2 GB")."""
    rows: list[tuple[str, str]] = []
    if rep.ram is not None:
        rows.append(("RAM liberada", optimizer.format_bytes(rep.ram.freed)))
    if rep.files is not None:
        rows.append(("Arquivos removidos", f"{optimizer.format_bytes(rep.files.bytes)} ({rep.files.files})"))
    if rep.hotkeys_off:
        rows.append(("Teclas de aderência", "atalho desativado"))
    return rows or [("Nada a fazer", "tudo certo")]


def summary(rep: "optimizer.BoostReport") -> str:
    return " · ".join(f"{a}: {b}" for a, b in result_rows(rep))


class BoostController(QObject):
    """Liga o ``GameBooster`` à interface: o trabalho roda em outra thread e os sinais voltam para a janela."""

    started = Signal(str)
    finished = Signal(object)

    def __init__(self, win: "MainWindow") -> None:
        super().__init__(win)
        self.win = win
        self.notice = BoostNotice(win)
        self.booster = optimizer.GameBooster(lambda: win.prefs.optimizer, self.started.emit, self.finished.emit,
                                             name_of=_game_name, exclude=self.playing,
                                             state_path=config_dir() / "teclas-modo-jogo.json")
        self.started.connect(self._started)
        self.finished.connect(self._finished)

    def playing(self) -> set[str]:
        """Executáveis dos jogos abertos (a otimização não mexe na memória deles)."""
        names: set[str] = set()
        for gid in self.win.games.snapshot().running:
            if gid in GAMES_BY_ID:
                names.update(p.lower() for p in GAMES_BY_ID[gid].processes)
        return names

    def cfg(self) -> dict:
        return optimizer.settings(self.win.prefs.optimizer)

    def tick(self) -> None:
        self.booster.tick(self.win.games.snapshot().running)

    def run_now(self) -> bool:
        cfg = self.cfg()
        cfg["game_files"], cfg["game_ram"] = True, True  # o botão sempre faz o trabalho todo
        return self.booster.start("Otimização manual", cfg)

    def shutdown(self) -> None:
        self.booster.restore_hotkeys()
        self.notice.hide()

    def _started(self, game: str) -> None:
        if self.cfg()["game_overlay"]:
            self.notice.show_working(game)

    def _finished(self, rep) -> None:
        if self.cfg()["game_overlay"]:
            self.notice.show_result(rep)
        self.win.optimize_page.refresh(rep)


def _game_name(gid: str) -> str:
    g = GAMES_BY_ID.get(gid)
    return g.name if g else gid
