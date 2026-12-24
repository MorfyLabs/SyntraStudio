import pytest

from syntra_studio import isengard
from syntra_studio.config import Config
from syntra_studio.fans import RpmSensor, Snapshot, Temp
from syntra_studio.isengard import (
    IsengardService,
    PortCandidate,
    IsengardSerialTransport,
    encode_status_packet,
    serial_access_denied,
    serial_retry_delay,
    USB_PID,
    USB_VID,
    fan_rpm_options,
    pump_rpm_options,
    selected_values,
    temperature_options,
)


class FakeFanService:
    def snapshot(self):
        return Snapshot(available=True)


def test_detection_matches_only_the_expected_ch340_vid_pid():
    ports = [
        PortCandidate("COM3", "USB-SERIAL CH340", USB_VID, USB_PID),
        PortCandidate("COM4", "Another serial adapter", 0x1234, 0x5678),
    ]
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: ports)

    status = service.scan()

    assert status.detected
    assert status.port == "COM3"
    assert len(status.candidates) == 1


def test_saved_com_port_is_preferred_when_multiple_ch340_adapters_exist():
    cfg = Config(isengard={"port": "COM8"})
    ports = [
        PortCandidate("COM3", "CH340 A", USB_VID, USB_PID),
        PortCandidate("COM8", "CH340 B", USB_VID, USB_PID),
    ]
    service = IsengardService(FakeFanService(), cfg, port_provider=lambda: ports)

    assert service.scan().port == "COM8"


def test_sensor_lists_never_mix_temperature_pump_and_fan_categories():
    snapshot = Snapshot(
        available=True,
        temps=[
            Temp("cpu-temp", "CPU Package", "Intel CPU", 42.0),
            Temp("gpu-temp", "GPU Core", "NVIDIA GPU", 49.0),
        ],
        rpm_sensors=[
            RpmSensor("pump", "AIO Pump", "SuperFrame", 1800),
            RpmSensor("fan1", "CPU Fan", "Motherboard", 1100),
            RpmSensor("fan2", "System Fan #1", "Motherboard", 950),
        ],
    )

    assert {key for key, _ in temperature_options(snapshot)} == {"cpu-temp", "gpu-temp"}
    # Both RPM fields expose the full inventory. LHM can report the pump as "Fan".
    expected_rpm = {"pump", "fan1", "fan2"}
    assert {key for key, _ in pump_rpm_options(snapshot)} == expected_rpm
    assert {key for key, _ in fan_rpm_options(snapshot)} == expected_rpm


def test_selected_values_reject_temperature_ids_in_rpm_fields_but_accept_generic_fan_as_pump():
    snapshot = Snapshot(
        available=True,
        temps=[Temp("cpu-temp", "CPU Package", "CPU", 42.0)],
        rpm_sensors=[
            RpmSensor("pump", "AIO Pump", "Cooler", 1800),
            RpmSensor("fan", "Radiator Fan", "Cooler", 1100),
        ],
    )

    values = selected_values(snapshot, {
        "temperature_sensor": "pump",
        "pump_rpm_sensor": "fan",
        "fan_rpm_sensor": "pump",
    })

    # A SensorType.Fan entry may physically be the pump; it remains a valid RPM choice.
    assert values == {"temperature": None, "pump_rpm": 1100, "fan_rpm": 1800}


def test_valid_selected_sources_return_their_own_units():
    snapshot = Snapshot(
        available=True,
        temps=[Temp("cpu-temp", "CPU Package", "CPU", 42.0)],
        rpm_sensors=[
            RpmSensor("pump", "AIO Pump", "Cooler", 1800),
            RpmSensor("fan", "Radiator Fan", "Cooler", 1100),
        ],
    )

    values = selected_values(snapshot, {
        "temperature_sensor": "cpu-temp",
        "pump_rpm_sensor": "pump",
        "fan_rpm_sensor": "fan",
    })

    assert values == {"temperature": 42.0, "pump_rpm": 1800, "fan_rpm": 1100}


class FakeSerial:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.is_open = True
        self.writes = []
        self.closed = False

    def reset_input_buffer(self):
        pass

    def write(self, packet):
        self.writes.append(bytes(packet))
        return len(packet)

    def flush(self):
        pass

    def read(self, size):
        return bytes((0x21,))

    def close(self):
        self.closed = True
        self.is_open = False


