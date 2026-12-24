"""Página Início: um resumo do setup com atalhos. Só mostra o que o app lê ou faz de verdade."""

from __future__ import annotations

import time

from collections import deque
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..battery_hub import STALE
from .. import fans as fan_model
from .. import overlay as overlay_model
from ..games import GAMES
from . import glass
from .device_photos import photo_menu
from .pages import _ClickCard, page_base, section
from .widgets import (ThemedWidget, ToggleSwitch, button, clear_layout, icon_pixmap, label,
                      paint_device_card, update_card_light)

if TYPE_CHECKING:
    from .app import MainWindow

DEVICE_W = 168  # largura mínima de um card de aparelho


def _font(widget: QWidget, px: int, weight=QFont.Normal) -> QFont:
    f = QFont(widget.font())
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


class DeviceCard(QAbstractButton, ThemedWidget):
    """A foto (ou o desenho aceso) do aparelho, o nome e a faixa de luz ao vivo."""

    def __init__(self, name: str, icon: str, photo=None) -> None:
        super().__init__()
        self.photo = photo  # função que devolve a foto pronta, ou None
        self.name = name
        self.icon_name = icon
        self.colors: list = []
        self.battery: tuple[int, bool] | None = None
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(name)
        self.setToolTip(f"Abrir {name}")
        self.setFixedHeight(168)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, 168)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(DEVICE_W, 168)

    def set_colors(self, colors: list) -> None:
        if colors != self.colors:
            self.colors = colors
            update_card_light(self)

    def enterEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        hot = self.underMouse() or self.hasFocus()
        paint_device_card(self, g, r, p, self.name, self.icon_name, self.photo() if self.photo else None,
                          self.colors, hot)
        if self.battery is not None:
            self._paint_battery(g, p)
        g.end()

    def set_battery(self, level: int | None, charging: bool = False, text: str = "") -> None:
        found = None if level is None else (level, charging)
        if text:
            self.setToolTip(f"Abrir {self.name}\n{text}")
        if found != self.battery:
            self.battery = found
            self.update()

    def _paint_battery(self, g: QPainter, p) -> None:
        level, charging = self.battery
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(0, 0, 0, 120))                      # legível por cima da foto
        g.drawRoundedRect(QRectF(7, 9, 66, 21), 10, 10)
        body = QRectF(12, 14, 22, 11)
        g.setPen(QPen(QColor(p.muted), 1.2))
        g.setBrush(Qt.NoBrush)
        g.drawRoundedRect(body, 3, 3)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(p.muted))
        g.drawRect(QRectF(body.right() + 1.5, 17, 2, 5))
        g.setBrush(QColor(p.ok if charging or level > 50 else "#ffb020" if level > 20 else "#ff4d5e"))
        g.drawRoundedRect(QRectF(14, 16, 18 * level / 100, 7), 1.5, 1.5)
        font = g.font()
        font.setPixelSize(11)
        font.setBold(True)
        g.setFont(font)
        g.setPen(QColor("#ffffff"))
        g.drawText(QRectF(40, 11, 34, 17), Qt.AlignVCenter | Qt.AlignLeft, f"{level}%")


