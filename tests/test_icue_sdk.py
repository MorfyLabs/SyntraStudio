"""Ponte com o iCUE SDK v4 contra um iCUE simulado (sem Corsair nem DLL)."""

import ctypes
import json

from syntra_studio.color import RGB
from syntra_studio.devices import icue, openrgb


class FakeFn:
    """Imita uma função da DLL: aceita argtypes/restype e chama o Python."""

    def __init__(self, fn):
        self.fn, self.argtypes, self.restype = fn, None, None

    def __call__(self, *a):
        return self.fn(*a)


def _obj(x):
    return getattr(x, "_obj", x)  # byref() -> objeto original


class FakeICue:
    """Commander Core XT igual ao do log do usuário: o iCUE informa 6 QL (34) + 6 LL (16) = 300 LEDs,
    mas agrupa os ids como 284 (grupo 11) + 16 (grupo 12)."""

    def __init__(self, full_info=True):
        self.full_info = full_info
        self.sent, self.control, self.cb = [], [], None
        self.reject = set()
        self.err = 0
        self.colors = {}
        ch1 = [(11 << 16) | i for i in range(284)]
        ch2 = [(12 << 16) | i for i in range(16)]
        self.ids = ch1 + ch2
        self._keep = []
        for name in ("CorsairConnect", "CorsairGetDevices", "CorsairGetLedPositions", "CorsairSetLedColors",
                     "CorsairRequestControl", "CorsairReadDeviceProperty", "CorsairFreeProperty",
                     "CorsairDisconnect", "CorsairGetLedColors"):
            setattr(self, name, FakeFn(getattr(self, "_" + name)))

    def state(self, st):
        self.cb(None, ctypes.pointer(icue._StateChanged(st)))

    def _CorsairConnect(self, cb, _ctx):
        self.cb = cb
        self.state(icue.CSS_CONNECTED)
        return 0

    def _CorsairDisconnect(self):
        return 0

    def _CorsairGetDevices(self, _flt, _max, arr, n):
        arr[0] = icue._DeviceInfo(0x20, b"{xt}", b"SERIAL", b"Commander CORE XT", len(self.ids), 2)
        _obj(n).value = 1
        return 0

    def _CorsairGetLedPositions(self, _id, _max, pos, n):
        for i, x in enumerate(self.ids):
            pos[i] = icue._LedPosition(x, float(i), 0.0)
        _obj(n).value = len(self.ids)
        return 0

    def _CorsairReadDeviceProperty(self, _id, prop, index, p):
        p = _obj(p)
        data = {(12, 0): [34] * 6, (13, 0): [5] * 6}
        if self.full_info:
            data.update({(12, 1): [16] * 6, (13, 1): [3] * 6})
        data = data.get((prop, index))
        if data is None:
            return 4
        arr = (ctypes.c_int32 * len(data))(*data)
        self._keep.append(arr)
        p.type = icue.CT_INT32_ARRAY
        p.value.array.items = ctypes.cast(arr, ctypes.c_void_p)
        p.value.array.count = len(data)
        return 0

    def _CorsairFreeProperty(self, _p):
        return 0

    def _CorsairRequestControl(self, dev, level):
        self.control.append((dev, level))
        return 0

    def _CorsairGetLedColors(self, _dev, n, arr):
        for i in range(n):
            r, g, b = self.colors.get(arr[i].id, (0, 0, 0))
            arr[i].r, arr[i].g, arr[i].b = r, g, b
        return 0

    def _CorsairSetLedColors(self, _dev, n, arr):
        ids = [arr[i].id for i in range(n)]
        if not self.err and not (self.reject & set(ids)):
            self.colors.update({arr[i].id: (arr[i].r, arr[i].g, arr[i].b) for i in range(n)})
        if self.err:
            return self.err
        if self.reject & set(ids):
            return icue.CE_INVALID_ARGS
        self.sent.append(ids)
        return 0


def _device(fake):  # noqa: D103
    s = icue.ICueSession(fake)
    [d] = s.devices()
    return s, d


def test_zones_follow_icue_channels():
    _s, d = _device(FakeICue())
    assert [z.name for z in d.zones] == ([f"Canal 1 · Fan QL {i}" for i in range(1, 7)] +
                                         [f"Canal 2 · Fan LL {i}" for i in range(1, 7)])
    assert [z.led_count for z in d.zones] == [34] * 6 + [16] * 6
    assert d.zone_ids[1][0] == (11 << 16) | 34  # fan 2 começa no LED 34 do grupo 11
    assert d.zone_ids[6][0] == (11 << 16) | 204  # a 1ª LL continua no grupo 11 (é assim que o iCUE agrupa)
    assert d.zone_ids[11] == [(12 << 16) | i for i in range(16)]  # só a última LL fica no grupo 12
    assert not d._spill


def test_leds_outside_zones_still_get_color():
    """Se o iCUE informar menos LEDs do que lista, os que sobram recebem a cor da zona anterior (não ficam apagados)."""
    fake = FakeICue(full_info=False)
    _s, d = _device(fake)
    assert [z.led_count for z in d.zones] == [34] * 6 + [16] and len(d._spill) == 80
    d.set_frame({zi: [RGB(zi * 10, 0, 0)] * z.led_count for zi, z in enumerate(d.zones)})
    assert len(fake.sent[-1]) == 300 and sorted(fake.sent[-1]) == sorted(fake.ids)