def test_status_packet_encodes_temperature_and_both_rpm_values_big_endian():
    packet = encode_status_packet(42.5, 1800, 1100)

    assert packet == bytes((0x01, 0x01, 0x01, 0xA9, 0x07, 0x08, 0x04, 0x4C))


def test_status_packet_clamps_values_to_display_ranges():
    packet = encode_status_packet(120.0, 12000, -10)

    assert packet == bytes((0x01, 0x01, 0x03, 0xE7, 0x27, 0x0F, 0x00, 0x00))


def test_status_packet_rejects_non_finite_sensor_values():
    with pytest.raises(ValueError):
        encode_status_packet(float("nan"), 1800, 1100)


def test_serial_access_denied_uses_bounded_exponential_backoff():
    wrapped_windows_error = RuntimeError(
        "could not open port 'COM3': PermissionError(13, 'Acesso negado.', None, 5)"
    )

    assert serial_access_denied(PermissionError("Acesso negado"))
    assert serial_access_denied(wrapped_windows_error)
    assert serial_retry_delay(wrapped_windows_error) == 5.0
    assert serial_retry_delay(wrapped_windows_error, 5.0) == 10.0
    assert serial_retry_delay(wrapped_windows_error, 10.0) == 20.0
    assert serial_retry_delay(wrapped_windows_error, 20.0) == 30.0
    assert serial_retry_delay(RuntimeError("timeout")) == 2.0


def test_serial_transport_opens_ch340_using_115200_8n1_and_reads_ack():
    created = []

    def factory(**kwargs):
        serial_port = FakeSerial(**kwargs)
        created.append(serial_port)
        return serial_port

    transport = IsengardSerialTransport(serial_factory=factory)
    transport.open("COM3")
    response = transport.exchange(bytes((0x01, 0x01, 0x00, 0x2A, 0x07, 0x08, 0x04, 0x4C)))

    assert created[0].kwargs == {
        "port": "COM3", "baudrate": 115200, "bytesize": 8, "parity": "N",
        "stopbits": 1, "timeout": 0.15, "write_timeout": 1.0,
    }
    assert created[0].writes == [bytes((0x01, 0x01, 0x00, 0x2A, 0x07, 0x08, 0x04, 0x4C))]
    assert response == bytes((0x21,))
    transport.close()
    assert created[0].closed


def test_service_transmits_selected_values_to_detected_ch340():
    snapshot = Snapshot(
        available=True,
        temps=[Temp("cpu-temp", "CPU Package", "CPU", 42.5)],
        rpm_sensors=[
            RpmSensor("pump", "Pump sensor reported as Fan", "Cooler", 1800),
            RpmSensor("fans", "Radiator fans", "Cooler", 1100),
        ],
    )
    config = Config(isengard={
        "temperature_sensor": "cpu-temp",
        "pump_rpm_sensor": "pump",
        "fan_rpm_sensor": "fans",
    })
    sent = []

    def factory(**kwargs):
        serial_port = FakeSerial(**kwargs)
        sent.append(serial_port)
        return serial_port

    service = IsengardService(
        FakeFanServiceWithSnapshot(snapshot),
        config,
        port_provider=lambda: [PortCandidate("COM3", "USB-SERIAL CH340", USB_VID, USB_PID)],
        serial_factory=factory,
    )
    service.scan()

    assert service.write_display_update(selected_values(snapshot, config.isengard))
    assert sent[0].writes == [bytes((0x01, 0x01, 0x01, 0xA9, 0x07, 0x08, 0x04, 0x4C))]
    service.stop()


class FakeFanServiceWithSnapshot:
    def __init__(self, snapshot):
        self._snapshot = snapshot

    def snapshot(self):
        return self._snapshot


def test_transmission_can_be_paused_and_is_enabled_by_default():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])

    assert service.transmission_enabled()
    service.set_transmission_enabled(False)
    assert not service.transmission_enabled()
    assert service.status().transmission_state == "Transmissão pausada pelo usuário."


