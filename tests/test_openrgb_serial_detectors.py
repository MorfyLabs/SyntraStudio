import json

import pytest

from syntra_studio.devices.openrgb import write_openrgb_settings


@pytest.mark.parametrize("corsair_off", [True, False])
def test_isengard_port_detectors_stay_off(tmp_path, corsair_off):
    names = ("Arctic RGB controller", "Skydimo Serial")
    path = tmp_path / "OpenRGB.json"
    path.write_text(json.dumps({"Detectors": {"detectors": dict.fromkeys(names, True)}}), encoding="utf-8")

    write_openrgb_settings(tmp_path, [], corsair_off=corsair_off)

    detectors = json.loads(path.read_text(encoding="utf-8"))["Detectors"]["detectors"]
    assert [detectors[name] for name in names] == [False, False]
