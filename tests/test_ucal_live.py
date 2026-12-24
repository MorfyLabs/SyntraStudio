"""Modo ao vivo do Ucal Pro: quadro do fabricante, opcional, sem gravar na memória."""
from syntra_studio.color import RGB
from syntra_studio.devices import ucal, ucal_live


class Io:
    def __init__(self):
        import threading

        self.lock, self.sent, self.last_used = threading.Lock(), [], -10.0

    def send(self, reports):
        self.sent.append(reports)

    def close(self):
        pass


class Channel:
    def __init__(self):
        self.frames, self.closed = [], False

    def send(self, frame):
        self.frames.append(frame)
        return True

    def close(self):
        self.closed = True


def _device():
    d = ucal.UcalProDevice(Io())
    d.macro_supported = True
    return d


def test_frame_layout():
    frame = ucal_live.build_frame({0: RGB(1, 2, 3), 125: RGB(4, 5, 6), 126: RGB(9, 9, 9)})
    assert len(frame) == 382 and frame[:4] == bytes((8, 0x0A, 0x7A, 1))
    assert frame[4:7] == bytes((1, 2, 3)) and frame[-3:] == bytes((4, 5, 6))


def test_live_is_off_by_default_and_never_writes_memory():
    d, ch = _device(), Channel()
    frame = {0: [RGB(255, 0, 0)] * d.zones[0].led_count}
    d.set_frame(frame)
    assert d.static_only and not ch.frames and not d.io.sent
    assert d.start_live(lambda: ch) and not d.static_only and d.needs_stream and not d.hardware_effects()
    d.set_frame(frame)
    d.set_frame(frame)
    assert len(ch.frames) == 2 and not d.io.sent
    d.stop_live()
    assert ch.closed and d.static_only and d.hardware_effects()


def test_live_waits_while_memory_is_used():
    import time

    d, ch = _device(), Channel()
    d.start_live(lambda: ch)
    d.io.last_used = time.monotonic()
    d.set_frame({0: []})
    d.io.last_used = -10.0
    with d.io.lock:
        d.set_frame({0: []})
    assert not ch.frames


def test_live_refuses_unknown_model():
    d = _device()
    d.macro_supported, d.signature = False, b"x"
    assert not d.start_live(Channel) and d.live_error and d.static_only
