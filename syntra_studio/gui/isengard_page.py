"""Página individual do display SuperFrame Isengard."""
from __future__ import annotations

import time

from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QVBoxLayout, QWidget

from ..isengard import (
    fan_rpm_options,
    pump_rpm_options,
    selected_values,
    temperature_options,
)
from .pages import page_base, section
from .widgets import button, label


class IsengardPage(QWidget):
    """Personaliza três fontes independentes, mantendo temperatura e RPM separados."""

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self._last_tick = 0.0

        page, lay = page_base(
            label("SuperFrame Isengard", "devTitle"),
            "Display de monitoramento · fontes de temperatura e rotação",
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        conn, cl = section("Conexão USB")
        self.connection = label("Procurando adaptador CH340…", "muted", wrap=True)
        cl.addWidget(self.connection)
        row = QHBoxLayout()
        retry = button("Procurar novamente")
        retry.clicked.connect(self._scan)
        row.addWidget(retry)
        row.addStretch()
        cl.addLayout(row)
        lay.addWidget(conn)

        info, il = section(
            "Indicadores do display",
            "Temperatura aceita apenas sensores térmicos. Bomba e fans aceitam qualquer RPM detectado: o LibreHardwareMonitor pode chamar a bomba de Fan. Escolha manualmente o sensor correto para cada indicador.",
        )
        self.temperature = self._sensor_row(il, "Temperatura", "Selecione um sensor térmico")
        self.pump_rpm = self._sensor_row(il, "Velocidade da bomba", "Selecione a leitura RPM da bomba…")
        self.fan_rpm = self._sensor_row(il, "Velocidade das fans", "Selecione a leitura RPM das fans…")
        lay.addWidget(info)

        preview, pl = section("Leituras selecionadas", "Valores atuais fornecidos pelo monitoramento do Syntra.")
        self.temperature_value = label("— °C", "value")
        self.pump_value = label("— RPM", "value")
        self.fan_value = label("— RPM", "value")
        self._preview_row(pl, "Temperatura", self.temperature_value)
        self._preview_row(pl, "Bomba", self.pump_value)
        self._preview_row(pl, "Fans", self.fan_value)
        lay.addWidget(preview)

        refresh_box, rfl = section(
            "Atualização do display",
            "Defina o intervalo entre as atualizações. O mesmo ajuste será usado pelo envio de telemetria quando o protocolo estiver habilitado.",
        )
        refresh_row = QHBoxLayout()
        refresh_row.addWidget(label("Atualizar a cada", "field"))
        self.display_refresh_interval = QDoubleSpinBox()
        self.display_refresh_interval.setRange(0.5, 10.0)
        self.display_refresh_interval.setSingleStep(0.5)
        self.display_refresh_interval.setDecimals(1)
        self.display_refresh_interval.setSuffix(" s")
        self.display_refresh_interval.setValue(self.win.isengard.display_refresh_interval())
        self.display_refresh_interval.setAccessibleName("Intervalo de atualização do display")
        self.display_refresh_interval.setToolTip("De 0,5 a 10 segundos. O padrão é 1 segundo.")
        self.display_refresh_interval.valueChanged.connect(self._save_display_refresh_interval)
        refresh_row.addWidget(self.display_refresh_interval)
        refresh_row.addStretch()
        rfl.addLayout(refresh_row)
        lay.addWidget(refresh_box)

        protocol, pr = section("Comunicação com o display")
        self.transmission_enabled = QCheckBox("Enviar dados para o display")
        self.transmission_enabled.setChecked(self.win.isengard.transmission_enabled())
        self.transmission_enabled.setAccessibleName("Ativar transmissão para o display Isengard")
        self.transmission_enabled.toggled.connect(self._set_transmission_enabled)
        pr.addWidget(self.transmission_enabled)
        self.transmission_status = label(self.win.isengard.status().transmission_state, "muted", wrap=True)
        pr.addWidget(self.transmission_status)
        self.protocol_note = label(
            "Protocolo serial experimental: CH340 · 115200 baud · 8N1 · ACK 0x21. "
            "O enquadramento foi publicado para o Isengard Smart 240 mm; a variante 360 mm precisa ser validada "
            "no display físico. A transmissão não altera PWM nem RGB.",
            "warn", wrap=True,
        )
        pr.addWidget(self.protocol_note)
        lay.addWidget(protocol)
        lay.addStretch()
        self.refresh()

    def _sensor_row(self, parent_layout, title: str, placeholder: str) -> QComboBox:
        row = QHBoxLayout()
        row.addWidget(label(title, "field"))
        combo = QComboBox()
        combo.setMinimumWidth(280)
        combo.setAccessibleName(title)
        combo.addItem(placeholder, "")
        combo.currentIndexChanged.connect(lambda *_args, c=combo: self._save_selection(c))
        row.addWidget(combo, 1)
        parent_layout.addLayout(row)
        return combo

    @staticmethod
    def _preview_row(parent_layout, title: str, value_widget) -> None:
        row = QHBoxLayout()
        row.addWidget(label(title, "field"))
        row.addStretch()
        row.addWidget(value_widget)
        parent_layout.addLayout(row)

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
        snap = self.win.fans.snapshot()
        values = selected_values(snap, self.win.manager.config.isengard)
        temp = values["temperature"]
        pump = values["pump_rpm"]
        fan = values["fan_rpm"]
        self.temperature_value.setText("— °C" if temp is None else f"{temp:.1f} °C")
        self.pump_value.setText("— RPM" if pump is None else f"{pump:.0f} RPM")
        self.fan_value.setText("— RPM" if fan is None else f"{fan:.0f} RPM")

    def refresh(self, source=None) -> None:
        status = self.win.isengard.status()
        self.transmission_enabled.blockSignals(True)
        self.transmission_enabled.setChecked(self.win.isengard.transmission_enabled())
        self.transmission_enabled.blockSignals(False)
        self.transmission_status.setText(status.transmission_state)
        if status.detected:
            extra = (f" · {len(status.candidates)} adaptadores compatíveis" if len(status.candidates) > 1 else "")
            self.connection.setText(
                f"Adaptador USB-Serial CH340 detectado em {status.port} ({status.port_name}){extra}."
            )
        elif status.error:
            self.connection.setText(f"Não foi possível consultar as portas seriais: {status.error}")
        else:
            self.connection.setText("Aguardando CH340 compatível (VID 1A86 · PID 7523).")

        snap = self.win.fans.snapshot()
        self._sync_combo(self.temperature, temperature_options(snap, self.win.manager.config.fans), "temperature_sensor",
                         "Selecione um sensor de temperatura…")
        self._sync_combo(self.pump_rpm, pump_rpm_options(snap, self.win.manager.config.fans), "pump_rpm_sensor",
                         "Nenhum sensor RPM detectado")
        self._sync_combo(self.fan_rpm, fan_rpm_options(snap, self.win.manager.config.fans), "fan_rpm_sensor",
                         "Nenhum sensor RPM detectado")
        self._update_preview()

    def tick(self) -> None:
        now = time.monotonic()
        if now - self._last_tick < self.win.isengard.display_refresh_interval():
            return
        self._last_tick = now
        self.refresh()
