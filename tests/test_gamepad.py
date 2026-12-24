import threading
import time
import zlib

from syntra_studio import gamepad as gp
from syntra_studio.gamepads import GamepadService, Pad


def _ds_usb(buttons0=0x08, buttons1=0, buttons2=0, lx=128, ly=128, l2=0, r2=0, status=0x05, touch=None):
    r = bytearray(64)
    r[0] = 0x01
    d = memoryview(r)[1:]
    d[0], d[1], d[2], d[3], d[4], d[5] = lx, ly, 128, 128, l2, r2
    d[7], d[8], d[9] = buttons0, buttons1, buttons2
    d[32] = 0x80
    if touch:
        x, y = touch
        d[32] = 0x01
        d[33] = x & 0xFF
        d[34] = (x >> 8) & 0x0F | (y & 0x0F) << 4
        d[35] = y >> 4
    d[52] = status
    return bytes(r)


def test_dualsense_usb_buttons_axes_battery():
    s = gp.parse_dualsense(_ds_usb(buttons0=0x20 | 0x02, buttons1=0x01 | 0x20, buttons2=0x01, lx=255, l2=128,
                                   status=0x15, touch=(1919, 0)))
    assert {"south", "right", "l1", "start", "home"} <= s.buttons
    assert s.lx > 0.99 and abs(s.ly) < 0.01
    assert round(s.lt * 100) == 50
    assert s.battery == 55 and s.charging
    assert s.touch == (1.0, 0.0)


def test_dualsense_hat_released_and_bt_full():
    s = gp.parse_dualsense(_ds_usb(buttons0=0x08))
    assert not s.buttons
    usb = _ds_usb(buttons0=0x80 | 0x08)
    bt = bytes([0x31, 0x00]) + usb[1:] + bytes(78 - 65)
    assert gp.parse_dualsense(bt).buttons == {"north"}


def test_dualsense_bt_simple_report():
    r = bytes([0x01, 0, 128, 128, 128, 0x10 | 0x08, 0x02, 0x00, 255, 0])
    s = gp.parse_dualsense(r)
    assert s.buttons == {"west", "r1"} and s.lx < -0.99 and s.lt == 1.0


def test_dualsense_output_usb_and_bt_crc():
    out = gp.DualSenseOutput(lightbar=(255, 10, 0), player_leds=2, mute_led=1,
                             right_trigger=gp.trigger_effect("weapon", 8, 3))
    usb = gp.dualsense_report(out, bluetooth=False)
    assert len(usb) == 48 and usb[0] == 0x02
    c = usb[1:]
    assert c[1] & 0x04 and c[1] & 0x10 and c[1] & 0x01 and c[0] & 0x04 and not c[0] & 0x08
    assert (c[44], c[45], c[46]) == (255, 10, 0)
    assert c[43] & 0x1F == 0x0A and c[10] == 0x25
    bt = gp.dualsense_report(out, bluetooth=True, seq=3)
    assert len(bt) == 78 and bt[0] == 0x31 and bt[1] == 0x30 and bt[2] == 0x10
    assert bt[3:50] == c
    assert gp.check_bt_crc(bt)
    assert int.from_bytes(bt[74:], "little") == zlib.crc32(b"\xa2" + bt[:74]) & 0xFFFFFFFF


def test_trigger_effects():
    assert gp.trigger_effect("game") is None
    assert gp.trigger_effect("off")[0] == 0x05
    r = gp.trigger_effect("resist", 8, 0)
    assert r[0] == 0x21 and int.from_bytes(r[1:3], "little") == 0x3FF
    assert int.from_bytes(r[3:7], "little") == int("111" * 10, 2)
    v = gp.trigger_effect("vibrate", 1, 9, 40)
    assert v[0] == 0x26 and int.from_bytes(v[1:3], "little") == 1 << 9 and v[9] == 40
    w = gp.trigger_effect("weapon", 5, 4)
    assert w[0] == 0x25 and int.from_bytes(w[1:3], "little") == (1 << 4) | (1 << 7) and w[3] == 4
    assert all(len(gp.trigger_effect(p)) == 11 for p in ("off", "resist", "weapon", "vibrate"))


