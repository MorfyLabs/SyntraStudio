from syntra_studio import ucal_report
from syntra_studio.devices import ucal


class _IO:
    def __init__(self, config: bytes) -> None:
        self.config, self.sent = config, []

    def read_feature(self, request: bytes) -> bytes:
        command = request[1]
        if command == 0x8A:
            raise OSError("sem resposta")
        data = {0x82: ucal.UCAL_PRO_SIGNATURE, 0x84: self.config}.get(command, bytes(600))
        return bytes(8) + data + bytes(600 - len(data))

    def send(self, reports) -> None:
        self.sent.append(reports)


def _device():
    config = bytearray(0x80)
    config[0x0A] = 5
    config[0x38 + 10], config[0x38 + 11] = 4, 0x27
    io = _IO(bytes(config))
    return ucal.UcalProDevice(io), io


def test_current_effect_is_read_from_the_keyboard_without_writing():
    device, io = _device()
    effect, text = ucal_report.current_effect(device)
    assert effect == 5 and "Pingos de chuva" in text and "velocidade 2" in text and "várias cores" in text
    assert not io.sent


def test_report_keeps_going_when_one_block_fails():
    device, io = _device()
    text = ucal_report.build(device, ["- efeito 5 -> visto: onda"], "1.0")
    assert "visto: onda" in text and "[cores 0x8A] falhou: sem resposta" in text
    assert "[configuração 0x84] 128 bytes" in text and "[camada 2 0x83]" in text
    assert not io.sent
