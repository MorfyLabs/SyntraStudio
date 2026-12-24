"""Editor de iluminação do Ucal Pro: as 7 cores do efeito nativo aparecem, são editáveis e escolhíveis."""

import os
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

from syntra_studio.config import DeviceSettings  # noqa: E402
from syntra_studio.devices import ucal  # noqa: E402
from syntra_studio.gui import theme  # noqa: E402
from syntra_studio.gui.editor import LightingEditor, settings_target  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


class _IO:
    def close(self):
        pass


def _editor(settings):
    device = ucal.UcalProDevice(_IO(), {})
    device.signature, device.macro_supported = ucal.UCAL_PRO_SIGNATURE, True
    win = types.SimpleNamespace(prefs=types.SimpleNamespace(recent_colors=[]), palette=theme.resolve("syntra"),
                                remember_color=lambda c: None)
    editor = LightingEditor(win, settings_target(settings), lambda final: None, device, allow_hw=True, loose=True)
    editor.refresh()
    return editor


def test_palette_is_shown_for_native_color_effect_and_edits_reach_settings(qapp):
    s = DeviceSettings(mode="hw:native_2", palette=["#ff0000"] * 7, color_slot=2)
    editor = _editor(s)
    assert editor.palette_box.isVisibleTo(editor) and len(editor.pal_buttons) == 7
    editor.pal_buttons[3].committed.emit("#123456")
    assert s.palette[3] == "#123456" and s.color_slot == 2
    editor.slot_chips.buttons["3"].click()
    assert s.color_slot == 3 and s.colors[0] == "#123456"
    editor.slot_chips.buttons["7"].click()
    assert s.color_slot == 7


def test_palette_is_hidden_for_effects_without_color(qapp):
    editor = _editor(DeviceSettings(mode="hw:native_3"))  # Arco-íris: sem seletor de cor
    assert not editor.palette_box.isVisibleTo(editor)


def test_palette_swatches_keep_their_real_color_while_the_editor_is_locked(qapp):
    """Com o editor travado (gravando ou conferindo na memória do teclado) as cores do efeito têm que aparecer."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon

    colors = ["#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "#ffffff"]
    editor = _editor(DeviceSettings(mode="hw:native_2", palette=colors, color_slot=7))
    editor.setEnabled(False)
    for button, hex_color in zip(editor.pal_buttons, colors):
        assert not button.isEnabled()
        image = button.icon().pixmap(QSize(18, 18), QIcon.Disabled).toImage()
        pixel = image.pixelColor(image.width() // 2, image.height() // 2)
        assert pixel.name() == hex_color


def _pick(editor, key):
    editor.chips.buttons[key].click()


def _lit(editor):
    return [key for key, tile in editor.chips.buttons.items() if tile.isChecked()]


def test_effect_tiles_choose_the_keyboards_own_mode_when_there_is_an_equivalent(qapp):
    s = DeviceSettings(mode="sw:static")
    editor = _editor(s)
    for tile, native in (("off", "hw:native_0"), ("static", "hw:native_1"), ("breathing", "hw:native_2"),
                         ("rainbow", "hw:native_11"), ("spectrum", "hw:native_3"),
                         ("starlight", "hw:native_8")):
        _pick(editor, tile)
        assert s.mode == native, tile
        assert _lit(editor) == [tile]                            # o bloco continua aceso para o modo equivalente
        assert editor.hw.currentData() == native                 # e o menu do aparelho mostra o mesmo modo
        if tile == "rainbow":
            assert s.color_slot == 7                             # arco-íris de verdade, não onda de uma cor


def test_effect_tiles_without_an_equivalent_stay_app_effects_with_an_honest_note(qapp):
    s = DeviceSettings(mode="hw:native_3")
    editor = _editor(s)
    _pick(editor, "color_wave")
    assert s.mode == "sw:color_wave" and editor.hw.currentIndex() == 0 and _lit(editor) == ["color_wave"]
    assert "imagem por tecla" in editor.note.text() and "sem animação" in editor.note.text()
    assert "Syntra Studio aberto" not in editor.note.text()      # o teclado não depende do app aberto


def test_device_menu_modes_without_a_tile_still_switch_and_clear_the_tiles(qapp):
    s = DeviceSettings(mode="sw:static")
    editor = _editor(s)
    editor.hw.setCurrentIndex(editor.hw.findData("hw:native_6"))   # Roda de arco-íris: não tem bloco
    assert s.mode == "hw:native_6" and _lit(editor) == []


def test_tiles_are_plain_app_effects_while_the_keyboard_is_not_identified(qapp):
    device = ucal.UcalProDevice(_IO(), {})                          # identidade não confirmada: só a cor única
    win = types.SimpleNamespace(prefs=types.SimpleNamespace(recent_colors=[]), palette=theme.resolve("syntra"),
                                remember_color=lambda c: None)
    s = DeviceSettings(mode="sw:static")
    editor = LightingEditor(win, settings_target(s), lambda final: None, device, allow_hw=True, loose=True)
    _pick(editor, "rainbow")
    assert s.mode == "sw:rainbow"