def test_frame_requests_control_and_sends_every_fan_led():
    fake = FakeICue()
    s, d = _device(fake)
    d.on_software_mode()
    d.set_frame({zi: [RGB(255, 0, 0)] * z.led_count for zi, z in enumerate(d.zones)})
    assert fake.control == [(b"{xt}", 1)]
    assert len(fake.sent[-1]) == 300 and sorted(fake.sent[-1]) == sorted(fake.ids)  # todos os LEDs, como na 0.5.6
    d.set_frame({0: [RGB(1, 2, 3)] * 34})
    assert len(fake.control) == 1  # o controle só é pedido de novo depois de reconectar
    fake.state(5)  # iCUE fechou
    fake.state(icue.CSS_CONNECTED)  # e voltou
    d.set_frame({0: [RGB(1, 2, 3)] * 34})
    assert len(fake.control) == 2


def test_errors_never_raise_and_bad_leds_are_dropped():
    fake = FakeICue()
    _s, d = _device(fake)
    fake.reject = {(11 << 16) | 5}
    frame = {zi: [RGB(0, 255, 0)] * z.led_count for zi, z in enumerate(d.zones)}
    d.set_frame(frame)  # não levanta: acha o LED recusado
    assert d._bad == {(11 << 16) | 5}
    d.set_frame(frame)
    assert (11 << 16) | 5 not in fake.sent[-1] and len(fake.sent[-1]) == 299
    fake.err = icue.CE_NO_CONTROL
    d.set_frame(frame)  # sem controle: não levanta e pede de novo no próximo quadro
    assert d._gen == -1


def test_disconnected_skips_frame_without_error():
    fake = FakeICue()
    s, d = _device(fake)
    fake.state(5)
    s._last_try = 1e18  # sem tentar reconectar no teste
    n = len(fake.sent)
    d.set_frame({0: [RGB(1, 1, 1)] * 34})
    assert len(fake.sent) == n


def test_openrgb_leaves_commander_core_to_icue_on_first_run(tmp_path):
    openrgb.write_openrgb_settings(tmp_path, [], corsair_off=True)
    det = json.loads((tmp_path / "OpenRGB.json").read_text(encoding="utf-8"))["Detectors"]["detectors"]
    assert det["Corsair Commander Core XT"] is False and det["Corsair Commander Core"] is False
    openrgb.write_openrgb_settings(tmp_path, [], corsair_off=False)
    det = json.loads((tmp_path / "OpenRGB.json").read_text(encoding="utf-8"))["Detectors"]["detectors"]
    assert det["Corsair Commander Core XT"] is True


def test_diagnostic_plan_runs_and_builds_report():
    from syntra_studio import icue_diag

    fake = FakeICue()
    _s, d = _device(fake)
    steps = icue_diag.plan(d)
    assert steps[0].title == "Tudo em vermelho" and len(steps[0].colors) == 300
    assert any("grupo 12" in st.title for st in steps) and steps[-1].exclusive
    res = icue_diag.run_step(d, steps[1])  # só o grupo 11 em verde
    assert res["SetLedColors"] == 0 and res["GetLedColors"] == 0
    assert set(res["cores_lidas"].values()) <= {"#00ff00", "#000000"}
    steps[1].answer = "não"

    class M:
        corsair_conflict = False

    text = icue_diag.report(d, M(), steps)
    assert "resposta = não" in text and "Commander CORE XT" in text and "grupo 11" in text


def test_diagnostic_dialog_walks_all_steps(tmp_path, monkeypatch):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from syntra_studio import icue_diag
    from syntra_studio.gui.icue_diag_dialog import IcueDiagDialog

    _app = QApplication.instance() or QApplication([])  # mantém a aplicação viva
    monkeypatch.setattr(icue_diag, "save", lambda text: tmp_path / "r.txt")
    fake = FakeICue()
    _s, d = _device(fake)

    from PySide6.QtWidgets import QWidget

    class FakeWin(QWidget):
        def __init__(self):
            super().__init__()
            self.applied = []

            class Eng:
                def set_job(self, *_a):
                    pass

            class Man:
                engine = Eng()
                corsair_conflict = False
            self.manager = Man()

        def device_name(self, dev):
            return dev.name

        def theme_widget(self, _w):
            pass

        def request_apply(self, devs, *_a, **_k):
            self.applied.append(devs)

    w = FakeWin()
    dlg = IcueDiagDialog(w, d)
    dlg._next()
    for _ in dlg.steps:
        dlg._answer("não")
    assert dlg.out.isVisibleTo(dlg) and "resposta = não" in dlg.out.toPlainText()
    assert fake.sent  # mandou cores em cada passo
    dlg.close()
    assert w.applied  # devolveu o efeito normal


def test_leftover_icue_folder_is_not_an_installed_icue(tmp_path, monkeypatch):
    from syntra_studio import games

    monkeypatch.setattr(icue.sys, "platform", "win32")
    monkeypatch.setattr(games, "running_processes", lambda *_: set())
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "x86"))
    folder = tmp_path / "Corsair" / "CORSAIR iCUE 5 Software"
    folder.mkdir(parents=True)
    assert icue.installed() is False
    (folder / "iCUE.exe").write_bytes(b"")
    assert icue.installed() is True
