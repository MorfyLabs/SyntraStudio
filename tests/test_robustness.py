"""Regressões de robustez: limpeza x junções, travas, fans, arquivos corrompidos, suspensão e vigia."""
import json
import logging
import os
import sys
import threading
import time

import pytest

from syntra_studio import effects as fx
from syntra_studio import fans as fans_mod
from syntra_studio import optimizer as opt
from syntra_studio import perf, vpad
from syntra_studio.color import RGB
from syntra_studio.config import Config
from syntra_studio.devices.base import Device, HardwareEffect, Zone
from syntra_studio.devices.openrgb_fake import FakeBackend
from syntra_studio.fans import FanChannel, FanService, Temp
from syntra_studio.gui.store import ProfileStore, UiPrefs
from syntra_studio.manager import Manager


def _wait(cond, seconds=3.0):
    t0 = time.monotonic()
    while not cond() and time.monotonic() - t0 < seconds:
        time.sleep(0.01)
    return cond()


# ------------------------------------------------------------------------------- 1 e 7: otimização
def _junction(target, link):
    if sys.platform != "win32":
        pytest.skip("junção NTFS só existe no Windows")
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def test_clean_never_follows_junctions(tmp_path):
    temp, precious, empty = tmp_path / "temp", tmp_path / "precious", tmp_path / "precious" / "vazia"
    temp.mkdir(), empty.mkdir(parents=True)
    (precious / "doc.txt").write_text("x")
    _junction(precious, temp / "link")
    roots = lambda cid: [temp]  # noqa: E731
    later = time.time() + 99999
    assert opt.scan(["temp"], roots, now=later).files == 0
    assert opt.clean(["temp"], roots, now=later).files == 0
    assert (precious / "doc.txt").exists() and empty.is_dir() and os.path.lexists(temp / "link")


def test_clean_skips_a_root_that_is_a_junction(tmp_path):
    precious = tmp_path / "precious"
    (precious / "vazia").mkdir(parents=True)
    (precious / "doc.txt").write_text("x")
    _junction(precious, tmp_path / "root")
    roots = lambda cid: [tmp_path / "root"]  # noqa: E731
    later = time.time() + 99999
    assert opt.scan(["temp"], roots, now=later).files == 0
    assert opt.clean(["temp"], roots, now=later).files == 0
    assert (precious / "doc.txt").exists() and (precious / "vazia").is_dir()


def test_clean_keeps_a_just_created_file_with_old_mtime(tmp_path):
    if sys.platform != "win32":
        pytest.skip("data de criação é do Windows")
    f = tmp_path / "extraido.tmp"  # instalador extraindo agora mantém a data original do arquivo
    f.write_text("x")
    os.utime(f, (time.time() - 99999,) * 2)
    assert opt.clean(["temp"], lambda c: [tmp_path]).files == 0 and f.exists()


def test_game_booster_restores_hotkeys_after_a_crash(tmp_path, monkeypatch):
    state = tmp_path / "teclas.json"
    flags = {k: True for k in opt.ACCESS_KINDS}
    monkeypatch.setattr(opt, "hotkey_enabled", lambda k: flags[k])
    works = {"ok": True}

    def set_hotkey(kind, on):
        if not on:
            assert kind in json.loads(state.read_text())["restore"]  # anotado antes de desligar
        if works["ok"]:
            flags[kind] = on
        return works["ok"]

    monkeypatch.setattr(opt, "set_hotkey", set_hotkey)
    make = lambda: opt.GameBooster(dict, lambda n: None, lambda r: None, state_path=state)  # noqa: E731
    make()._run("jogo", opt.settings({"game_hotkeys": True, "game_files": False, "game_ram": False}))
    assert not any(flags.values())  # o app "cai" aqui
    works["ok"] = False
    make().recover()
    assert state.exists()  # não conseguiu: fica para a próxima
    works["ok"] = True
    make().recover()
    assert all(flags.values()) and not state.exists()


# ------------------------------------------------------------------------------------ 2: identificar
class _Fake(Device):
    def __init__(self):
        super().__init__(None, "fake")
        self.frames, self.hw = [], 0

    @property
    def zones(self):
        return [Zone("z", 3)]

    def set_frame(self, frame):
        self.frames.append(frame)

    def hardware_effects(self):
        return [HardwareEffect("m1", "x")]

    def apply_hardware_effect(self, *a, **k):
        self.hw += 1


