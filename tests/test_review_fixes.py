"""Correções da revisão de 23/12/2026: cada teste reproduz o defeito que existia na 0.9.32."""
import gc
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from syntra_studio import effects, optimizer, updater
from syntra_studio.color import RGB
from syntra_studio.config import DeviceSettings
from syntra_studio.gui.store import ProfileStore, UiPrefs


# -------------------------------------------------------------- atualizador
def _redirects(monkeypatch, steps):
    import email.message

    seen = []

    class Opener:
        def open(self, req, timeout=0):
            seen.append(req.full_url)
            msg = email.message.Message()
            code, location = steps[req.full_url]
            if location:
                msg["Location"] = location
            raise urllib.error.HTTPError(req.full_url, code, "x", msg, None)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: Opener())
    return seen


def test_update_check_follows_a_renamed_project(monkeypatch):
    new = "https://github.com/OutroDono/Syntra/releases"
    seen = _redirects(monkeypatch, {updater.RELEASES_PAGE: (301, f"{new}/latest"),
                                    f"{new}/latest": (302, f"{new}/tag/v9.9.9")})
    rel = updater.fetch_latest_without_api()
    assert len(seen) == 2 and rel.version == "9.9.9"
    assert rel.asset_url == f"{new}/download/v9.9.9/SyntraStudio-Setup-9.9.9.exe"


def test_update_check_never_leaves_github_and_never_loops(monkeypatch):
    _redirects(monkeypatch, {updater.RELEASES_PAGE: (302, "https://exemplo.invalid/releases/tag/v9.9.9")})
    with pytest.raises(RuntimeError):  # erro, e não "você está atualizado"
        updater.fetch_latest_without_api()
    seen = _redirects(monkeypatch, {updater.RELEASES_PAGE: (302, updater.RELEASES_PAGE)})
    with pytest.raises(RuntimeError):
        updater.fetch_latest_without_api()
    assert len(seen) == updater.MAX_HOPS


# ------------------------------------------------------------------ motor
class FlakyDevice:
    id, name, static_only = "x", "Aparelho", False

    def __init__(self, failures):
        from syntra_studio.devices.base import Zone

        self.zones, self.failures, self.sent, self.invalidated = [Zone("a", 3)], failures, 0, 0

    def invalidate(self):
        self.invalidated += 1

    def set_frame(self, _frame):
        if self.failures:
            self.failures -= 1
            raise OSError("USB ocupado")
        self.sent += 1


@pytest.mark.parametrize("effect", ["static", "rainbow"])
def test_one_usb_failure_does_not_drop_the_device(monkeypatch, effect):
    monkeypatch.setattr(effects, "RETRY_WAITS", (0.0, 0.0))
    errors = []
    engine = effects.EffectEngine(on_error=lambda d, e: errors.append(d.id))
    dev = FlakyDevice(1)
    engine.set_job(dev, effects.DeviceJob(effect, [RGB(1, 2, 3)]))
    engine.tick()
    engine.tick()
    assert dev.sent == 1 and dev.invalidated == 1 and not errors and "x" in engine._jobs


def test_a_dead_device_is_dropped_after_the_last_retry(monkeypatch):
    monkeypatch.setattr(effects, "RETRY_WAITS", (0.0, 0.0))
    errors = []
    engine = effects.EffectEngine(on_error=lambda d, e: errors.append(d.id))
    dev = FlakyDevice(99)
    engine.set_job(dev, effects.DeviceJob("static", [RGB(1, 2, 3)]))
    for _ in range(6):
        engine.tick()
    assert errors == ["x"] and "x" not in engine._jobs and dev.failures == 96


def test_retry_waits_before_trying_again():
    engine = effects.EffectEngine()
    dev = FlakyDevice(99)
    engine.set_job(dev, effects.DeviceJob("rainbow", [RGB(1, 2, 3)]))
    for _ in range(5):
        engine.tick()
    assert dev.failures == 98  # uma tentativa só: a próxima espera meio segundo


# ----------------------------------------------------------- apagar e acender
def test_lights_off_reaches_outputs_and_survives_a_restart(tmp_path):
    prefs = UiPrefs()
    s = DeviceSettings(mode="sw:rainbow", zones={"1": {"mode": "sw:static", "colors": ["#ff0000"]}})
    prefs.put_out("d", s)
    prefs.put_out("d", s)  # apagar de novo não pode guardar "apagado"
    prefs.lights_off = True
    assert s.mode == "sw:off" and s.zones == {}
    prefs.save(tmp_path / "ui.json")
    again = UiPrefs.load(tmp_path / "ui.json")
    assert again.lights_off
    again.light_up("d", s)
    assert s.mode == "sw:rainbow" and s.zones == {"1": {"mode": "sw:static", "colors": ["#ff0000"]}}
    assert again.lights_before == {}


