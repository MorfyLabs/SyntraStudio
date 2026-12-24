"""Ajustes comuns aos testes."""
import gc
import sys

import pytest


@pytest.fixture(autouse=True)
def _no_powershell_inventory(monkeypatch):
    """A janela lê mouse/fone pelo PowerShell em segundo plano: nos testes não chama o Windows de verdade."""
    from syntra_studio import inventory

    monkeypatch.setattr(inventory, "query", lambda: inventory.Inventory())


@pytest.fixture(autouse=True)
def _no_real_keyboard_io(monkeypatch):
    """Teste nenhum registra atalho global, aperta tecla, clica ou muda a Tecla de Aderência de verdade (no CI do
    Windows isso aconteceria na área de trabalho): os testes que precisam usam objetos falsos."""
    from syntra_studio import hotkeys, keyboard_service, keyboard_win

    def boom(*_a, **_k):
        raise AssertionError("o teste tentou enviar teclas/cliques reais")

    monkeypatch.setattr(keyboard_service, "default_backend", lambda: hotkeys.NullHotkeys())
    for name in ("key", "unicode", "click", "set_sticky_flags"):
        monkeypatch.setattr(keyboard_win.Sender, name, boom)


@pytest.fixture(autouse=True)
def _discard_windows():
    """Destrói as janelas principais ao fim de cada teste.

    Fechar não basta: cada janela nova reaplica o estilo em todas as que ainda existem, e a suíte
    inteira passava de 4 horas.

    Como no app (``gui/main_gc.py``), o coletor de lixo não roda sozinho: numa thread do teste ele
    destruiria sobras de janela fora da thread da interface, e o Windows caía no temporizador delas.
    """
    gc.disable()
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    window = False
    for widget in app.topLevelWidgets():
        if type(widget).__name__ == "MainWindow":
            window = True
            widget.deleteLater()
    for child in app.children():
        if type(child).__name__ == "SmoothButtons":  # filtro de eventos que cada janela instala
            app.removeEventFilter(child)
            child.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    if window:
        gc.collect()


@pytest.fixture(autouse=True)
def _no_real_pointer_settings(monkeypatch):
    """Nenhum teste muda a velocidade do ponteiro, a rolagem ou o duplo clique do Windows de verdade."""
    from syntra_studio import winmouse

    class Harmless:
        def spi(self, *_a, **_k):
            return True

        def get_double_click(self):
            return 500

        def set_double_click(self, _ms):
            return True

    monkeypatch.setattr(winmouse, "_User32", Harmless)