@pytest.mark.parametrize("released", [True, False])
def test_identify_on_released_or_hardware_mode_does_not_deadlock(tmp_path, released):
    m = Manager(Config(), tmp_path / "c.json")
    d = _Fake()
    m.devices = [d]
    s = m.settings(d)
    s.released, s.mode = released, "hw:m1"
    m.apply(d)
    m.engine.blink(d, seconds=0.0, on_done=lambda: m.apply(d))
    t = threading.Thread(target=m.engine.tick, daemon=True)
    t.start()
    t.join(3)
    assert not t.is_alive()
    assert d.hw == (0 if released else 2)


def test_removed_device_drops_its_blink(tmp_path):
    engine = fx.EffectEngine()
    d, called = _Fake(), []
    engine.blink(d, seconds=0.0, on_done=lambda: called.append(1))
    engine.set_job(d, None)
    engine.tick()
    assert not called and not engine.blinking(d.id)


def test_identify_callback_ignores_a_device_that_left_the_list(tmp_path):
    m = Manager(Config(), tmp_path / "c.json")
    d, got = _Fake(), []
    m.devices = [d]
    m.engine.blink = lambda dev, zone, seconds, on_done: got.append(on_done)
    m.engine.start = lambda: None
    m.identify(d)
    m.devices = [_Fake()]  # nova busca de aparelhos
    m.settings(d).mode = "hw:m1"
    got[0]()
    assert d.hw == 0


# ------------------------------------------------------------------------------------- 3 e 8: fans
def _chan():
    return FanChannel("/x/control/0", "F", "mb", 900, None, 0, 100)


class _Backend:
    def __init__(self):
        self.sets, self.defaults, self.generation, self.fail = [], [], 1, False
        self.temp = 50.0

    def read(self):
        if self.fail:
            raise RuntimeError("sem leitura")
        return [_chan()], ([] if self.temp is None else [Temp("t/cpu", "CPU", "mb", self.temp)])

    def set_percent(self, cid, v):
        self.sets.append(v)

    def set_default(self, cid):
        self.defaults.append(cid)

    def close(self):
        pass


def _fixed():
    return Config(fans={"controls": {"/x/control/0": {"mode": "fixed", "fixed": 90}}})


def test_fans_are_commanded_again_after_worker_restart_and_resume():
    be = _Backend()
    svc = FanService(_fixed(), backend_factory=lambda: be, interval=0.02)
    svc.start()
    try:
        assert _wait(lambda: len(be.sets) == 1)
        be.generation += 1
        assert _wait(lambda: len(be.sets) == 2)
        svc.on_resume()
        assert _wait(lambda: len(be.sets) == 3)
    finally:
        svc.stop()


def test_remote_backend_counts_restarts(tmp_path):
    script = tmp_path / "wk.py"
    script.write_text("import sys,json\nprint(json.dumps({'ready':True}),flush=True)\n"
                      "for l in sys.stdin: print(json.dumps({'fans':[],'temps':[]}),flush=True)\n")
    be = fans_mod.RemoteLhmBackend([sys.executable, str(script)])
    try:
        first = be.generation
        be._proc.kill(), be._proc.wait()
        be.read()
        assert be.generation == first + 1
    finally:
        be.close()


def test_fan_control_recovers_after_repeated_read_failures():
    backends = []

    def factory():
        be = _Backend()
        be.fail = not backends
        backends.append(be)
        return be

    svc = FanService(_fixed(), backend_factory=factory, interval=0.01)
    svc.recover_backoff = 0.02
    svc.start()
    try:
        assert _wait(lambda: len(backends) > 1 and backends[-1].sets == [90.0])
        assert svc.snapshot().available
    finally:
        svc.stop()


