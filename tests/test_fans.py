import time
from pathlib import Path

from syntra_studio import fans as fans_mod

from syntra_studio.config import Config
from syntra_studio.fans import (FanChannel, FanService, RpmSensor, Temp, _enable_sensor_groups,
                                compute_targets, curve_value, visible_fan_channels)


def fan(cid, name, lo=0, hi=100):
    return FanChannel(cid, name, "placa", 1000, 40, lo, hi)


FANS = [fan("c/0", "CPU Fan"), fan("c/1", "Pump Fan"), fan("c/2", "System Fan #1"), fan("g/1", "GPU Fan 1", 30, 100)]
TEMPS = [Temp("t/cpu", "CPU", "placa", 50.0), Temp("t/gpu", "GPU Core", "gpu", 60.0)]



def test_visible_fans_distinguishes_unknown_rpm_from_stopped():
    unknown = FanChannel("c/unknown", "System Fan #4", "placa", None, None, 0, 100)
    stopped = FanChannel("c/stopped", "System Fan #5", "placa", 0.0, 0.0, 0, 100)
    running = fan("c/running", "System Fan #1")
    manual = FanChannel("c/manual", "System Fan #2", "placa", 0.0, 35.0, 0, 100)
    cfg = {"controls": {"c/manual": {"mode": "fixed", "fixed": 35}}}

    assert visible_fan_channels([unknown, stopped, running, manual], cfg) == [unknown, running, manual]
    assert visible_fan_channels([unknown, stopped, running, manual], cfg, show_stopped=True) == [
        unknown, stopped, running, manual
    ]


def test_lhm_sensor_groups_include_dimm_memory_and_storage():
    class FakeComputer:
        IsMotherboardEnabled = False
        IsGpuEnabled = False
        IsCpuEnabled = False
        IsMemoryEnabled = False
        IsStorageEnabled = False

    computer = FakeComputer()
    _enable_sensor_groups(computer)

    assert computer.IsMotherboardEnabled
    assert computer.IsGpuEnabled
    assert computer.IsCpuEnabled
    assert computer.IsMemoryEnabled
    assert computer.IsStorageEnabled


def test_curve_interpolation():
    pts = [(30, 30), (50, 50), (80, 100)]
    assert curve_value(pts, 20) == 30 and curve_value(pts, 40) == 40 and curve_value(pts, 90) == 100
    assert abs(curve_value(pts, 65) - 75) < 1e-9


def test_default_is_auto_and_untouched():
    targets, failsafe = compute_targets({}, FANS, TEMPS, {})
    assert all(v is None for v in targets.values()) and not failsafe


def test_floors_and_gpu_minimum():
    cfg = {"controls": {"c/0": {"mode": "fixed", "fixed": 10}, "c/1": {"mode": "fixed", "fixed": 10},
                        "c/2": {"mode": "fixed", "fixed": 10}, "g/1": {"mode": "fixed", "fixed": 10}}}
    t, _ = compute_targets(cfg, FANS, TEMPS, {})
    assert t["c/0"] == 30 and t["c/1"] == 50 and t["c/2"] == 10 and t["g/1"] == 30


def test_curve_follows_source_and_failsafe():
    cfg = {"failsafe_temp": 85, "controls": {"c/2": {"mode": "curve", "source": "t/cpu", "curve": [(40, 20), (60, 60)]}}}
    t, fs = compute_targets(cfg, FANS, TEMPS, {})
    assert t["c/2"] == 40 and not fs
    hot = [Temp("t/cpu", "CPU", "placa", 90.0)]
    t, fs = compute_targets(cfg, FANS, hot, {})
    assert fs and t["c/2"] == 100
    gone = [Temp("t/gpu", "GPU", "gpu", 60.0)]  # sensor da curva sumiu
    t, fs = compute_targets(cfg, FANS, gone, {})
    assert fs and t["c/2"] == 100
    assert t["c/0"] is None  # quem está em automático continua com a placa


def test_slow_ramp_down():
    cfg = {"controls": {"c/2": {"mode": "fixed", "fixed": 20}}}
    t, _ = compute_targets(cfg, FANS, TEMPS, {"c/2": 80.0}, dt=1.0)
    assert t["c/2"] == 76.0  # desce no máximo 4%/s
    cfg["controls"]["c/2"]["fixed"] = 90
    t, _ = compute_targets(cfg, FANS, TEMPS, {"c/2": 30.0}, dt=1.0)
    assert t["c/2"] == 90  # sobe na hora


