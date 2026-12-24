"""O coletor de lixo só pode destruir peças de tela na thread da interface."""
import gc
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from syntra_studio.gui.gc_guard import YOUNG, InterfaceGC, due  # noqa: E402


def _discarded(gone):
    w = QWidget()
    w.timer = QTimer(w, interval=5)
    w.timer.start()
    w.me = w                                       # ciclo: só o coletor solta
    w.destroyed.connect(lambda: gone.append(threading.current_thread().name))


def test_background_threads_never_destroy_widgets():
    _app = QApplication.instance() or QApplication([])
    before, ran = gc.isenabled(), []
    note = lambda phase, info: ran.append(threading.current_thread().name)     # noqa: E731
    gc.enable()
    keeper = InterfaceGC(None)
    gc.callbacks.append(note)
    try:
        assert not gc.isenabled()
        gone: list = []
        _discarded(gone)
        t = threading.Thread(target=lambda: [[] for _ in range(50000)], name="fundo")
        t.start(), t.join()
        assert not ran and not gone
        keep = [[] for _ in range(5000)]
        assert len(keep) >= YOUNG and due() is not None
        keeper.collect()
        assert set(ran) == {"MainThread"}
        gc.collect()
        assert gone == ["MainThread"] and keep
        assert due() is None                       # sem lixo novo, não trabalha à toa
    finally:
        gc.callbacks.remove(note)
        keeper._timer.stop()
        gc.enable()
        if not before:
            gc.disable()
