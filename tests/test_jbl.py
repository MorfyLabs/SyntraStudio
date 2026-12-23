import pytest

from syntra_studio import jbl_hid, jbl_proto as jp


class Fake:
    def __init__(self, values):
        self.values, self.sent = values, []

    def get(self, rid):
        v = self.values.get(rid)
        return None if v is None else bytes((rid,)) + v + bytes(4)

    def set(self, report):
        self.sent.append(report)
        return True

    def close(self):
        pass


def test_light_reports_custom_and_preset():
    light = jp.Light(preset="custom", effect="breathing", speed=25, colors=["#ff0000", "#00ff00"])
    assert jp.light_reports(light) == [bytes((0x4C, 0, 25, 2)), bytes((0x4D, 0, 0, 255, 0, 0, 0, 0)),
                                       bytes((0x4D, 0, 1, 0, 255, 0, 0, 5))]
    first = jp.light_reports(jp.Light(preset="dystopia"))
    assert first[0] == bytes((0x4C, 0, 100, 2)) and first[2] == bytes((0x4D, 0, 1, 255, 127, 0, 0, 5))


def test_set_light_turns_on_first_and_off_sends_only_the_switch():
    fake = Fake({jp.LIGHT_GET: b"\x00"})
    jbl_hid.Headset(fake).set_light(jp.Light(preset="custom", colors=["#010203"]))
    assert fake.sent == [bytes((0x4B, 1)), bytes((0x4C, 0, 75, 1)), bytes((0x4D, 0, 0, 1, 2, 3, 1, 0)), bytes((0x4B, 1))]
    fake.sent.clear()
    jbl_hid.Headset(fake).set_light(jp.Light(on=False))
    assert fake.sent == [bytes((0x4B, 0))]


def test_read_and_disconnected():
    fake = Fake({jp.CONNECTED: b"\x01", jp.BATTERY: bytes((80,)), jp.SIDETONE_GET: b"\x02", jp.AUTO_OFF: b"\x0c",
                 jp.LIGHT_GET: b"\x01", jp.FIRMWARE: bytes((3, 2, 1)) + bytes(9)})
    s = jbl_hid.Headset(fake).read()
    assert (s.connected, s.battery, s.sidetone, s.auto_off, s.light_on, s.firmware) == (True, 80, 2, 12, True, "1.2.3")
    assert jbl_hid.Headset(Fake({jp.CONNECTED: b"\x00"})).read() == jbl_hid.State(connected=False)
    assert jbl_hid.Headset(Fake({})).read() == jbl_hid.State(connected=None)


def test_writes_are_limited():
    head = jbl_hid.Headset(Fake({}))
    with pytest.raises(ValueError):
        head._send(bytes((0x60, 0)))
    with pytest.raises(ValueError):
        head.set_sidetone(4)
    with pytest.raises(ValueError):
        head.set_auto_off(7)


def test_bad_saved_light_falls_back():
    light = jp.Light.from_dict({"preset": "x", "speed": 3, "colors": ["red", "#ABCDEF"] + ["#000000"] * 9})
    assert light.preset == "sound" and light.speed == 75 and light.colors[0] == "#abcdef"
    assert len(light.colors) == jp.MAX_COLORS