class FakeLhm:
    def __init__(self):
        self.sets, self.defaults, self.closed = [], [], False
        self.rpm_sensors = [RpmSensor("rpm/read-only", "Radiator Fan", "water cooler", 1120)]

    def read(self):
        return list(FANS), list(TEMPS)

    def set_percent(self, cid, v):
        self.sets.append((cid, v))

    def set_default(self, cid):
        self.defaults.append(cid)

    def close(self):
        self.closed = True


def test_service_applies_and_restores_on_stop():
    fake = FakeLhm()
    cfg = Config(fans={"controls": {"c/2": {"mode": "fixed", "fixed": 70}}})
    svc = FanService(cfg, backend_factory=lambda: fake, interval=0.05)
    svc.start()
    t0 = time.monotonic()
    while not fake.sets and time.monotonic() - t0 < 3:
        time.sleep(0.02)
    snap = svc.snapshot()
    assert ("c/2", 70.0) in fake.sets and snap.available and snap.targets == {"c/2": 70.0}
    rpm_ids = {sensor.id for sensor in snap.rpm_sensors}
    assert "rpm/read-only" in rpm_ids
    assert {"c/0", "c/1", "c/2", "g/1"}.issubset(rpm_ids)
    cfg.fans["controls"]["c/2"]["mode"] = "auto"  # devolver ao automático em tempo real
    t0 = time.monotonic()
    while "c/2" not in fake.defaults and time.monotonic() - t0 < 3:
        time.sleep(0.02)
    assert "c/2" in fake.defaults
    cfg.fans["controls"]["c/2"] = {"mode": "fixed", "fixed": 60}
    time.sleep(0.2)
    svc.stop()
    assert fake.defaults.count("c/2") >= 2 and fake.closed  # ao sair, tudo volta para a placa


def test_service_reports_missing_library():
    def boom():
        raise RuntimeError("biblioteca de sensores não encontrada")

    svc = FanService(Config(), backend_factory=boom)
    svc.start()
    svc.stop()
    s = svc.snapshot()
    assert not s.available and "biblioteca" in s.error


def test_presets_are_valid_and_ordered():
    from syntra_studio.fans import PRESETS

    for key, pts in PRESETS.items():
        temps = [t for t, _ in pts]
        assert temps == sorted(temps) and all(0 <= p <= 100 for _, p in pts), key
    assert curve_value(PRESETS["silent"], 60) < curve_value(PRESETS["balanced"], 60) < curve_value(PRESETS["performance"], 60)


def test_identify_spins_to_100_then_returns_to_board():
    fake = FakeLhm()
    cfg = Config()
    svc = FanService(cfg, backend_factory=lambda: fake, interval=0.05)
    svc.start()
    svc.identify("c/2", seconds=0.3)
    t0 = time.monotonic()
    while ("c/2", 100.0) not in fake.sets and time.monotonic() - t0 < 3:
        time.sleep(0.02)
    assert ("c/2", 100.0) in fake.sets
    t0 = time.monotonic()
    while "c/2" not in fake.defaults and time.monotonic() - t0 < 3:
        time.sleep(0.02)
    svc.stop()
    assert "c/2" in fake.defaults  # estava em automático: voltou para a placa


def test_service_survives_a_failed_read():
    class Flaky:
        def __init__(self):
            self.calls, self.defaults = 0, []

        def read(self):
            self.calls += 1
            if self.calls <= 2:
                raise TypeError("'PropertyObject' object is not iterable")
            return [fan("c/2", "System Fan #1")], [Temp("t/cpu", "CPU", "placa", 50.0)]

        def set_percent(self, cid, v):
            pass

        def set_default(self, cid):
            self.defaults.append(cid)

        def close(self):
            pass

    fake = Flaky()
    svc = FanService(Config(), backend_factory=lambda: fake, interval=0.02)
    svc.start()
    try:
        t0 = time.monotonic()
        while not svc.snapshot().available and time.monotonic() - t0 < 3:
            time.sleep(0.02)
        assert svc.snapshot().available and fake.calls > 2  # duas falhas e o controle continuou
    finally:
        svc.stop()