def test_xinput_and_ds4_and_names():
    s = gp.parse_xinput(0x1000 | 0x0400 | 0x0001, 255, 0, 32767, -32768, 0, 0)
    assert {"south", "home", "up", "l2b"} <= s.buttons and s.lx == 1.0 and s.ly == 1.0
    ds4 = bytearray(64)
    ds4[0] = 0x01
    ds4[1:5] = bytes([128] * 4)
    ds4[5] = 0x40 | 0x08
    ds4[30] = 0x10 | 0x05
    st = gp.parse_ds4(bytes(ds4))
    assert st.buttons == {"east"} and st.charging
    assert gp.brand_name(0x3537, 0x1001, "Controller (XBOX 360 For Windows)") == "Controle GameSir"
    assert gp.brand_name(0x045E, 0x0B13) == "Controle Xbox Series X|S"
    assert gp.brand_name(0x054C, 0x0CE6) == "DualSense"
    assert gp.brand_name(0x2DC8, 0x3106, "8BitDo Ultimate") == "8BitDo Ultimate"


def test_service_output_from_settings():
    cfg = {"ps5:x": {"light": "color", "color": "#102030", "players": 3, "tl": {"preset": "resist", "strength": 4}}}
    svc = GamepadService(lambda pid: cfg.get(pid, {}))
    out = svc.output_for("ps5:x")
    assert out.lightbar == (0x10, 0x20, 0x30) and out.player_leds == 3
    assert out.left_trigger[0] == 0x21 and out.right_trigger is None and out.mute_led is None
    svc._sync["ps5:y"] = (1, 2, 3)
    assert svc.output_for("ps5:y").lightbar == (1, 2, 3)
    svc._pads["ps5:y"] = Pad("ps5:y", "DualSense", "ps5", "Bluetooth")
    devs = svc.light_devices()
    assert len(devs) == 1 and devs[0].kind == "dualsense" and devs[0].type_name == "Controle de jogo"
    from syntra_studio.color import RGB

    devs[0].set_frame({0: [RGB(9, 8, 7)]})
    assert svc._sync["ps5:y"] == (9, 8, 7)


def test_drift_correction():
    cal = gp.suggest_calibration([(0.08, -0.05), (0.09, -0.06), (0.07, -0.04)])
    assert abs(cal["cx"] - 0.08) < 1e-6 and abs(cal["cy"] + 0.05) < 1e-6 and 0.03 <= cal["inner"] < 0.1
    assert gp.correct_stick(0.08, -0.05, cal) == (0.0, 0.0)
    x, y = gp.correct_stick(1.0, 0.0, {"inner": 0.1, "outer": 0.9})
    assert x == 1.0 and y == 0.0
    x, _ = gp.correct_stick(0.5, 0.0, {"inner": 0.1, "outer": 0.9})
    assert abs(x - 0.5) < 1e-9
    assert gp.correct_trigger(0.05, 0.1) == 0 and gp.correct_trigger(1.0, 0.1) == 1.0
    st = gp.PadState(lx=0.06, ly=0.0, lt=0.04)
    out = gp.apply_drift(st, {"l": {"inner": 0.1}, "lt": 0.05})
    assert out.lx == 0 and out.lt == 0 and st.lx == 0.06
    assert gp.apply_drift(st, None) is st
    assert abs(gp.drift_amount([(0.03, 0.04)]) - 0.05) < 1e-9