def test_effect_chosen_in_the_dark_wins_over_the_saved_one():
    prefs = UiPrefs()
    s = DeviceSettings(mode="sw:rainbow")
    prefs.put_out("d", s)
    s.mode = "sw:breathing"
    prefs.light_up("d", s)
    assert s.mode == "sw:breathing"


def test_output_effects_are_never_lost_between_off_and_on():
    red, blue = {"mode": "sw:static", "colors": ["#ff0000"]}, {"mode": "sw:static", "colors": ["#0000ff"]}
    prefs = UiPrefs()
    s = DeviceSettings(mode="sw:rainbow", zones={"1": dict(red)})
    prefs.put_out("d", s)
    s.mode = "sw:breathing"  # escolheu um efeito no escuro e apagou de novo
    prefs.put_out("d", s)
    s.zones = {"2": dict(blue)}  # mexeu em outra saída com tudo apagado
    prefs.light_up("d", s)
    assert s.mode == "sw:breathing" and s.zones == {"1": red, "2": blue}


# ------------------------------------------------------------------ perfis
def test_updating_a_profile_keeps_unplugged_devices(tmp_path):
    from types import SimpleNamespace

    from syntra_studio.config import Config

    devs = [SimpleNamespace(id=i, name=i, type_name="Mouse", zones=[], resizable_zones=lambda: []) for i in ("a", "b")]
    manager = SimpleNamespace(config=Config(), devices=list(devs))
    manager.config.devices = {"a": DeviceSettings(mode="sw:rainbow"), "b": DeviceSettings(mode="sw:static")}
    store = ProfileStore(tmp_path / "profiles.json")
    p = store.create("X", manager)
    manager.devices = devs[1:]
    manager.config.devices["b"].mode = "sw:breathing"
    store.overwrite(p.id, manager)
    saved = ProfileStore(tmp_path / "profiles.json").get(p.id)
    assert saved.devices["a"].settings["mode"] == "sw:rainbow"
    assert saved.devices["b"].settings["mode"] == "sw:breathing"


# ----------------------------------------------------------------- limpeza
def test_cleaning_skips_a_folder_still_in_use(tmp_path):
    old = time.time()
    for name in ("_MEI1", "parada"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "a.dll").write_bytes(b"x" * 10)
        (tmp_path / name / "b.dll").write_bytes(b"x" * 10)
    later = old + 3 * 24 * 3600
    os.utime(tmp_path / "_MEI1" / "b.dll", (later, later))  # um arquivo novo: a pasta toda é de um programa aberto
    roots = lambda cid: [tmp_path] if cid == "temp" else []  # noqa: E731
    assert optimizer.scan(["temp"], roots, now=later).files == 2
    assert optimizer.clean(["temp"], roots, now=later).files == 2
    assert (tmp_path / "_MEI1" / "a.dll").exists() and not (tmp_path / "parada").exists()


def test_cleaning_keeps_files_from_today(tmp_path):
    (tmp_path / "a.tmp").write_bytes(b"x")
    roots = lambda cid: [tmp_path]  # noqa: E731
    assert optimizer.clean(["temp"], roots, now=time.time() + 23 * 3600).files == 0


@pytest.mark.skipif(sys.platform != "win32", reason="trava de arquivo do Windows")
def test_cleaning_skips_a_folder_with_an_open_file(tmp_path):
    folder = tmp_path / "aberta"
    folder.mkdir()
    (folder / "solto.txt").write_bytes(b"x")
    roots = lambda cid: [tmp_path]  # noqa: E731
    later = time.time() + 3 * 24 * 3600
    with open(folder / "preso.txt", "wb"):
        assert optimizer.scan(["temp"], roots, now=later).files == 0  # a lista não mostra o que a limpeza não apaga
        assert optimizer.clean(["temp"], roots, now=later).files == 0 and (folder / "solto.txt").exists()
    assert optimizer.clean(["temp"], roots, now=later).files == 2 and not folder.exists()


# --------------------------------------------------------- coleta de lixo
def test_garbage_is_collected_on_the_interface_thread():
    from syntra_studio.gui.gc_guard import YOUNG, InterfaceGC

    where = []

    class Loop:
        def __init__(self):
            self.me = self

        def __del__(self):
            where.append(threading.current_thread())

    assert not gc.isenabled()

    def work():
        for _ in range(YOUNG * 3):
            Loop()

    t = threading.Thread(target=work)
    t.start()
    t.join()
    assert where == []
    InterfaceGC.collect()
    assert len(where) >= YOUNG and set(where) == {threading.current_thread()}


