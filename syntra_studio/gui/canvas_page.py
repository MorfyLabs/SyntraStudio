"""Tela Canvas: layout dos dispositivos sobre uma imagem compartilhada (efeitos, vídeo/GIF, tela)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QMovie, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from .. import canvas_fx
from ..canvas import SHAPES, _native, led_positions
from .fx_gallery import FxGallery
from ..color import RGB
from .pages import page_base, section
from .widgets import ChipGroup, ColorButton, ThemedWidget, button, label

if TYPE_CHECKING:
    from .app import MainWindow

GRID_W, GRID_H = 96, 54  # resolução da imagem amostrada (leve e suficiente para LEDs)


def image_to_grid(img: QImage) -> list[list[RGB]]:
    small = img.scaled(GRID_W, GRID_H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
    rows = []
    for y in range(GRID_H):
        row = []
        for x in range(GRID_W):
            c = small.pixel(x, y)
            row.append(RGB((c >> 16) & 255, (c >> 8) & 255, c & 255))
        rows.append(row)
    return rows


def image_to_rgb(img: QImage) -> tuple[int, int, bytes]:
    """Mesma redução de ``image_to_grid``, em RGB sequencial (a conversão pixel a pixel é feita em Rust)."""
    small = img.scaled(GRID_W, GRID_H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB32)
    if _native is not None and hasattr(_native, "bgra_to_rgb"):
        return GRID_W, GRID_H, _native.bgra_to_rgb(bytes(small.constBits()), GRID_W, GRID_H, small.bytesPerLine())
    out = bytearray()
    for y in range(GRID_H):
        for x in range(GRID_W):
            c = small.pixel(x, y)
            out += bytes(((c >> 16) & 255, (c >> 8) & 255, c & 255))
    return GRID_W, GRID_H, bytes(out)


class CanvasFeed:
    """Alimenta o canvas com vídeo/GIF ou a tela (roda na thread da interface)."""

    def __init__(self, win: "MainWindow") -> None:
        self.win = win
        self.movie: QMovie | None = None
        self.player = None
        self.sink = None
        self._last = 0.0
        self.error = ""
        self.screen_timer = QTimer(win, interval=100)  # ~10 quadros/s: leve
        self.screen_timer.timeout.connect(self._grab_screen)

    @property
    def canvas(self):
        return self.win.manager.canvas

    def stop(self) -> None:
        self.screen_timer.stop()
        if self.movie is not None:
            self.movie.stop()
            self.movie = None
        if self.player is not None:
            self.player.stop()
            self.player = None
        self.canvas.set_image(None)

    def apply(self) -> None:
        """Liga a fonte escolhida (e desliga as outras)."""
        self.stop()
        self.error = ""
        src = self.canvas.source
        if src == "screen":
            self.screen_timer.start()
        elif src == "media":
            path = self.canvas.config.get("media", "")
            if not path or not Path(path).exists():
                self.error = "Escolha um vídeo ou GIF."
                return
            if Path(path).suffix.lower() in (".gif", ".webp", ".apng", ".png"):
                self.movie = QMovie(path)
                self.movie.frameChanged.connect(lambda *_: self._frame(self.movie.currentImage()))
                self.movie.start()
            else:
                try:
                    from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
                except ImportError:
                    self.error = "Este computador não tem suporte a vídeo; use um GIF."
                    return
                self.player = QMediaPlayer(self.win)
                self.sink = QVideoSink(self.win)
                self.player.setVideoSink(self.sink)
                self.player.setLoops(QMediaPlayer.Infinite)
                self.sink.videoFrameChanged.connect(lambda f: self._frame(f.toImage()))
                self.player.setSource(QUrl.fromLocalFile(path))
                self.player.play()

    def _frame(self, img: QImage) -> None:
        now = time.monotonic()
        if img.isNull() or now - self._last < 1 / 30:
            return
        self._last = now
        self.canvas.set_image_rgb(*image_to_rgb(img))

    def _grab_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self._frame(screen.grabWindow(0).toImage())


class CanvasView(QWidget, ThemedWidget):
    """Prévia 16:9 do canvas com os retângulos das zonas (arrastar move; canto redimensiona)."""

    def __init__(self, page: "CanvasPage") -> None:
        super().__init__()
        self.page = page
        self.win = page.win
        self.selected: tuple[str, int] | None = None
        self._drag = None
        self.setMinimumHeight(360)
        self.setMouseTracking(True)
        self.setAccessibleName("Layout do canvas: arraste os dispositivos; o canto inferior direito redimensiona")

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return int(w * 9 / 16)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def sizeHint(self) -> QSize:
        return QSize(800, 450)

    def _area(self) -> QRectF:
        w = self.width() - 2
        h = min(self.height() - 2, w * 9 / 16)
        return QRectF(1, 1, h * 16 / 9, h)

    def _rect_px(self, r: dict) -> QRectF:
        a = self._area()
        return QRectF(a.left() + r["x"] * a.width(), a.top() + r["y"] * a.height(), r["w"] * a.width(), r["h"] * a.height())

    def _zones(self):
        cv = self.win.manager.canvas
        for d in self.win.devices:
            for zi, z in enumerate(d.zones):
                r = cv.rect(d.id, zi)
                if r is not None and z.led_count:
                    yield d, zi, z, r

    def paintEvent(self, _ev) -> None:
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        a = self._area()
        cv = self.win.manager.canvas
        t = time.monotonic() - self.win._t0
        # fundo: a própria imagem do canvas, em baixa resolução
        cols, rows = 40, 22
        g.setPen(Qt.NoPen)
        g_s = self.win.manager.config.global_settings
        c1 = RGB.from_hex(g_s.colors[0]) if g_s.colors else RGB(255, 255, 255)
        c2 = RGB.from_hex(g_s.colors[1]) if len(g_s.colors) > 1 else RGB(0, 0, 0)
        fx = canvas_fx.BY_ID.get(cv.source)
        fn = fx.make(t, max(.05, g_s.speed), c1, c2) if fx is not None else cv._pixel
        img = QImage(cols, rows, QImage.Format_RGB32)
        for yy in range(rows):
            for xx in range(cols):
                c = fn((xx + .5) / cols, (yy + .5) / rows)
                img.setPixel(xx, yy, (255 << 24) | (c.r << 16) | (c.g << 8) | c.b)
        g.save()
        clip = QPainterPath()
        clip.addRoundedRect(a, 10, 10)
        g.setClipPath(clip)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        g.setOpacity(.45)
        g.drawImage(a, img)
        g.restore()
        g.setPen(QPen(QColor(p.line), 1))
        g.setBrush(Qt.NoBrush)
        g.drawRoundedRect(a, 10, 10)
        f = QFont(self.font())
        f.setPixelSize(11)
        g.setFont(f)
        for d, zi, z, r in self._zones():
            rp = self._rect_px(r)
            sel = self.selected == (d.id, zi)
            g.setPen(QPen(QColor(p.amber if sel else p.text), 2 if sel else 1, Qt.SolidLine if sel else Qt.DashLine))
            g.setBrush(QColor(0, 0, 0, 60))
            g.drawRoundedRect(rp, 6, 6)
            frame = self.win.frames.get(d.id, {}).get(zi, [])
            for i, (x, y) in enumerate(led_positions(r, z.led_count, z.matrix)):
                c = frame[i] if i < len(frame) else RGB(0, 0, 0)
                g.setPen(Qt.NoPen)
                g.setBrush(QColor(c.r, c.g, c.b))
                g.drawEllipse(QPointF(a.left() + x * a.width(), a.top() + y * a.height()), 2.5, 2.5)
            name = self.page.zone_name(d, zi)
            g.setPen(QColor(p.text))
            width = max(rp.width(), 60)
            name = g.fontMetrics().elidedText(name, Qt.ElideRight, int(width))
            g.drawText(QRectF(rp.left(), rp.top() - 16, width, 14), Qt.AlignLeft | Qt.AlignVCenter, name)
            if sel:  # alça de redimensionar
                g.setBrush(QColor(p.amber))
                g.drawRect(QRectF(rp.right() - 5, rp.bottom() - 5, 10, 10))
        g.end()

    def _hit(self, pos):
        for d, zi, z, r in reversed(list(self._zones())):
            rp = self._rect_px(r)
            if QRectF(rp.right() - 8, rp.bottom() - 8, 16, 16).contains(pos) and self.selected == (d.id, zi):
                return d, zi, r, "resize"
            if rp.adjusted(-4, -4, 4, 4).contains(pos):
                return d, zi, r, "move"
        return None

    def mousePressEvent(self, ev) -> None:
        hit = self._hit(ev.position())
        if hit is None:
            self.selected = None
            self.page.select(None)
            self.update()
            return
        d, zi, r, kind = hit
        self.selected = (d.id, zi)
        self._drag = (kind, ev.position(), dict(r), d.id, zi)
        self.page.select((d, zi))
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        if self._drag is None:
            hit = self._hit(ev.position())
            self.setCursor(Qt.SizeFDiagCursor if hit and hit[3] == "resize" else Qt.SizeAllCursor if hit else Qt.ArrowCursor)
            return
        kind, start, r0, dev_id, zi = self._drag
        a = self._area()
        dx = (ev.position().x() - start.x()) / a.width()
        dy = (ev.position().y() - start.y()) / a.height()
        r = dict(r0)
        if kind == "move":
            r["x"] = min(1 - r["w"], max(0.0, r0["x"] + dx))
            r["y"] = min(1 - r["h"], max(0.0, r0["y"] + dy))
        else:
            r["w"] = min(1 - r["x"], max(.03, r0["w"] + dx))
            r["h"] = min(1 - r["y"], max(.03, r0["h"] + dy))
        self.win.manager.canvas.set_rect(dev_id, zi, r)
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:
        if self._drag is not None:
            self._drag = None
            self.win._save_timer.start()


class CanvasPage(QWidget):
    def __init__(self, win: "MainWindow") -> None:
        super().__init__()
        self.win = win
        use = button("Usar em todos os dispositivos", "primary")
        use.clicked.connect(self._use_all)
        page, lay = page_base(label("Canvas", "devTitle"), "Uma imagem passa por trás do seu setup e cada LED pega a cor do ponto "
                                                       "onde está. Posicione os dispositivos e escolha o que passa no canvas.", [use])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        src, sl = section("O que passa no canvas")
        cur = win.manager.canvas.source
        self.kind = ChipGroup([("fx", "Efeitos"), ("media", "Vídeo ou GIF"), ("screen", "Espelhar a tela")],
                              cur if cur in ("media", "screen") else "fx")
        self.kind.changed.connect(self._kind)
        sl.addWidget(self.kind)
        g0 = win.manager.config.global_settings
        cs0 = list(g0.colors) + ["#5FE1FF", "#B14DFF"]
        self.gallery = FxGallery(lambda: win.palette, cur if cur in canvas_fx.BY_ID else "",
                                 RGB.from_hex(cs0[0]), RGB.from_hex(cs0[1]), g0.speed)
        self.gallery.chosen.connect(self._source)
        sl.addWidget(self.gallery)
        media = QHBoxLayout()
        self.pick = button("Escolher vídeo ou GIF…")
        self.pick.clicked.connect(self._pick_media)
        media.addWidget(self.pick)
        self.media_name = label("", "muted")
        media.addWidget(self.media_name, 1)
        sl.addLayout(media)
        opts = QHBoxLayout()
        recent = lambda: win.prefs.recent_colors
        pal = lambda: win.palette
        g = win.manager.config.global_settings
        cs = list(g.colors) + ["#5FE1FF", "#B14DFF"]
        self.c1 = ColorButton(cs[0], "Primeira cor", recent, pal)
        self.c2 = ColorButton(cs[1], "Segunda cor", recent, pal)
        for i, b in enumerate((self.c1, self.c2)):
            b.committed.connect(lambda c, i=i: self._color(i, c))
            opts.addWidget(b)
        opts.addSpacing(16)
        opts.addWidget(label("Velocidade", "field"))
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(1, 40)
        self.speed.setValue(int(g.speed * 10))
        self.speed.setMaximumWidth(260)
        self.speed.setAccessibleName("Velocidade do canvas")
        self.speed.valueChanged.connect(self._speed)
        opts.addWidget(self.speed)
        opts.addStretch()
        self.opts_box = QWidget()
        self.opts_box.setObjectName("clear")
        self.opts_box.setLayout(opts)
        opts.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.opts_box)
        self.note = label("", "small", wrap=True)
        sl.addWidget(self.note)
        sl.removeWidget(self.gallery)  # cores e velocidade ficam acima da galeria (antes ficavam lá embaixo)
        sl.addWidget(self.gallery)
        lay.addWidget(src)

        lsec, ll = section("Layout", "Arraste cada dispositivo ou saída para onde ele fica no seu setup. Clique para "
                                     "escolher o formato; o canto laranja redimensiona.")
        self.view = CanvasView(self)
        win.theme_widget(self.view)
        ll.addWidget(self.view)
        props = QHBoxLayout()
        self.sel_name = label("Nenhuma zona selecionada", "muted")
        props.addWidget(self.sel_name)
        props.addStretch()
        self.shape = ChipGroup(SHAPES)
        self.shape.changed.connect(self._shape)
        props.addWidget(self.shape)
        props.addWidget(label("Ângulo", "field"))
        self.angle = QSlider(Qt.Horizontal)
        self.angle.setRange(-180, 180)
        self.angle.setFixedWidth(160)
        self.angle.setAccessibleName("Ângulo da linha")
        self.angle.valueChanged.connect(self._angle)
        props.addWidget(self.angle)
        ll.addLayout(props)
        lay.addWidget(lsec)
        lay.addStretch()
        self._sel = None
        self.select(None)
        self._update_source_ui()

    # -- dados -------------------------------------------------------------
    def zone_name(self, d, zi: int) -> str:
        meta = self.win.prefs.zone_meta(d.id, zi).get("name")
        base = self.win.device_name(d)
        return f"{base}: {meta}" if meta else (base if len(d.zones) == 1 else f"{base}: {d.zones[zi].name}")

    def rebuild(self) -> None:
        self.win.manager.canvas.auto_layout(self.win.devices)
        self.view.update()

    def refresh(self, source=None) -> None:
        self._update_source_ui()
        self.view.update()  # nomes de dispositivos e saídas renomeados aparecem na hora
        if self._sel is not None:
            self.sel_name.setText(self.zone_name(*self._sel))

    def tick(self) -> None:
        self.view.update()
        self.gallery.tick()

    def select(self, sel) -> None:
        self._sel = sel
        on = sel is not None
        for w in (self.shape, self.angle):
            w.setEnabled(on)
        if not on:
            self.sel_name.setText("Nenhuma zona selecionada")
            return
        d, zi = sel
        r = self.win.manager.canvas.rect(d.id, zi) or {}
        self.sel_name.setText(self.zone_name(d, zi))
        self.shape.set_value(r.get("shape", "grid" if d.zones[zi].matrix else "line"))
        self.angle.blockSignals(True)
        self.angle.setValue(int(r.get("angle", 0)))
        self.angle.blockSignals(False)

    def _edit(self, **changes) -> None:
        if self._sel is None:
            return
        d, zi = self._sel
        cv = self.win.manager.canvas
        r = dict(cv.rect(d.id, zi) or {})
        r.update(changes)
        cv.set_rect(d.id, zi, r)
        self.win._save_timer.start()
        self.view.update()

    def _shape(self, shape: str) -> None:
        self._edit(shape=shape)

    def _angle(self, v: int) -> None:
        self._edit(angle=v)

    # -- fonte -------------------------------------------------------------
    def _update_source_ui(self) -> None:
        cv = self.win.manager.canvas
        src = cv.source
        self.pick.setVisible(src == "media")
        self.media_name.setVisible(src == "media")
        path = cv.config.get("media", "")
        self.media_name.setText(Path(path).name if path else "Nenhum arquivo escolhido")
        fx = canvas_fx.BY_ID.get(src)
        self.kind.set_value("fx" if fx else src)
        self.gallery.setVisible(fx is not None)
        self.opts_box.setVisible(src != "screen")
        self.c1.setVisible(bool(fx and fx.colors))
        self.c2.setVisible(bool(fx and fx.colors))
        notes = {"screen": "As cores do seu monitor principal vão para o PC (10 vezes por segundo).",
                 "media": self.win.canvas_feed.error or "O vídeo ou GIF toca em repetição, sem som."}
        self.note.setText(notes.get(src, f"{fx.name}: efeito calculado pelo Syntra Studio" + (
            " com as cores escolhidas." if fx and fx.colors else ".") if fx else ""))

    def _kind(self, kind: str) -> None:
        if kind == "fx":  # volta para o último efeito escolhido (ou o primeiro da galeria)
            last = self.win.manager.canvas.config.get("last_fx", "fireplace")
            self.gallery.select(last)
            self._source(last)
        else:
            self._source(kind)

    def _source(self, src: str) -> None:
        if src in canvas_fx.BY_ID:
            self.win.manager.canvas.config["last_fx"] = src
        self.win.manager.canvas.config["source"] = src
        self.win.canvas_feed.apply()
        self.win._save_timer.start()
        self._update_source_ui()

    def _pick_media(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Escolher vídeo ou GIF", str(Path.home()),
                                              "Vídeos e animações (*.mp4 *.mkv *.webm *.mov *.avi *.gif *.webp)")
        if path:
            self.win.manager.canvas.config["media"] = path
            self._source("media")

    def _color(self, i: int, color: str) -> None:
        g = self.win.manager.config.global_settings
        cs = (list(g.colors) + ["#5FE1FF", "#B14DFF"])[:2]
        cs[i] = color
        g.colors = cs
        self.gallery.set_colors(RGB.from_hex(cs[0]), RGB.from_hex(cs[1]), g.speed)
        self.win.remember_color(color)
        self.win.apply_to_all(True)

    def _speed(self, v: int) -> None:
        self.win.manager.config.global_settings.speed = v / 10
        self.win.apply_to_all(not self.speed.isSliderDown())

    def _use_all(self) -> None:
        g = self.win.manager.config.global_settings
        g.mode = "sw:canvas"
        self.win.apply_to_all(True)
        self.win.all_page.refresh()
        self.win.toast("Todos os dispositivos incluídos agora seguem o canvas")
