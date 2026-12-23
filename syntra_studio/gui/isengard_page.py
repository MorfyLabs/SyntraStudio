"""Página individual do display SuperFrame Isengard: prévia da tela, controle dela e as três fontes."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QVBoxLayout, QWidget

from ..isengard import (
    fan_rpm_options,
    pump_rpm_options,
    selected_values,
    temperature_options,
)
from .pages import page_base, section
from .widgets import ThemedWidget, ToggleSwitch, button, label


class DisplayPreview(QWidget, ThemedWidget):
    """A tela redonda da bomba desenhada com os valores atuais (apagada quando desligada)."""

    def __init__(self) -> None:
        super().__init__()
        self.values: dict = {}
        self.on = True
        self.setFixedSize(236, 236)
        self.setAccessibleName("Prévia da tela da bomba")

    def show_values(self, values: dict, on: bool) -> None:
        self.values, self.on = dict(values), on
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = self.palette_
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        ring = QConicalGradient(outer.center(), 90)
        for at, color in ((0.0, p.accent), (0.5, p.amber), (1.0, p.accent)):
            ring.setColorAt(at, QColor(color if self.on else p.line))
        g.setPen(Qt.NoPen)
        g.setBrush(ring)
        g.drawEllipse(outer)
        g.setBrush(QColor("#05060B"))
        screen = outer.adjusted(7, 7, -7, -7)
        g.drawEllipse(screen)

        def text(rect: QRectF, value: str, size: int, color: str, bold: bool = True) -> None:
            font = QFont(self.font())
            font.setPixelSize(size)
            font.setBold(bold)
            g.setFont(font)
            g.setPen(QColor(color))
            g.drawText(rect, Qt.AlignCenter, value)

        cx, top = screen.center().x(), screen.top()
        if not self.on:
            text(screen, "Tela desligada", 15, "#5A5F78")
            return
        for x, key, name in ((cx - 76, "pump_rpm", "BOMBA"), (cx + 6, "fan_rpm", "FANS")):
            box = QRectF(x, top + 36, 70, 54)
            g.setPen(QPen(QColor(p.line), 1))
            g.setBrush(QColor("#0E1020"))
            g.drawRoundedRect(box, 9, 9)
            value = self.values.get(key)
            text(box.adjusted(0, 3, 0, -18), "—" if value is None else f"{value:.0f}", 20, "#FFFFFF")
            text(box.adjusted(0, 32, 0, -3), f"{name} RPM", 9, "#8A90B8", False)
        temp = self.values.get("temperature")
        text(QRectF(screen.left(), top + 98, screen.width(), 62), "—" if temp is None else f"{temp:.1f}", 50, "#FFFFFF")
        text(QRectF(screen.left(), top + 160, screen.width(), 18), "°C", 14, p.accent)
        g.setPen(Qt.NoPen)
        g.setBrush(QColor(p.accent))
        g.drawEllipse(QPointF(cx, screen.bottom() - 18), 3, 3)


class IsengardPage(QWidget):
    """Personaliza três fontes independentes, mantendo temperatura e RPM separados."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self._last_tick = 0.0

        page, lay = page_base(label("SuperFrame Isengard", "h1"), "A telinha da bomba do seu water cooler")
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
        self.usb = button("Reiniciar o USB da tela", "quiet", "Para quando acordar não resolve: o Windows religa o aparelho")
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

    def tick(self) -> None:
        now = time.monotonic()
        if now - self._last_tick < self.win.isengard.display_refresh_interval():
            return
        self._last_tick = now
        self.refresh()
