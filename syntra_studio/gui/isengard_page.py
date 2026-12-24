"""Página individual do display SuperFrame Isengard: prévia da tela, controle dela e as três fontes."""
from __future__ import annotations

import math
import time
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QVBoxLayout, QWidget

from ..isengard import (
    fan_rpm_options,
    pump_rpm_options,
    selected_values,
    temperature_options,
)
from .pages import ZoneRow, page_base, section
from . import art
from .widgets import ThemedWidget, ToggleSwitch, button, label


class DisplayPreview(QWidget, ThemedWidget):
    """A tela redonda da bomba desenhada com os valores atuais (apagada quando desligada)."""

    def __init__(self) -> None:
        super().__init__()
        self.values: dict = {}
        self.on = True
        self.colors: list[str] = []   # as cores da saída ARGB da bomba, ao vivo
        self.setFixedSize(300, 300)
        self.setAccessibleName("Prévia da tela da bomba")

    def show_values(self, values: dict, on: bool) -> None:
        self.values, self.on = dict(values), on
        self.update()

    def set_colors(self, colors: list) -> None:
        picked = [art.screen_color(c.r, c.g, c.b).name() for c in (colors[i * len(colors) // 24] for i in range(24))] \
            if colors else []
        if picked != self.colors:
            self.colors = picked
            self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        """A cabeça da bomba como ela é: corpo branco com aro ciano serrilhado e o mesmo desenho da tela."""
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.scale(self.width() / 300, self.height() / 300)
        c = QPointF(150, 150)
        cyan = QColor("#7CF3EA")

        def disc(radius: float, brush) -> None:
            g.setPen(Qt.NoPen)
            g.setBrush(brush)
            g.drawEllipse(c, radius, radius)

        if self.colors:   # o aro com as cores que a saída da bomba está mostrando
            ring = QConicalGradient(c, 90)
            for i, color in enumerate(self.colors + self.colors[:1]):
                ring.setColorAt(i / len(self.colors), QColor(color))
            lit = QColor(self.colors[0])
        else:
            ring, lit = (cyan, cyan) if self.on else (QColor("#B9C4CC"), QColor("#B9C4CC"))
        glow = QRadialGradient(c, 150)
        glow.setColorAt(0.80, QColor(lit.red(), lit.green(), lit.blue(), 110))
        glow.setColorAt(1.0, QColor(lit.red(), lit.green(), lit.blue(), 0))
        disc(150, glow)
        disc(138, ring)
        g.setPen(QPen(QColor(255, 255, 255, 200), 3))
        for step in range(72):   # o serrilhado do aro
            a = math.radians(step * 5)
            g.drawLine(c + QPointF(math.cos(a), math.sin(a)) * 129, c + QPointF(math.cos(a), math.sin(a)) * 137)
        body = QLinearGradient(40, 30, 260, 270)
        body.setColorAt(0, QColor("#FFFFFF"))
        body.setColorAt(1, QColor("#C9CDD8"))
        disc(127, body)
        disc(113, QColor("#15161D"))
        disc(109, QColor("#030306"))

        def font(size: int, weight=QFont.DemiBold, italic: bool = False) -> QFont:
            f = QFont(self.font())
            f.setPixelSize(size)
            f.setWeight(weight)
            f.setItalic(italic)
            g.setFont(f)
            return f

        def text(rect: QRectF, value: str, color: str = "#FFFFFF", align=Qt.AlignCenter) -> None:
            g.setPen(QColor(color))
            g.drawText(rect, align, value)

        if not self.on:
            font(17)
            text(QRectF(0, 0, 300, 300), "Tela desligada", "#4B5068")
            return

        def pair(cx: float, base: float, value: str, big: int, unit: str, small: int, raise_: int = 0) -> None:
            """Número grande com a unidade menor ao lado, centralizados juntos."""
            vm = QFontMetricsF(font(big, QFont.Bold))
            vw = vm.horizontalAdvance(value)
            um = QFontMetricsF(font(small, QFont.Bold))
            x = cx - (vw + 2 + um.horizontalAdvance(unit)) / 2
            g.setPen(QColor("#FFFFFF"))
            font(big, QFont.Bold)
            g.drawText(QPointF(x, base), value)
            font(small, QFont.Bold)
            g.drawText(QPointF(x + vw + 2, base - raise_), unit)

        # logotipo com os dois traços
        font(13, QFont.Black, italic=True)
        text(QRectF(0, 52, 300, 18), "SUPERFRAME")
        g.setPen(QPen(QColor("#FFFFFF"), 1.6, Qt.SolidLine, Qt.RoundCap))
        g.drawLine(QPointF(100, 52), QPointF(184, 52))
        g.drawLine(QPointF(116, 71), QPointF(200, 71))

        for cx, key, name in ((107.0, "fan_rpm", "FAN SPEED"), (193.0, "pump_rpm", "PUMP SPEED")):
            g.setPen(QPen(QColor("#E6E8F2"), 2.2))
            g.setBrush(Qt.NoBrush)
            g.drawEllipse(QPointF(cx, 119), 39, 39)
            value = self.values.get(key)
            pair(cx, 122, "—" if value is None else f"{value:.0f}", 22, "RPM", 7)
            font(8, QFont.Bold)
            text(QRectF(cx - 39, 127, 78, 14), name)

        # o arco grande de baixo, onde fica a temperatura
        g.save()
        clip = QPainterPath()
        clip.addEllipse(c, 107, 107)
        g.setClipPath(clip)
        g.setPen(QPen(QColor("#E6E8F2"), 2.2))
        g.setBrush(Qt.NoBrush)
        g.drawEllipse(QPointF(150, 270), 104, 104)
        g.restore()
        temp = self.values.get("temperature")
        pair(150, 221, "—" if temp is None else f"{temp:.1f}", 44, "°C", 17, 18)
        font(12, QFont.Bold)
        text(QRectF(0, 231, 300, 16), "CPU")


class IsengardPage(QWidget):
    """Personaliza três fontes independentes, mantendo temperatura e RPM separados."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self._last_tick = 0.0

        page, lay = page_base(label("SuperFrame Isengard", "devTitle"), "A telinha da bomba do seu water cooler")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        hero, hl = section()
        row = QHBoxLayout()
        row.setSpacing(28)
        self.preview = DisplayPreview()
        row.addWidget(self.preview, 0, Qt.AlignTop)
        side = QVBoxLayout()
        side.setSpacing(12)
        side.addStretch(1)
        self.transmission_status = label(win.isengard.status().transmission_state, None, wrap=True)
        side.addWidget(self.transmission_status)
        self.screen = ToggleSwitch("Tela ligada", win.isengard.screen_on())
        self.screen.toggled.connect(lambda v: self._request("on" if v else "off"))
        side.addWidget(self.screen)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.wake = button("Acordar a tela", "primary", "Desliga, reabre a conexão e liga de novo")
        self.wake.clicked.connect(lambda: self._request("pulse"))
        self.usb = button("Reiniciar o USB da tela", "quiet", "O Windows desativa e reativa o adaptador. Não corta a energia: se a tela travou de vez, desligue o PC da tomada")
        self.usb.clicked.connect(lambda: self._request("usb"))
        actions.addWidget(self.wake)
        actions.addWidget(self.usb)
        actions.addStretch(1)
        side.addLayout(actions)
        self.connection = label("Procurando adaptador CH340…", "small", wrap=True)
        side.addWidget(self.connection)
        retry = button("Procurar novamente", "quiet")
        retry.clicked.connect(self._scan)
        side.addWidget(retry, 0, Qt.AlignLeft)
        side.addStretch(1)
        row.addLayout(side, 1)
        hl.addLayout(row)
        lay.addWidget(hero)

        cards = QHBoxLayout()
        cards.setSpacing(16)
        self.temperature, self.temperature_value = self._sensor_card(cards, "Temperatura", "— °C")
        self.pump_rpm, self.pump_value = self._sensor_card(cards, "Bomba", "— RPM")
        self.fan_rpm, self.fan_value = self._sensor_card(cards, "Fans", "— RPM")
        lay.addLayout(cards)
        lay.addWidget(label("A bomba pode aparecer como \"Fan\" na leitura da placa-mãe: escolha o sensor certo em cada um.",
                            "small", wrap=True))

        light, ll = section("Luz da bomba", "O RGB não passa pelo cabo da tela: vai na saída ARGB onde a bomba está "
                            "plugada (controladora ou placa-mãe).")
        pick = QHBoxLayout()
        self.rgb_output = QComboBox()
        self.rgb_output.setAccessibleName("Saída ARGB da bomba")
        self.rgb_output.currentIndexChanged.connect(self._pick_output)
        pick.addWidget(self.rgb_output, 1)
        self.identify = button("Piscar", "quiet", "Pisca a saída escolhida, para conferir se é a bomba")
        self.identify.clicked.connect(self._identify)
        pick.addWidget(self.identify)
        ll.addLayout(pick)
        self.rgb_hint = label("Ligue <b>Efeito próprio</b> para dar à bomba cor e efeito só dela.", "small", wrap=True)
        ll.addWidget(self.rgb_hint)
        self.rgb_box = QVBoxLayout()
        ll.addLayout(self.rgb_box)
        self.rgb_row: ZoneRow | None = None
        self._rgb_signature: tuple = ()
        lay.addWidget(light)

        options, ol = section("Ajustes")
        refresh_row = QHBoxLayout()
        refresh_row.addWidget(label("Atualizar a cada", "field"))
        self.display_refresh_interval = QDoubleSpinBox()
        self.display_refresh_interval.setRange(0.5, 10.0)
        self.display_refresh_interval.setSingleStep(0.5)
        self.display_refresh_interval.setDecimals(1)
        self.display_refresh_interval.setSuffix(" s")
        self.display_refresh_interval.setValue(win.isengard.display_refresh_interval())
        self.display_refresh_interval.setAccessibleName("Intervalo de atualização do display")
        self.display_refresh_interval.valueChanged.connect(self._save_display_refresh_interval)
        refresh_row.addWidget(self.display_refresh_interval)
        refresh_row.addStretch()
        ol.addLayout(refresh_row)
        self.transmission_enabled = ToggleSwitch("Enviar dados para o display", win.isengard.transmission_enabled())
        self.transmission_enabled.toggled.connect(self._set_transmission_enabled)
        ol.addWidget(self.transmission_enabled)
        ol.addWidget(label("Comunicação experimental (serial CH340). Ligar, desligar e acordar a tela ainda não foram "
                           "confirmados no modelo de 360 mm. Nada altera PWM nem RGB.", "small", wrap=True))
        lay.addWidget(options)
        lay.addStretch()
        self.refresh()

    def _sensor_card(self, row: QHBoxLayout, title: str, empty: str):
        card, cl = section(title)
        value = label(empty, "h1")
        cl.addWidget(value)
        combo = QComboBox()
        combo.setMinimumContentsLength(12)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setAccessibleName(title)
        combo.currentIndexChanged.connect(lambda *_args, c=combo: self._save_selection(c))
        cl.addWidget(combo)
        row.addWidget(card, 1)
        return combo, value

    # -- luz da bomba (uma saída de um aparelho com RGB) -----------------------------------------------------------
    def _output(self) -> tuple:
        """(aparelho, saída) escolhidos, ou (None, -1)."""
        dev_id, _, zi = str(self.win.manager.config.isengard.get("rgb_output") or "").rpartition("|")
        for d in self.win.devices:
            if d.id == dev_id and zi.isdigit() and int(zi) < len(d.zones):
                return d, int(zi)
        return None, -1

    def _sync_output(self) -> None:
        options = []
        for d in self.win.devices:
            if getattr(d, "kind", "") == "ucal" or getattr(d, "static_only", False):
                continue
            for zi, zone in enumerate(d.zones):
                name = self.win.prefs.zone_meta(d.id, zi).get("name") or zone.name
                options.append((f"{d.id}|{zi}", f"{self.win.device_name(d)} · {name} ({zone.led_count} LEDs)"))
        saved = str(self.win.manager.config.isengard.get("rgb_output") or "")
        device, zi = self._output()
        signature = (tuple(options), saved, id(device))
        if signature == self._rgb_signature:
            return
        self._rgb_signature = signature
        self.rgb_output.blockSignals(True)
        self.rgb_output.clear()
        self.rgb_output.addItem("Onde a bomba está ligada?", "")
        for key, text in options:
            self.rgb_output.addItem(text, key)
        self.rgb_output.setCurrentIndex(max(0, self.rgb_output.findData(saved)))
        self.rgb_output.blockSignals(False)
        self.identify.setEnabled(device is not None)
        self.rgb_hint.setVisible(device is not None)
        if self.rgb_row is not None:
            self.rgb_row.hide()
            self.rgb_row.deleteLater()
            self.rgb_row = None
        if device is not None:
            self.rgb_row = ZoneRow(SimpleNamespace(win=self.win, device=device), zi, True)
            self.win.theme_widget(self.rgb_row)
            self.rgb_box.addWidget(self.rgb_row)
        else:
            self.preview.set_colors([])

    def _pick_output(self, *_args) -> None:
        self.win.manager.config.isengard["rgb_output"] = str(self.rgb_output.currentData() or "")
        self.win.manager.save()
        self._sync_output()
        self._update_light()

    def _identify(self) -> None:
        device, zi = self._output()
        if device is not None:
            self.win.identify(device, zi)

    def _update_light(self) -> None:
        device, zi = self._output()
        if device is None or self.rgb_row is None:
            return
        colors = (self.win.frames.get(device.id) or {}).get(zi, [])
        self.rgb_row.bar.set_colors(colors)
        self.preview.set_colors(colors)

    def _request(self, action: str) -> None:
        self.win.isengard.request(action)
        self.win.manager.save()
        self.screen.blockSignals(True)
        self.screen.setChecked(self.win.isengard.screen_on())
        self.screen.blockSignals(False)
        self._update_preview()

    def _scan(self) -> None:
        self.win.isengard.scan()
        self.refresh()
        self.win._update_isengard_nav()

    def _save_display_refresh_interval(self, seconds: float) -> None:
        self.win.isengard.set_display_refresh_interval(seconds)
        self.win.manager.save()
        self._last_tick = 0.0

    def _set_transmission_enabled(self, enabled: bool) -> None:
        self.win.isengard.set_transmission_enabled(enabled)
        self.win.manager.save()
        self.transmission_status.setText(self.win.isengard.status().transmission_state)

    def _save_selection(self, combo: QComboBox) -> None:
        settings = self.win.manager.config.isengard
        if combo is self.temperature:
            key = "temperature_sensor"
        elif combo is self.pump_rpm:
            key = "pump_rpm_sensor"
        else:
            key = "fan_rpm_sensor"
        settings[key] = str(combo.currentData() or "")
        self.win.manager.save()
        self._update_preview()

    def _sync_combo(self, combo: QComboBox, options: list[tuple[str, str]], key: str, placeholder: str) -> None:
        settings = self.win.manager.config.isengard
        selected = str(settings.get(key) or "")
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

    def _update_preview(self) -> None:
        values = selected_values(self.win.fans.snapshot(), self.win.manager.config.isengard)
        temp = values["temperature"]
        pump = values["pump_rpm"]
        fan = values["fan_rpm"]
        self.temperature_value.setText("— °C" if temp is None else f"{temp:.1f} °C")
        self.pump_value.setText("— RPM" if pump is None else f"{pump:.0f} RPM")
        self.fan_value.setText("— RPM" if fan is None else f"{fan:.0f} RPM")
        self.preview.show_values(values, self.win.isengard.screen_on())

    def refresh(self, source=None) -> None:
        status = self.win.isengard.status()
        for switch, value in ((self.transmission_enabled, self.win.isengard.transmission_enabled()),
                              (self.screen, self.win.isengard.screen_on())):
            switch.blockSignals(True)
            switch.setChecked(value)
            switch.blockSignals(False)
        self.transmission_status.setText(status.transmission_state)
        if status.detected:
            extra = (f" · {len(status.candidates)} adaptadores compatíveis" if len(status.candidates) > 1 else "")
            self.connection.setText(f"CH340 em {status.port} ({status.port_name}){extra}.")
        elif status.error:
            self.connection.setText(f"Não foi possível consultar as portas seriais: {status.error}")
        else:
            self.connection.setText("Aguardando CH340 compatível (VID 1A86 · PID 7523).")

        snap = self.win.fans.snapshot()
        cfg = self.win.manager.config.fans
        self._sync_combo(self.temperature, temperature_options(snap, cfg), "temperature_sensor", "Escolha o sensor…")
        self._sync_combo(self.pump_rpm, pump_rpm_options(snap, cfg), "pump_rpm_sensor", "Escolha o sensor…")
        self._sync_combo(self.fan_rpm, fan_rpm_options(snap, cfg), "fan_rpm_sensor", "Escolha o sensor…")
        self._update_preview()
        self._sync_output()
        self._update_light()

    def tick(self) -> None:
        self._update_light()
        now = time.monotonic()
        if now - self._last_tick < self.win.isengard.display_refresh_interval():
            return
        self._last_tick = now
        self.refresh()