def test_virtual_reports_and_instance_id():
    s = gp.PadState(buttons={"south", "up", "right", "l1", "home"}, lx=1.0, ly=-1.0, lt=0.5)
    b, lt, rt, lx, ly, rx, ry = gp.to_xusb(s)
    assert b == 0x1000 | 0x0001 | 0x0008 | 0x0100 | 0x0400 and lt == 128 and lx == 32767 and ly == 32767
    lx, ly, rx, ry, buttons, special, l2, r2 = gp.to_ds4(s)
    assert lx == 255 and ly == 0 and rx == 128 and buttons & 0xF == 1 and buttons & (1 << 5) and special == 1
    assert gp.to_ds4(gp.PadState())[4] & 0xF == 8
    path = "\\\\?\\hid#vid_054c&pid_0ce6&mi_03#7&1a2b3c&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
    assert gp.instance_id(path) == r"HID\VID_054C&PID_0CE6&MI_03\7&1A2B3C&0&0000"


def test_dualsense_motion_and_second_finger():
    r = bytearray(_ds_usb())
    d = memoryview(r)[1:]
    d[15:17] = int(164).to_bytes(2, "little", signed=True)      # 10 °/s no X
    d[21:27] = (0).to_bytes(2, "little") + int(8192).to_bytes(2, "little", signed=True) + (0).to_bytes(2, "little")
    d[36] = 0x02  # segundo dedo encostado em (0, 0)
    s = gp.parse_dualsense(bytes(r))
    assert s.gyro == (10.0, 0.0, 0.0)
    assert s.accel == (0.0, 1.0, 0.0)
    assert gp.tilt(s.accel) == (0.0, 0.0)
    assert s.touch2 == (0.0, 0.0)


def test_output_audio_and_mic():
    o = gp.DualSenseOutput(speaker_volume=100, headphone_volume=100, mic_volume=100, mic_mute=True,
                           audio_path="speaker")
    r = gp.dualsense_report(o, bluetooth=False)
    c = r[1:]
    assert c[0] & 0xF0 == 0xF0
    assert (c[4], c[5], c[6], c[7]) == (0x7F, 0x64, 0x40, 0x30)
    assert c[1] & 0x03 == 0x03 and c[9] == 0x10 and c[8] == 1  # mudo acende o LED
    off = gp.dualsense_report(gp.DualSenseOutput(speaker_volume=0, mic_mute=False), bluetooth=False)[1:]
    assert off[5] == 0 and off[9] == 0 and off[8] == 0


def test_edge_remap_and_game_profiles():
    st = gp.PadState(buttons={"paddle_l", "fn_r"})
    remap = {"paddle_l": "pad:south", "fn_r": "key:F", "paddle_r": "pad:east"}
    add, keys = gp.remap_actions(st, remap)
    assert add == {"south"} and keys == {ord("F")}
    assert "south" in gp.apply_remap(st, remap).buttons and "south" not in st.buttons
    cfg = {"light": "sync", "tl": {"preset": "off"}, "drift": {"on": True},
           "games": {"cs2": {"light": "color", "color": "#FF0000", "tl": {"preset": "weapon"}}}}
    assert gp.game_profile(cfg, {"cs2", "x"}) == "cs2"
    assert gp.game_profile(cfg, set()) == ""
    eff = gp.effective_cfg(cfg, "cs2")
    assert eff["light"] == "color" and eff["tl"]["preset"] == "weapon" and eff["drift"]["on"]
    assert gp.effective_cfg(cfg, "")["light"] == "sync"


def test_service_uses_game_profile():
    cfg = {"light": "off", "games": {"cs2": {"light": "color", "color": "#00FF00"}}}
    svc = GamepadService(lambda _id: cfg)
    assert svc.output_for("ps5:a").lightbar == (0, 0, 0)
    svc._running = {"cs2"}
    assert svc.output_for("ps5:a").lightbar == (0, 255, 0)


def test_haptic_dsp():
    from array import array

    from syntra_studio import pad_audio as pa

    state = [0.0] * 4
    block = array("f", [1.0, -1.0] * 4800)  # graves constantes
    hl, hr, mono = pa.haptic_block(block, state, gain=1.0)
    assert len(hl) == len(hr) == len(mono) == 4800
    assert hl[-1] > 0.9 and hr[-1] < -0.9 and abs(mono[0]) < 1e-6
    for kind in pa.PATTERNS:
        a, b = pa.pattern(kind)
        assert len(a) == len(b) > 1000 and max(map(abs, a + b)) <= 1.5
    out = pa.interleave(4, 3, {2: [0.5, 0.5, 0.5], 3: [-0.5]})
    assert list(out) == [0, 0, 0.5, -0.5, 0, 0, 0.5, 0, 0, 0, 0.5, 0]