class Ring(QWidget, ThemedWidget):
    """Anel de uso (0-100%) com a porcentagem no meio e a temperatura embaixo."""

    def __init__(self, name: str, color: str) -> None:
        super().__init__()
        self.name = name
        self.color = color
        self.load: float | None = None
        self.temp: float | None = None
        self._shown = 0.0   # valor desenhado: desliza até ``load`` (o texto já mostra o valor novo)
        self._glide = QTimer(self, interval=33)
        self._glide.timeout.connect(self._step)
        self.setFixedSize(138, 164)

    def _step(self) -> None:
        goal = self.load or 0.0
        self._shown += (goal - self._shown) * 0.28
        if abs(goal - self._shown) < 0.2 or not self.isVisible():
            self._shown = goal
            self._glide.stop()
        self.update()

    def set_values(self, load: float | None, temp: float | None) -> None:
        if (load, temp) != (self.load, self.temp):
            self.load, self.temp = load, temp
            if self.isVisible() and abs((load or 0.0) - self._shown) > 0.5:
                self._glide.start()
            else:
                self._shown = load or 0.0
            self.setAccessibleName(f"{self.name}: uso {self._pct()}, temperatura {self._temp()}")
            self.update()

    def _pct(self) -> str:
        return "—" if self.load is None else f"{self.load:.0f}%"

    def _temp(self) -> str:
        return "—" if self.temp is None else f"{self.temp:.0f} °C"

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(18, 8, 102, 102)
        color = (p.amber if self.name == "GPU" else p.accent) if p.flat else self.color
        g.setBrush(glass.alpha(color, .06))
        g.setPen(QPen(glass.alpha("#8C9BFF", .22), 8))
        g.drawEllipse(r)
        if self._shown > 0.2:
            span = -round(360 * 16 * min(100.0, self._shown) / 100)
            g.setPen(QPen(QColor(color), 8, Qt.SolidLine, Qt.RoundCap))
            g.drawArc(r, 225 * 16, span)
        g.setPen(QColor(p.text))
        g.setFont(_font(self, 24, QFont.Bold))
        g.drawText(r.adjusted(0, -8, 0, -8), Qt.AlignCenter, self._pct())
        g.setFont(_font(self, 12))
        g.setPen(QColor(p.muted))
        g.drawText(QRectF(r.left(), r.center().y() + 12, r.width(), 18), Qt.AlignCenter, self.name)
        g.setFont(_font(self, 15, QFont.DemiBold))
        width = g.fontMetrics().horizontalAdvance(self._temp()) + 24
        x = self.width() / 2 - width / 2
        g.drawPixmap(QPointF(x, 132), icon_pixmap("thermo", color, 20))
        g.setPen(QColor(p.text))
        g.drawText(QRectF(x + 24, 130, width, 24), Qt.AlignVCenter | Qt.AlignLeft, self._temp())
        g.end()


class Bar(QWidget, ThemedWidget):
    """Barra de preenchimento em degradê (memória RAM)."""

    def __init__(self) -> None:
        super().__init__()
        self.share = 0.0
        self._shown = 0.0
        self._glide = QTimer(self, interval=33)
        self._glide.timeout.connect(self._step)
        self.setFixedHeight(12)

    def _step(self) -> None:
        self._shown += (self.share - self._shown) * 0.28
        if abs(self.share - self._shown) < .004 or not self.isVisible():
            self._shown = self.share
            self._glide.stop()
        self.update()

    def set_share(self, share: float) -> None:
        if abs(share - self.share) > .002:
            self.share = share
            if self.isVisible():
                self._glide.start()
            else:
                self._shown = share
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0, 1, 0, -1)
        g.setPen(Qt.NoPen)
        g.setBrush(glass.alpha("#8C9BFF", .2))
        g.drawRoundedRect(r, 5, 5)
        if self._shown > 0:
            grad = QLinearGradient(r.topLeft(), r.topRight())
            p = self.palette_
            grad.setColorAt(0, QColor(p.accent if p.flat else "#4C6BFF"))
            grad.setColorAt(1, QColor(p.amber if p.flat else "#B04BFF"))
            g.setBrush(grad)
            g.drawRoundedRect(QRectF(r.left(), r.top(), max(10.0, r.width() * min(1.0, self._shown)), r.height()), 5, 5)
        g.end()


