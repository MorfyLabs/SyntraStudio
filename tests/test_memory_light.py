"""Luz gravada na memória do aparelho (RAM, placa-mãe) e o que mudou em "Todos", contagem e RGB ON GAME."""
from syntra_studio import memory_light
from syntra_studio.color import RGB
from syntra_studio.config import Config
from syntra_studio.devices import openrgb as o, ucal_live
from syntra_studio.devices.openrgb_fake import FakeBackend, mode
from syntra_studio.games import GameState, Scene
from syntra_studio.gui import dialogs, memory_box, mobile_panels
from syntra_studio.manager import Manager
from tests.test_ucal_live import Channel
from tests.test_ucal_sync_window import _no_usb_listing, _open, _wait, keyboard, qapp  # noqa: F401

DIRECT = lambda: mode("Direct", o.FLAG_HAS_PER_LED_COLOR, color_mode=o.COLORS_PER_LED)   # noqa: E731


def stick(i):
    auto = o.FLAG_AUTOMATIC_SAVE
    return o.ORGBController(
        i, 1, "Corsair Dominator Platinum", "Corsair", "DRAM", "", "", f"I2C: 0x5{i}", 0,
        [DIRECT(), mode("Custom", o.FLAG_HAS_PER_LED_COLOR | auto, color_mode=o.COLORS_PER_LED),
         mode("Rainbow", o.FLAG_HAS_SPEED | auto)],
        [o.ORGBZone("RAM", o.ZONE_LINEAR, 3, 3, 3)], ["LED"] * 3, [RGB(0, 0, 0)] * 3)


def board(i):
    save = o.FLAG_MANUAL_SAVE | o.FLAG_HAS_BRIGHTNESS
    return o.ORGBController(
        i, 0, "Z390 AORUS ELITE", "Gigabyte", "", "", "B1", "HID: x", 0,
        [DIRECT(), mode("Static", save | o.FLAG_HAS_MODE_SPECIFIC_COLOR, 1, o.COLORS_MODE_SPECIFIC),
         mode("Color Cycle", save | o.FLAG_HAS_SPEED), mode("Temporary", o.FLAG_HAS_SPEED)],
        [o.ORGBZone("LED", o.ZONE_LINEAR, 2, 2, 2)], ["LED"] * 2, [RGB(0, 0, 0)] * 2)


def setup():
    b = FakeBackend(controllers_data=[stick(0), stick(1), board(2)])
    m = Manager(Config(), openrgb_backend=b)
    devices = m.scan()
    return b, m, next(d for d in devices if d.kind == "ram"), next(d for d in devices if "Z390" in d.name)


def test_ram_stores_own_color_of_each_stick_then_returns_to_live():
    b, m, ram, _mb = setup()
    s = m.settings(ram)
    s.mode, s.colors, s.brightness = "sw:static", ["#ff0000"], 0.5
    s.zones = {"1": {"mode": "sw:static", "colors": ["#0000ff"]}}
    b.received.clear()
    m.store_memory(ram, memory_light.suggest(ram.memory_effects(), s.mode))
    assert [(r.cmd, r.index) for r in b.received[:6]] == [
        ("mode", 0), ("leds", 0), ("save", 0), ("mode", 1), ("leds", 1), ("save", 1)]
    leds = [r.args[0] for r in b.calls("leds")]
    assert leds[0] == [RGB(255, 0, 0).scaled(0.5)] * 3 and leds[1] == [RGB(0, 0, 255).scaled(0.5)] * 3
    saved = len(b.calls("save"))
    m.engine.tick()                                        # volta ao modo direto, sem gravar outra vez
    assert len(b.calls("custom")) == 2 and len(b.calls("save")) == saved


def test_board_saves_only_modes_with_the_flag():
    b, m, _ram, mb = setup()
    assert [e.name for e in mb.memory_effects()] == ["Static", "Color Cycle"]
    s = m.settings(mb)
    s.colors, s.brightness = ["#00ff00"], 0.4
    b.received.clear()
    m.store_memory(mb, "mode1")
    sent = b.calls("mode")[0].args[1]
    assert (sent.name, sent.colors, sent.brightness) == ("Static", [RGB(0, 255, 0)], 40)
    assert [r.cmd for r in b.received[:2]] == ["mode", "save"]
    m.store_memory(mb, "off")
    assert b.calls("mode")[-1].args[1].colors == [RGB(0, 0, 0)]
    try:
        m.store_memory(mb, "mode3")
    except RuntimeError:
        pass
    else:
        raise AssertionError("gravou um modo que o aparelho não guarda")
    assert mb.id in m.engine._jobs                         # mesmo com erro, a luz ao vivo volta


def test_commander_modes_are_only_for_saving():
    save = o.FLAG_MANUAL_SAVE
    xt = o.ORGBController(
        0, 3, "Corsair Commander Core XT", "Corsair", "", "", "", "HID: y", 0,
        [DIRECT(), mode("Static", save | o.FLAG_HAS_MODE_SPECIFIC_COLOR, 1, o.COLORS_MODE_SPECIFIC),
         mode("Rainbow Wave", save | o.FLAG_HAS_SPEED), mode("Random Color Pulse", save | o.FLAG_HAS_SPEED)],
        [o.ORGBZone(f"P{i}", o.ZONE_LINEAR, 0, 34, 16) for i in range(7)], ["LED"] * 112, [RGB(0, 0, 0)] * 112)
    b = FakeBackend(controllers_data=[xt])
    m = Manager(Config(), openrgb_backend=b)
    d = m.scan()[0]
    assert d.hardware_effects() == []
    assert [n for _k, n in memory_light.options(d.memory_effects())] == [
        "Cor fixa", "Onda arco-íris", "Respiração (cores sorteadas)", "Apagado"]
    assert memory_light.suggest(d.memory_effects(), "sw:breathing") == "mode3"
    m.settings(d).colors = ["#102030"]
    b.received.clear()
    m.store_memory(d, "mode1")
    assert [r.cmd for r in b.received[:2]] == ["mode", "save"]
    assert b.calls("mode")[0].args[1].colors == [RGB(0x10, 0x20, 0x30)]