def test_virtual_slot_never_steals_the_real_pad_and_loop_guard():
    import time as _t

    class FakeX:
        available = True

        def __init__(self):
            self.slots = {0: (0, 0, 0, 0, 0, 0, 0)}

        def state(self, slot):
            v = self.slots.get(slot)
            if v is None:
                return None
            from types import SimpleNamespace
            return SimpleNamespace(wButtons=v[0], bLeftTrigger=v[1], bRightTrigger=v[2], sThumbLX=v[3],
                                   sThumbLY=v[4], sThumbRX=v[5], sThumbRY=v[6])

        def battery(self, slot):
            return None

    class FakeTarget:
        def __init__(self, pad_id):
            self.pad_id, self.slot, self.reported, self.created = pad_id, None, 0, _t.monotonic()

    class FakeV:
        def __init__(self):
            self.t = {}

        def update(self, pad_id, state, hide):
            self.t.setdefault(pad_id, FakeTarget(pad_id))
            xs.slots[1] = (0, 0, 0, 0, 0, 0, 0)  # o virtual aparece no slot 1 (mas o driver disse 0)

        def active(self, pad_id):
            return pad_id in self.t

        def remove(self, pad_id):
            self.t.pop(pad_id, None)
            xs.slots.pop(1, None)

        def slots(self):
            return {t.slot for t in self.t.values() if t.slot is not None}

        def pending(self):
            return [t for t in self.t.values() if t.slot is None]

        def assign(self, t, slot):
            t.slot = slot

        def created_at(self, pad_id):
            return self.t[pad_id].created if pad_id in self.t else None

        def count(self):
            return len(self.t)

    cfg = {"drift": {"on": True}}
    svc = GamepadService(lambda _id: cfg)
    xs = FakeX()
    svc.xinput = xs
    svc.vpads = FakeV()
    import sys
    plat = sys.platform
    sys.platform = "win32"
    try:
        for _ in range(4):
            svc._scan_xinput(full=True)
    finally:
        sys.platform = plat
    assert [p.id for p in svc.pads()] == ["xbox:0"]  # o real continua; o virtual (slot 1) não vira controle
    assert svc.vpads.slots() == {1}
    assert svc.vpads.active("xbox:0")
    # trava: o real cai duas vezes logo após criar o virtual -> pausa o virtual
    svc._lost("xbox:0")
    svc._pads["xbox:0"] = Pad("xbox:0", "X", "xbox", "XInput")
    svc.vpads.t["xbox:0"] = FakeTarget("xbox:0")
    svc._lost("xbox:0")
    assert "xbox:0" in svc._drift_blocked


def test_xinput_battery_level_only_counts_for_a_known_battery():
    assert [gp.xinput_battery(k, 0) for k in (0, 1, 2, 3, 255)] == [None, None, 5, 5, None]
    assert [gp.xinput_battery(255, n) for n in (1, 2, 3)] == [30, 65, 100]
    assert [gp.xinput_battery(3, n) for n in (0, 1, 2, 3)] == [5, 30, 65, 100]


def test_probe_journal_logs_only_changes_and_stops_at_the_limit():
    from syntra_studio.gamesir_link import Journal

    j = Journal(limit=3)
    assert j.note("a", b"\x01", 0.0)
    assert not j.note("a", b"\x01", 1.0)          # igual ao anterior
    assert not j.note("a", b"\x02", 0.1)          # cedo demais
    assert j.note("a", b"\x02", 1.0) and j.note("b", b"\x02", 1.0)
    assert not j.note("a", b"\x03", 9.0)          # acabou o limite