# ------------------------------------------------ sensores em processo separado
class _FakeLhm:
    def __init__(self):
        self.slow_gpu = False
        self.calls = []
        self.rpm_sensors = [fans_mod.RpmSensor("/fan/1", "Fan 1", "Placa", 900.0)]
        self.metrics = [fans_mod.Metric("CPU Total", "CPU", "Cpu", "Load", 12.5)]

    def read(self):
        return ([fans_mod.FanChannel("/control/1", "Fan 1", "Placa", 900.0, 40.0, 0.0, 100.0)],
                [fans_mod.Temp("/t/1", "CPU", "CPU", 51.0)])

    def set_percent(self, cid, value):
        self.calls.append(("set", cid, value))

    def set_default(self, cid):
        self.calls.append(("default", cid))

    def close(self):
        self.calls.append(("close",))


def test_worker_protocol_roundtrip_and_restores_fans_on_eof():
    import io
    import json

    from syntra_studio import fans_worker

    fake = _FakeLhm()
    lines = [{"op": "read", "slow_gpu": True}, {"op": "set", "id": "/control/1", "value": 80}, {"op": "bogus"}]
    out = io.StringIO()
    fans_worker.serve(fake, io.StringIO("".join(json.dumps(x) + "\n" for x in lines)), out)  # a entrada fecha no fim
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert fake.slow_gpu is True
    assert replies[0]["fans"][0]["id"] == "/control/1" and replies[0]["metrics"][0]["value"] == 12.5
    assert replies[1] == {"ok": True} and "error" in replies[2]
    assert fake.calls == [("set", "/control/1", 80.0), ("default", "/control/1"), ("close",)]


def test_remote_backend_talks_to_a_real_subprocess(tmp_path):
    import sys

    script = tmp_path / "fake_worker.py"
    script.write_text(
        "import sys, json\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
        "from syntra_studio import fans_worker\n"
        "from tests.test_fans import _FakeLhm\n"
        "print(json.dumps({'ready': True}), flush=True)\n"
        "fans_worker.serve(_FakeLhm(), sys.stdin, sys.stdout)\n", encoding="utf-8")
    be = fans_mod.RemoteLhmBackend([sys.executable, str(script)])
    try:
        be.slow_gpu = False
        fans, temps = be.read()
        assert fans[0].name == "Fan 1" and temps[0].value == 51.0
        assert be.rpm_sensors[0].rpm == 900.0 and be.metrics[0].kind == "Load"
        be.set_percent("/control/1", 70)
        be._proc.kill()          # o processo cai: a próxima leitura sobe outro
        be._proc.wait()
        assert be.read()[0][0].id == "/control/1"
    finally:
        be.close()


def test_remote_backend_reports_start_failure(tmp_path):
    import sys

    script = tmp_path / "broken.py"
    script.write_text("import json; print(json.dumps({'error': 'sem biblioteca'}), flush=True)\n", encoding="utf-8")
    try:
        fans_mod.RemoteLhmBackend([sys.executable, str(script)])
    except RuntimeError as exc:
        assert "sem biblioteca" in str(exc)
    else:
        raise AssertionError("devia falhar")


def test_cadence_keeps_curve_sources_fast():
    from syntra_studio.fans import FanChannel, FanService

    class Cfg:
        fans = {"controls": {"/lpc/fan/1": {"mode": "curve", "source": "/amdcpu/0/temperature/2"}}}

    f = [FanChannel("/lpc/fan/1", "Fan 1", "MB", 900.0, 50.0, 20.0, 100.0)]
    svc = FanService(Cfg())
    assert svc.cadence(f) == (1, 1)               # alguém olhando: tudo a cada segundo
    svc.relaxed = True
    assert svc.cadence(f) == (4, 1)               # curva de CPU: CPU a cada segundo, GPU espaçada
    Cfg.fans = {"controls": {"/lpc/fan/1": {"mode": "curve", "source": "/gpu-nvidia/0/temperature/0"}}}
    assert svc.cadence(f) == (1, 1)               # curva que usa a GPU: GPU a cada segundo
    Cfg.fans = {}
    assert svc.cadence(f) == (4, 2)               # sem curvas e sem ninguém olhando


def test_one_sensor_can_move_to_another_card_and_back():
    from syntra_studio import sensor_layout as sl

    groups = {"DIMM 1": [("ram1", "Temp", "temp")], "CPU": [("cpu", "Core", "temp")]}
    layout: dict = {}
    sl.set_sensor_home(layout, "ram1", "CPU")
    moved = sl.apply_moves(groups, layout)
    assert list(moved) == ["CPU"] and [i[0] for i in moved["CPU"]] == ["ram1", "cpu"]
    assert sl.normalize_layout(layout, list(moved))["moved"] == {"ram1": "CPU"}
    sl.set_sensor_home(layout, "ram1", None)
    assert sl.apply_moves(groups, layout) == groups
