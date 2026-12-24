import time

from syntra_studio.gui import app


def test_exit_guard_forces_exit_only_when_shutdown_hangs(monkeypatch):
    codes = []
    monkeypatch.setattr(app.os, "_exit", codes.append)
    monkeypatch.setattr(app.logging, "shutdown", lambda: None)

    app._exit_guard(0.05).cancel()  # desligou a tempo
    time.sleep(0.15)
    assert codes == []

    guard = app._exit_guard(0.05)  # travou
    guard.join(2)
    assert codes == [0]