def test_vibe_mixer_follows_pressure_and_fires_effects_on_press():
    from syntra_studio.pad_vibe import VibeMixer

    mixer = VibeMixer(GamepadService.PATTERNS)
    assert mixer.mix({}, {"south"}, 1.0, 1.0, 0.0) == (0.0, 0.0, 0.0, 0.0)          # nada marcado, nada vibra
    assert mixer.mix({"triggers": True}, set(), .01, .2, 0.0) == (0.0, 0.0, .01, .2)
    assert mixer.mix({"sides": True}, set(), .3, .0, 0.0) == (0.0, .3, 0.0, 0.0)    # LT vibra o lado direito
    assert mixer.mix({"sides": True}, set(), .0, .4, 0.0) == (.4, 0.0, 0.0, 0.0)    # RT vibra o esquerdo

    cfg = {"fx": {"pulse": {"on": True, "button": "east"}}}
    assert mixer.mix(cfg, set(), 0, 0, 1.0)[:2] == (0.0, 0.0)
    assert mixer.mix(cfg, {"east"}, 0, 0, 1.0)[:2] == (1.0, 1.0)                    # apertou o B
    assert mixer.mix(cfg, set(), 0, 0, 1.25)[:2] == (0, 0)                          # intervalo do pulso
    assert mixer.mix(cfg, set(), 0, 0, 1.40)[:2] == (1.0, 1.0)
    assert mixer.mix(cfg, set(), 0, 0, 9.0)[:2] == (0.0, 0.0)                       # acabou
    assert mixer.mix(cfg, {"south"}, 0, 0, 10.0)[:2] == (0.0, 0.0)                  # outro botão não dispara


def test_service_writes_the_marked_vibration_only_when_it_changes(monkeypatch):
    calls, triggers = [], []
    cfg = {"vibe": {"sides": True}}
    service = GamepadService(lambda _id: cfg)
    service.xinput = type("X", (), {"vibrate": lambda self, *a: calls.append(a)})()
    service._triggers = type("T", (), {"set": lambda self, *a: triggers.append(a) or 1})()
    pad = Pad("xbox:0", "GameSir-G7 Pro", "xbox", "XInput")
    service._triggers.gamepads = lambda: 1
    service._xslots = {0: "xbox:0"}
    pad.state = gp.PadState(lt=.5)
    service._vibe(pad, 0)
    service._vibe(pad, 0)
    assert calls == [(0, 0.0, .5)] and not triggers
    cfg["vibe"] = {"triggers": True}
    service._vibe(pad, 0)
    assert triggers == [(0.0, 0.0, .5, 0.0)] and calls[-1] == (0, 0.0, 0.0)          # os lados desligam pelo XInput
    cfg["vibe"] = {}
    service._vibe(pad, 0)                                                           # desmarcou: para os motores
    assert triggers[-1] == (0.0, 0.0, 0.0, 0.0)
    cfg["vibe"] = {"sides": True, "triggers": True}
    service._vibe(pad, 0)
    service._stop_vibration()                                                       # fechou o app
    assert calls[-1] == (0, 0, 0) and triggers[-1] == (0.0, 0.0, 0.0, 0.0)


def test_trigger_rumble_is_harmless_without_a_controller():
    from syntra_studio.trigger_rumble import TriggerRumble

    found = []                                             # no Windows do CI chama a API de verdade, sem controle;
    worker = threading.Thread(target=lambda: found.append(TriggerRumble().set(0.0, 0.0, 0.0, 0.0)))   # thread à parte:
    worker.start()                                         # o COM não pode mudar a thread do Qt
    worker.join(10)
    assert found == [0]


