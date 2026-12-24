"""Página do fone JBL Quantum 610 no desenho do programa da JBL (cartões e "Mais" abrindo cada tela), com o tema do Syntra.

Luz, tom lateral, desligamento e bateria vão para o próprio fone (``jbl_proto``), sempre fora da thread da interface.
Equalizadores e Footstep dependem do Equalizer APO (``eq_apo``). ``JblKeeper`` reenvia a luz quando o fone religa.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QSlider, QStackedWidget, QVBoxLayout,
                               QWidget)

from .. import eq_apo, jbl_hid, jbl_proto as jp
from . import theme
from .battery import BatteryGauge
from .pages import section
from .widgets import ChipGroup, ColorButton, ToggleSwitch, button, label

REFRESH_MS = 5000
DIAL_MS = 400       # a rodinha jogo/voz é relida só com a página na tela
KEEPER_MS = 15000
MIC_WORDS = ("quantum", "610")
PHOTO = Path(__file__).resolve().parent.parent / "assets" / "devices" / "jbl-quantum-610.png"
def mic_gain(value: int | None = None) -> int | None:
    """Ganho do microfone do fone no Windows (0 a 100); ``None`` se não der para ler."""
    if sys.platform != "win32":
        return None
    from .. import audio_win

    try:
        return audio_win.capture_volume(MIC_WORDS, value)
    except OSError as exc:
        jbl_hid.log.warning("JBL: microfone: %s", exc)
        return None


class _Bridge(QObject):
    done = Signal(object, object)


def _background(bridge: _Bridge, tag: object, action) -> None:
    def job() -> None:
        try:
            result = jbl_hid.run(action)
        except Exception as exc:   # USB que caiu no meio não derruba nada
            jbl_hid.log.warning("JBL: %s", exc)
            result = exc
        try:
            bridge.done.emit(tag, result)
        except RuntimeError:
            pass   # a página já foi destruída

    threading.Thread(target=job, name="jbl", daemon=True).start()


def _hz(freq: int) -> str:
    return f"{freq // 1000}k" if freq >= 1000 else str(freq)


class _Bands(QWidget):
    """Barras verticais de ganho, de -12 a +12 dB."""

    def __init__(self, freqs, changed) -> None:
        super().__init__()
        self.setObjectName("clear")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.sliders: list[QSlider] = []
        self.values = []
        for i, freq in enumerate(freqs):
            col = QVBoxLayout()
            value = label("0", "small")
            slider = QSlider(Qt.Vertical)
            slider.setObjectName("eqBand")
            slider.setRange(-eq_apo.LIMIT, eq_apo.LIMIT)
            slider.setFixedHeight(320)
            slider.setAccessibleName(f"{_hz(freq)} Hz")
            slider.valueChanged.connect(lambda v, i=i: changed(i, v))
            for widget in (value, slider, label(_hz(freq), "small")):
                col.addWidget(widget, 0, Qt.AlignHCenter)
            row.addLayout(col, 1)
            self.sliders.append(slider)
            self.values.append(value)

    def show_gains(self, gains) -> None:
        for slider, value, gain in zip(self.sliders, self.values, gains):
            slider.blockSignals(True)
            slider.setValue(gain)
            slider.blockSignals(False)
            value.setText(f"{gain:+d}" if gain else "0")


class _Curve(QWidget):
    """A curva do equalizador no cartão de entrada."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.gains: list[int] = [0] * len(eq_apo.BANDS)
        self.setMinimumHeight(130)

    def show_gains(self, gains) -> None:
        self.gains = list(gains)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height() - 18
        step = w / len(self.gains)
        points = [QPointF(step * (i + 0.5), h / 2 - gain / eq_apo.LIMIT * (h / 2 - 6)) for i, gain in enumerate(self.gains)]
        pal = self.win.palette
        g.setPen(QPen(QColor(pal.line), 1, Qt.DotLine))
        for point in points:
            g.drawLine(QPointF(point.x(), 0), QPointF(point.x(), h))
        path = QPainterPath(points[0])
        for before, after in zip(points, points[1:]):
            mid = (before.x() + after.x()) / 2
            path.cubicTo(QPointF(mid, before.y()), QPointF(mid, after.y()), after)
        for width, alpha in ((9, 40), (5, 80), (2, 255)):
            color = QLinearGradient(0, 0, w, 0)
            for stop, name in ((0, pal.accent), (1, pal.amber)):
                tone = QColor(name)
                tone.setAlpha(alpha)
                color.setColorAt(stop, tone)
            g.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
            g.drawPath(path)
        g.setPen(QColor(pal.muted))
        for i, freq in enumerate(eq_apo.BANDS):
            g.drawText(QRectF(step * i, h + 2, step, 16), Qt.AlignCenter, _hz(freq))


