"""Botões extras do GameSir ensinados pelo que cada um manda ao Windows."""
import time

from syntra_studio import gamepad as gp
from syntra_studio import pad_learn as pl
from syntra_studio.gamepads import GamepadService, Pad
from syntra_studio.gamesir_link import GamesirLink


def test_media_reports_from_the_users_log():
    assert pl.media_codes(bytes.fromhex("02b600b500")) == {"midia:00b6", "midia:00b5"}
    assert not pl.media_codes(bytes.fromhex("0200000000")) and not pl.media_codes(b"")


def test_learner_takes_the_first_new_signal_and_gives_up():
    lesson = pl.Learner("l4", frozenset({"pad:south"}), 0.0)
    assert lesson.feed(frozenset({"pad:south"}), .1) is None                 # já estava apertado
    assert lesson.feed(frozenset({"pad:south", "midia:00b5"}), .2) == "midia:00b5"
    lesson = pl.Learner("l4", frozenset({"pad:south"}), 0.0)
    assert lesson.feed(frozenset(), .1) is None
    assert lesson.feed(frozenset({"pad:south"}), .2) == "pad:south"          # soltou e apertou de novo
    assert pl.Learner("l4", frozenset(), 0.0).feed(frozenset(), pl.WAIT) == pl.NOTHING


def test_only_distinct_signals_light_a_button():
    learned = {"l4": "midia:00b5", "r4": "midia:00b6", "l5": "midia:00b6", "m": "pad:south", "share": pl.NOTHING}
    down = frozenset({"midia:00b5", "midia:00b6", "pad:south"})
    assert pl.pressed(learned, down) == {"l4"}


def test_taught_button_lights_with_the_vendor_channel_silent():
    service = GamepadService(lambda _id: {"extras": {"l4": "midia:00b5", "r5": "tecla:1e"}})
    pad = Pad("xbox:0", "GameSir-G7 Pro", "xbox", "XInput")
    now = time.monotonic()
    service.gamesir._media(bytes.fromhex("02b5000000"), now)
    service.gamesir.hold("tecla:1e", True, now)
    state = gp.PadState(buttons={"south"})
    service._gamesir(pad, state)
    assert state.buttons == {"south", "l4", "r5"} and state.battery is None
    service.gamesir._media(bytes.fromhex("0200000000"), now - 1)
    service.gamesir.hold("tecla:1e", False, now - 1)
    state = gp.PadState()
    service._gamesir(pad, state)
    assert not state.buttons


def test_paddles_come_recognized_by_the_track_keys():
    assert pl.pressed(pl.with_paddles(None), frozenset({"midia:00b6"})) == {"l4"}
    assert pl.pressed(pl.with_paddles({"l4": pl.NOTHING}), frozenset({"midia:00b5"})) == {"r4"}
    assert pl.with_paddles({"l4": "midia:00b5"}) == {"l4": "midia:00b5", "r4": "midia:00b6"}   # lados trocados
    assert pl.with_paddles({"m": "midia:00b5", "share": "midia:00b6"}).keys() == {"m", "share"}


def test_quick_tap_is_kept_for_an_instant():
    link = GamesirLink()
    link._media(bytes.fromhex("02cd000000"), 1.0)
    link._media(bytes.fromhex("0200000000"), 1.01)
    assert link.signals(1.1) == {"midia:00cd"} and not link.signals(1.3)


def test_page_teaches_in_sequence_and_saves(tmp_path):
    from PySide6.QtWidgets import QApplication

    from syntra_studio.config import Config
    from syntra_studio.devices.openrgb_fake import FakeBackend
    from syntra_studio.gui import app as gui
    from syntra_studio.gui.gamepad_page import GamepadPage
    from syntra_studio.manager import Manager

    QApplication.instance() or QApplication([])
    win = gui.MainWindow(Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=FakeBackend()))
    win.tray = None
    pad = Pad("xbox:0", "GameSir-G7 Pro", "xbox", "XInput")
    win.gamepads._pads["xbox:0"] = pad
    page = GamepadPage(win, "xbox:0")
    page._learn(["l4", "m"])
    now = time.monotonic()
    page.link.hold("midia:00b5", True, now)
    page._learn_tick(now)
    assert page._cfg()["extras"] == {"l4": "midia:00b5"} and page._learner.target == "m"
    page._learn_tick(now + 60)
    assert page._cfg()["extras"]["m"] == pl.NOTHING and page._learner is None
    assert "próxima faixa" in page.learn_rows["l4"][0].text() and "L4=midia:00b5" in page._diag_text()
    page._set(extras=None)
    page._show_learned()
    assert "faixa anterior" in page.learn_rows["l4"][0].text() and "sozinho" in page.learn_rows["l4"][0].text()
    assert "ainda não" in page.learn_rows["m"][0].text()
    page.link._signals = {}
    page.deleteLater()
