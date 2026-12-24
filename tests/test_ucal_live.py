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


class Hid:
    """``hidwin`` de mentira: conta aberturas e deixa a escrita falhar."""

    def __init__(self):
        self.path, self.opened, self.ok = "a", [], True

    feature_len = 382

    def collections(self, vid, pid):
        info = type("I", (), {"path": self.path, "usage_page": 0xFF00, "usage": 1, "feature_len": self.feature_len})()
        return [(f"hid#vid_258a&pid_010c&mi_01&col07#x", info, True)]

    def open_path(self, path):
        self.opened.append(path)
        return 1

    def set_feature(self, handle, frame):
        return self.ok

    def close(self, handle):
        pass


def test_channel_finds_the_new_path_after_a_failure_and_never_reopens_after_close():
    hid = Hid()
    ch = ucal_live.LiveChannel(hid)
    frame = ucal_live.build_frame({})
    assert ch.send(frame) and hid.opened == ["a"]
    hid.ok = False
    assert not ch.send(frame)
    hid.ok, hid.path = True, "b"
    assert ch.send(frame) and hid.opened == ["a", "b"]
    ch.close()
    assert not ch.send(frame) and hid.opened == ["a", "b"]


def test_repeated_failures_pause_the_sending():
    d, hid = _device(), Hid()
    d.start_live(lambda: ucal_live.LiveChannel(hid))
    hid.ok = False
    for _ in range(25):
        d.set_frame({0: []})
    assert d.live_sent == [0, 10] and d.live_error


def test_missing_channel_lists_what_windows_shows():
    d, hid = _device(), Hid()
    hid.feature_len = 520
    assert not d.start_live(lambda: ucal_live.LiveChannel(hid))
    assert "col07 FF00:0001 feature 520" in d.live_listing and d.static_only
