"""Ligar, falhar ao ligar e desligar o modo ao vivo pela página do teclado."""
from syntra_studio.devices import ucal_live
from tests.test_ucal_live import Channel
from tests.test_ucal_sync_window import _no_usb_listing, _open, _wait, keyboard, qapp  # noqa: F401


def test_toggle_live(keyboard, monkeypatch):  # noqa: F811
    qapp, win, kb, io = keyboard
    before = win.manager.settings(kb).mode

    def refuse():
        raise OSError("sem canal")

    monkeypatch.setattr(ucal_live, "open_channel", refuse)
    page = _open(qapp, win, kb)
    page.ucal.live_switch.click()
    qapp.processEvents()
    assert not kb.live and not win.manager.config.ucal_live and not page.ucal.live_switch.isChecked()
    assert win.manager.settings(kb).mode == before

    channel = Channel()
    monkeypatch.setattr(ucal_live, "open_channel", lambda: channel)
    page.ucal.live_switch.click()
    assert _wait(qapp, lambda: kb.id in win.manager.engine._jobs)
    for _ in range(4):                                     # no teste o motor não tem thread: um quadro por vez
        win.manager.engine.tick()
    assert kb.live and len(channel.frames) > 3             # até cor parada é reenviada
    assert win.device_page.ucal.state_pill.text() == "Ao vivo"
    assert not win.device_page.ucal.save_button.isEnabled() and not win.device_page.ucal.calibration_box.isEnabled()
    assert io.sent == []                                   # nada vai para a memória

    win.device_page.ucal.live_switch.click()
    assert _wait(qapp, lambda: not kb.live and channel.closed and win.device_page.ucal.state_pill.text() != "Ao vivo")
    assert not win.manager.config.ucal_live and io.sent == []
