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
    light = jp.Light(preset="custom", speed=25, keys=[jp.Key("#ff0000", "breathing", 0), jp.Key("#00ff00", "breathing", 5)])
    assert jp.light_reports(light) == [bytes((0x4C, 0, 25, 2)), bytes((0x4D, 0, 0, 255, 0, 0, 0, 0)),
                                       bytes((0x4D, 0, 1, 0, 255, 0, 0, 5))]
    first = jp.light_reports(jp.Light(preset="dystopia"))
    assert first[0] == bytes((0x4C, 0, 100, 2)) and first[2] == bytes((0x4D, 0, 1, 255, 127, 0, 0, 5))


def test_set_light_turns_on_first_and_off_sends_only_the_switch():
    fake = Fake({jp.LIGHT_GET: b"\x00"})
    jbl_hid.Headset(fake).set_light(jp.Light(preset="custom", keys=[jp.Key("#010203", "solid", 0)]))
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
    light = jp.Light.from_dict({"preset": "x", "speed": 3, "keys": [["red", "solid", 0], ["#ABCDEF", "wave", 4],
                                                                   ["#000000", "no", 6], ["#111111", "solid", 99]]})
    assert light.preset == "sound" and light.speed == 75 and light.keys == [jp.Key("#abcdef", "wave", 0)]


def test_blocks_split_remove_and_start_from_a_preset():
    light = jp.Light(preset="sound")
    assert [light.length(i) for i in range(5)] == [2, 2, 2, 2, 2]
    assert light.split(0) and light.preset == "custom" and light.speed == 100
    assert [k.start for k in light.keys] == [0, 1, 2, 4, 6, 8]
    assert not light.split(0)                       # um pedaço só não divide
    light.set_key(1, color="#FF0000", effect="solid")
    assert light.keys[1] == jp.Key("#ff0000", "solid", 1)
    assert light.remove(0) and light.keys[0] == jp.Key("#ff0000", "solid", 0)
    assert jp.Light.from_dict(light.to_dict()) == light


def test_dial_reads_voice_share_and_rejects_garbage():
    assert jbl_hid.Headset(Fake({jp.BALANCE: bytes((12,))})).balance() == 12
    assert jbl_hid.Headset(Fake({jp.BALANCE: bytes((200,))})).balance() is None
    assert jp.BALANCE not in jp.WRITE_ALLOWED


def test_dial_mix_is_full_on_both_sides_at_the_middle():
    assert jp.mix(8) == (100, 100) and jp.mix(0) == (0, 100) and jp.mix(16) == (100, 0)
    assert jp.mix(4) == (50, 100) and jp.mix(200) == (100, 0)