def test_failsafe_tolerates_two_missing_readings_and_logs_the_sensor(caplog):
    caplog.set_level(logging.WARNING, logger="syntra_studio.fans")
    cfg = Config(fans={"failsafe_temp": 85, "controls": {"/x/control/0": {
        "mode": "curve", "source": "t/cpu", "curve": [[30, 30], [80, 80]]}}})
    svc = FanService(cfg)
    fans = [_chan()]
    step = lambda temp: svc._targets(cfg.fans, fans, [] if temp is None else [Temp("t/cpu", "CPU", "mb", temp)], 1.0)  # noqa: E731
    assert step(None)[1] is True  # nunca lido: segurança na hora
    assert step(50.0)[1] is False
    assert step(None)[1] is False and step(None)[1] is False
    targets, failsafe = step(None)
    assert failsafe and targets["/x/control/0"] == 100.0
    assert step(50.0)[1] is False
    caplog.clear()
    assert step(90.0)[1] is True and step(90.0)[1] is True
    texts = [r.getMessage() for r in caplog.records]
    assert len(texts) == 1 and "t/cpu" in texts[0] and "90" in texts[0]


# ------------------------------------------------------------------------------ 4: arquivos ruins
def _backups(tmp_path, stem):
    return list(tmp_path.glob(f"{stem}.corrompido*"))


@pytest.mark.parametrize("content", ["\0" * 20, "[]", '{"devices": {"a": null}}', '{"devices": []}',
                                     '{"zone_order": [1], "ucal_map": [1], "calibration": [1]}',
                                     '{"zone_sizes": {"a": "xy"}}', '{"global_settings": {"colors": null, "speed": "x"}}'])
def test_bad_config_is_backed_up_and_does_not_crash(tmp_path, content):
    p = tmp_path / "config.json"
    p.write_text(content)
    c = Config.load(p)
    assert c.global_settings.speed == 1.0 and isinstance(c.global_settings.colors, list)
    c.save(p)
    assert _backups(tmp_path, "config")[0].read_text() == content


def test_good_config_makes_no_backup(tmp_path):
    p = tmp_path / "config.json"
    Config().save(p)
    Config.load(p)
    assert not _backups(tmp_path, "config")


@pytest.mark.parametrize("content", ["\0" * 20, '{"profiles": null}', '{"profiles": [{"name": "sem id"}]}', "[]"])
def test_bad_profiles_are_backed_up(tmp_path, content):
    p = tmp_path / "profiles.json"
    p.write_text(content)
    s = ProfileStore(p)
    s.save()
    assert _backups(tmp_path, "profiles")[0].read_text() == content


def test_bad_ui_prefs_do_not_crash(tmp_path):
    p = tmp_path / "ui.json"
    p.write_text('{"recent_colors": 5, "all_excluded": 3}')
    prefs = UiPrefs.load(p)
    assert prefs.recent_colors == [] and prefs.all_excluded == []
    assert _backups(tmp_path, "ui")


def test_concurrent_config_saves_do_not_fail(tmp_path):
    c, errors = Config(), []

    def run():
        for _ in range(150):
            try:
                c.save(tmp_path / "c.json")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(3)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert not errors


# ------------------------------------------------------------------------------------ 5: suspensão
def test_resume_sends_direct_mode_and_frame_again(tmp_path):
    b = FakeBackend()
    m = Manager(Config(), tmp_path / "c.json", openrgb_backend=b)
    m.scan()
    for d in m.devices:
        s = m.settings(d)
        s.mode, s.colors = "sw:static", ["#ff0000"]
    m.apply_all()
    m.engine.tick()
    m.suspend()
    for wake in (m.resume, m.reapply):
        modes, leds = len(b.calls("custom")), len(b.calls("leds"))
        wake()
        m.engine.tick()
        assert len(b.calls("leds")) >= leds + len(m.devices)
        assert len(b.calls("custom")) >= modes + len(m.devices)


def test_ram_group_forwards_invalidate():
    from syntra_studio.devices.ram_group import RamGroup

    class Stick:
        done = False

        def invalidate(self):
            self.done = True

    g = RamGroup.__new__(RamGroup)
    g.sticks = [Stick(), Stick()]
    g.invalidate()
    assert all(s.done for s in g.sticks)


# -------------------------------------------------------------------------------------- 6: HidHide
def test_restore_hidden_keeps_what_could_not_be_shown(tmp_path, monkeypatch):
    state = tmp_path / "hidhide.json"
    monkeypatch.setattr(vpad, "_state_file", lambda: state)
    monkeypatch.setattr(vpad, "hidhide_cli", lambda *a: (a[1] == "a", ""))
    vpad._save_hidden(["a", "b"])
    vpad.restore_hidden()
    assert vpad._load_hidden() == ["b"]
    pads = vpad.VirtualPads()
    pads.dll = type("Dll", (), {"__getattr__": lambda s, n: lambda *a: 0})()
    t = vpad._Target(1, "p", ["b"])
    pads._targets["p"] = t
    pads.remove("p")
    assert vpad._load_hidden() == ["b"]


