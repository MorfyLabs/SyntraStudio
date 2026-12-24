import importlib.util
import re
from pathlib import Path

from syntra_studio.devices import commander_xt as xt


def _patches():
    path = Path(__file__).resolve().parents[1] / "native" / "patch_commander_xt.py"
    spec = importlib.util.spec_from_file_location("patch_commander_xt", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PATCHES


def test_fan_types_match_the_native_driver():
    code = "".join(new for _f, _old, new in _patches())
    native = [int(n) for n in re.findall(r"\{\s*(\d+), 0x0\d \},", code)]
    assert native == [n for n, _ in xt.FAN_TYPES if n]


def test_sizes_restart_as_common_fans_once_and_keep_the_header():
    assert xt.sizes(None, 7, False) == [0] + [16] * 6
    assert xt.sizes([96] + [34] * 6, 7, False) == [96] + [16] * 6
    assert xt.sizes([96, 34, 0, 9], 7, True) == [96, 34, 0, 10, 16, 16, 16]
