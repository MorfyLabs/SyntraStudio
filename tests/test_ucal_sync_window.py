"""Janela real com um Ucal Pro simulado: a página mostra o que o teclado tem e o estado de sincronização."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QEventLoop  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from syntra_studio.config import Config  # noqa: E402
from syntra_studio.devices import ucal  # noqa: E402
from syntra_studio.devices.openrgb_fake import FakeBackend  # noqa: E402
from syntra_studio.manager import Manager  # noqa: E402
from tests.test_ucal import VENDOR_PALETTE, _native_io, _set_effect  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


def _wait(qapp, cond, ms=4000):
    t0 = time.monotonic()
    while time.monotonic() - t0 < ms / 1000:
        qapp.processEvents(QEventLoop.AllEvents, 20)
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def _no_usb_listing(monkeypatch):
    """Sem enumeração HID real: no Windows de verdade ``locate`` não acharia o teclado simulado."""
    def unavailable():
        raise OSError("lista de dispositivos HID indisponível neste sistema")
    monkeypatch.setattr(ucal, "locate", unavailable)


@pytest.fixture
def keyboard(qapp, tmp_path, monkeypatch):
    """Janela com o Ucal simulado: cada busca cria um objeto novo sobre o mesmo teclado (como o detect real)."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(ucal, "config_dir", lambda: tmp_path)
    io = _native_io(marker=False)
    _set_effect(io, 6, 3, 2, 7)

    def fake_detect(mapping):
        device = ucal.UcalProDevice(io, mapping)
        device.signature, device.macro_supported = ucal.UCAL_PRO_SIGNATURE, True
        return device

    monkeypatch.setattr(ucal, "detect", fake_detect)
    monkeypatch.setattr(ucal.UcalProDevice, "read_all_keymaps", lambda self: [bytes(504)] * 3)  # painel de macros
    from syntra_studio.gui import app as gui

    m = Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=FakeBackend())
    win = gui.MainWindow(m)
    win.tray = None
    win.show()
    win.scan()
    assert _wait(qapp, lambda: not win.scanning and any(getattr(d, "kind", "") == "ucal" for d in win.devices))
    kb = next(d for d in win.devices if getattr(d, "kind", "") == "ucal")
    assert _wait(qapp, lambda: win.ucal_sync.state(kb) == "synced")
    yield qapp, win, kb, io
    win._quitting = True
    win.close()


def _open(qapp, win, kb):
    win.go(f"dev:{kb.id}")
    qapp.processEvents()
    return win.device_page