# ------------------------------------------------------------------- fotos
def test_photo_list_is_asked_once_a_day(tmp_path, monkeypatch):
    from syntra_studio.gui import device_photos as dp

    monkeypatch.setattr(dp, "cache_dir", lambda: tmp_path)
    calls = []

    def fetch(url, headers=None):
        calls.append(url)
        if len(calls) == 2:
            raise OSError("sem internet")
        return b"[]", "etag"

    monkeypatch.setattr(dp, "_fetch", fetch)
    clock = [1_000_000.0]
    monkeypatch.setattr(dp.time, "time", lambda: clock[0])
    photos = dp.DevicePhotos(UiPrefs())
    photos._update_index()
    photos._update_index()
    photos.stop()
    photos = dp.DevicePhotos(UiPrefs())  # reabriu o app no mesmo dia
    photos._update_index()
    assert len(calls) == 1
    clock[0] += 25 * 3600
    with pytest.raises(OSError):
        photos._update_index()
    photos._update_index()  # falhou agora há pouco: não insiste
    assert len(calls) == 2
    clock[0] += 2 * 3600
    photos._update_index()
    assert len(calls) == 3 and json.loads((tmp_path / "biblioteca.json").read_text("utf-8"))["checked"] == clock[0]
    photos.stop()


# ---------------------------------------------------------- segundo plano
@pytest.fixture
def quiet_hotplug(monkeypatch):
    from syntra_studio import hotplug

    monkeypatch.setattr(hotplug, "enabled", True)
    monkeypatch.setattr(hotplug, "_changed_at", time.monotonic() - 60)
    monkeypatch.setattr(hotplug, "_ports_at", float("-inf"))
    return hotplug


def test_device_lists_are_reread_only_after_a_change(quiet_hotplug, monkeypatch):
    from serial.tools import list_ports

    reads = []
    monkeypatch.setattr(list_ports, "comports", lambda: reads.append(1) or [])
    hp = quiet_hotplug
    assert hp.interval(2.0) == hp.SAFETY_S
    hp.serial_ports(), hp.serial_ports()
    assert len(reads) == 1
    hp.changed()  # o Windows avisou: relê já, e volta ao ritmo rápido por alguns segundos
    hp.serial_ports()
    assert len(reads) == 2 and hp.interval(2.0) == 2.0


def test_without_the_window_lists_keep_the_old_pace(monkeypatch):
    from syntra_studio import hotplug

    monkeypatch.setattr(hotplug, "enabled", False)
    monkeypatch.setattr(hotplug, "_changed_at", time.monotonic() - 999)
    assert hotplug.interval(2.0) == 2.0


def test_process_names_are_read_only_when_something_opened_or_closed(monkeypatch):
    from syntra_studio import games

    ids, reads = [b"1234"], []
    monkeypatch.setattr(games.sys, "platform", "win32")
    monkeypatch.setattr(games, "_last_scan", (b"", 0.0, set()))
    monkeypatch.setattr(games, "_process_ids", lambda: ids[0])
    monkeypatch.setattr(games, "_scan_names", lambda: reads.append(1) or {"a.exe"})
    assert games.scan_processes() == {"a.exe"} == games.scan_processes()
    assert len(reads) == 1
    ids[0] = b"12345678"
    games.scan_processes()
    assert len(reads) == 2
    ids[0] = b""  # o Windows não respondeu: lê a lista inteira, como antes
    games.scan_processes(), games.scan_processes()
    assert len(reads) == 4


def test_wheel_guard_works_from_the_native_window():
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QScrollArea, QSlider, QVBoxLayout, QWidget

    from syntra_studio.gui.wheel_guard import install

    app = QApplication.instance() or QApplication([])
    inner = QWidget()
    lay = QVBoxLayout(inner)
    slider = QSlider(Qt.Horizontal)
    slider.setRange(0, 100), slider.setValue(50)
    lay.addWidget(slider)
    lay.addSpacing(3000)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(inner)
    area.resize(300, 200)
    area.show()
    app.processEvents()
    install(area.windowHandle())
    glob = QPointF(slider.mapToGlobal(slider.rect().center()))
    local = QPointF(area.mapFromGlobal(glob.toPoint()))
    app.sendEvent(area.windowHandle(), QWheelEvent(local, glob, QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                                                   Qt.NoScrollPhase, False))
    app.processEvents()
    assert slider.value() == 50 and area.verticalScrollBar().value() > 0
    area.close()