def test_suggestions_follow_the_current_effect():
    _b, _m, ram, mb = setup()
    names = dict(memory_light.options(ram.memory_effects()))
    pick = lambda d, mode: memory_light.suggest(d.memory_effects(), mode)     # noqa: E731
    assert names[pick(ram, "sw:rainbow")] == "Arco-íris" and names[pick(ram, "sw:off")] == "Apagado"
    assert names[pick(ram, "sw:breathing")] == "Cor fixa" and pick(ram, "hw:mode2") == "mode2"
    assert pick(mb, "sw:spectrum") == "mode2"


def test_box_asks_before_writing(keyboard, monkeypatch):  # noqa: F811
    qapp, win, _kb, _io = keyboard
    b, m, ram, mb = setup()
    win.manager.devices += [ram, mb]
    win.devices = list(win.manager.devices)
    b.received.clear()
    win.go(f"dev:{mb.id}")
    box = win.device_page.memory
    monkeypatch.setattr(dialogs, "ask", lambda *a, **k: False)
    box.save.click()
    assert not b.calls("save")
    monkeypatch.setattr(dialogs, "ask", lambda *a, **k: True)
    box.save.click()
    assert _wait(qapp, lambda: bool(b.calls("save")) and box.save.isEnabled())
    fields = [f for s in mobile_panels.build(win, mb.id) if s["title"] == "Luz ao ligar o PC" for f in s["fields"]]
    assert [f["label"] for f in fields] == ["Gravar: Cor fixa", "Gravar: Ciclo de cores", "Gravar: Apagado"]
    assert all(f["confirm"] for f in fields)


def test_board_without_memory_says_so(keyboard):  # noqa: F811
    _qapp, win, kb, _io = keyboard

    class Board:
        name, id, type_name = "MSI", "msi", "Placa-mãe"

        def memory_effects(self):
            return []

    assert memory_box.available(Board()) and memory_box.MemoryBox(win, Board()).save is None
    assert not memory_box.available(kb)


def _row_switch(win):
    from syntra_studio.gui.widgets import ToggleSwitch
    page = win.all_page
    return [page.rows.itemAt(i).widget().findChild(ToggleSwitch) for i in range(page.rows.count())]


def test_keyboard_joins_all_by_turning_live_on(keyboard, monkeypatch):  # noqa: F811
    qapp, win, kb, io = keyboard

    def refuse():
        raise OSError("sem canal")

    monkeypatch.setattr(ucal_live, "open_channel", refuse)
    win.all_page.rebuild()
    index = win.devices.index(kb)
    sw = _row_switch(win)[index]
    assert sw.isEnabled() and not sw.isChecked()
    sw.click()
    for _ in range(3):
        qapp.processEvents()
    assert not _row_switch(win)[index].isChecked() and not win.manager.config.ucal_live

    monkeypatch.setattr(ucal_live, "open_channel", Channel)
    win.manager.config.global_settings.mode = "sw:rainbow"
    _row_switch(win)[index].click()
    assert _wait(qapp, lambda: kb.id in win.manager.engine._jobs)
    assert kb.live and win.manager.config.ucal_live and kb in win.included_devices()
    assert win.manager.settings(kb).mode == "sw:rainbow"
    win.all_page.tick()                                    # percebe que o teclado passou a ser ao vivo
    assert _row_switch(win)[index].isChecked()
    assert io.sent == []


def test_rgb_on_game_turns_keyboard_live_and_paints_it(keyboard, monkeypatch):  # noqa: F811
    qapp, win, kb, io = keyboard
    channel = Channel()
    monkeypatch.setattr(ucal_live, "open_channel", lambda: channel)
    win.games_page._master(True)
    assert _wait(qapp, lambda: kb.id in win.manager.engine._jobs)
    seen = []
    monkeypatch.setattr(kb, "set_frame", seen.append)
    scene = Scene(GameState(game="cs2", at=0.0, team="CT"), keys={"w", "space"}, key_color=RGB(1, 2, 3))

    class Game:
        def scene(self):
            return scene

    monkeypatch.setattr(win.manager.engine, "game", Game())
    win.manager.engine.tick()
    zone = kb.zones[0]
    painted = {zone.keys[i] for i, c in enumerate(seen[-1][0]) if c == RGB(1, 2, 3)}
    assert painted == {"W", "Space"} and io.sent == []


def test_status_counts_everything_on_home(keyboard, monkeypatch):  # noqa: F811
    from syntra_studio.inventory import Peripheral
    _qapp, win, _kb, _io = keyboard
    before = win.device_counts()[0]
    win.peripherals = [Peripheral("mouse", "Redragon M686", "25A7:FA35"), Peripheral("headset", "JBL Quantum 610", "0ECB:205C")]
    assert win.device_counts()[0] == before + 2
    monkeypatch.setattr(type(win.manager), "openrgb_status", "ok")
    assert win.openrgb_state()[1] == f"{before + 2} aparelhos, {len(win.devices)} com luz pelo Syntra"