class FanChart(QWidget, ThemedWidget):
    """A curva da primeira fan em modo curva ou, sem curva, o RPM dos últimos minutos."""

    def __init__(self) -> None:
        super().__init__()
        self.points: list[tuple[float, float]] = []  # 0..1
        self.dots = False
        self.caption = ""
        self.setMinimumSize(180, 120)

    def set_data(self, points: list, dots: bool, caption: str) -> None:
        if (points, dots, caption) != (self.points, self.dots, self.caption):
            self.points, self.dots, self.caption = points, dots, caption
            self.setAccessibleName(caption)
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(6, 8, -8, -22)
        g.setPen(QPen(glass.alpha("#8C9BFF", .18), 1))
        for i in range(4):
            y = r.top() + r.height() * i / 3
            g.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        g.drawLine(r.topLeft(), r.bottomLeft())
        g.drawLine(r.topRight(), r.bottomRight())
        g.setFont(_font(self, 11))
        g.setPen(QColor(p.muted))
        g.drawText(QRectF(r.left(), r.bottom() + 4, r.width(), 16), Qt.AlignCenter, self.caption)
        if len(self.points) > 1:
            pts = [QPointF(r.left() + r.width() * x, r.bottom() - r.height() * max(0.0, min(1.0, y)))
                   for x, y in self.points]
            line = QPainterPath(pts[0])
            for q in pts[1:]:
                line.lineTo(q)
            area = QPainterPath(line)
            area.lineTo(pts[-1].x(), r.bottom())
            area.lineTo(pts[0].x(), r.bottom())
            area.closeSubpath()
            fill = QLinearGradient(0, r.top(), 0, r.bottom())
            tone = p.accent if p.flat else "#B66BFF"
            fill.setColorAt(0, glass.alpha(tone, .18))
            fill.setColorAt(1, glass.alpha(tone, .02))
            g.fillPath(area, fill)
            g.setBrush(Qt.NoBrush)
            g.setPen(QPen(QColor(tone), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.drawPath(line)
            if self.dots:
                g.setPen(QPen(QColor(tone), 2))
                g.setBrush(QColor(p.surface))
                for q in pts:
                    g.drawEllipse(q, 4.2, 4.2)
        g.end()


class FanRow(QAbstractButton, ThemedWidget):
    def __init__(self) -> None:
        super().__init__()
        self.name = ""
        self.rpm = ""
        self.setFixedHeight(44)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, 44)

    def set_values(self, name: str, rpm: str) -> None:
        if (name, rpm) != (self.name, self.rpm):
            self.name, self.rpm = name, rpm
            self.setAccessibleName(f"{name}: {rpm} RPM")
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        glass.panel(g, r, p, 12, selected=self.underMouse() or self.hasFocus())
        g.drawPixmap(QPointF(r.left() + 12, r.center().y() - 10), icon_pixmap("fan", p.text, 20))
        g.setFont(_font(self, 13, QFont.DemiBold))
        g.setPen(QColor(p.text))
        g.drawText(QRectF(r.left() + 42, r.top(), r.width() - 160, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   g.fontMetrics().elidedText(self.name, Qt.ElideRight, int(r.width() - 160)))
        g.setFont(_font(self, 11, QFont.DemiBold))
        unit = g.fontMetrics().horizontalAdvance("RPM")
        g.setPen(QColor(p.accent))
        g.drawText(QRectF(r.right() - 34 - unit, r.top() + 1, unit + 2, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   "RPM")
        g.setFont(_font(self, 15, QFont.Bold))
        g.drawText(QRectF(r.right() - 118 - unit, r.top(), 78, r.height()), Qt.AlignVCenter | Qt.AlignRight, self.rpm)
        g.drawPixmap(QPointF(r.right() - 24, r.center().y() - 8), icon_pixmap("right", p.muted, 16))
        g.end()


class Wave(QWidget, ThemedWidget):
    """A ondinha colorida do card do jogo."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(30)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        path = QPainterPath(QPointF(2, h * .72))
        path.cubicTo(w * .22, h * .95, w * .3, h * .3, w * .48, h * .5)
        path.cubicTo(w * .66, h * .72, w * .74, h * .05, w - 2, h * .38)
        grad = QLinearGradient(0, 0, w, 0)
        for i, color in enumerate(("#0000FFFF", "#22E0FF", "#4DFF9A", "#FFD23D", "#FF4D8D", "#B04BFF")):
            grad.setColorAt(i / 5, QColor(color) if i else QColor(34, 224, 255, 0))
        for width, a in ((7, .22), (2, 1.0)):
            g.setOpacity(a)
            g.setPen(QPen(QBrush(grad), width, Qt.SolidLine, Qt.RoundCap))
            g.drawPath(path)
        g.end()


class CoverView(QWidget, ThemedWidget):
    """Capa de um jogo recortada para preencher o espaço, com cantos arredondados."""

    def __init__(self, covers, width: int, height: int) -> None:
        super().__init__()
        self.covers = covers
        self.gid = ""
        self._pix = None   # capa já recortada e reduzida ao tamanho da caixa (reescalar a cada quadro piscava)
        self._pix_key = None
        self.setFixedSize(width, height)
        covers.loaded.connect(self._loaded)

    def _loaded(self, gid: str) -> None:
        if gid == self.gid:
            self.update()

    def set_game(self, gid: str) -> None:
        if gid != self.gid:
            self.gid = gid
            self.update()

    def _cover_pix(self, img, r: QRectF):
        dpr = self.devicePixelRatioF()
        w, h = round(r.width() * dpr), round(r.height() * dpr)
        key = (img.cacheKey(), w, h)
        if key != self._pix_key:
            scaled = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            y = round((scaled.height() - h) * .35)  # recorte central, um pouco mais para o alto
            pix = QPixmap.fromImage(scaled.copy((scaled.width() - w) // 2, y, w, h))
            pix.setDevicePixelRatio(dpr)
            self._pix, self._pix_key = pix, key
        return self._pix

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(r, 12, 12)
        g.save()
        g.setClipPath(clip)
        img = self.covers.image(self.gid) if self.gid else None
        if img is None:
            g.fillRect(r, glass.alpha("#6A5CC8", .3))
            g.drawPixmap(QPointF(r.center().x() - 20, r.center().y() - 20), icon_pixmap("pad", p.muted, 40))
        else:
            g.drawPixmap(r.toRect().topLeft(), self._cover_pix(img, r))
        g.restore()
        g.setPen(QPen(glass.alpha("#8C9BFF", .35), 1))
        g.setBrush(Qt.NoBrush)
        g.drawRoundedRect(r, 12, 12)
        g.end()


class HomePage(QWidget):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        page, lay = page_base(label("Início", "h1"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.rows: list[tuple[QHBoxLayout, int, int]] = []
        self.cards_per_row = 4
        self._narrow = False
        self._rpm: deque = deque(maxlen=90)
        self._rpm_id = ""

        def row(left: QFrame, right: QFrame, a: int, b: int) -> None:
            box = QGridLayout()
            box.setHorizontalSpacing(16)
            box.setVerticalSpacing(16)
            box.addWidget(left, 0, 0)
            box.addWidget(right, 0, 1)
            box.setColumnStretch(0, a)
            box.setColumnStretch(1, b)
            lay.addLayout(box)
            self.rows.append((box, a, b))

        # aparelhos
        self.count_btn = button("", "quiet")
        self.count_btn.clicked.connect(lambda: win.go("devices"))
        devices, cl = section("Seus Dispositivos", None, self.count_btn, icon="image", tone="accent")
        self.dev_grid = QGridLayout()
        self.dev_grid.setSpacing(8)
        cl.addLayout(self.dev_grid)
        self.no_devices = label("", "muted", wrap=True)
        cl.addWidget(self.no_devices)
        cl.addStretch()
        self.bars: dict[str, DeviceCard] = {}
        self._signature: tuple | None = None

        # RGB ON GAME
        open_games = button("Abrir  ›", "quiet")
        open_games.clicked.connect(lambda: win.go("games"))
        game, cl = section("RGB On Game", None, open_games, icon="pad")
        inner = _ClickCard(lambda: win.go("games"))
        inner.setObjectName("zoneEditor")
        inner.setCursor(Qt.PointingHandCursor)
        il = QHBoxLayout(inner)
        il.setContentsMargins(14, 10, 14, 10)
        il.setSpacing(18)
        self.cover = CoverView(win.games_page.covers, 108, 128)
        il.addWidget(self.cover, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(8)
        col.addStretch()
        self.game_name = label("", "h2", wrap=True)
        col.addWidget(self.game_name)
        srow = QHBoxLayout()
        self.game_dot = label("")
        srow.addWidget(self.game_dot, 1)
        self.master = ToggleSwitch("", win.games.rgb_on_game)
        self.master.setAccessibleName("Ativar RGB on Game")
        self.master.setToolTip("Ativar RGB on Game")
        self.master.toggled.connect(self._master)
        srow.addWidget(self.master)
        col.addLayout(srow)
        self.game_state = label("", "muted", wrap=True)
        col.addWidget(self.game_state)
        col.addWidget(Wave())
        col.addStretch()
        il.addLayout(col, 1)
        cl.addWidget(inner)
        cl.addStretch()
        row(devices, game, 7, 3)

        # sistema
        system, cl = section("Sistema", icon="monitor", tone="accent")
        line = QFrame()
        line.setObjectName("line")
        cl.addWidget(line)
        sr = QHBoxLayout()
        sr.setSpacing(6)
        self.cpu, self.gpu = Ring("CPU", "#22D3FF"), Ring("GPU", "#B04BFF")
        sr.addWidget(self.cpu)
        sr.addWidget(self.gpu)
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setStyleSheet("background: rgba(130,140,225,70);")
        sr.addSpacing(8)
        sr.addWidget(sep)
        sr.addSpacing(14)
        col = QVBoxLayout()
        col.setSpacing(8)
        col.addStretch()
        head = QHBoxLayout()
        self.ram_icon = label()
        head.addWidget(self.ram_icon)
        head.addWidget(label("RAM", "field"), 1)
        col.addLayout(head)
        vals = QHBoxLayout()
        self.ram_text = label("—")
        self.ram_text.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.ram_pct = label("")
        self.ram_pct.setStyleSheet("font-size: 14px; font-weight: 700;")
        vals.addWidget(self.ram_text, 1)
        vals.addWidget(self.ram_pct)
        col.addLayout(vals)
        self.ram_bar = Bar()
        col.addWidget(self.ram_bar)
        col.addSpacing(6)
        thin = QFrame()
        thin.setObjectName("line")
        col.addWidget(thin)
        fps = QHBoxLayout()
        self.fps_icon = label()
        fps.addWidget(self.fps_icon)
        fps.addWidget(label("FPS (Overlay)", "field"), 1)
        self.fps_text = label("—")
        self.fps_text.setStyleSheet("font-size: 19px; font-weight: 800; color: #22D3FF;")
        fps.addWidget(self.fps_text)
        col.addLayout(fps)
        col.addStretch()
        sr.addLayout(col, 1)
        cl.addLayout(sr)
        self.sensor_note = label("", "small", wrap=True)
        cl.addWidget(self.sensor_note)
        cl.addStretch()

        # fans
        open_fans = button("Abrir  ›", "quiet")
        open_fans.clicked.connect(lambda: win.go("fans"))
        fans, cl = section("Fans", None, open_fans, icon="fan")
        fr = QHBoxLayout()
        fr.setSpacing(16)
        self.chart = FanChart()
        fr.addWidget(self.chart, 1)
        rows = QVBoxLayout()
        rows.setSpacing(4)
        self.fan_rows: list[FanRow] = []
        for _ in range(3):
            item = FanRow()
            item.clicked.connect(lambda: win.go("fans"))
            rows.addWidget(item)
            self.fan_rows.append(item)
        rows.addStretch()
        side = QWidget()
        side.setObjectName("clear")
        side.setLayout(rows)
        rows.setContentsMargins(0, 0, 0, 0)
        side.setMinimumWidth(250)
        side.setMaximumWidth(330)
        fr.addWidget(side, 1)
        cl.addLayout(fr)
        self.no_fans = label("", "muted", wrap=True)
        cl.addWidget(self.no_fans)
        cl.addStretch()
        row(system, fans, 1, 1)

        lay.addStretch()

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        narrow = self.width() < 1120  # janela pequena: os painéis ficam um embaixo do outro
        per_row = max(2, min(4, int((self.width() * (1 if narrow else .66) - 90) // DEVICE_W)))
        if narrow != self._narrow:
            self._narrow = narrow
            for box, a, b in self.rows:
                right = box.itemAtPosition(1, 0) or box.itemAtPosition(0, 1)
                widget = right.widget()
                box.removeWidget(widget)
                box.addWidget(widget, 1 if narrow else 0, 0 if narrow else 1)
                box.setColumnStretch(0, 1 if narrow else a)
                box.setColumnStretch(1, 0 if narrow else b)
        if per_row != self.cards_per_row:
            self.cards_per_row = per_row
            self.rebuild()

    # -- ações ----------------------------------------------------------------
    def _master(self, on: bool) -> None:
        if on != self.win.games.rgb_on_game:
            self.win.games_page.master.setChecked(on)  # mesmo caminho da página do jogo
            self.refresh()

    # -- conteúdo -------------------------------------------------------------
    def _entries(self) -> list[tuple[str, str, str, str]]:
        """(tela, nome, ícone, id para a faixa de luz) de cada aparelho presente."""
        win = self.win
        out = [(f"dev:{d.id}", win.device_name(d), win.device_icon(d), d.id) for d in win.devices
               if getattr(d, "kind", "") != "dualsense"]
        out += [(f"pad:{p.id}", win.prefs.device_name(p.id, p.name), "game", p.id)
                for p in win.gamepads.pads()]
        out += [(f"periph:{p.key}", win.prefs.device_name(p.key, p.name), p.kind if p.kind in ("headset", "keyboard") else "mouse", p.key)
                for p in win.peripherals]
        if win.isengard.status().detected:
            out.append(("isengard", "SuperFrame Isengard", "pump", "isengard"))
        if win.round5.status().detected:
            out.append(("round5", "ROUND5 Zephyro", "pump", "round5"))
        return out

    def rebuild(self) -> None:
        self._signature = None
        self.refresh()

    def photo_loaded(self, dev_id: str) -> None:
        card = self.bars.get(dev_id)
        if card is not None:
            card.update()

    def _build_devices(self, entries) -> None:
        clear_layout(self.dev_grid)
        self.bars = {}
        per_row = self.cards_per_row
        for pad in self.win.gamepads.pads():
            self.win.photos.register(pad.id, pad.name, "")
        for i, (key, name, icon, dev_id) in enumerate(entries):
            card = DeviceCard(name, icon, (lambda d=dev_id: self.win.photos.image(d)) if dev_id else None)
            card.clicked.connect(lambda _=False, k=key: self.win.go(k))
            if dev_id:
                card.setToolTip(f"Abrir {name} (botão direito: trocar a foto)")
                card.setContextMenuPolicy(Qt.CustomContextMenu)
                card.customContextMenuRequested.connect(
                    lambda pos, c=card, d=dev_id: photo_menu(self.win, d, c, c.mapToGlobal(pos)))
            self.win.theme_widget(card)
            if dev_id:
                self.bars[dev_id] = card
            self.dev_grid.addWidget(card, i // per_row, i % per_row)
        for c in range(4):
            self.dev_grid.setColumnStretch(c, 1 if c < per_row else 0)

    def refresh(self, source=None) -> None:
        win = self.win
        entries = self._entries()
        signature = (tuple(entries), win.palette.name, self.cards_per_row)
        if signature != self._signature:
            self._signature = signature
            self._build_devices(entries)
            p = win.palette
            self.ram_icon.setPixmap(icon_pixmap("ram", p.text, 22))
            self.fps_icon.setPixmap(icon_pixmap("gauge", p.text, 22))
            self.tick()
        n = len(entries)
        self.count_btn.setText(f"{n} dispositivo{'s' if n != 1 else ''} conectado{'s' if n != 1 else ''}  ›")
        self.no_devices.setVisible(not entries)
        self.no_devices.setText("Procurando dispositivos…" if win.scanning else "Nenhum dispositivo encontrado.")
        self._refresh_batteries(entries)
        self._refresh_game()
        self._refresh_sensors()

    def _refresh_batteries(self, entries) -> None:
        watch = getattr(self.win, "battery_watch", None)
        if watch is None:
            return
        for key, _name, _icon, dev_id in entries:
            card = self.bars.get(dev_id)
            item = watch.book.items.get(dev_id)
            if card is not None and item is not None:
                recent = time.time() - item.get("at", 0) <= STALE       # leitura velha não vira selo
                card.set_battery(item["level"] if recent else None, item.get("charging", False),
                                 watch.book.describe(dev_id))

    def _refresh_game(self) -> None:
        svc = self.win.games
        p = self.win.palette
        snap = svc.snapshot()
        gid = svc.current_game()
        shown = gid or next((g.id for g in GAMES if g.id in snap.running), "") \
            or next((g.id for g in GAMES if svc.enabled(g.id)), "")
        info = next((g for g in GAMES if g.id == shown), None)
        self.cover.set_game(shown)
        self.game_name.setText(info.name if info else "Nenhum jogo ligado")
        on = svc.rgb_on_game
        color = p.ok if on else p.muted
        word = "Aberto agora" if on and gid else "Ativo" if on else "Desativado"
        self.game_dot.setText(f"<span style='color:{color}'>● &nbsp;{word}</span>")
        if not on:
            state = "Os jogos não mudam a luz."
        elif gid:
            state = "Sincronização RGB em tempo real"
        elif info:
            state = "Esperando o jogo abrir"
        else:
            state = "Ligue um jogo na página RGB ON GAME"
        self.game_state.setText(state)
        if self.master.isChecked() != on:
            self.master.blockSignals(True)
            self.master.setChecked(on)
            self.master.blockSignals(False)
            self.master.update()

    def _refresh_sensors(self) -> None:
        snap = self.win.fans.snapshot()
        rd = overlay_model.readings(snap.metrics, overlay_model.system_ram())
        self.cpu.set_values(rd.cpu.get("load"), rd.cpu.get("temp"))
        self.gpu.set_values(rd.gpu.get("load"), rd.gpu.get("temp"))
        if rd.ram is not None and rd.ram_total:
            self.ram_text.setText(f"{rd.ram:.1f} / {rd.ram_total:.0f} GB".replace(".", ","))
            share = max(0.0, min(1.0, rd.ram / rd.ram_total))
            self.ram_pct.setText(f"{share:.0%}")
            self.ram_bar.set_share(share)
        # current() devolve (processo, None) quando nenhum jogo desenha: sem estatística não há FPS (isso derrubava o Início)
        _pid, stats = self.win.overlay.fps.current() if self.win.overlay.fps.running else (0, None)
        fps = stats.get("fps") if stats else None
        self.fps_text.setText("—" if not fps else f"{fps:.0f}")
        self.fps_text.setToolTip("" if fps else "O FPS aparece com o overlay ligado e um jogo aberto")
        note = "" if snap.metrics else (snap.error or "Lendo os sensores…")
        self.sensor_note.setText(note)
        self.sensor_note.setVisible(bool(note))
        self._refresh_fans(snap)

    def _refresh_fans(self, snap) -> None:
        spinning = [f for f in snap.fans if f.rpm]
        for i, item in enumerate(self.fan_rows):
            fan = spinning[i] if i < len(spinning) else None
            item.setVisible(fan is not None)
            if fan is not None:
                item.set_values(self._fan_name(fan), f"{fan.rpm:.0f}")
        self.no_fans.setVisible(not spinning)
        self.no_fans.setText(snap.error or "Nenhuma fan com leitura de RPM.")
        self.chart.setVisible(bool(spinning))
        if not spinning:
            return
        cfg = self.win.manager.config.fans or {}
        curved = next((f for f in snap.fans if fan_model.fan_settings(cfg, f)["mode"] == "curve"), None)
        if curved is not None:
            pts = sorted((float(t), float(v)) for t, v in fan_model.fan_settings(cfg, curved)["curve"])
            lo, hi = pts[0][0], max(pts[-1][0], pts[0][0] + 1)
            self.chart.set_data([((t - lo) / (hi - lo), v / 100) for t, v in pts], True,
                                f"Curva de {self._fan_name(curved)} · {lo:.0f}–{hi:.0f} °C")
            return
        fan = spinning[0]
        if fan.id != self._rpm_id:
            self._rpm_id = fan.id
            self._rpm.clear()
        self._rpm.append(float(fan.rpm))
        top = max(self._rpm) * 1.25
        values = list(self._rpm) if len(self._rpm) > 1 else [self._rpm[0]] * 2
        self.chart.set_data([(i / (len(values) - 1), v / top) for i, v in enumerate(values)], False,
                            f"RPM de {self._fan_name(fan)} agora")

    def _fan_name(self, fan) -> str:
        cfg = self.win.manager.config.fans or {}
        return fan_model.fan_settings(cfg, fan).get("name") or fan.name

    def tick(self) -> None:
        for dev_id, card in self.bars.items():
            frame = self.win.frames.get(dev_id)
            if frame:
                card.set_colors([c for zi in sorted(frame) for c in frame[zi]])