def test_custom_fan_and_component_names_are_reflected_in_both_rpm_selectors():
    snapshot = Snapshot(
        available=True,
        rpm_sensors=[RpmSensor("/lpc/nct/fan/1", "Fan #1", "SuperFrame Controller", 1800)],
    )
    fan_config = {
        "controls": {"/lpc/nct/control/1": {"name": "Bomba do Water Cooler"}},
        "components": {"SuperFrame Controller": "Water Cooler"},
    }

    pump = dict(pump_rpm_options(snapshot, fan_config))
    fans = dict(fan_rpm_options(snapshot, fan_config))

    assert pump == fans
    assert pump["/lpc/nct/fan/1"] == "Bomba do Water Cooler · Water Cooler"


def test_display_refresh_interval_defaults_to_one_second():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])

    assert service.display_refresh_interval() == 1.0


def test_display_refresh_interval_is_configurable_clamped_and_persisted():
    config = Config()
    service = IsengardService(FakeFanService(), config, port_provider=lambda: [])

    assert service.set_display_refresh_interval(2.5) == 2.5
    assert config.isengard["display_refresh_interval"] == 2.5
    assert service.display_refresh_interval() == 2.5
    assert service.set_display_refresh_interval(0.1) == 0.5
    assert service.set_display_refresh_interval(99) == 10.0


def test_display_updates_obey_the_configured_interval():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])
    service.set_display_refresh_interval(1.5)
    sent = []
    service.write_display_update = lambda values: sent.append(values)
    values = {"temperature": 42.0, "pump_rpm": 1800, "fan_rpm": 1100}

    assert service.update_display_if_due(values, now=10.0)
    assert not service.update_display_if_due(values, now=11.4)
    assert service.update_display_if_due(values, now=11.5)
    assert sent == [values, values]


def test_update_interval_change_resets_the_send_schedule():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])
    service.set_display_refresh_interval(2.0)
    sent = []
    service.write_display_update = lambda values: sent.append(values)

    assert service.update_display_if_due({}, now=10.0)
    assert not service.update_display_if_due({}, now=11.0)
    service.set_display_refresh_interval(3.0)
    assert service.update_display_if_due({}, now=11.0)
    assert len(sent) == 2


def test_screen_commands_send_the_expected_bytes():
    from types import SimpleNamespace

    from syntra_studio.isengard import IsengardService

    sent, restarts = [], []

    class Port:
        is_open = True

        def __init__(self, **_kw):
            self.is_open = True

        def reset_input_buffer(self):
            pass

        def write(self, data):
            sent.append(bytes(data))

        def flush(self):
            pass

        def read(self, _n):
            return b"!"

        def close(self):
            self.is_open = False

    service = IsengardService(None, SimpleNamespace(isengard={}), port_provider=list, serial_factory=Port,
                              usb_restart=lambda: restarts.append(1) or True)
    service._stop.set()   # sem esperas
    assert service.screen_on()
    for action, expected in (("off", [b"\x02\x00\x01"]), ("on", [b"\x02\x01\x00"]),
                             ("pulse", [b"\x02\x00\x01", b"\x02\x01\x00"])):
        service.request(action)
        sent.clear()
        service.run_command("COM3")
        assert sent == expected
        assert service.screen_on() is (action != "off")
    service.request("usb")
    service.run_command("COM3")
    assert restarts == [1] and not service._transport.is_open


def test_short_sensor_gap_keeps_the_screen_fed():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])
    full = {"temperature": 50.0, "pump_rpm": 2000.0, "fan_rpm": 900.0}
    assert service.hold_values(full, now=10) == full
    gap = dict(full, pump_rpm=None)
    assert service.hold_values(gap, now=40) == full
    assert service.hold_values(gap, now=10 + 40 + isengard.HOLD_SECONDS)["pump_rpm"] is None


def test_screen_that_stops_answering_is_reopened():
    service = IsengardService(FakeFanService(), Config(), port_provider=lambda: [])
    closed = []
    service._transport.close = lambda: closed.append(True)
    for _ in range(20):
        service.note_ack(False)          # nunca respondeu: não há o que recuperar
    assert not closed
    service.note_ack(True)
    for _ in range(isengard.MAX_MISSED_ACKS):
        service.note_ack(False)
    assert closed == [True]