class _Hero(QWidget):
    """O fone no alto, com anéis que pulsam com o som que sai para ele."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        photo = QPixmap(str(PHOTO))
        self.photo = photo if photo.isNull() else photo.scaled(460, 344, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.setFixedHeight(190)
        self.level = 0.0
        self.meter = None
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self._tick)

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if sys.platform == "win32":
            self.timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self.timer.stop()
        if self.meter is not None:
            self.meter.close()
            self.meter = None
        super().hideEvent(ev)

    def _tick(self) -> None:
        from .. import audio_win

        try:
            if self.meter is None:
                self.meter = audio_win.OutputMeter(MIC_WORDS)
            peak = self.meter.peak()
        except OSError as exc:   # sem áudio agora: tenta de novo daqui a pouco
            jbl_hid.log.debug("JBL: medidor: %s", exc)
            self.meter, peak = None, 0.0
            self.timer.setInterval(2000)
        else:
            self.timer.setInterval(60 if self.meter.found else 2000)
            if not self.meter.found:
                self.meter.close()
                self.meter = None
        self.set_level(peak)

    def set_level(self, peak: float) -> None:
        """Sobe na hora e desce devagar; parado, não redesenha."""
        level = max(min(1.0, peak) ** 0.5, self.level * 0.82)
        level = 0.0 if level < 0.02 else level
        if abs(level - self.level) > 0.005:
            self.level = level
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        pal = self.win.palette
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        center = QPointF(self.width() / 2, self.height() * 0.55)
        for i in range(1, 10):
            lit = max(0.0, self.level * 10 - (i - 1))          # quanto mais alto, mais anéis acendem
            lit = min(1.0, lit)
            ring = QColor(pal.accent if i % 2 else pal.amber)
            ring.setAlpha(min(255, round(max(6, 48 - i * 5) + lit * (190 - i * 14))))
            g.setPen(QPen(ring, 2 + lit * 2))
            radius = 70 + i * 22 + self.level * 6
            g.drawEllipse(center, radius, radius)
        if not self.photo.isNull():
            size = self.photo.size().scaled(230, 172, Qt.KeepAspectRatio)
            g.drawPixmap(QRectF(center.x() - size.width() / 2, center.y() - size.height() / 2, size.width(),
                                size.height()), self.photo, QRectF(self.photo.rect()))
        g.setFont(theme.display_font(17, QFont.Bold))
        g.setPen(QColor(pal.text))
        g.drawText(QRectF(4, 8, 320, 24), Qt.AlignLeft | Qt.AlignVCenter, "JBL Quantum 610")


def _card(title: str = "", action: QWidget | None = None) -> tuple[QFrame, QVBoxLayout]:
    frame, lay = section()
    lay.setContentsMargins(16, 16, 16, 16)
    lay.setSpacing(12)
    if title:
        head = QHBoxLayout()
        head.addWidget(label(title, "h2"))
        head.addStretch(1)
        if action is not None:
            head.addWidget(action)
        lay.addLayout(head)
    return frame, lay


def _combo(options) -> QComboBox:
    combo = QComboBox()
    for key, text in options:
        combo.addItem(text, key)
    return combo


def _pick(combo: QComboBox, key: str) -> None:
    combo.blockSignals(True)
    combo.setCurrentIndex(max(0, combo.findData(key)))
    combo.blockSignals(False)


class BlockBar(QWidget):
    """Os blocos do efeito, como no programa da JBL: clicar escolhe o bloco."""

    picked = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.keys: tuple = ()
        self.index = 0
        self.setFixedHeight(46)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Blocos do efeito")

    def show_keys(self, keys: tuple, index: int) -> None:
        self.keys, self.index = tuple(keys), index
        self.update()

    def _rect(self, i: int) -> QRectF:
        unit = self.width() / jp.SEGMENTS
        end = self.keys[i + 1].start if i + 1 < len(self.keys) else jp.SEGMENTS
        return QRectF(self.keys[i].start * unit + 2, 2, (end - self.keys[i].start) * unit - 4, self.height() - 4)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        for i, key in enumerate(self.keys):
            g.setBrush(QColor(key.color))
            g.setPen(QPen(QColor("#FFFFFF"), 2.5) if i == self.index else QPen(QColor(255, 255, 255, 60), 1))
            g.drawRoundedRect(self._rect(i), 8, 8)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        for i in range(len(self.keys)):
            if self._rect(i).contains(ev.position()):
                self.picked.emit(i)


class _Stops(QWidget):
    """Barra de 4 posições com o nome embaixo, como o "Tom lateral" do programa da JBL."""

    changed = Signal(str)

    def __init__(self, options) -> None:
        super().__init__()
        self.keys = [k for k, _t in options]
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, len(options) - 1)
        self.slider.setPageStep(1)
        self.slider.setTracking(False)   # só envia ao soltar
        self.slider.valueChanged.connect(lambda i: self.changed.emit(self.keys[i]))
        col.addWidget(self.slider)
        names = QHBoxLayout()
        for i, (_k, text) in enumerate(options):
            if i:
                names.addStretch(1)
            names.addWidget(label(text, "small"))
        col.addLayout(names)

    def set_value(self, key: str | None) -> None:
        if key in self.keys and not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(self.keys.index(key))
            self.slider.blockSignals(False)


class _Dial(QWidget):
    """A rodinha jogo/voz do fone, só para ver: no meio os dois lados ficam em 100%."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.raw: int | None = None
        self.setFixedHeight(46)
        self.setAccessibleName("Balanço entre jogo e voz")

    def show_value(self, raw: int | None) -> None:
        if raw != self.raw:
            self.raw = raw
            if raw is not None:
                jbl_hid.log.info("JBL: rodinha jogo/voz = %d", raw)
                self.setToolTip(f"Posição da rodinha: {raw} de {jp.BALANCE_MAX}")
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        pal = self.win.palette
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        raw = jp.BALANCE_MAX // 2 if self.raw is None else self.raw
        voice, game = jp.mix(raw)
        x0, x1, y = 12.0, w - 12.0, 32.0
        x = x0 + (x1 - x0) * (jp.BALANCE_MAX - raw) / jp.BALANCE_MAX     # mais jogo: ponto para a direita
        middle = (x0 + x1) / 2
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(pal.line))
        g.drawRoundedRect(QRectF(x0, y - 4, x1 - x0, 8), 4, 4)
        tone = QColor(pal.accent if x >= middle else pal.amber)
        if self.raw is not None:
            g.setBrush(tone)
            g.drawRoundedRect(QRectF(min(x, middle), y - 4, abs(x - middle), 8), 4, 4)
        g.setBrush(QColor(pal.muted))
        g.drawRect(QRectF(middle - 1, y - 9, 2, 18))
        if self.raw is not None:
            g.setBrush(QColor("#FFFFFF"))
            g.setPen(QPen(tone, 3))
            g.drawEllipse(QPointF(x, y), 9, 9)
        g.setPen(QColor(pal.amber))
        g.drawText(QRectF(0, 0, w / 2, 18), Qt.AlignLeft, "Voz" if self.raw is None else f"Voz {voice}%")
        g.setPen(QColor(pal.accent))
        g.drawText(QRectF(w / 2, 0, w / 2, 18), Qt.AlignRight, "Jogo" if self.raw is None else f"Jogo {game}%")