# ---------------------------------------------------------------------------------------- 9: vigia
def test_stall_watch_arms_a_bounded_native_dump(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(perf.faulthandler, "dump_traceback_later", lambda s, **k: calls.append(("arm", s)))
    monkeypatch.setattr(perf.faulthandler, "cancel_dump_traceback_later", lambda: calls.append(("cancel",)))
    now = [100.0]
    with open(tmp_path / "crash.log", "w") as f:
        w = perf.StallWatch(dump_file=f, clock=lambda: now[0])
        w.beat(), w.beat()
        assert calls == [("arm", 2.0)]  # uma vez por segundo, não a cada batida
        now[0] += 1.1
        w.beat()
        assert calls[-1] == ("arm", 2.0) and len(calls) == 2
        w.suspend()
        now[0] += 1.1
        w.beat()
        assert calls[-1] == ("cancel",)  # suspendendo: não rearma
        w.resume()
        assert calls[-1] == ("arm", 2.0)
        f.write("x" * (perf.StallWatch.DUMP_MAX + 1)), f.flush()
        now[0] += 1.1
        w.beat()
        assert calls[-1] == ("cancel",)
        w.stop()


def test_stall_watch_labels_a_process_wide_stall(caplog):
    caplog.set_level(logging.WARNING, logger="syntra_studio.perf")
    now = [0.0]
    w = perf.StallWatch(limit=0.6, clock=lambda: now[0])
    now[0] = 3.0
    w.check(late=2.75)
    w.beat()
    texts = [r.getMessage() for r in caplog.records]
    assert any("vigia atrasado" in t for t in texts) and not any(" em: " in t for t in texts)


# --------------------------------------------------------------------------- 10: janela escondida
def test_hidden_window_does_not_refresh_the_page(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from syntra_studio.gui import app as gui

    qapp = QApplication.instance() or QApplication([])
    win = gui.MainWindow(Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=FakeBackend()))
    win.tray = None
    win.go("home")
    calls = []
    monkeypatch.setattr(win.home_page, "refresh", lambda *a: calls.append(1))
    win.hide()
    win._watch_state()
    assert not calls
    win.show()
    qapp.processEvents()
    assert calls
    win._quitting = True
    win.close()


def test_same_bad_file_is_backed_up_only_once(tmp_path):
    p = tmp_path / "profiles.json"
    p.write_text('{"profiles": [{"name": "sem id"}]}')
    ProfileStore(p), ProfileStore(p)
    assert len(_backups(tmp_path, "profiles")) == 1


def test_invalid_profile_settings_are_not_kept_raw(tmp_path):
    p = tmp_path / "profiles.json"
    bad = {"colors": 5, "mode": "sw:static"}
    p.write_text(json.dumps({"profiles": [
        {"id": "a", "name": "A", "sync_all": True, "global_settings": bad},
        {"id": "b", "name": "B", "devices": {"x": {"settings": bad}}}]}))
    store = ProfileStore(p)
    assert all(isinstance(prof.colors(), list) for prof in store.profiles)
    assert store.profiles[1].devices["x"].settings["colors"] != 5


def test_fan_backoff_grows_when_the_loop_fails_after_reading():
    built = []

    class Bad(_Backend):
        pass

    svc = FanService(Config(fans={"failsafe_temp": "x"}), backend_factory=lambda: built.append(1) or Bad(),
                     interval=0.01)
    svc.recover_backoff = 0.05
    svc.start()
    time.sleep(0.6)
    svc.stop()
    assert len(built) <= 5  # 0,05 + 0,1 + 0,2 + 0,4: sem a espera crescente seriam uns 12


def test_identify_callback_survives_a_failing_frame(monkeypatch):
    engine = fx.EffectEngine()
    d, other, called = _Fake(), _Fake(), []
    other.name = "outro"
    engine.set_job(d, fx.DeviceJob("static", [RGB(1, 2, 3)]))
    engine.blink(_Fake(), seconds=0.0, on_done=lambda: called.append(1))
    monkeypatch.setattr(fx, "render", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        engine.tick()
    assert called == [1]
