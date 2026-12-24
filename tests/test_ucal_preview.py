"""Prévia do Ucal Pro: a barra de cima e o mapa de teclas mostram as cores reais do efeito nativo escolhido."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from syntra_studio.color import RGB  # noqa: E402
from syntra_studio.config import DeviceSettings  # noqa: E402
from syntra_studio.devices import ucal  # noqa: E402
from syntra_studio.effects import EffectState  # noqa: E402
from syntra_studio.gui.editor import mode_info, preview_frame, preview_time  # noqa: E402
from syntra_studio.gui.ucal_preview import DEFAULT_PALETTE, active_color, native_preview  # noqa: E402

PALETTE = [RGB(10, 20, 30), RGB(40, 50, 60), RGB(70, 80, 90), RGB(100, 110, 120),
           RGB(130, 140, 150), RGB(160, 170, 180), RGB(190, 200, 210)]


class _IO:
    def close(self):
        pass


@pytest.fixture(scope="module")
def device():
    d = ucal.UcalProDevice(_IO(), {})
    d.signature, d.macro_supported = ucal.UCAL_PRO_SIGNATURE, True
    return d


def _lit(frame):
    return [c for c in frame if c.r + c.g + c.b > 12]


@pytest.mark.parametrize("effect", range(0, 19))
def test_every_native_effect_has_a_preview_of_the_right_size(device, effect):
    zone = device.zones[0]
    for slot in (0, 4, 7):
        for t in (0.0, 0.7, 3.3):
            assert len(native_preview(effect, zone, t, PALETTE, slot, 1.0, 1.0)) == zone.led_count


def test_off_is_black_and_static_uses_the_chosen_palette_color(device):
    zone = device.zones[0]
    assert not _lit(native_preview(0, zone, 1.0, PALETTE, 0))
    frame = native_preview(1, zone, 1.0, PALETTE, 3)
    assert set(frame) == {PALETTE[3]}
    assert active_color(PALETTE, 3) == PALETTE[3]


def test_multicolor_uses_the_whole_palette_and_single_color_only_the_chosen_one(device):
    zone = device.zones[0]
    colors = {c for t in range(40) for c in native_preview(7, zone, t / 5, PALETTE, 7) if c.r + c.g + c.b > 12}
    assert len(colors) > 7  # todas as cores da paleta e as misturas entre elas
    chosen = PALETTE[2]  # cor única: só tons (mais escuros) da cor escolhida, na mesma proporção entre os canais
    for t in range(40):
        for c in native_preview(7, zone, t / 5, PALETTE, 2):
            assert c.r <= chosen.r and c.g <= chosen.g and c.b <= chosen.b
            if c.b > 20:
                assert abs(c.r / c.b - chosen.r / chosen.b) < 0.1 and abs(c.g / c.b - chosen.g / chosen.b) < 0.1


@pytest.mark.parametrize("effect", [2, 4, 5, 8, 10, 12, 13, 14])
def test_animated_effects_change_over_time(device, effect):
    zone = device.zones[0]
    frames = {tuple(native_preview(effect, zone, t / 4, PALETTE, 0)) for t in range(16)}
    assert len(frames) > 1


@pytest.mark.parametrize("effect", [15, 16, 17])
def test_effects_without_color_selector_are_rainbow_whatever_the_palette(device, effect):
    zone = device.zones[0]
    frame = native_preview(effect, zone, 1.3, PALETTE, 0)
    assert len({c for c in _lit(frame)}) > 5
    assert frame == native_preview(effect, zone, 1.3, DEFAULT_PALETTE, 5)


def test_brightness_scales_the_frame(device):
    zone = device.zones[0]
    bright = native_preview(1, zone, 0, [RGB(200, 100, 50)] * 7, 0, 1.0, 1.0)[0]
    dim = native_preview(1, zone, 0, [RGB(200, 100, 50)] * 7, 0, 1.0, 0.5)[0]
    assert dim == RGB(100, 50, 25) and bright == RGB(200, 100, 50)


def test_header_and_key_map_frames_follow_the_selected_native_effect(device):
    """O erro da barra vermelha: nomes em português não casavam e tudo virava "estático" com a 1ª cor."""
    settings = DeviceSettings(mode="hw:native_6", palette=[c.to_hex() for c in PALETTE], color_slot=7,
                              colors=["#ff0000"])
    assert mode_info(device, settings.mode)["name"] == "Roda de arco-íris"
    frames = [preview_frame(settings, device, t / 3, EffectState())[0] for t in range(12)]
    assert all(len(f) == device.zones[0].led_count for f in frames)
    assert len({tuple(f) for f in frames}) > 1                      # anima
    assert not any(set(f) == {RGB(255, 0, 0)} for f in frames)      # não é a cor 1 chapada
    seen = {c for f in frames for c in f}
    assert any(c.r + c.g + c.b > 12 and c != RGB(255, 0, 0) for c in seen)


def test_single_color_effect_follows_the_chosen_slot_color(device):
    settings = DeviceSettings(mode="hw:native_1", palette=[c.to_hex() for c in PALETTE], color_slot=4,
                              colors=["#ff0000"], brightness=1.0)
    frame = preview_frame(settings, device, 0.0, EffectState())[0]
    assert set(frame) == {PALETTE[4]}


def test_preview_without_palette_uses_main_color_then_factory_colors(device):
    settings = DeviceSettings(mode="hw:native_1", colors=["#00ff00"], color_slot=0, brightness=1.0)
    assert set(preview_frame(settings, device, 0.0, EffectState())[0]) == {RGB(0, 255, 0)}
    settings = DeviceSettings(mode="hw:native_1", colors=["#00ff00"], color_slot=2, brightness=1.0)
    assert set(preview_frame(settings, device, 0.0, EffectState())[0]) == {DEFAULT_PALETTE[2]}


def test_led_count_counts_the_space_key(device):
    from syntra_studio.gui.pages import led_count

    assert led_count(device) == 82


def test_window_clock_animates_native_effects_of_the_ucal_and_keeps_images_still(device):
    """O Ucal é "static_only" (recebe uma foto parada), mas o efeito nativo roda no firmware: a prévia anima."""
    native = DeviceSettings(mode="hw:native_6", palette=[c.to_hex() for c in PALETTE], color_slot=7)
    assert preview_time(native, device, 3.5) == 3.5
    assert preview_time(DeviceSettings(mode="hw:native_1"), device, 3.5) == 3.5
    assert preview_time(DeviceSettings(mode="sw:static"), device, 3.5) == 0.0     # imagem gravada: sempre o mesmo quadro
    assert preview_time(DeviceSettings(mode="hw:global"), device, 3.5) == 0.0
    other = type("Other", (), {"static_only": False, "kind": "openrgb"})()
    assert preview_time(native, other, 3.5) == 3.5                                 # demais aparelhos não mudam
    frames = {tuple(preview_frame(native, device, preview_time(native, device, t / 2), EffectState())[0])
              for t in range(8)}
    assert len(frames) > 1


def test_color_cycle_lights_the_whole_keyboard_the_same_and_changes(device):
    """O que o dono viu no teclado: todas as teclas na mesma cor, trocando devagar."""
    zone = device.zones[0]
    first, later = (_lit(native_preview(3, zone, t, PALETTE, 0)) for t in (1.0, 4.0))
    assert len(set(first)) == 1 and len(set(later)) == 1 and first[0] != later[0]
