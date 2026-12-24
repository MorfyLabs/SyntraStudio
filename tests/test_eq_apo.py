from syntra_studio import eq_apo


def test_text_and_config_include(tmp_path):
    (tmp_path / "config.txt").write_text("Preamp: -6 dB", encoding="utf-8")
    sound = eq_apo.Sound(on=True, preset="cs2", footstep=1)
    eq_apo.apply(sound, tmp_path)
    eq_apo.apply(sound, tmp_path)
    assert (tmp_path / "config.txt").read_text() == "Preamp: -6 dB\nInclude: syntra_jbl.txt\n"
    assert (tmp_path / "config.antes-do-syntra.txt").read_text() == "Preamp: -6 dB"
    text = (tmp_path / "syntra_jbl.txt").read_text()
    assert "Preamp: -6 dB\nGraphicEQ: 31 -6; 62 -4;" in text and "2000 6; 4000 6; 8000 4" in text
    assert text.endswith("Device: all\nStage: post-mix capture\n") and "capture\nPreamp" not in text


def test_off_writes_no_curve_and_editing_a_preset_goes_custom():
    assert "GraphicEQ" not in eq_apo.text(eq_apo.Sound())
    sound = eq_apo.Sound(preset="cs2")
    sound.set_band(0, 40)
    assert sound.preset == "custom" and sound.bands[:2] == [12, -4]
    assert eq_apo.Sound.from_dict(sound.to_dict()) == sound
