import json

import pytest

from syntra_studio import mouse_model as mm


def test_defaults_match_the_official_screens():
    d = mm.MouseDraft.from_dict(None)
    assert len(d.profiles) == 5 and d.active == 0
    p = d.current
    assert [s.value for s in p.dpi] == [1000, 2000, 4000, 8000, 16000]
    assert p.polling == 1000 and p.light.effect == "streaming" and len(p.buttons) == 8
    assert p.buttons[0].action == "left"


def test_from_dict_clamps_and_rejects_garbage():
    d = mm.MouseDraft.from_dict({"active": 99, "profiles": [{
        "light": {"effect": "laser", "brightness": 900, "speed": -4, "color": "vermelho", "logo_effect": "off"},
        "dpi": [{"value": 149, "enabled": False}, "x"], "polling": 333, "dpi_effect": "??",
        "buttons": [{"action": "macro", "macro": 3}], "macros": [{"name": "x" * 90, "repeat": "?", "times": 0}]}]})
    p = d.profiles[0]
    assert d.active == 4
    assert p.light.effect == "streaming" and p.light.brightness == 100 and p.light.speed == 0
    assert p.light.color == "#ff1744" and p.light.logo_effect == "off"
    assert p.dpi[0].value == 100 and not p.dpi[0].enabled and p.dpi[1].value == 2000   # 149 -> passo de 100 (100)
    assert p.polling == 1000 and p.dpi_effect == "breathing"
    assert p.buttons[0].action == "left"     # macro 3 não existe -> volta ao padrão do botão
    assert len(p.macros[0].name) == 40 and p.macros[0].repeat == "once" and p.macros[0].times == 1


def test_roundtrip_and_export_import():
    d = mm.MouseDraft.from_dict(None)
    p = d.current
    p.name, p.light.effect, p.light.color, p.polling = "Jogo", "breathing", "#12ab34", 500
    p.macros.append(mm.Macro("Rajada", "times", 5, False))
    p.buttons[3] = mm.ButtonMap("macro", 0)
    assert mm.MouseDraft.from_dict(json.loads(json.dumps(d.to_dict()))).to_dict() == d.to_dict()
    back = mm.import_profile(mm.export_profile(p))
    assert back.to_dict() == p.to_dict()


@pytest.mark.parametrize("text", ["não é json", "[]", '{"format": "outro"}', '{"format": "syntra-mouse-profile", "profile": 3}'])
def test_import_rejects_foreign_files(text):
    with pytest.raises(ValueError):
        mm.import_profile(text)


def test_preview_colors():
    light = mm.Light(effect="off")
    assert all(c.r + c.g + c.b == 0 for c in mm.preview_colors(light))
    assert {c.to_hex() for c in mm.preview_colors(mm.Light(effect="steady", color="#102030", brightness=100))} == {"#102030"}
    assert len({c.to_hex() for c in mm.preview_colors(mm.Light(effect="streaming"))}) > 5
    assert all(c.r + c.g + c.b == 0 for c in mm.preview_colors(mm.Light(effect="steady", brightness=0)))


def test_battery_text_without_reading_and_with_value():
    assert "sem leitura" in mm.battery_text(None)
    assert mm.battery_text(90) == "Bateria: 90%"
    assert mm.battery_text(150) == "Bateria: 100%"


def test_live_colors_follow_the_effect():
    from syntra_studio import mouse_model as mm
    from syntra_studio.color import RGB

    red = RGB(255, 0, 0)
    assert mm.live_colors("steady", "#ff0000", 100, 50, 3.0, 4) == [red] * 4
    assert mm.live_colors("off", "#ff0000", 100, 50, 3.0, 2) == [RGB(0, 0, 0)] * 2
    assert mm.live_colors("steady", "#ff0000", 0, 50, 3.0, 2) == [RGB(0, 0, 0)] * 2
    assert mm.live_colors("breathing", "#ff0000", 100, 100, 0.0, 1) == [RGB(0, 0, 0)]      # começo da respiração
    assert mm.live_colors("breathing", "#ff0000", 100, 100, 0.75, 1) == [red]              # meia volta de 1,5 s
    flow = mm.live_colors("streaming", "#ff0000", 100, 50, 1.0, 6)
    assert len(set(flow)) == 6 and flow != mm.live_colors("streaming", "#ff0000", 100, 50, 1.4, 6)
    assert len(set(mm.live_colors("neon", "#ff0000", 100, 50, 1.0, 6))) == 1
