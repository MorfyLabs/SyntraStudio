import sys

import pytest

if sys.platform != "win32":
    pytest.skip("a interface só carrega no Windows", allow_module_level=True)

from syntra_studio import inventory, jbl_hid, jbl_proto as jp  # noqa: E402
from syntra_studio.gui import jbl_panel  # noqa: E402


class Fake:
    def __init__(self):
        self.on, self.sent = True, []

    def get(self, rid):
        value = {jp.CONNECTED: int(self.on), jp.LIGHT_GET: 1}.get(rid, 0)
        return bytes((rid, value))

    def set(self, report):
        self.sent.append(report)
        return True

    def close(self):
        pass


def test_detected_headset_has_the_id_the_page_looks_for():
    rows = [{"Class": "HIDClass", "FriendlyName": "HID", "InstanceId": f"USB\\VID_0ECB&PID_{pid}\\1"}
            for pid in ("205C", "205B")]
    rows[1]["FriendlyName"] = "JBL Quantum 610"
    found = [p for p in inventory.parse_peripherals(rows) if p.kind == "headset"]
    assert len(found) == 1 and jp.USB_ID in found[0].ids


def test_keeper_resends_once_when_the_headset_comes_back(monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    fake, real_run = Fake(), jbl_hid.run
    monkeypatch.setattr(jbl_panel.jbl_hid, "run", lambda action: real_run(action, lambda: fake))
    monkeypatch.setattr(jbl_panel, "_background",
                        lambda bridge, tag, action: bridge.done.emit(tag, jbl_panel.jbl_hid.run(action)))
    win = QObject()
    win.prefs = SimpleNamespace(devices={"periph:jbl": {"jbl_light": jp.Light().to_dict()}})
    keeper = jbl_panel.JblKeeper(win)
    keeper.tick()
    fake.sent.clear()
    for on in (True, False, True, True):
        fake.on = on
        keeper.tick()
    assert [r[0] for r in fake.sent].count(jp.ANIMATION) == 1
    assert app is not None