class JblPanel(QWidget):
    def __init__(self, win, dev_id: str) -> None:
        super().__init__()
        self.setObjectName("clear")
        self.win, self.dev_id = win, dev_id
        saved = win.prefs.devices.get(dev_id, {})
        self.light = jp.Light.from_dict(saved.get("jbl_light"))
        self.sound = eq_apo.Sound.from_dict(saved.get("jbl_sound"))
        self.folder = eq_apo.config_dir()
        self.block = 0
        self._busy = False
        self._error = ""
        self._pending: list = []
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)
        self._send_timer = QTimer(self, singleShot=True, interval=350)
        self._send_timer.timeout.connect(self._send_light)
        self._write_timer = QTimer(self, singleShot=True, interval=250)
        self._write_timer.timeout.connect(self._apply_sound)
        self._refresh_timer = QTimer(self, interval=REFRESH_MS)
        self._refresh_timer.timeout.connect(self.refresh_state)
        self._dial_timer = QTimer(self, interval=DIAL_MS)
        self._dial_timer.timeout.connect(self._read_dial)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        col.addWidget(self.stack)
        self.pages: dict[str, int] = {}
        self._add_page("home", self._home())
        self._add_page("eq", self._detail("Equalizador", self._eq_body()))
        self._add_page("mic", self._detail("Microfone", self._mic_body()))
        self._add_page("light", self._detail("Iluminação", self._light_body()))
        self._show_sound()
        self._show_blocks()
        # a página pode ser recriada (nova busca de aparelhos): volta para a mesma tela em vez de pular para a entrada
        self.open(getattr(win, "jbl_view", {}).get(dev_id, "home"))

    def _add_page(self, key: str, page: QWidget) -> None:
        self.pages[key] = self.stack.addWidget(page)

    def open(self, key: str) -> None:
        self.stack.setCurrentIndex(self.pages[key])
        if not hasattr(self.win, "jbl_view"):
            self.win.jbl_view = {}
        self.win.jbl_view[self.dev_id] = key

    def _more(self, key: str) -> QWidget:
        b = button("Mais  ›", "quiet")
        b.clicked.connect(lambda: self.open(key))
        return b

    # -- entrada -----------------------------------------------------------------------------------------------
    def _home(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(16, 6, 16, 16)
        col.setSpacing(12)
        hero = _Hero(self.win)
        col.addWidget(hero)
        self.status = label("Lendo o fone…", None, wrap=True)
        self.status.setAlignment(Qt.AlignCenter)
        col.addWidget(self.status)
        self.battery = BatteryGauge(self.win)     # no canto esquerdo, embaixo do nome do fone
        self.battery.setParent(hero)
        self.battery.move(4, 40)
        dial, dl = _card("Balanço jogo / voz")
        self.dial = _Dial(self.win)
        dl.addWidget(self.dial)
        dl.addWidget(label("É a rodinha do próprio fone: aqui só aparece onde ela está.", "small", wrap=True))
        col.addWidget(dial)
        grid = QGridLayout()
        grid.setSpacing(16)

        eq, el = _card("Equalizador")
        self.curve = _Curve(self.win)
        el.addWidget(self.curve)
        self.preset = _combo([(k, v[0]) for k, v in eq_apo.PRESETS.items()] + [("custom", "Personalizado")])
        self.preset.currentIndexChanged.connect(lambda _=0: self._change_sound(preset=self.preset.currentData(), on=True))
        el.addWidget(self.preset)
        el.addStretch(1)
        el.addWidget(self._more("eq"), 0, Qt.AlignRight)
        grid.addWidget(eq, 0, 0)

        middle = QVBoxLayout()
        middle.setSpacing(16)
        self.footstep_on = ToggleSwitch("", self.sound.footstep > 0)
        self.footstep_on.toggled.connect(lambda v: self._change_sound(footstep=1 if v else 0))
        foot, fl = _card("Footstep Booster", self.footstep_on)
        inner = QHBoxLayout()
        inner.addWidget(label("Nível", "small"))
        self.footstep = QSlider(Qt.Horizontal)
        self.footstep.setRange(0, 3)
        self.footstep.valueChanged.connect(lambda v: self._change_sound(footstep=v))
        inner.addWidget(self.footstep, 1)
        self.footstep_value = label("0", "small")
        inner.addWidget(self.footstep_value)
        fl.addLayout(inner)
        middle.addWidget(foot)
        spatial, sl = _card("Som espacial")
        sl.addWidget(label("Pelo Windows Sonic, do próprio Windows.", "small", wrap=True))
        open_sound = button("Abrir as configurações de som", "quiet")
        open_sound.clicked.connect(lambda: os.startfile("ms-settings:sound") if sys.platform == "win32" else None)
        sl.addWidget(open_sound)
        middle.addWidget(spatial)
        middle.addStretch(1)
        grid.addLayout(middle, 0, 1)

        mic, ml = _card("Microfone")
        head = QHBoxLayout()
        head.addWidget(label("Ganho:", "small"))
        head.addStretch(1)
        self.gain_value = label("—")
        head.addWidget(self.gain_value)
        ml.addLayout(head)
        self.gain = QSlider(Qt.Horizontal)
        self.gain.setRange(0, 100)
        self.gain.setAccessibleName("Ganho do microfone")
        self.gain.setEnabled(False)
        self.gain.valueChanged.connect(self._set_gain)
        ml.addWidget(self.gain)
        ml.addWidget(label("Tom lateral:", "small"))
        self.sidetone = _Stops(jp.SIDETONE)
        self.sidetone.changed.connect(lambda k: self._write(lambda h: h.set_sidetone(int(k))))
        ml.addWidget(self.sidetone)
        ml.addStretch(1)
        ml.addWidget(self._more("mic"), 0, Qt.AlignRight)
        grid.addWidget(mic, 0, 2)

        self.on = ToggleSwitch("", self.light.on)
        self.on.toggled.connect(lambda v: self._change(on=v))
        light, ll = _card("Iluminação", self.on)
        self.light_preset = _combo([(k, v[0]) for k, v in jp.PRESETS.items()] + [("custom", "Personalizada")])
        self.light_preset.currentIndexChanged.connect(lambda _=0: self._change(preset=self.light_preset.currentData()))
        ll.addWidget(self.light_preset)
        self.preview = BlockBar()
        self.preview.picked.connect(lambda i: (self._pick_block(i), self.open("light")))
        ll.addWidget(self.preview)
        ll.addStretch(1)
        ll.addWidget(self._more("light"), 0, Qt.AlignRight)
        grid.addWidget(light, 1, 0)

        power, pl = _card("Desligar sozinho")
        self.auto_off = _Stops(jp.AUTO_OFF_CHOICES)
        self.auto_off.changed.connect(lambda k: self._write(lambda h: h.set_auto_off(int(k))))
        pl.addWidget(self.auto_off)
        pl.addStretch(1)
        grid.addWidget(power, 1, 1, 1, 2)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        col.addLayout(grid)
        col.addWidget(label("Feche o JBL QuantumENGINE (também na bandeja), senão ele desfaz o que for escolhido aqui.",
                            "small", wrap=True))
        col.addStretch(1)
        return page

    # -- telas de cada cartão ----------------------------------------------------------------------------------
    def _detail(self, title: str, body: QWidget) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(16, 12, 16, 16)
        head = QHBoxLayout()
        back = button("‹  Voltar", "quiet")
        back.setAccessibleName("Voltar")
        back.clicked.connect(lambda: self.open("home"))
        head.addWidget(back)
        head.addStretch(1)
        head.addWidget(label(title, "h2"))
        head.addStretch(1)
        head.addSpacing(back.sizeHint().width())
        col.addLayout(head)
        col.addWidget(body)
        col.addStretch(1)
        return page

    def _apo_notice(self) -> QWidget:
        box, bl = _card()
        bl.addWidget(label("O equalizador usa o <b>Equalizer APO</b>, um programa gratuito. Instale, marque o fone e o "
                           "microfone no configurador dele e reinicie o PC.", None, wrap=True))
        row = QHBoxLayout()
        get = button("Baixar o Equalizer APO", "primary")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(eq_apo.DOWNLOAD)))
        again = button("Já instalei", "quiet")
        again.clicked.connect(self._check_apo)
        row.addWidget(get)
        row.addWidget(again)
        row.addStretch(1)
        bl.addLayout(row)
        self._notices.append(box)
        return box

    def _eq_body(self) -> QWidget:
        self._notices: list[QWidget] = []
        body = QWidget()
        col = QVBoxLayout(body)
        col.addWidget(self._apo_notice())
        self.eq_on = ToggleSwitch("Equalizador ligado", self.sound.on)
        self.eq_on.toggled.connect(lambda v: self._change_sound(on=v))
        col.addWidget(self.eq_on)
        self.eq_preset = _combo([(k, v[0]) for k, v in eq_apo.PRESETS.items()] + [("custom", "Personalizado")])
        self.eq_preset.currentIndexChanged.connect(lambda _=0: self._change_sound(preset=self.eq_preset.currentData()))
        col.addWidget(self.eq_preset, 0, Qt.AlignLeft)
        box, bl = _card()
        self.bands = _Bands(eq_apo.BANDS, self._band)
        bl.addWidget(self.bands)
        col.addWidget(box)
        return body

    def _mic_body(self) -> QWidget:
        body = QWidget()
        col = QVBoxLayout(body)
        col.addWidget(self._apo_notice())
        self.mic_on = ToggleSwitch("Equalizador do microfone ligado", self.sound.mic_on)
        self.mic_on.toggled.connect(lambda v: self._change_sound(mic_on=v))
        col.addWidget(self.mic_on)
        box, bl = _card()
        self.mic_bands = _Bands(eq_apo.MIC_BANDS, self._mic_band)
        bl.addWidget(self.mic_bands)
        col.addWidget(box)
        col.addWidget(label("Porta de ruído, redução de ruído e DRC só existem no programa da JBL.", "small", wrap=True))
        return body

    def _light_body(self) -> QWidget:
        body = QWidget()
        col = QVBoxLayout(body)
        box, bl = _card()
        bl.addWidget(label("Logótipo"))
        self.bar = BlockBar()
        self.bar.picked.connect(self._pick_block)
        bl.addWidget(self.bar)
        tools = QHBoxLayout()
        self.cut = button("✂ Dividir", "quiet", tip="Divide o bloco escolhido em dois")
        self.cut.clicked.connect(self._split)
        self.trash = button("Apagar bloco", "quiet", tip="O bloco vizinho ocupa o lugar")
        self.trash.clicked.connect(self._remove)
        tools.addWidget(self.cut)
        tools.addWidget(self.trash)
        tools.addStretch(1)
        self.speed = ChipGroup([(str(v), n) for n, v in jp.SPEEDS])
        self.speed.changed.connect(self._speed)
        tools.addWidget(self.speed, 1)
        bl.addLayout(tools)
        col.addWidget(box)
        row = QHBoxLayout()
        row.addWidget(label("Cor"))
        win = self.win
        self.well = ColorButton("#ff6a00", "Cor do bloco", lambda: win.prefs.recent_colors, lambda: win.palette)
        self.well.committed.connect(self._color)
        row.addWidget(self.well)
        row.addStretch(1)
        row.addWidget(label("Efeito"))
        self.effect = _combo([(k, n) for k, n, _v in jp.EFFECTS])
        self.effect.currentIndexChanged.connect(lambda _=0: self._effect(self.effect.currentData()))
        row.addWidget(self.effect)
        col.addLayout(row)
        return body

    # -- microfone ---------------------------------------------------------------------------------------------
    def _set_gain(self, value: int) -> None:
        now = mic_gain(value)
        self.gain_value.setText("—" if now is None else f"{now}%")

    def _show_gain(self) -> None:
        if self.gain.isSliderDown():
            return
        now = mic_gain()
        self.gain.setEnabled(now is not None)
        self.gain_value.setText("não encontrado" if now is None else f"{now}%")
        if now is not None:
            self.gain.blockSignals(True)
            self.gain.setValue(now)
            self.gain.blockSignals(False)

    # -- equalizador -------------------------------------------------------------------------------------------
    def _show_sound(self) -> None:
        for box in self._notices:
            box.setVisible(self.folder is None)
        gains = self.sound.output_bands()
        self.curve.show_gains(gains)
        self.bands.show_gains(gains)
        self.mic_bands.show_gains(self.sound.mic_bands)
        _pick(self.preset, self.sound.preset)
        _pick(self.eq_preset, self.sound.preset)
        for widget, value in ((self.footstep_on, self.sound.footstep > 0), (self.eq_on, self.sound.on),
                              (self.mic_on, self.sound.mic_on)):
            widget.blockSignals(True)
            widget.setChecked(value)
            widget.blockSignals(False)
        self.footstep.blockSignals(True)
        self.footstep.setValue(self.sound.footstep)
        self.footstep.blockSignals(False)
        self.footstep_value.setText(str(self.sound.footstep))

    def _check_apo(self) -> None:
        self.folder = eq_apo.config_dir()
        self._show_sound()
        self._apply_sound()

    def _band(self, i: int, value: int) -> None:
        self.sound.set_band(i, value)
        self._change_sound()

    def _mic_band(self, i: int, value: int) -> None:
        self.sound.mic_bands[i] = value
        self._change_sound()

    def _change_sound(self, **values) -> None:
        for k, v in values.items():
            setattr(self.sound, k, v)
        self.win.prefs.set_device(self.dev_id, jbl_sound=self.sound.to_dict())
        self.win.prefs.save()
        self._show_sound()
        self._write_timer.start()

    def _apply_sound(self) -> None:
        if self.folder is None:
            return
        try:
            eq_apo.apply(self.sound, self.folder)
        except OSError as exc:
            jbl_hid.log.warning("JBL: equalizador: %s", exc)

    # -- luz ---------------------------------------------------------------------------------------------------
    def _show_blocks(self) -> None:
        speed, keys = self.light.frames()
        self.block = min(self.block, len(keys) - 1)
        key = keys[self.block]
        self.bar.show_keys(keys, self.block)
        self.preview.show_keys(keys, -1)
        self.well.set_color(key.color)
        _pick(self.effect, key.effect)
        self.speed.set_value(str(min((v for _n, v in jp.SPEEDS), key=lambda v: abs(v - speed))))
        _pick(self.light_preset, self.light.preset)
        self.cut.setEnabled(self.light.length(self.block) > 1)
        self.trash.setEnabled(len(keys) > 1)

    def _pick_block(self, i: int) -> None:
        self.block = i
        self._show_blocks()

    def _split(self) -> None:
        if self.light.split(self.block):
            self._change()

    def _remove(self) -> None:
        if self.light.remove(self.block):
            self.block = max(0, self.block - 1)
            self._change()

    def _color(self, color: str) -> None:
        self.light.set_key(self.block, color=color)
        self._change()

    def _effect(self, effect: str) -> None:
        self.light.set_key(self.block, effect=effect)
        self._change()

    def _speed(self, value: str) -> None:
        self.light.customize()
        self._change(speed=int(value))

    def _change(self, **values) -> None:
        for k, v in values.items():
            setattr(self.light, k, v)
        self._show_blocks()
        self.win.prefs.set_device(self.dev_id, jbl_light=self.light.to_dict())
        self.win.prefs.save()
        self._send_timer.start()

    def _send_light(self) -> None:
        light = jp.Light.from_dict(self.light.to_dict())
        self._write(lambda h: h.set_light(light))

    # -- USB ---------------------------------------------------------------------------------------------------
    def _write(self, action) -> None:
        """Só escreve com o fone respondendo que está ligado."""
        self._error = ""
        self._queue("write", lambda h: h.connected() is True and action(h))

    def _queue(self, tag: str, action) -> None:
        if self._busy:
            if tag == "write":
                self._pending.append(action)
            return
        self._busy = True
        _background(self._bridge, tag, action)

    def refresh_state(self) -> None:
        self._show_gain()
        self._queue("read", lambda h: h.read())

    def _read_dial(self) -> None:
        """Só o relatório da rodinha; pula a vez se outra conversa com o fone estiver no ar."""
        self._queue("dial", lambda h: h.balance())

    def _done(self, tag: str, result) -> None:
        self._busy = False
        if tag == "dial":
            if isinstance(result, int):
                self.dial.show_value(result)
            if self._pending:
                self._queue("write", self._pending.pop(0))
            return
        if result is None:
            self.status.setText("Não achei o dongle do fone (0ECB:205C).")
        elif isinstance(result, Exception):
            self.status.setText("Não consegui falar com o fone. O registro do Syntra guarda o motivo.")
        elif tag == "read":
            self._show(result)
        elif result is False:
            self._error = "O fone não aceitou a última mudança: confira se ele está ligado."
            self.status.setText(self._error)
        if self._pending:
            self._queue("write", self._pending.pop(0))
        elif tag == "write":
            self.refresh_state()

    def _show(self, state: jbl_hid.State) -> None:
        watch = getattr(self.win, "battery_watch", None)
        level = state.battery if state.connected else None
        self.battery.set_level(level)
        if watch is not None:
            watch.feed("headset", level)
        if state.connected is None:
            self.status.setText("O dongle não respondeu à leitura. O registro do Syntra guarda o que veio.")
            return
        self.dial.show_value(state.balance if state.connected else None)
        if not state.connected:
            self.status.setText("O dongle está no PC, mas o fone está desligado.")
            return
        if state.light_on is not None and not self.win.prefs.devices.get(self.dev_id, {}).get("jbl_light"):
            self.light.on = state.light_on   # nada escolhido ainda: a chave mostra o que o fone diz
            self.on.blockSignals(True)
            self.on.setChecked(state.light_on)
            self.on.blockSignals(False)
        parts = ["<b>Fone ligado</b>"]
        if state.firmware:
            parts.append(f"firmware {state.firmware}")
        if self._error:
            parts.append(self._error)
        self.status.setText(" · ".join(parts))
        self.sidetone.set_value(None if state.sidetone is None else str(state.sidetone))
        self.auto_off.set_value(None if state.auto_off is None else str(state.auto_off))

    def flush(self) -> None:
        if self._write_timer.isActive():
            self._write_timer.stop()
            self._apply_sound()
        if self._send_timer.isActive():
            self._send_timer.stop()
            self._send_light()

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        self.refresh_state()
        self._refresh_timer.start()
        self._dial_timer.start()

    def hideEvent(self, ev) -> None:  # noqa: N802
        self._refresh_timer.stop()
        self._dial_timer.stop()
        super().hideEvent(ev)


class JblKeeper(QObject):
    """Com uma luz já escolhida, reenvia a luz quando o fone sai de desligado para ligado.

    Não depende da lista de aparelhos: com o fone desligado ele some dela, e é aí que o reenvio precisa estar atento."""

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        self._was: bool | None = None
        self._busy = False
        self._bridge = _Bridge()
        self._bridge.done.connect(self._done)
        self.timer = QTimer(self, interval=KEEPER_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def _saved(self) -> dict | None:
        return next((d["jbl_light"] for d in self.win.prefs.devices.values() if d.get("jbl_light")), None)

    def tick(self) -> None:
        saved = self._saved()
        if saved is None or self._busy:
            return
        self._busy = True
        was, light = self._was, jp.Light.from_dict(saved)

        def action(head):
            connected = head.connected()
            if connected is True and was is not True:
                head.set_light(light)
            return connected

        _background(self._bridge, "keep", action)

    def _done(self, _tag, result) -> None:
        self._busy = False
        self._was = result if isinstance(result, bool) else None