def test_gamesir_vendor_frames_give_paddles_and_battery():
    from syntra_studio import gamesir_link as gs

    body = bytearray(60)
    body[0], body[28], body[29], body[53], body[54] = 0xE0, 1, 96, 0x02 | 0x08 | 0x20, 0x02
    found = gs.parse_vendor(bytes(body))
    assert found.buttons == {"share", "l4", "m", "r5"} and found.battery == 96 and found.charging
    body[29] = 0
    assert gs.parse_vendor(bytes(body)).battery is None                      # sem valor não vira 0%
    assert gs.parse_vendor(b"\x0a" + bytes(59)) is None and gs.parse_vendor(b"\xe0") is None

    report = bytearray(64)
    report[0], report[35], report[36], report[60], report[61] = 0x12, 0, 87, 0x10, 0x01
    assert gs.parse_hid(bytes(report)) is None                              # quadro vazio (bytes 1-4 zerados)
    report[1], report[63] = 0x80, 0xFF                                      # 63 é gatilho fora dos 8K
    found = gs.parse_hid(bytes(report), pid=0x6701)
    assert found.buttons == {"r4", "l5"} and found.battery == 87 and not found.charging
    report[63] = 0x02
    assert gs.parse_hid(bytes(report), pid=0x10C8).buttons == {"r4", "r5"}
    assert gs.parse_hid(b"\x01" + bytes(63)) is None

    message = gs.gip_message(7, gs.GIP_VENDOR_OUT, 3, b"\xf2\x00")
    assert len(message) == 22 and message[8] == 0x0F and message[10] == 3 and message[12] == 2
    assert gs.parse_gip(message) == (7, 0x0F, b"\xf2\x00") and gs.parse_gip(b"123") is None


def test_gamesir_reading_joins_the_xinput_state():
    from syntra_studio import gamesir_link as gs

    service = GamepadService(lambda _id: {})
    pad = Pad("xbox:0", "GameSir-G7 Pro", "xbox", "XInput")
    service.gamesir.reading = gs.Reading(frozenset({"l4"}), 93, False, time.monotonic())
    state = gp.PadState(buttons={"south"})
    service._gamesir(pad, state)
    assert state.buttons == {"south", "l4"} and state.battery == 93
    service.gamesir.reading = gs.Reading(frozenset({"l4"}), 93, False, time.monotonic() - 5)
    state = gp.PadState()
    service._gamesir(pad, state)
    assert not state.buttons and state.battery == 93                         # botão velho cai, bateria fica
    other = gp.PadState()
    service._gamesir(Pad("xbox:1", "Controle Xbox", "xbox", "XInput"), other)
    assert other.battery is None


def test_copy_diagnostics_button_really_copies():
    """O botão dava erro (faltava o import) e nada ia para a área de transferência."""
    from types import SimpleNamespace

    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication
    from syntra_studio.gui.gamepad_page import GamepadPage

    qapp = QApplication.instance() or QApplication([])
    toasts = []
    page = SimpleNamespace(_diag_text=lambda: "Diagnóstico GameSir", win=SimpleNamespace(toast=lambda *a: toasts.append(a)))
    GamepadPage._copy_diag(page)
    assert QGuiApplication.clipboard().text() == "Diagnóstico GameSir" and toasts


def test_gamesir_diagnostics_separate_collections_and_report_ids():
    from syntra_studio.gamesir_link import GamesirLink

    link = GamesirLink()
    for report, page in ((b"\x00\xf8\x7e", "0001"), (b"\x00\x10\x20", "0001"), (b"\x02\x01\x00", "FFF0"),
                         (b"\x02\x02\x00", "FFF0")):
        link._count(report, page)
    text = link.status()
    assert "0001 id 00 ×2: 00 10 20" in text and "FFF0 id 02 ×2: 02 01 | 02 02" in text


def test_gamesir_native_hid_mode_streams_the_battery_in_report_10():
    from syntra_studio.gamesir_link import parse_hid

    r = bytearray(64)
    r[0], r[3], r[4], r[32], r[33], r[57] = 0x10, 0x3C, 0xE0, 1, 87, 0x08
    found = parse_hid(bytes(r), 1.0, 0x1022)
    assert (found.battery, found.charging, found.buttons) == (87, True, {"l4"})
    r[4] = 0x05                                            # resposta de configuração: não é o quadro de entrada
    assert parse_hid(bytes(r), 1.0, 0x1022) is None