def test_page_shows_what_the_keyboard_has_with_its_sync_state(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    assert page.ucal.state_pill.text() == "Sincronizado"
    assert page.editor.hw.currentData() == "hw:native_6"           # o efeito que o teclado está rodando
    assert [b.color for b in page.editor.pal_buttons] == [c.to_hex() for c in VENDOR_PALETTE]
    assert page.editor.slot_chips.value() == "7"
    assert not page.ucal.save_button.isEnabled() and page.ucal.read_button.isEnabled()
    assert io.sent == []                                             # abrir e ler nunca grava


def test_editing_is_a_pending_draft_and_the_button_writes_once_and_confirms(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    page.editor.bright.setValue(25)                                  # brilho 25% = nível 1
    assert page.ucal.state_pill.text() == "Alterações pendentes" and page.ucal.save_button.isEnabled()
    assert io.sent == []                                             # editar nunca grava
    page.ucal.save_button.click()
    assert _wait(qapp, lambda: page.ucal.state_pill.text() == "Sincronizado")
    assert io.sent == [0x04]                                         # uma gravação (a tabela de cores não mudou)
    assert io.config[0x38 + 2 * 6] == 1
    assert not page.ucal.save_button.isEnabled()


def test_read_button_picks_up_a_change_made_on_the_keyboard(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    _set_effect(io, 3, 4, 1, 7)                                      # Fn + teclas: Arco-íris, brilho máximo
    page.ucal.read_button.click()
    assert _wait(qapp, lambda: page.editor.hw.currentData() == "hw:native_3")
    assert page.ucal.state_pill.text() == "Sincronizado" and page.editor.bright.value() == 100
    assert io.sent == []


def test_page_reopened_keeps_the_unsaved_draft_and_a_new_scan_does_not_overwrite_it(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    page.editor.bright.setValue(25)
    win.go("all")
    page = _open(qapp, win, kb)                                      # a página é recriada a cada visita
    assert page.ucal.state_pill.text() == "Alterações pendentes" and page.editor.bright.value() == 25
    win.scan(rescan=True)                                            # o objeto do teclado é trocado
    assert _wait(qapp, lambda: not win.scanning)
    assert _wait(qapp, lambda: win.worker.pending == 0)
    page = win.device_page
    assert page.ucal.state_pill.text() == "Alterações pendentes" and page.editor.bright.value() == 25
    assert io.sent == []


def test_read_failure_is_shown_and_the_page_stays_usable(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    original = io.read_feature

    def unreadable(request):
        raise OSError("sem resposta do teclado")
    io.read_feature = unreadable
    page.ucal.read_button.click()
    assert _wait(qapp, lambda: page.ucal.state_pill.text() == "Falha de leitura")
    assert "Sem resposta do teclado." in page.ucal.memory_status.text() and not page.ucal.save_button.isEnabled()
    io.read_feature = original
    page.ucal.read_button.click()
    assert _wait(qapp, lambda: page.ucal.state_pill.text() == "Sincronizado")


def test_clicking_a_tile_picks_the_keyboards_own_mode_with_its_stored_values_and_saves_it(keyboard):
    qapp, win, kb, io = keyboard
    io.config[0x38 + 2 * 11], io.config[0x38 + 2 * 11 + 1] = 4, (1 << 4) | 7     # Fluxo neon: brilho máximo, vel. 1
    win.ucal_sync.read(kb, "teste")
    assert _wait(qapp, lambda: win.ucal_sync.state(kb) == "synced")
    page = _open(qapp, win, kb)
    page.editor.chips.buttons["rainbow"].click()
    s = win.manager.settings(kb)
    assert s.mode == "hw:native_11" and page.editor.hw.currentData() == "hw:native_11"
    assert page.editor.bright.value() == 100                                  # os valores guardados desse efeito
    assert page.ucal.state_pill.text() == "Alterações pendentes" and io.sent == []
    page.ucal.save_button.click()
    assert _wait(qapp, lambda: page.ucal.state_pill.text() == "Sincronizado")
    assert io.config[0x0A] == 11 and io.sent == [0x04]
    assert [k for k, t in page.editor.chips.buttons.items() if t.isChecked()] == ["rainbow"]


def test_global_actions_never_change_a_keyboard_that_keeps_its_light_in_memory(keyboard):
    qapp, win, kb, io = keyboard
    s = win.manager.settings(kb)
    before = s.mode
    assert kb not in win.included_devices()                                   # "Todos" não o segue
    win.toggle_lights()
    win.toggle_device_power(kb)
    win.manager.config.global_settings.mode = "sw:rainbow"
    win.apply_to_all(True)
    assert _wait(qapp, lambda: win.worker.pending == 0)
    assert s.mode == before and win.ucal_sync.state(kb) == "synced" and io.sent == []


def test_window_activation_rereads_the_keyboard_page_that_is_open(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    _set_effect(io, 3, 4, 1, 7)                                               # Fn + teclas com o app em segundo plano
    win.ucal_sync.record(kb).checked_at = 0.0                                 # faz tempo desde a última leitura
    win.isActiveWindow = lambda: True                                         # a janela offscreen nunca ativa de verdade
    QApplication.sendEvent(win, QEvent(QEvent.ActivationChange))
    assert _wait(qapp, lambda: page.editor.hw.currentData() == "hw:native_3")
    assert page.ucal.state_pill.text() == "Sincronizado" and page.editor.bright.value() == 100
    assert io.sent == []                                                      # reler nunca grava


def test_window_activation_does_not_read_the_keyboard_from_another_page(keyboard):
    qapp, win, kb, io = keyboard
    _open(qapp, win, kb)
    win.go("all")                                                             # a página do teclado fica para trás
    assert win.device_page is not None and win.current == "all"
    _set_effect(io, 3, 4, 1, 7)
    win.ucal_sync.record(kb).checked_at = 0.0
    win.isActiveWindow = lambda: True
    QApplication.sendEvent(win, QEvent(QEvent.ActivationChange))
    qapp.processEvents()
    assert _wait(qapp, lambda: win.worker.pending == 0)
    assert win.manager.settings(kb).mode == "hw:native_6"                     # sem página aberta, sem leitura


def test_usb_change_notice_shows_disconnected_then_reads_the_keyboard_again(keyboard, monkeypatch):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    win.device_change_event(0x0007)                                           # WM_DEVICECHANGE: algo USB mudou
    assert win._hotplug_timer.isActive()                                      # espera a rajada de avisos assentar
    monkeypatch.setattr(ucal, "locate", lambda: None)                         # o Windows não lista mais o teclado
    win._hotplug_timer.stop()
    win._hotplug_timer.timeout.emit()
    assert _wait(qapp, lambda: page.ucal.state_pill.text() == "Desconectado")
    assert not page.ucal.save_button.isEnabled() and page.ucal.read_button.isEnabled()
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")              # cabo de volta
    _set_effect(io, 3, 4, 1, 7)                                               # e o teclado estava em outro efeito
    win.device_change_event(0x8000)
    win._hotplug_timer.stop()
    win._hotplug_timer.timeout.emit()
    assert _wait(qapp, lambda: page.editor.hw.currentData() == "hw:native_3")
    assert page.ucal.state_pill.text() == "Sincronizado" and io.sent == []


def test_other_window_messages_do_not_start_the_usb_check(keyboard):
    qapp, win, kb, io = keyboard
    win._hotplug_timer.stop()
    win.device_change_event(0x0018)                                           # DBT_DEVICEQUERYREMOVE... não é o nosso
    assert not win._hotplug_timer.isActive()


def test_keyboard_plugged_in_with_the_app_open_shows_up_without_a_full_scan(keyboard, monkeypatch):
    qapp, win, kb, io = keyboard
    monkeypatch.setattr(ucal, "detect", lambda mapping: None)
    win.scan()
    assert _wait(qapp, lambda: not win.scanning)
    assert not any(getattr(d, "kind", "") == "ucal" for d in win.devices)     # o app ficou sem o teclado
    scans = []
    original_scan = win.manager.scan
    win.manager.scan = lambda *a, **k: (scans.append(1), original_scan(*a, **k))[1]

    def fake_detect(mapping):
        device = ucal.UcalProDevice(io, mapping)
        device.signature, device.macro_supported = ucal.UCAL_PRO_SIGNATURE, True
        return device
    monkeypatch.setattr(ucal, "detect", fake_detect)
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")
    win.ucal_sync.recheck()
    assert _wait(qapp, lambda: any(getattr(d, "kind", "") == "ucal" for d in win.devices))
    new = next(d for d in win.devices if getattr(d, "kind", "") == "ucal")
    assert _wait(qapp, lambda: win.ucal_sync.state(new) == "synced")
    assert scans == [] and f"dev:{new.id}" in win.nav_items                  # entrou na lateral sem varrer o resto
    assert io.sent == []


def test_late_identification_recreates_the_open_page_only_for_that_keyboard(keyboard):
    qapp, win, kb, io = keyboard
    page = _open(qapp, win, kb)
    win._ucal_rebuild("outro-aparelho")
    assert win.device_page is page
    win._ucal_rebuild(kb.id)
    assert win.device_page is not page and win.current == f"dev:{kb.id}"
