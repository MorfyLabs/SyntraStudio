"""Testes da interface Syntra Studio: armazenamento, limitação de envio e a janela."""

from syntra_studio.gui import dialogs  # noqa: E402
import json
import os

import pytest

from syntra_studio.config import Config
from syntra_studio.devices.openrgb_fake import FakeBackend
from syntra_studio.gui.store import ProfileStore, UiPrefs
from syntra_studio.manager import Manager


def manager(tmp_path, backend=None):
    m = Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=backend or FakeBackend())
    m.scan()
    return m


def by_name(m, part):
    return next(d for d in m.devices if part in d.name)


# ------------------------------------------------------------- preferências
def test_prefs_roundtrip_and_recent_colors(tmp_path):
    p = UiPrefs(theme="light", reduce_motion=True)
    for c in ["#FF0000", "00ff00", "#ff0000", "inválida"]:
        p.add_recent(c)
    assert p.recent_colors == ["#ff0000", "#00ff00"]
    p.set_device("openrgb:x", name="Placa", icon="motherboard")
    p.set_zone("openrgb:x", 1, name="Bomba do WC", kind="pump")
    p.all_excluded = ["openrgb:y"]
    p.save(tmp_path / "ui.json")
    q = UiPrefs.load(tmp_path / "ui.json")
    assert (q.theme, q.reduce_motion, q.recent_colors) == ("light", True, ["#ff0000", "#00ff00"])
    assert q.device_name("openrgb:x", "?") == "Placa" and q.device_icon("openrgb:x", "gpu") == "motherboard"
    assert q.zone_meta("openrgb:x", 1) == {"name": "Bomba do WC", "kind": "pump"} and q.all_excluded == ["openrgb:y"]
    q.set_device("openrgb:x", name=None)  # apagar volta ao nome original
    assert q.device_name("openrgb:x", "Original") == "Original"


def test_prefs_tolerate_bad_file(tmp_path):
    (tmp_path / "ui.json").write_text('{"theme": "rosa", "recent_colors": ["#12345", 7]}', encoding="utf-8")
    q = UiPrefs.load(tmp_path / "ui.json")
    assert q.theme == "syntra" and q.recent_colors == []
    (tmp_path / "ui.json").write_text("{quebrado", encoding="utf-8")
    assert UiPrefs.load(tmp_path / "ui.json").theme == "syntra"


# -------------------------------------------------------------------- perfis
def test_profile_create_persist_and_reapply(tmp_path):
    m = manager(tmp_path)
    mouse, mb = by_name(m, "G502"), by_name(m, "B550")
    m.settings(mouse).mode, m.settings(mouse).colors = "sw:static", ["#ff0000", "#000000"]
    m.resize_zones(mb, {1: 20})
    store = ProfileStore(tmp_path / "profiles.json")
    p = store.create("Noite", m)
    assert p.devices[mb.id].zones == [6, 20]

    m.settings(mouse).colors = ["#0000ff", "#000000"]
    m.resize_zones(mb, {1: 3})
    store2 = ProfileStore(tmp_path / "profiles.json")  # relido do disco
    report = ProfileStore.apply(store2.profiles[0], m)
    assert len(report.applied) == 3 and not report.missing and not report.failed
    assert m.settings(mouse).colors[0] == "#ff0000"
    assert mb.zones[1].led_count == 20
    assert store2.profiles[0].colors()[0] == "#ff0000"


def test_profile_missing_device_and_partial_failure(tmp_path):
    m = manager(tmp_path)
    mouse, ram = by_name(m, "G502"), by_name(m, "Corsair")
    p = ProfileStore(tmp_path / "profiles.json").create("Tudo", m)
    m.devices = [d for d in m.devices if d is not ram]  # a memória sumiu
    mouse.set_brightness = lambda v: (_ for _ in ()).throw(OSError("USB ocupado"))
    report = ProfileStore.apply(p, m)
    assert report.missing == [ram.name]
    assert report.failed[0][0] == mouse.name and "USB ocupado" in report.failed[0][1]
    assert by_name(m, "B550").name in report.applied  # os demais continuam


def test_profile_rename_duplicate_delete(tmp_path):
    m = manager(tmp_path)
    store = ProfileStore(tmp_path / "profiles.json")
    a = store.create("A", m)
    b = store.create("A", m)
    assert b.name == "A (2)"
    store.rename(b.id, "a")
    assert store.get(b.id).name != "A"
    c = store.duplicate(a.id)
    assert c.name == "A (cópia)" and c.devices.keys() == a.devices.keys() and c.id != a.id
    c.devices[next(iter(c.devices))].settings["mode"] = "sw:off"
    assert a.devices[next(iter(a.devices))].settings["mode"] != "sw:off"
    assert store.delete(a.id) and store.get(a.id) is None
    saved = json.loads((tmp_path / "profiles.json").read_text(encoding="utf-8"))
    assert sorted(p["name"] for p in saved["profiles"]) == sorted([store.get(b.id).name, "A (cópia)"])


def test_profile_ignores_invalid_entries(tmp_path):
    (tmp_path / "profiles.json").write_text(json.dumps({"profiles": [{"name": "sem id"}, {
        "id": "x", "name": "ok", "devices": {"openrgb:x": {"name": "Teclado", "settings": {"mode": "sw:off", "lixo": 1}}}}]}),
        encoding="utf-8")
    assert [p.name for p in ProfileStore(tmp_path / "profiles.json").profiles] == ["ok"]


# ---------------------------------------------------------- interface (Qt)
@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def _wait(qapp, cond, ms=3000):
    import time

    from PySide6.QtCore import QEventLoop

    t0 = time.monotonic()
    while not cond() and time.monotonic() - t0 < ms / 1000:
        qapp.processEvents(QEventLoop.AllEvents, 20)
    return cond()


def test_throttle_sends_final_value(qapp):
    from PySide6.QtWidgets import QWidget

    from syntra_studio.gui.widgets import Throttle

    host = QWidget()
    sent = []
    th = Throttle(host, 40)
    for v in range(10):
        th.call("k", lambda v=v: sent.append(v))
    assert sent == [0]
    assert _wait(qapp, lambda: sent[-1] == 9)
    assert len(sent) == 2
    th.flush("k", lambda: sent.append("final"))
    assert sent[-1] == "final"


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # fora do Windows as preferências ficam aqui
    from syntra_studio.gui import app as gui

    m = Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=FakeBackend())
    win = gui.MainWindow(m)
    win.tray = None
    win.show()
    win.scan()
    assert _wait(qapp, lambda: not win.scanning and len(win.devices) == 3)
    yield win
    win._quitting = True
    win.close()


def idle(qapp, win):
    assert _wait(qapp, lambda: win.worker.pending == 0)


def test_all_devices_applies_to_included_only(qapp, window):
    win = window
    mouse, mb, ram = win.devices
    win.set_included(ram.id, False)
    g = win.manager.config.global_settings
    g.mode, g.colors = "sw:breathing", ["#00ff88", "#000000"]
    win.apply_to_all(final=True)
    idle(qapp, win)
    assert win.manager.settings(mouse).mode == "sw:breathing" and win.manager.settings(mb).colors[0] == "#00ff88"
    assert win.manager.settings(ram).mode != "sw:breathing"  # fora do "Todos"
    assert win.prefs.all_excluded == [ram.id]


def test_device_page_rename_icon_and_zone_own_effect(qapp, window):
    win = window
    mb = win.devices[1]
    win.go(f"dev:{mb.id}")
    page = win.device_page
    assert page.device is mb and page.title.text() == mb.name
    page.title.setText("Placa-mãe MSI")
    page._rename()
    assert win.nav_items[f"dev:{mb.id}"].text() == "Placa-mãe MSI"
    page._set_icon("motherboard")
    assert win.device_icon(mb) == "motherboard"
    row = page.zone_rows[1]  # header ARGB configurável
    row._set_kind("pump")
    row.name.setText("Bomba do WC")
    row._rename()
    assert win.prefs.zone_meta(mb.id, 1) == {"kind": "pump", "name": "Bomba do WC"}
    row.own.setChecked(True)
    idle(qapp, win)
    assert "1" in win.manager.settings(mb).zones and row.editor_box is not None
    # modo do aparelho: efeito por saída fica indisponível (o firmware controla tudo)
    page.editor.hw.setCurrentIndex(page.editor.hw.findData("hw:mode1"))
    idle(qapp, win)
    assert not row.own.isEnabled() and row.editor_box is None


def test_window_partial_failure_marks_device(qapp, window):
    win = window
    mouse, mb, _ram = win.devices
    mouse.set_brightness = lambda v: (_ for _ in ()).throw(OSError("dispositivo desconectado"))
    win.apply_to_all(final=True)
    win._submit_apply([d.id for d in win.devices], "ok")
    idle(qapp, win)
    assert "desconectado" in win.device_errors.get(mouse.id, "")
    assert mb.id not in win.device_errors
    assert "2 de 3" in win.toast_box.text()


def test_lights_off_and_on_restores_modes(qapp, window):
    win = window
    mouse = win.devices[0]
    win.manager.settings(mouse).mode = "sw:breathing"
    win.toggle_lights()
    idle(qapp, win)
    assert all(win.manager.settings(d).mode == "sw:off" for d in win.devices) and not win.lights_on
    win.toggle_lights()
    idle(qapp, win)
    assert win.manager.settings(mouse).mode == "sw:breathing" and win.lights_on


def test_profile_applies_through_window(qapp, window):
    win = window
    mouse = win.devices[0]
    win.manager.settings(mouse).mode = "sw:rainbow"
    p = win.profiles.create("Teste", win.manager)
    win.manager.settings(mouse).mode = "sw:off"
    win.apply_profile(p)
    idle(qapp, win)
    assert _wait(qapp, lambda: win.current_profile == p.id)  # o aviso "pronto" chega depois da fila esvaziar
    assert win.manager.settings(mouse).mode == "sw:rainbow"


def test_bell_shows_update_and_themes(qapp, window):
    win = window
    rel = type("R", (), {"version": "9.9.9", "notes": "novidades", "asset_url": "", "page_url": "http://x"})()
    win.updates._on_found(rel, True)
    assert win.titlebar.bell.has_news
    win.updates._on_found(None, False)
    assert not win.titlebar.bell.has_news
    for choice in ("light", "black", "syntra"):
        win.set_theme_choice(choice)
    for key in ["all", "canvas", "games", "fans", "profiles", "settings"] + [f"dev:{d.id}" for d in win.devices]:
        win.go(key)
        qapp.processEvents()
        assert not win.grab().isNull()  # desenha tudo: pega erros dentro de paintEvent
    assert win.current == f"dev:{win.devices[-1].id}"


def test_fans_page_modes_reach_hardware(qapp, window):
    from syntra_studio.fans import FanChannel, FanService, Temp

    class Fake:
        def __init__(self):
            self.sets, self.defaults = [], []

        def read(self):
            return ([FanChannel("/lpc/c/control/2", "System Fan #1", "placa", 1050, 40, 0, 100),
                     FanChannel("/lpc/c/control/3", "System Fan #2", "placa", 650, 35, 0, 100)],
                    [Temp("/lpc/c/temperature/0", "CPU", "placa", 47.0)])

        def set_percent(self, cid, v):
            self.sets.append((cid, v))

        def set_default(self, cid):
            self.defaults.append(cid)

        def close(self):
            pass

    win = window
    fake = Fake()
    win.fans = FanService(win.manager.config, backend_factory=lambda: fake, interval=0.05)
    win.fans.start()
    assert _wait(qapp, lambda: win.fans.snapshot().available)
    win.go("fans")
    page = win.fans_page
    page.refresh()
    assert list(page.cards) == ["/lpc/c/control/2", "/lpc/c/control/3"]
    assert list(page.fan_panels) == ["/lpc/c/control/2", "/lpc/c/control/3"]
    assert page.selected == "/lpc/c/control/2"  # a primeira fan já abre no painel de controles
    row = page.rows["/lpc/c/control/2"]
    assert page.tiles and not win.grab().isNull()  # sensores em cards por componente
    row._mode("fixed")
    row._put(fixed=65.0)
    assert _wait(qapp, lambda: ("/lpc/c/control/2", 65.0) in fake.sets)
    row._mode("auto")
    assert _wait(qapp, lambda: "/lpc/c/control/2" in fake.defaults)

    group = page._merge_fan_entries("/lpc/c/control/3", "/lpc/c/control/2")
    assert group in win.manager.config.fans["fan_dashboard"]["groups"]
    assert list(page.fan_panels) == [group]
    page._split_fan_panel(group)
    assert set(page.fan_panels) == {"/lpc/c/control/2", "/lpc/c/control/3"}
    page._open("/lpc/c/control/2")
    assert "/lpc/c/control/2" in page.rows  # as opções continuam funcionais após agrupar/separar
    win.fans.stop()


def test_profile_apply_preserves_sensor_dashboard_preferences(tmp_path):
    m = manager(tmp_path)
    current_layout = {
        "order": ["cpu"],
        "components": {"cpu": {"color": "#ff00aa"}},
        "groups": {},
    }
    m.config.fans = {"failsafe_temp": 80, "sensor_dashboard": current_layout,
                     "components": {"ITE": "Controlador"}}
    store = ProfileStore(tmp_path / "profiles.json")
    profile = store.create("Antigo", m)
    profile.fans.pop("sensor_dashboard")
    profile.fans.pop("components")
    m.config.fans["sensor_dashboard"]["components"]["cpu"]["color"] = "#00ffaa"
    ProfileStore.apply(profile, m)
    assert m.config.fans["sensor_dashboard"]["components"]["cpu"]["color"] == "#00ffaa"
    assert m.config.fans["components"] == {"ITE": "Controlador"}


def test_profile_apply_preserves_both_sensor_and_fan_dashboards(tmp_path):
    m = manager(tmp_path)
    m.config.fans = {
        "failsafe_temp": 80,
        "sensor_dashboard": {"order": ["cpu"], "components": {"cpu": {"color": "#ff00aa"}}, "groups": {}},
        "fan_dashboard": {"order": ["fan-a"], "components": {"fan-a": {"color": "#00ffaa"}}, "groups": {}},
    }
    store = ProfileStore(tmp_path / "profiles.json")
    profile = store.create("Base", m)
    profile.fans.pop("sensor_dashboard")
    profile.fans.pop("fan_dashboard")
    m.config.fans["sensor_dashboard"]["components"]["cpu"]["color"] = "#aabbcc"
    m.config.fans["fan_dashboard"]["components"]["fan-a"]["color"] = "#ccbbaa"
    ProfileStore.apply(profile, m)
    assert m.config.fans["sensor_dashboard"]["components"]["cpu"]["color"] == "#aabbcc"
    assert m.config.fans["fan_dashboard"]["components"]["fan-a"]["color"] == "#ccbbaa"


def test_profile_keeps_fan_curves(tmp_path):
    m = manager(tmp_path)
    m.config.fans = {"failsafe_temp": 80, "controls": {"c/2": {"mode": "curve", "curve": [[30, 20], [70, 90]]}}}
    store = ProfileStore(tmp_path / "profiles.json")
    p = store.create("Gamer", m)
    m.config.fans["controls"]["c/2"]["mode"] = "auto"
    ProfileStore.apply(ProfileStore(tmp_path / "profiles.json").profiles[0], m)
    assert m.config.fans["controls"]["c/2"]["mode"] == "curve" and m.config.fans["failsafe_temp"] == 80
    assert store.duplicate(p.id).fans == p.fans


def test_games_cards_open_and_close_detail(qapp, window):
    win = window
    win.go("games")
    page = win.games_page
    page.select("cs2")
    from PySide6.QtCore import QAbstractAnimation

    done = lambda: page.expander.h.state() != QAbstractAnimation.Running  # noqa: E731
    assert _wait(qapp, lambda: done() and page.expander.height() > 100)  # abriu animando
    opened = page.expander.height()
    qapp.processEvents()
    assert page.expander.height() == opened  # sem pulo depois de terminar
    assert page.expander.content.info.id == "cs2"
    page.select("dota2")  # mesma fileira: só troca o conteúdo
    assert _wait(qapp, lambda: page.selected == "dota2" and done() and page.expander.height() > 100)
    page.select("dota2")  # clicar de novo fecha
    assert _wait(qapp, lambda: page.expander.content is None)
    assert not win.grab().isNull()


def test_canvas_page_layout_and_use_all(qapp, window):
    win = window
    win.go("canvas")
    page = win.canvas_page
    page.rebuild()
    zones = list(page.view._zones())
    assert zones  # todo dispositivo com LEDs ganhou lugar no canvas
    d, zi, z, r = zones[0]
    page.select((d, zi))
    page._shape("ring")
    assert win.manager.canvas.rect(d.id, zi)["shape"] == "ring"
    page._source("plasma")
    page._use_all()
    idle(qapp, win)
    assert all(win.manager.settings(x).mode == "sw:canvas" for x in win.included_devices())
    assert not win.grab().isNull()


def test_card_panel_animation_has_no_jumps(qapp, window):
    """"Editar efeitos" abre as opções dentro do card do topo: a grade desce e sobe sem ir e voltar."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    win = window
    win.resize(1500, 760)
    win.go("games")
    page = win.games_page
    page._filter("all")
    _wait(qapp, lambda: False, 200)
    below = page.cards[min(len(page.cards) - 1, 2 * page._cols)]
    vp = next(w for w in page.findChildren(QScrollArea)).viewport()
    pts = []
    page.expander.h.valueChanged.connect(lambda *_: pts.append(below.mapTo(vp, QPoint(0, 0)).y()))
    page.hero._edit()
    _wait(qapp, lambda: False, 700)
    assert page.expander.content is not None and page.hero.isAncestorOf(page.expander.content)
    opened = len(pts)
    page.hero._edit()  # o mesmo botão recolhe
    _wait(qapp, lambda: False, 700)
    assert page.expander.content is None
    for part in (pts[:opened], pts[opened:]):
        for j in range(2, len(part)):
            assert (part[j] - part[j - 1]) * (part[j - 1] - part[j - 2]) >= -4, f"a grade foi e voltou: {part[j-2:j+1]}"


def test_power_off_device_and_single_output(qapp, window):
    win = window
    mouse, mb = win.devices[0], win.devices[1]
    win.manager.settings(mouse).mode = "sw:breathing"
    win.toggle_device_power(mouse)
    idle(qapp, win)
    assert win.manager.settings(mouse).mode == "sw:off" and mouse.id in win.prefs.all_excluded
    win.toggle_device_power(mouse)
    idle(qapp, win)
    assert win.manager.settings(mouse).mode == "sw:breathing" and mouse.id not in win.prefs.all_excluded
    win.go(f"dev:{mb.id}")
    row = win.device_page.zone_rows[0]
    row._toggle_power()
    idle(qapp, win)
    assert win.manager.settings(mb).zones[str(row.zi)]["mode"] == "sw:off" and row.power.isChecked()
    row._toggle_power()
    assert str(row.zi) not in (win.manager.settings(mb).zones or {})


def test_ucal_calibration_page_maps_clicked_key(qapp, window):
    from syntra_studio.devices import ucal

    class IO:
        def __init__(self):
            self.sent = []

        def send(self, reports):
            self.sent.append(reports[2])

        def close(self):
            pass

    win = window
    io = IO()
    kb = ucal.UcalProDevice(io, win.manager.config.ucal_map)
    win.devices.append(kb)
    win._rebuild_device_nav()
    win.go(f"dev:{kb.id}")
    cal = win.device_page.ucal
    assert cal is not None and not win.grab().isNull()
    cal._light()  # acende o slot 0 sozinho
    idle(qapp, win)
    assert io.sent and io.sent[-1][8] == 255 and sum(io.sent[-1][8:134]) == 255
    cal._clicked(kb.zones[0].keys.index("Escape"))  # a pessoa diz que foi o Esc
    idle(qapp, win)
    assert win.manager.config.ucal_map == {"Escape": 0} and cal.slot == 1
    cal._undo()
    assert win.manager.config.ucal_map == {}


def test_games_installed_first_and_search(qapp, window):
    win = window
    win.go("games")
    page = win.games_page
    win.games._snap.running = set()  # jogo aberto no PC (ex.: CS2) não pode mexer na ordem do teste
    win.games._snap.installed = {"valorant", "rust"}
    page.refresh()
    ids = [c.info.id for c in page.shown()]
    assert ids[:2] == ["valorant", "rust"]  # instalados sobem, na ordem de sempre
    assert sorted(ids) == ["rust", "valorant"]  # "Meus jogos": só os instalados ou ligados
    page._filter("all")
    page.search.setText("elden")
    assert [c.info.id for c in page.shown()] == ["eldenring"] and not page.empty.isVisible()
    page.search.setText("PoKéMoN")
    assert page.shown() == [] and page.empty.isVisibleTo(page)
    page.search.setText("")
    assert len(page.shown()) == len(page.cards)


def test_layers_box_adds_edits_and_removes(qapp, window):
    from syntra_studio.gui.layers_box import LayersBox

    win = window
    dev = win.devices[0]
    calls = []
    box = LayersBox(win, dev, calls.append)
    box._add({"type": "reactive", "color": "#ffffff", "duration": 0.5})
    box._add({"type": "ripple", "color": "#00e5ff", "duration": 0.9})
    assert [x["type"] for x in win.manager.settings(dev).layers] == ["reactive", "ripple"]
    box._set(0, "color", "#ff0000")
    box._remove(1)
    assert win.manager.settings(dev).layers == [{"type": "reactive", "color": "#ff0000", "duration": 0.5}]
    assert calls and box.rows.count() == 1


def test_canvas_gallery_picks_effect(qapp, window):
    win = window
    win.go("canvas")
    page = win.canvas_page
    page.gallery.tiles["neon_sunset"].click()
    assert win.manager.canvas.source == "neon_sunset" and page.gallery.tiles["neon_sunset"].isChecked()
    page.kind.set_value("screen")
    page._kind("screen")
    assert win.manager.canvas.source == "screen" and not page.gallery.isVisibleTo(page)
    page._kind("fx")
    assert win.manager.canvas.source == "neon_sunset"  # volta para o último efeito
    page.tick()


def test_overlay_page_and_window(qapp, window, monkeypatch):
    from syntra_studio import fans
    from tests.test_overlay import M

    win = window
    monkeypatch.setattr(win.fans, "snapshot", lambda: fans.Snapshot(metrics=M))
    monkeypatch.setattr(win.overlay.fps, "start", lambda: False)
    from syntra_studio import rtss
    monkeypatch.setattr(rtss, "running", lambda: False)  # sem RivaTuner: usa a janela própria
    monkeypatch.setattr(rtss, "installed", lambda: False)
    win.go("overlay")
    page = win.overlay_page
    page.tick(force=True)
    assert [r[0] for r in page.preview.rows][:3] == ["FPS", "GPU", "CPU"]
    page.checks["gpu_power"].setChecked(True)
    assert "gpu_power" in win.overlay.cfg["items"]
    page.only.setChecked(False)  # sempre visível (fora de jogo também)
    page.master.setChecked(True)
    assert win.overlay.enabled and win.overlay.window.isVisible()
    page.master.setChecked(False)
    assert not win.overlay.window.isVisible() and not win.manager.config.overlay["enabled"]
    page._preset("neon")
    assert win.overlay.cfg["font"] == "Bahnschrift" and page.font.currentText() == "Bahnschrift"
    page._move(0, 1)
    assert win.overlay.cfg["order"][:2] == ["gpu", "fps"]
    page._name("gpu", "RTX 3080")
    page.tick(force=True)
    assert page.preview.rows[0][0] == "RTX 3080"
    page.layout_chips.set_value("horizontal")
    page._set("layout", "horizontal")
    page.tick(force=True)
    assert page.preview.width() > page.preview.height() * 3  # tudo numa linha só


def test_round5_preview_size_stays_fixed_and_video_player_is_set_to_loop(qapp, window):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QSizePolicy

    page = window.round5_page
    assert page.preview.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored
    assert page.preview.sizePolicy().verticalPolicy() == QSizePolicy.Ignored
    assert page.player.loops() == page.player.Loops.Infinite

    frame = QImage(480, 480, QImage.Format.Format_RGB32)
    frame.fill(0xFF336699)
    page._preview_frame = frame
    page._render_preview()
    qapp.processEvents()
    first_size = page.preview.size()

    for _ in range(12):
        page._render_preview()
        qapp.processEvents()

    assert page.preview.size() == first_size
    assert isinstance(first_size, QSize)



def test_round5_layout_editor_adds_positions_and_persists_custom_widgets(qapp, window):
    page = window.round5_page

    # O canvas inicia com os quatro indicadores térmicos/RPM e um texto livre.
    assert len(page._layout_text_items) == 5
    assert {item.spec["type"] for item in page._layout_text_items} == {
        "cpu_temp", "gpu_temp", "pump_rpm", "fan_rpm", "text",
    }

    page._add_element("text")
    assert len(page._layout_text_items) == 6

    item = next(item for item in page._layout_text_items if item.isSelected())
    item.setPos(132, 176)
    page.layout_label_edit.setText("KAYKY PC")
    page.layout_font_size.setValue(26)
    page._apply_layout_properties()

    saved = window.manager.config.round5["layout"]["items"]
    persisted = next(spec for spec in saved if spec["id"] == item.spec["id"])
    assert persisted["text"] == "KAYKY PC"
    assert persisted["font_size"] == 26
    assert persisted["x"] == 132
    assert persisted["y"] == 176

    rendered = page._render_layout_image()
    assert not rendered.isNull()
    assert (rendered.width(), rendered.height()) == (480, 480)


def test_round5_render_profiles_and_automatic_rotation_controls(qapp, window):
    from syntra_studio.round5 import resolve_display_rotation

    page = window.round5_page
    assert page.render_mode_combo.currentData() == "balanced"
    assert page.rotation.currentData() == "auto"
    assert resolve_display_rotation(90, "auto") == 270

    page.render_mode_combo.setCurrentIndex(page.render_mode_combo.findData("highQuality"))
    page._render_mode_changed()
    assert window.manager.config.round5["render_mode"] == "highQuality"
    assert window.round5.render_mode() == "highQuality"

    page.rotation.setCurrentIndex(page.rotation.findData(90))
    page._rotation_changed()
    assert window.manager.config.round5["rotation"] == 90



def test_round5_static_image_overlay_refreshes_sensor_frame(qapp, window, tmp_path):
    from pathlib import Path
    from PySide6.QtGui import QImage
    from syntra_studio.round5 import Round5Status

    win = window
    page = win.round5_page
    win.round5._set_status(Round5Status(
        detected=True, port="COM9", model="TXW818-ST7701S-4.0inch",
        firmware="3.1", width=480, height=480,
        max_frame_kb=60, live_rate=30,
    ))
    frame = QImage(480, 480, QImage.Format.Format_RGB32)
    frame.fill(0xFF202020)
    page._source_image = frame
    page._selected_path = Path(tmp_path / "static.png")
    page._sending = True
    page.show_overlay.setChecked(True)

    assert page._layout_refresh_timer.isActive()
    page._layout_timer_tick()
    assert win.round5._frame_pending
    assert win.round5._latest_frame is not None

    page._stop()
    assert not page._layout_refresh_timer.isActive()


def test_round5_rotates_the_complete_frame_only_for_lcd_output(qapp, window):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage
    from syntra_studio.round5 import Round5Status

    win = window
    page = win.round5_page
    win.round5._set_status(Round5Status(
        detected=True, port="COM9", model="TXW818-ST7701S-4.0inch",
        firmware="3.1", width=50, height=50,
    ))
    frame = QImage(50, 50, QImage.Format.Format_ARGB32)
    frame.fill(QColor("#000000"))
    frame.setPixelColor(0, 0, QColor("#FFFFFF"))

    # A prévia continua na orientação lógica; a transformação vai ao framebuffer enviado.
    preview = frame.copy()
    page.rotation.setCurrentIndex(page.rotation.findData("auto"))
    rotated = page._apply_display_rotation(frame)
    assert rotated.size() == QSize(50, 50)
    assert rotated.pixelColor(0, 0) != QColor("#FFFFFF")
    assert preview.pixelColor(0, 0) == QColor("#FFFFFF")

    page.rotation.setCurrentIndex(page.rotation.findData(0))
    unrotated = page._apply_display_rotation(frame)
    assert unrotated.pixelColor(0, 0) == QColor("#FFFFFF")

def test_overlay_hotkey_records_any_combination(qapp, window):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    win = window
    win.go("overlay")
    hk = win.overlay_page.hotkey
    hk.click()
    hk.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_F9, Qt.AltModifier, 0x78, 0x78, 0, "", False, 1))
    assert win.overlay.cfg["hotkey"] == "Alt+F9" and win.overlay.cfg["hotkey_vk"] == 0x78


def test_pawnio_missing_shows_general_banner(qapp, window, monkeypatch):
    from syntra_studio import drivers

    win = window
    monkeypatch.setattr(drivers, "pawnio_installed", lambda: False)
    win._check_pawnio()
    assert win.driver_bar.isVisibleTo(win) and "PawnIO" in win.driver_bar.text.text()
    monkeypatch.setattr(drivers, "pawnio_installed", lambda: True)
    win._check_pawnio()
    assert not win.driver_bar.isVisibleTo(win)


def test_settings_shows_drivers(qapp, window, monkeypatch):
    from syntra_studio import drivers, rtss

    win = window
    monkeypatch.setattr(drivers, "pawnio_installed", lambda: False)
    monkeypatch.setattr(rtss, "installed", lambda: True)
    win.go("settings")
    page = win.settings_page
    page.show_tab("integrations")
    assert "não instalado" in page.drv_rows["pawnio"][1].text() and page.drv_rows["pawnio"][2].isVisibleTo(page)
    assert not page.drv_rows["rtss"][2].isVisibleTo(page)


def test_round5_page_migrates_single_rotation_to_lcd_and_preview_keys(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from syntra_studio.gui import app as gui

    cfg = Config()
    cfg.round5 = {"rotation": 180, "rotation_auto_migrated": True}
    m = Manager(cfg, config_path=tmp_path / "config.json", openrgb_backend=FakeBackend())
    win = gui.MainWindow(m)
    win.tray = None
    try:
        page = win.round5_page
        assert m.config.round5["rotation_lcd"] == 180
        assert m.config.round5["rotation_preview"] == 0
        assert m.config.round5["schema"] == 2
        assert page.rotation.currentData() == 180
        page.rotation.setCurrentIndex(page.rotation.findData(270))
        assert m.config.round5["rotation_lcd"] == 270 and m.config.round5["rotation"] == 270
        assert (tmp_path / "config.json").is_file()
    finally:
        win._quitting = True
        win.close()


def test_round5_preview_and_lcd_rotation_are_independent(qapp, window):
    from PySide6.QtGui import QColor, QImage
    from syntra_studio.round5 import Round5Status

    win = window
    page = win.round5_page
    win.round5._set_status(Round5Status(
        detected=True, port="COM9", model="TXW818-ST7701S-4.0inch",
        firmware="3.1", width=50, height=50, max_frame_kb=60, live_rate=30,
    ))
    frame = QImage(50, 50, QImage.Format.Format_ARGB32)
    frame.fill(QColor("#000000"))
    frame.setPixelColor(0, 0, QColor("#FFFFFF"))
    page._preview_frame = frame
    cfg = win.manager.config.round5

    # Girar só na tela: grava rotation_preview, não mexe em rotation_lcd nem no quadro do LCD.
    page.rotation.setCurrentIndex(page.rotation.findData(0))
    page.preview_rotation.setCurrentIndex(page.preview_rotation.findData(90))
    assert cfg["rotation_preview"] == 90
    assert cfg["rotation_lcd"] == 0 and cfg["rotation"] == 0
    assert page._preview_rotation_angle() == 90
    assert page._apply_display_rotation(frame).pixelColor(0, 0) == QColor("#FFFFFF")

    # Girar só no WC: grava rotation_lcd, não mexe em rotation_preview.
    page.preview_rotation.setCurrentIndex(page.preview_rotation.findData(0))
    page.rotation.setCurrentIndex(page.rotation.findData(180))
    assert cfg["rotation_lcd"] == 180 and cfg["rotation"] == 180
    assert cfg["rotation_preview"] == 0
    assert page._apply_display_rotation(frame).pixelColor(49, 49) == QColor("#FFFFFF")
    assert page._preview_rotation_angle() == 0



def test_round5_layout_editor_offers_the_whole_sensor_catalog_and_edits_every_property(qapp, window):
    from PySide6.QtCore import Qt
    from syntra_studio import round5_model as model

    page = window.round5_page
    assert {page.layout_source.itemData(i) for i in range(page.layout_source.count())} == set(
        model.SENSOR_TYPES)
    assert page.layout_list.count() == len(page._layout_text_items) == 5

    page._add_layout_widget("gpu_load")
    item = page._layout_text_items[-1]
    assert item.isSelected() and page.layout_list.currentRow() == 0   # o novo fica na frente (topo da lista)

    # Fonte, tamanho, negrito, rótulo/unidade/casas e posição aplicam na hora e vão para a config salva.
    page.layout_font_size.setValue(31)
    page.layout_bold.setChecked(False)
    page.layout_show_unit.setChecked(False)
    page.layout_decimals.setValue(2)
    page.layout_label_edit.setText("PLACA")
    page.layout_label_edit.editingFinished.emit()
    page.layout_x.setValue(222)
    page.layout_y.setValue(111)
    page.canvas.persist()
    saved = next(s for s in window.manager.config.round5["layout"]["items"] if s["id"] == item.spec["id"])
    assert (saved["font_size"], saved["bold"], saved["show_unit"], saved["decimals"]) == (31, False, False, 2)
    assert (saved["label"], saved["x"], saved["y"]) == ("PLACA", 222, 111)
    assert item.pos().x() == 222 and item.font().pixelSize() == 31 and not item.font().bold()
    assert item.toPlainText().startswith("PLACA")

    # Arrastar atualiza os campos X/Y.
    item.setPos(40, 50)
    assert (page.layout_x.value(), page.layout_y.value()) == (40, 50)

    # Oculto some do quadro, continua na lista, pode ser editado, reexibido e removido.
    row = page._row_of(item)
    page.layout_list.item(row).setCheckState(Qt.Unchecked)
    assert not item.isVisible() and page.layout_list.currentRow() == row
    page.layout_font_size.setValue(20)
    assert item.spec["font_size"] == 20
    page.layout_list.item(row).setCheckState(Qt.Checked)
    assert item.isVisible()
    page.layout_list.item(row).setCheckState(Qt.Unchecked)
    page._duplicate_layout_widget()
    assert len(page._layout_text_items) == 7
    page.layout_list.setCurrentRow(page._row_of(item))
    page._remove_layout_widget()
    assert item not in page._layout_text_items and len(page._layout_text_items) == 6
    assert page.layout_list.count() == 6


def test_round5_layout_editor_follows_preview_rotation_and_overlay_toggle_is_shared(qapp, window):
    page = window.round5_page
    assert page.canvas.view_rotation == 0
    page.preview_rotation.setCurrentIndex(page.preview_rotation.findData(90))
    assert page.canvas.view_rotation == 90
    # O giro da prévia não mexe nas posições gravadas nem na rotação do WC.
    assert window.manager.config.round5["layout"]["items"][0]["x"] == 18
    assert window.manager.config.round5["rotation_preview"] == 90
    page.preview_rotation.setCurrentIndex(page.preview_rotation.findData(0))
    assert page.canvas.view_rotation == 0

    assert not page.show_overlay.isChecked() and not page.layout_overlay_check.isChecked()
    page.layout_overlay_check.setChecked(True)
    assert page.show_overlay.isChecked() and window.manager.config.round5["show_overlay"] is True
    page.show_overlay.setChecked(False)
    assert not page.layout_overlay_check.isChecked()


def test_round5_sensor_widgets_are_drawn_on_media_frames_and_sent_rotated(qapp, window, monkeypatch):
    from PySide6.QtGui import QColor, QImage
    from syntra_studio import round5_model as model
    from syntra_studio.round5 import Round5Status

    win, page = window, window.round5_page
    win.round5._set_status(Round5Status(
        detected=True, port="COM9", model="TXW818-ST7701S-4.0inch", firmware="3.1",
        width=200, height=120, max_frame_kb=60, live_rate=30,
    ))
    monkeypatch.setattr(page, "_sensor_values", lambda: {"cpu_temp": 55.0})
    page.canvas.load([model.normalize_widget({"type": "cpu_temp", "x": 10, "y": 10, "font_size": 30,
                                              "color": "#00FF00"})])
    page.show_overlay.setChecked(True)
    media = QImage(200, 120, QImage.Format.Format_RGB32)
    media.fill(QColor("#000000"))
    page._display_image(media, send=False)
    drawn = page._preview_frame
    greens = [(x, y) for x in range(200) for y in range(120) if drawn.pixelColor(x, y).green() > 150]
    assert greens and min(x for x, _y in greens) >= 8  # o sensor aparece em cima da mídia, na posição salva

    page.show_overlay.setChecked(False)
    page._display_image(media, send=False)
    assert not any(page._preview_frame.pixelColor(x, y).green() > 150 for x in range(0, 200, 3)
                   for y in range(0, 120, 3))


def test_device_photo_official_custom_and_drawing(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtGui import QColor, QImage, QPainter

    from syntra_studio.gui import device_photos as dp

    usb = r"HID: \\?\hid#vid_1532&pid_024e&mi_03#8&1&0&0000"
    assert dp.razer_pid(usb) == 0x024E and 0x024E in dp.IMAGES
    assert dp.razer_pid("HID: VID&00021532_PID&0095") == 0x0095
    assert dp.razer_pid("I2C: 0x58") is None
    assert all(url.startswith("https://") and ".razer" in url for url in dp.IMAGES.values())

    def shot(path):  # produto no meio de uma margem transparente
        img = QImage(600, 600, QImage.Format_ARGB32)
        img.fill(0)
        g = QPainter(img)
        g.fillRect(100, 200, 400, 150, QColor("#202020"))
        g.end()
        img.save(str(path), "PNG")

    asked = []
    win = window
    monkeypatch.setattr(win.photos, "_download", lambda url, target: (asked.append(url), shot(target)))
    dev = win.devices[0].id
    win.photos.library.pop(dev, None)  # o G502 já tem foto na biblioteca: aqui vale um aparelho sem foto
    assert win.photos.image(dev) is None  # aparelho sem código Razer: fica o desenho
    win.photos.register(dev, "Teclado", usb)
    assert _wait(qapp, lambda: win.photos.image(dev) is not None)
    img = win.photos.image(dev)
    assert (img.width(), img.height()) == (400, 150)  # a sobra transparente saiu
    assert asked == [dp.IMAGES[0x024E]]

    mine = tmp_path / "minha.png"
    shot(mine)
    assert win.photos.set_custom(dev, str(mine))
    mine.unlink()  # vale a cópia guardada
    assert _wait(qapp, lambda: win.photos.image(dev) is not None)
    assert not win.photos.set_custom(dev, str(tmp_path / "nao-existe.png"))
    win.photos.set_choice(dev, "off")
    assert win.photos.image(dev) is None
    win.photos.set_choice(dev, "")
    assert _wait(qapp, lambda: win.photos.image(dev) is not None)
    win.go("home")
    assert win.home_page.bars[dev].photo() is not None


def test_device_photo_from_library_by_name(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtGui import QColor, QImage

    from syntra_studio.gui import device_photos as dp

    img = QImage(40, 20, QImage.Format_ARGB32)
    img.fill(QColor("red"))
    img.save(str(tmp_path / "nollie-8ch.png"))
    monkeypatch.setattr(dp, "LIBRARY", tmp_path)
    assert dp.library_photo("Nollie 8CH") and not dp.library_photo("Nollie 16CH")
    window.photos.register("novo", "Nollie 8CH", "")
    assert _wait(qapp, lambda: window.photos.image("novo") is not None)


def test_device_photo_library_links():
    from pathlib import Path

    from syntra_studio.gui import device_photos as dp

    def got(name, location=""):
        return Path(dp.library_photo(name, location)).name

    assert got("Gainward GeForce RTX 3080 Phoenix") == "gainward-rtx-3080-phoenix.png"
    assert got("MSI", r"HID: \\?\hid#vid_1462&pid_7c56#x") == "msi-mpg-b550-gaming-plus.png"
    assert got("MSI", r"HID: \\?\hid#vid_1462&pid_7d25#x") == ""  # outra placa MSI: não herda a foto
    assert got("Nollie 8CH") == got("Nollie 12CH") == "nollie.png"
    assert got("Corsair Dominator Platinum RGB") == "corsair-dominator.png"
    assert got("Corsair Vengeance RGB PRO") == ""
    assert got("JBL Quantum 610") == got("Fone", r"HID: \\?\hid#vid_0ecb&pid_205c#x") == "jbl-quantum-610.png"
    assert got("USB Optical Mouse", "vid_046d&pid_c05a") == got("Mouse", "vid_046d&pid_c077") == "logitech-m90.png"
    assert got("Redragon Vampire Elite M686") == "redragon-vampire-elite-m686.png"
    assert got("Redragon Horus K619 RGB") == got("Teclado", "vid_258a&pid_0049") == "redragon-k619.png"
    assert got("Mouse", "vid_24ae&pid_1200") == got("Mouse", "vid_24ae&pid_418a") == "rapoo-vt9-pro.png"   # pelo ID, sem o nome
    assert got("Teclado Genérico") == "teclado-generico.png"


def test_device_photo_from_github_library(qapp, window, tmp_path, monkeypatch):
    import hashlib
    import json
    import urllib.error

    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage

    from syntra_studio.gui import device_photos as dp

    def png(color):
        img = QImage(30, 20, QImage.Format_ARGB32)
        img.fill(QColor(color))
        raw = QByteArray()
        buf = QBuffer(raw)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(raw.data())

    monkeypatch.setattr(dp, "INDEX_AGE", 0.0)  # sem a espera de um dia entre as consultas
    monkeypatch.setattr(dp, "RETRY_AGE", 0.0)
    files, state = {"mouse-novo.png": png("red")}, {"etag": "1", "error": 0}

    def sha(data):
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

    def fetch(url, headers=None):
        if state["error"]:
            raise urllib.error.HTTPError(url, state["error"], "x", {}, None)
        if url != dp.ONLINE:
            return files[url.rsplit("/", 1)[1]], ""
        if headers and headers.get("If-None-Match") == state["etag"]:
            raise urllib.error.HTTPError(url, 304, "x", {}, None)
        items = [{"type": "file", "name": n, "sha": sha(d), "download_url": dp.ONLINE_FILES + n}
                 for n, d in files.items()]
        items.append({"type": "file", "name": "../fora.png", "sha": "0" * 40, "download_url": dp.ONLINE_FILES + "a"})
        items.append({"type": "file", "name": "outro.png", "sha": "0" * 40, "download_url": "https://exemplo.com/a"})
        return json.dumps(items).encode(), state["etag"]

    monkeypatch.setattr(dp, "_fetch", fetch)
    photos = window.photos
    photos.register("m", "Mouse Novo", "")
    assert photos.image("m") is None
    photos.online = True

    def color():
        img = photos.image("m")
        return img.pixelColor(5, 5).name() if img else ""

    def sync():
        photos.refresh()
        assert _wait(qapp, lambda: not photos._syncing)

    sync()
    assert set(photos._index["files"]) == {"mouse-novo.png"}
    assert _wait(qapp, lambda: color() == "#ff0000")
    sync()  # 304: continua igual
    state["error"] = 403
    sync()  # limite do GitHub: continua com a guardada
    assert color() == "#ff0000"
    state.update(error=0, etag="2")
    files["mouse-novo.png"] = png("blue")
    sync()
    assert _wait(qapp, lambda: color() == "#0000ff")
    assert photos.has_automatic("m")


def test_suspend_turns_leds_off_and_resume_restores(qapp, window):
    win = window
    sent = {}
    for d in win.devices:
        real = d.set_frame
        d.set_frame = lambda frame, d=d, real=real: (sent.__setitem__(d.id, frame), real(frame))
    win.manager.apply_all()
    win.power_event(0x0004)
    assert win.manager.engine.paused
    lit = [d for d in win.devices if not d.static_only]
    assert lit and all(all(c.r + c.g + c.b == 0 for z in sent[d.id].values() for c in z) for d in lit)
    sent.clear()
    win.manager.engine.tick()
    assert not sent  # nada reacende enquanto está suspenso
    win.power_event(0x0012)
    idle(qapp, win)
    assert not win.manager.engine.paused
    win.manager.engine.tick()
    assert sent


def test_overlay_tab_summary_of_all_and_device_page_layout(qapp, window):
    win = window
    win.go("overlay")
    assert win.nav_items["overlay"].isChecked() and not win.nav_items["settings"].isChecked()
    win.go("all")
    assert win.all_page.preview.count == len(win.included_devices()) == 3
    assert win.all_page.preview.title
    win.go(f"dev:{win.devices[0].id}")
    page = win.device_page
    assert page.editor.pad.isVisibleTo(page) and not page.editor.no_colors.isVisibleTo(page)
    page.editor.chips.buttons["rainbow"].click()  # efeito com cores próprias
    assert not page.editor.pad.isVisibleTo(page) and page.editor.no_colors.isVisibleTo(page)
    page._arrange(True)
    assert page.columns.getItemPosition(page.columns.indexOf(page.side))[:2] == (1, 0)



def test_hidden_window_releases_covers_and_slows_down_out_of_focus(qapp, window, monkeypatch):
    from syntra_studio.gui import app as gui

    trimmed = []
    monkeypatch.setattr(gui, "trim_working_set", lambda: trimmed.append(True))
    window.games_page.art._images["x"] = object()
    window.release_memory()  # com a janela na tela não faz nada
    assert window.games_page.art._images and not trimmed

    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    window._tick()
    assert window._preview.interval() == gui.PREVIEW_BACKGROUND_MS

    window.hide()
    assert window._release_timer.isActive()
    window.release_memory()
    assert not window.games_page.art._images and trimmed
    window.show()
    assert not window._release_timer.isActive()


def test_gpu_is_read_less_often_only_while_hidden_without_overlay(qapp, window):
    window._watch_state()
    assert window.fans.background is False
    window.hide()
    window.overlay.cfg["enabled"] = False
    window._watch_state()
    assert window.fans.background is True
    window.overlay.cfg["enabled"] = True
    window._watch_state()
    assert window.fans.background is False
    window.overlay.cfg["enabled"] = False
    window.show()


def test_effect_engine_survives_a_broken_frame(caplog):
    import time

    from syntra_studio.effects import EffectEngine

    engine = EffectEngine(fps=100)
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("quadro ruim")

    engine._tick = broken
    engine.start()
    end = time.monotonic() + 5
    while len(calls) < 2 and time.monotonic() < end:
        time.sleep(.05)
    assert len(calls) >= 2 and engine._thread.is_alive()
    engine.stop()
    assert sum("motor de efeitos" in r.message for r in caplog.records) == 1


def test_color_calibration_only_changes_what_the_device_receives(tmp_path):
    from syntra_studio.color import RGB, calibrate
    from syntra_studio.config import Config
    from syntra_studio.effects import EffectEngine

    assert calibrate([RGB(200, 100, 50)], None) == [RGB(200, 100, 50)]
    assert calibrate([RGB(200, 100, 50)], [1.0, 0.5, 0.2]) == [RGB(200, 50, 10)]

    cfg = Config()
    cfg.calibration["openrgb:x"] = [1.0, 0.6, 0.8]
    cfg.save(tmp_path / "config.json")
    assert Config.load(tmp_path / "config.json").calibration == {"openrgb:x": [1.0, 0.6, 0.8]}

    got = []

    class Dev:
        calibration = [0.5, 1.0, 1.0]

        def set_frame(self, frame):
            got.append(frame)

    original = {0: [RGB(100, 100, 100)]}
    EffectEngine._send(Dev(), original)
    assert got == [{0: [RGB(50, 100, 100)]}]
    assert original == {0: [RGB(100, 100, 100)]}


def test_calibration_box_on_device_page(window, qapp):
    from syntra_studio.color import RGB
    from syntra_studio.gui.calibration_box import CalibrationBox

    win = window
    d = by_name(win.manager, "G502")
    win.go(f"dev:{d.id}")
    box = win.device_page.findChild(CalibrationBox)
    box.sliders[1].setValue(60)
    assert win.manager.config.calibration[d.id] == [1.0, 0.6, 1.0] and d.calibration == [1.0, 0.6, 1.0]
    box.test.buttons["white"].click()
    assert win.manager.engine.test_color == RGB(255, 255, 255)
    win.manager.engine.tick()
    win.go("all")  # sair do aparelho encerra o teste
    assert win.manager.engine.test_color is None
    win.apply_to_all(True)
    assert win.manager.config.calibration[d.id] == [1.0, 0.6, 1.0]
    win.go(f"dev:{d.id}")
    win.device_page.findChild(CalibrationBox)._reset()
    assert d.id not in win.manager.config.calibration and d.calibration is None


def test_photo_rule_with_board_model():
    from syntra_studio.gui.device_photos import match_photo

    links = {"a.png": ["contem:ASRock+placa:B450M Pro4"]}
    assert match_photo({"a.png"}, links, "ASRock", board="ASRock B450M Pro4") == "a.png"
    assert match_photo({"a.png"}, links, "ASRock", board="ASRock B550M Pro4") == ""
    assert match_photo({"a.png"}, links, "MSI", board="ASRock B450M Pro4") == ""


def test_ram_sticks_become_one_device(tmp_path):
    from dataclasses import replace

    from syntra_studio.color import RGB
    from syntra_studio.devices import openrgb as o
    from syntra_studio.devices.openrgb_fake import FakeBackend, sample_controllers

    base = sample_controllers()
    ram = base[2]
    second = replace(ram, index=3, location="I2C: 0x59", zones=[o.ORGBZone("RAM", o.ZONE_LINEAR, 10, 10, 10)])
    backend = FakeBackend(controllers_data=[*base, second])
    m = manager(tmp_path, backend)
    rams = [d for d in m.devices if d.kind == "ram"]
    assert len(rams) == 1 and len(m.devices) == 3
    group = rams[0]
    assert [z.name for z in group.zones] == ["Pente 1", "Pente 2"]
    s = m.settings(group)
    s.mode, s.colors = "sw:static", ["#112233", "#000000"]
    s.zones = {"1": {"mode": "sw:static", "colors": ["#ff0000", "#000000"]}}
    backend.received.clear()
    m.apply(group)
    m.engine.tick()
    sent = [r for r in backend.received if r.cmd == "leds"]
    assert [r.index for r in sent][-2:] == [2, 3]
    assert sent[-2].args[0][0] == RGB(0x11, 0x22, 0x33) and sent[-1].args[0][0] == RGB(255, 0, 0)


def test_optimize_page_and_game_mode_notice(qapp, window, monkeypatch):
    from syntra_studio import optimizer

    window.go("optimize")
    assert window.stack.currentWidget() is window.optimize_page
    page = window.optimize_page
    page.game_mode.setChecked(True)
    page.game_hotkeys.setChecked(True)
    assert window.prefs.optimizer["game_mode"] is True and window.prefs.optimizer["game_hotkeys"] is True
    page.cats["updates"].setChecked(True)
    assert "updates" in window.prefs.optimizer["clean"]
    # sem mexer no PC real: limpeza, RAM e atalhos viram simulações
    monkeypatch.setattr(optimizer, "clean", lambda cats, *a, **k: optimizer.CleanReport(
        {"temp": optimizer.CleanItem("temp", files=3, bytes=3 * 1024 * 1024)}))
    monkeypatch.setattr(optimizer, "free_ram", lambda *a, **k: optimizer.RamReport(freed=512 * 1024 * 1024, processes=9))
    monkeypatch.setattr(optimizer, "hotkey_enabled", lambda kind: True)
    monkeypatch.setattr(optimizer, "set_hotkey", lambda kind, on: True)
    assert window.boost.booster.start("Jogo de teste")
    notice = window.boost.notice
    assert _wait(qapp, lambda: notice.isVisible() and not notice.working, 8000)
    labels = dict(notice.rows)
    assert labels["RAM liberada"] == "512,0 MB" and labels["Arquivos removidos"].startswith("3,0 MB")
    assert "Teclas de aderência" in labels
    assert "Jogo de teste" in page.last.text()
    window.boost.shutdown()  # devolve os atalhos como estavam
    assert not window.boost.booster._restore


def test_settings_hardware_card_lists_sticks_by_kit_and_peripherals(qapp, window, monkeypatch):
    from syntra_studio import inventory
    from tests.test_inventory import RAW

    win = window
    win.go("settings")
    page = win.settings_page
    page.show_tab("devices")
    monkeypatch.setattr(inventory, "query", lambda: inventory.parse(RAW))
    page._hw_done(inventory.parse(RAW))
    text = page.hw_list.text()
    assert "Kit A" in text and "Kit B" in text and "DIMM_B2" in text
    assert "Redragon Vampire Elite M686" in text and "JBL Quantum 610" in text and "SSD NVMe" in text
    assert page.hw_copy.isVisibleTo(page) and "Kit B · DIMM_B2" in page._hw_text
    page._hw_done(RuntimeError("falhou"))
    assert "falhou" in page.hw_list.text()


def test_mouse_and_headset_cards_appear_in_strip_and_home(qapp, window, monkeypatch):
    from syntra_studio import inventory
    from tests.test_inventory import RAW

    win = window
    monkeypatch.setattr(win, "_controlled_mice", lambda: [])               # sem mouse com luz pelo OpenRGB nesta prova
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    keys = {f"periph:{p.key}" for p in found}
    assert keys <= set(win.nav_items) and any("headset" in k for k in keys) and any("mouse" in k for k in keys)
    assert {k for k, *_ in win.home_page._entries() if k.startswith("periph:")} == keys
    mouse = next(p for p in found if p.ids == "25A7:FA35")
    win.go(f"periph:{mouse.key}")
    assert win.current == f"periph:{mouse.key}" and win.strip.isVisibleTo(win)
    assert "Ler do mouse" in " ".join(w.text() for w in win.periph_page.findChildren(type(win.dev_empty)))
    # o aparelho sumiu da lista do Windows: a tela volta para Todos
    win._periph_done([])
    assert win.current == "all" and not any(k.startswith("periph:") for k in win.nav_items)
    # peripheral não entra em Todos nem no motor
    assert all(not getattr(d, "kind", "").startswith("periph") for d in win.devices)


def test_mouse_page_has_windows_settings_and_planned_features(qapp, window, monkeypatch):
    from syntra_studio import inventory, winmouse
    from tests.test_inventory import RAW

    class Fake:
        def __init__(self):
            self.v = winmouse.MouseSettings(speed=7, scroll=4, double_click=450, precision=False)
            self.calls = []

        def read(self):
            return self.v

        def set_speed(self, v):
            self.calls.append(("speed", v)); self.v.speed = v; return True

        def set_precision(self, on):
            self.calls.append(("precision", on)); self.v.precision = on; return True

        def set_scroll(self, v):
            self.calls.append(("scroll", v)); return True

        def set_double_click(self, v):
            self.calls.append(("dbl", v)); return True

        def reset(self):
            self.v = winmouse.MouseSettings(); self.calls.append(("reset", 0)); return True

    fake = Fake()
    monkeypatch.setattr(winmouse, "supported", lambda: True)
    monkeypatch.setattr(winmouse, "WinMouse", lambda: fake)
    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    mouse = next(p for p in found if p.kind == "mouse" and p.ids == "25A7:FA35")
    win.go(f"periph:{mouse.key}")
    page = win.periph_page
    assert page._wm_rows[0][0].value() == 7 and not page.precision.isChecked()   # lê o que o Windows tem
    assert fake.calls == []                                                       # abrir a página não grava nada
    page._wm_rows[0][0].setValue(12)
    page.precision.setChecked(True)
    assert ("speed", 12) in fake.calls and ("precision", True) in fake.calls
    page._wm_reset()
    assert ("reset", 0) in fake.calls and page._wm_rows[0][0].value() == 10
    text = " ".join(w.text() for w in page.findChildren(type(win.dev_empty)))
    assert "DPI" in text and "Taxa de polling" in text and "rascunho" in text.lower()
    assert hasattr(page, "panel") and fake.calls[-1][0] == "reset"          # a página do mouse traz o painel de rascunho


def test_mouse_panel_is_a_draft_that_persists_and_never_writes(qapp, window, monkeypatch):
    from syntra_studio import inventory, mouse_model as mm
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    mouse = next(p for p in found if p.kind == "mouse")
    win.go(f"periph:{mouse.key}")
    panel = win.periph_page.panel
    assert not panel.write_btn.isEnabled()                       # sem protocolo: nada vai ao mouse
    panel.effects.buttons["m:breathing"].click()
    panel.bright.setValue(40)
    panel._set_color("#12ab34")
    panel.dpi_rows[1]["sl"].setValue(3250)
    panel.set_dpi_color(2, "#ffffff")
    panel.polling.buttons["500"].click()
    panel.profile_chips.buttons["1"].click()                    # outro perfil: não herda o que mudei no 1
    assert panel.prof.light.effect == "streaming" and panel.prof.polling == 1000
    panel.profile_chips.buttons["0"].click()
    p = panel.prof
    assert (p.light.effect, p.light.brightness, p.light.color, p.polling) == ("breathing", 40, "#12ab34", 500)
    assert p.dpi[1].value == 3300 and p.dpi[2].color == "#ffffff"
    assert [c.value() for c in panel.rgb_spins] == [0x12, 0xAB, 0x34]
    panel.flush()
    saved = mm.MouseDraft.from_dict(win.prefs.devices[mouse.key]["mouse"])
    assert saved.profiles[0].light.color == "#12ab34" and saved.profiles[0].polling == 500


def test_mouse_panel_dpi_keeps_one_stage_and_macros_link_to_buttons(qapp, window):
    from syntra_studio import inventory, mouse_model as mm
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    mouse = next(p for p in found if p.kind == "mouse")
    win.go(f"periph:{mouse.key}")
    panel = win.periph_page.panel
    for i in range(1, 5):
        panel.dpi_rows[i]["on"].setChecked(False)
    panel.dpi_rows[0]["on"].setChecked(False)                    # o último ligado não desliga
    assert panel.dpi_rows[0]["on"].isChecked() and panel.prof.enabled_dpi() == [0]
    panel._macro_new()
    panel._macro_new()
    idx = [k for k, _ in mm.BUTTON_ACTIONS].index("macro")
    panel.button_rows[3]["act"].setCurrentIndex(idx)
    panel.button_rows[3]["mac"].setCurrentIndex(1)
    assert (panel.prof.buttons[3].action, panel.prof.buttons[3].macro) == ("macro", 1)
    panel.macro_list.setCurrentRow(1)
    panel._macro_delete()                                       # apagar o macro solta o botão
    assert panel.prof.buttons[3].action == mm.DEFAULT_BUTTONS[3] and len(panel.prof.macros) == 1


def test_mouse_diagnostic_is_read_only_and_asks_before_reading(qapp, window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from syntra_studio import inventory, mouse_hid
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    win.go(f"periph:{next(p for p in found if p.kind == 'mouse').key}")
    panel = win.periph_page.panel
    calls = {"read": 0}
    cols = [mouse_hid.Collection("x#vid_25a7&pid_fa34", 0x25A7, 0xFA34, 0xFF02, 2, 0, 0, 17),
            mouse_hid.Collection("y#vid_25a7&pid_fa34", 0x25A7, 0xFA34, 0xFF01, 0, 17, 0, 0)]
    monkeypatch.setattr(mouse_hid, "list_collections", lambda vids=mouse_hid.MOUSE_VIDS: cols)

    def fake_read(**_k):
        calls["read"] += 1
        return mouse_hid.Dump(blocks={0: bytes(range(10))}), "ok"
    monkeypatch.setattr(mouse_hid, "read_memory", fake_read)

    def wait():
        for _ in range(200):
            qapp.processEvents()
            if not panel._diag_busy:
                return
            import time; time.sleep(0.01)
    panel.diag_list.click()
    wait()
    assert "FF02" in panel.diag_out.toPlainText().upper() and "achado." in panel.diag_out.toPlainText()
    assert calls["read"] == 0                                   # listar não lê nem envia nada
    monkeypatch.setattr(dialogs, "question", lambda *a, **k: QMessageBox.No)
    panel.diag_read.click()
    assert calls["read"] == 0                                   # sem confirmação, nada é enviado
    monkeypatch.setattr(dialogs, "question", lambda *a, **k: QMessageBox.Yes)
    panel.diag_read.click()
    wait()
    assert calls["read"] == 1 and "00 01 02 03" in panel.diag_out.toPlainText()


def test_mouse_edit_is_saved_when_leaving_the_page_before_the_debounce(qapp, window):
    from syntra_studio import inventory, mouse_model as mm
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    mouse = next(p for p in found if p.kind == "mouse")
    win.go(f"periph:{mouse.key}")
    win.periph_page.panel.polling.buttons["250"].click()          # o salvamento atrasado (400 ms) ainda não rodou
    win.go("all")                                                  # sair da página não pode perder a edição
    saved = mm.MouseDraft.from_dict(win.prefs.devices[mouse.key]["mouse"])
    assert saved.profiles[0].polling == 250
    win.go(f"periph:{mouse.key}")
    assert win.periph_page.panel.prof.polling == 250
    win._periph_done(list(found))                                  # mesma lista do Windows: a página aberta não é refeita
    assert win.periph_page.panel.prof.polling == 250


def test_mouse_panel_tabs_show_one_group_at_a_time(qapp, window):
    from syntra_studio import inventory
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    win.go(f"periph:{next(p for p in found if p.kind == 'mouse').key}")
    panel = win.periph_page.panel
    assert set(panel.tab_pages) - {"pointer"} == {"light", "dpi", "buttons", "macros", "more"}
    for key in panel.tab_pages:
        panel.tabs.buttons[key].click()
        assert [k for k, pg in panel.tab_pages.items() if not pg.isHidden()] == [key]
    assert not panel.write_btn.isEnabled() and panel.state_pill.property("tone") == "warn"   # gravar só depois de confirmar o mapa


def test_mouse_panel_shows_battery_slot_even_without_reading(qapp, window):
    from syntra_studio import inventory
    from tests.test_inventory import RAW

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    win.go(f"periph:{next(p for p in found if p.kind == 'mouse').key}")
    panel = win.periph_page.panel
    assert not panel.battery.isHidden() and panel.battery.text() == "Sem leitura"   # visível em qualquer aba
    panel.set_battery(90)
    assert panel.battery.text() == "90%"
    panel.set_battery(None)
    assert panel.battery.text() == "Sem leitura"


def test_mouse_dpi_read_adopts_the_mouse_then_writes_checks_and_restores(qapp, window, monkeypatch, tmp_path):
    import time
    from PySide6.QtWidgets import QMessageBox
    from syntra_studio import config, inventory, mouse_hid
    from tests.test_inventory import RAW
    from tests.test_mouse_write import WriteMouse

    win = window
    found = inventory.parse(RAW).peripherals
    win._periph_done(found)
    win.go(f"periph:{next(p for p in found if p.kind == 'mouse').key}")
    panel = win.periph_page.panel
    fake = WriteMouse()
    cols = [mouse_hid.Collection("x", 0x25A7, 0xFA34, 0xFF02, 2, 0, 0, 17),
            mouse_hid.Collection("y", 0x25A7, 0xFA34, 0xFF01, 0, 17, 0, 0)]
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(mouse_hid, "list_collections", lambda vids=mouse_hid.MOUSE_VIDS: cols)
    monkeypatch.setattr(mouse_hid, "WinTransport", lambda s, r: fake)
    real_dump, real_write = mouse_hid.dump, mouse_hid.write_and_verify
    def fake_read(**_k):
        d = real_dump(fake, timeout_ms=20)
        d.battery = mouse_hid.query_battery(fake, 20)
        return d, "ok"
    monkeypatch.setattr(mouse_hid, "read_memory", fake_read)
    monkeypatch.setattr(mouse_hid, "read_battery", lambda **_k: (mouse_hid.query_battery(fake, 20), "ok"))
    monkeypatch.setattr(mouse_hid, "write_and_verify",
                        lambda plan, **k: real_write(plan, open_transport=lambda s, r: fake, collections=lambda: cols, timeout_ms=20))
    monkeypatch.setattr(dialogs, "question", lambda *a, **k: QMessageBox.Yes)

    def wait():
        for _ in range(300):
            qapp.processEvents()
            if not panel._diag_busy:
                return
            time.sleep(0.01)

    assert not panel.write_btn.isEnabled()                        # sem leitura não grava
    assert panel.battery.text() == "Sem leitura"
    panel._poll_status()                                          # a página pergunta sozinha
    for _ in range(300):
        qapp.processEvents()
        if not panel._status_busy:
            break
        time.sleep(0.01)
    assert not fake.writes
    fake.battery = 5
    panel.diag_read.click()
    wait()
    assert panel.battery.text() == "50%"
    assert [r["sl"].value() for r in panel.dpi_rows] == [1000, 2000, 4000, 8000, 16000]   # o mouse manda, não o padrão do Syntra
    assert panel.state_pill.property("tone") == "ok" and not panel.write_btn.isEnabled()
    assert list(tmp_path.glob("mouse-backup-*.txt")) and not fake.writes
    panel.dpi_rows[1]["sl"].setValue(2500)
    assert panel.state_pill.property("tone") == "info" and panel.write_btn.isEnabled()
    panel.write_btn.click()
    wait()
    assert {a for a, _ in fake.writes} == {0x10} and panel.state_pill.property("tone") == "ok"
    assert "Tudo igual" in panel.state_pill.text() and panel.restore_btn.isEnabled()
    panel.restore_btn.click()
    wait()
    assert panel.dpi_rows[1]["sl"].value() == 2000 and not panel.restore_btn.isEnabled()
    assert fake.mem == bytearray(__import__("tests.test_mouse_write", fromlist=["x"]).real_memory())
    # trocar de perfil não pode rearmar a gravação com o rascunho de outro perfil
    panel.dpi_rows[0]["sl"].setValue(3000)
    assert panel.write_btn.isEnabled()
    panel.profile_chips.buttons["2"].click()
    assert not panel.write_btn.isEnabled() and "perfil" in panel.state_pill.text()
    panel.profile_chips.buttons["0"].click()
    assert panel.write_btn.isEnabled()
    # o mouse mudou por fora entre a leitura e a gravação: nada do que a pessoa não viu vai para ele
    fake.mem[0x10:0x14] = __import__("syntra_studio.mouse_mem", fromlist=["x"])._entry(0x2F, 0x2F, 0)
    n = len(fake.writes)
    panel.write_btn.click()
    wait()
    assert len(fake.writes) == n and "mudou" in panel.state_pill.text() and panel.state_pill.property("tone") == "error"
    assert not panel.write_btn.isEnabled()                        # exige nova leitura
    fake.mem[0x10:0x14] = bytes(__import__("tests.test_mouse_write", fromlist=["x"]).real_memory()[0x10:0x14])
    panel.diag_read.click()
    wait()
    fake.mode = "refuse"
    panel.dpi_rows[0]["sl"].setValue(3000)
    panel.write_btn.click()
    wait()
    assert panel.state_pill.property("tone") == "error" and "recusou" in panel.state_pill.text()


def test_plain_mouse_page_has_only_windows_settings(qapp, window, monkeypatch):
    """Mouse sem protocolo conhecido (ex.: Logitech M90) não ganha as abas do M686 nem botões de gravar."""
    from syntra_studio import inventory, winmouse
    from syntra_studio.gui.mouse_panel import MousePanel
    class Fake:
        def read(self):
            return winmouse.MouseSettings()

        set_speed = set_precision = set_scroll = set_double_click = lambda self, v: True
        reset = lambda self: True  # noqa: E731

    monkeypatch.setattr(winmouse, "supported", lambda: True)
    monkeypatch.setattr(winmouse, "WinMouse", lambda: Fake())
    raw = {"pnp": [{"FriendlyName": "Dispositivo de Entrada USB", "InstanceId": "USB\\VID_046D&PID_C05A\\5",
                    "Class": "HIDClass", "Desc": "USB Optical Mouse"},
                   {"FriendlyName": "Mouse compatível com HID", "InstanceId": "HID\\VID_046D&PID_C05A\\6", "Class": "Mouse"}]}
    found = inventory.parse(raw).peripherals
    window._periph_done(found)
    assert len(found) == 1
    window.go(f"periph:{found[0].key}")
    page = window.periph_page
    assert page.findChildren(MousePanel) == [] and not hasattr(page, "panel")
    assert hasattr(page, "wm")                      # os ajustes do Windows continuam
    page.flush()


# ----------------------------------------------------------------------------------------------- teclado genérico
class _KbApi:
    def __init__(self):
        self.flags, self.locks, self.pressed = 0x4, {0x90: True, 0x91: False, 0x14: False}, []

    def sticky_flags(self):
        return self.flags

    def set_sticky_flags(self, flags):
        self.flags = flags
        return True

    def toggled(self, vk):
        return self.locks[vk]

    def key(self, vk, up=False):
        self.pressed.append((vk, up))
        if not up:
            self.locks[vk] = not self.locks[vk]
        return True


def _generic_keyboard(win, monkeypatch):
    from syntra_studio import inventory
    from syntra_studio.keyboard_win import Keyboard

    api = _KbApi()
    win.kb_tools = Keyboard(api)
    raw = {"pnp": [{"FriendlyName": "Dispositivo de Entrada USB", "InstanceId": "USB\\VID_1A2C&PID_0E24\\5", "Class": "HIDClass", "Desc": "USB Keyboard"},
                   {"FriendlyName": "Teclado HID", "InstanceId": "HID\\VID_1A2C&PID_0E24&MI_00\\6", "Class": "Keyboard"}]}
    found = inventory.parse(raw).peripherals
    win._periph_done(found)
    return api, found


def test_generic_keyboard_card_page_has_keys_macros_and_autoclick(qapp, window, monkeypatch):
    from syntra_studio.gui.keyboard_boxes import AutoClickBox, MacrosBox, StickyLocksBox

    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    assert [p.name for p in win.peripherals] == ["Teclado Genérico"] and f"periph:{found[0].key}" in win.nav_items
    assert any(k.startswith("periph:") and n == "Teclado Genérico" for k, n, *_ in win.home_page._entries())
    win.go(f"periph:{found[0].key}")
    page = win.periph_page
    assert page.findChildren(StickyLocksBox) and page.findChildren(MacrosBox) and page.findChildren(AutoClickBox)
    assert not hasattr(page, "panel")
    assert win.photos.library.get(found[0].key, "").endswith("teclado-generico.png")        # a foto que o usuário mandou


def test_sticky_keys_and_lock_switches_follow_and_change_the_windows_state(qapp, window, monkeypatch):
    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    win.go(f"periph:{found[0].key}")
    box = win.periph_page.keys_box
    assert [box.switches[k].isChecked() for k in ("sticky", "num", "scroll", "caps")] == [False, True, False, False]
    box.switches["sticky"].setChecked(True)
    assert api.flags == 0x4 | 0x1
    box.switches["scroll"].setChecked(True)
    assert api.pressed == [(0x91, False), (0x91, True)]
    api.locks[0x14] = True                                   # apertaram Caps Lock no teclado
    box.refresh()
    assert box.switches["caps"].isChecked() and api.pressed == [(0x91, False), (0x91, True)]   # só leu, não apertou


def test_macros_box_adds_edits_validates_and_persists(qapp, window, monkeypatch):
    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    win.go(f"periph:{found[0].key}")
    from syntra_studio.gui.keyboard_boxes import MacrosBox

    box = win.periph_page.findChildren(MacrosBox)[0]
    seen = []
    win.keyboard_service.backend = type("B", (), {"start": lambda s, f: None, "stop": lambda s: None,
                                                  "apply": lambda s, w: seen.append(dict(w)) or {}})()
    win.keyboard_service._started = True
    box._add()
    row = box.rows["m1"]
    assert "Falta dizer" in row.status.text()                    # macro novo ainda não faz nada
    row.name.setText("Assinatura")
    row.name.editingFinished.emit()
    row._combo("Ctrl+Shift+K")
    row.value.setText("Att,\nFulano")
    row.value.editingFinished.emit()
    assert row.status.isHidden() and seen[-1] == {"macro:m1": (0x2 | 0x4, ord("K"))}
    saved = win.manager.config.keyboard["macros"][0]
    assert (saved["name"], saved["combo"], saved["value"]) == ("Assinatura", "Ctrl+Shift+K", "Att,\nFulano")
    row._combo("Q")                                              # letra sozinha: não vale
    assert "Ctrl" in row.status.text() and seen[-1] == {}
    row.enabled.setChecked(False)                                # desligado: sem aviso e nada registrado
    assert row.status.isHidden() and seen[-1] == {}
    box.remove("m1")
    assert win.manager.config.keyboard["macros"] == [] and not box.rows and box.empty.isVisibleTo(box)


def test_conflict_from_another_program_is_shown_on_the_macro_row(qapp, window, monkeypatch):
    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    win.go(f"periph:{found[0].key}")
    from syntra_studio.gui.keyboard_boxes import MacrosBox

    box = win.periph_page.findChildren(MacrosBox)[0]
    win.keyboard_service.backend = type("B", (), {"start": lambda s, f: None, "stop": lambda s: None,
                                                  "apply": lambda s, w: {k: "Esta combinação já é usada por outro programa." for k in w}})()
    win.keyboard_service._started = True
    box._add()
    row = box.rows["m1"]
    row._combo("Ctrl+Alt+K")
    row.value.setText("x")
    row.value.editingFinished.emit()
    assert "outro programa" in row.status.text() and not row.status.isHidden()


def test_autoclick_box_saves_combo_button_interval_and_reports_state(qapp, window, monkeypatch):
    from syntra_studio.gui.keyboard_boxes import AutoClickBox

    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    win.go(f"periph:{found[0].key}")
    box = win.periph_page.findChildren(AutoClickBox)[0]
    win.keyboard_service.backend = type("B", (), {"start": lambda s, f: None, "stop": lambda s: None,
                                                  "apply": lambda s, w: {}})()
    win.keyboard_service._started = True
    assert box.status.text() == "Desligado."
    box.enabled.setChecked(True)
    box._combo("F7")
    box.button.setCurrentIndex(box.button.findData("middle"))
    box.interval.setValue(250)
    box.interval.editingFinished.emit()
    assert win.manager.config.keyboard["autoclick"] == {"enabled": True, "combo": "F7", "interval_ms": 250, "button": "middle"}
    assert "F7" in box.status.text()
    class _Clicks:
        def click(self, button="left"):
            return True

    win.keyboard_service.clicker.sender = _Clicks()              # nunca o Sender de verdade
    win.keyboard_service.clicker.start("left", 10)               # ligou pela combinação: a caixa mostra que está clicando
    assert _wait(qapp, lambda: "Clicando" in box.status.text())
    win.keyboard_service.clicker.stop()
    assert _wait(qapp, lambda: "Pronto" in box.status.text())


def test_keyboard_already_controlled_by_syntra_is_not_listed_as_generic(qapp, window, monkeypatch):
    win = window
    kb = next(d for d in win.devices)
    kb.usb_ids = (0x1A2C, 0x0E24)
    api, found = _generic_keyboard(win, monkeypatch)
    assert win.peripherals == []                                 # mesmo VID:PID de um aparelho com luz
    kb.usb_ids = None
    win._periph_apply(win._periph_raw)
    assert [p.name for p in win.peripherals] == ["Teclado Genérico"]


def test_generic_keyboard_card_is_hidden_when_a_keyboard_is_already_controlled(qapp, window, monkeypatch):
    win = window
    kb = next(d for d in win.devices)
    api, found = _generic_keyboard(win, monkeypatch)
    assert [p.name for p in win.peripherals] == ["Teclado Genérico"]       # sem teclado controlado: o card aparece
    monkeypatch.setattr(kb.ctrl, "type", 5)                                 # 5 = Teclado: do OpenRGB, com outro VID:PID
    win._periph_apply(win._periph_raw)
    assert win.peripherals == []                                            # não precisa aparecer pelo USB
    monkeypatch.setattr(kb.ctrl, "type", 6)                                 # 6 = Mouse
    win._periph_apply(win._periph_raw)
    assert [p.name for p in win.peripherals] == ["Teclado Genérico"]       # só teclado esconde o card
    monkeypatch.setattr(kb, "kind", "ucal", raising=False)
    win._periph_apply(win._periph_raw)
    assert win.peripherals == []


def test_named_keyboards_stay_listed_even_with_a_controlled_keyboard(qapp, window, monkeypatch):
    from syntra_studio import inventory

    win = window
    kb = next(d for d in win.devices)
    monkeypatch.setattr(kb.ctrl, "type", 5)
    raw = {"pnp": [{"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_258A&PID_0049&MI_00\\7", "Class": "Keyboard"}]}
    win._periph_done(inventory.parse(raw).peripherals)
    assert [p.name for p in win.peripherals] == ["Redragon Horus K619 RGB"]


def test_matrix_keyboard_device_page_gets_the_autoclick_box(qapp, window):
    from syntra_studio.gui.keyboard_boxes import AutoClickBox, MacrosBox

    win = window
    plain = win.devices[0]
    win.go(f"dev:{plain.id}")
    assert not win.stack.currentWidget().findChildren(AutoClickBox)          # sem teclas em matriz: não é teclado
    zone = plain.zones[0]
    zone.matrix = (1, zone.led_count)                                        # vira um "teclado" de uma linha
    win.go("all")
    win.go(f"dev:{plain.id}")
    page = win.stack.currentWidget()
    assert page.findChildren(AutoClickBox) and not page.findChildren(MacrosBox)


def test_keyboard_keys_are_captured_with_modifiers_and_numpad(qapp):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    from syntra_studio.gui.keyboard_boxes import ComboButton

    got = []
    b = ComboButton("", got.append)
    b._start()
    b.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_F5, Qt.ControlModifier | Qt.ShiftModifier))
    assert got == ["Ctrl+Shift+F5"] and not b.recording and b.text() == "Ctrl+Shift+F5"
    b._start()
    b.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Shift, Qt.ShiftModifier))      # só o modificador: continua esperando
    assert b.recording
    b.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_5, Qt.KeypadModifier))
    assert got[-1] == "Num5"
    b._start()
    b.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))        # Esc cancela
    assert not b.recording and got[-1] == "Num5"


def test_recording_a_combo_releases_the_global_hotkeys_and_registers_them_again(qapp, window, monkeypatch):
    from syntra_studio.gui.keyboard_boxes import AutoClickBox

    win = window
    api, found = _generic_keyboard(win, monkeypatch)
    win.go(f"periph:{found[0].key}")
    box = win.periph_page.findChildren(AutoClickBox)[0]
    calls = []
    win.keyboard_service.backend = type("B", (), {"start": lambda s, f: None, "stop": lambda s: None,
                                                  "apply": lambda s, w: calls.append(dict(w)) or {}})()
    win.keyboard_service._started = True
    box.enabled.setChecked(True)
    assert calls[-1] == {"autoclick": (0, 0x75)}                 # F6 registrado
    box.combo._start()
    assert calls[-1] == {}                                       # gravando: nada registrado, a tecla chega à tela
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    box.combo.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_F6, Qt.NoModifier))   # a mesma F6 que estava em uso
    assert box.combo.current == "F6" and calls[-1] == {"autoclick": (0, 0x75)}      # voltou a registrar
    box.combo._start()
    box.combo.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert not box.combo.recording and calls[-1] == {"autoclick": (0, 0x75)}


def test_k619_page_has_windows_keyboard_tools_and_a_read_only_button(qapp, window):
    from syntra_studio import inventory
    from syntra_studio.gui.keyboard_boxes import AutoClickBox, MacrosBox, StickyLocksBox
    from PySide6.QtWidgets import QLabel

    raw = {"pnp": [{"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_258A&PID_0049&MI_00\\7", "Class": "Keyboard"},
                   {"FriendlyName": "Dispositivo de Entrada USB", "InstanceId": "USB\\VID_258A&PID_0049\\5", "Class": "HIDClass"}]}
    found = inventory.parse(raw).peripherals
    window._periph_done(found)
    assert [p.name for p in window.peripherals] == ["Redragon Horus K619 RGB"]
    window.go(f"periph:{found[0].key}")
    page = window.periph_page
    assert page.findChildren(StickyLocksBox) and page.findChildren(MacrosBox) and page.findChildren(AutoClickBox)
    texts = " ".join(lb.text() + lb.toolTip() for lb in page.findChildren(QLabel))
    assert "258A:0049" in texts and "só lê" in texts and page.k619.read_btn.isEnabled()
    from pathlib import Path

    from syntra_studio.gui import device_photos as dp

    assert Path(dp.library_photo(found[0].name, found[0].location)).name == "redragon-k619.png"
    page.flush()


def test_k619_read_button_asks_first_and_saves_the_dump(qapp, window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    from syntra_studio import config, inventory, k619_hid
    from syntra_studio.gui import k619_box

    raw = {"pnp": [{"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_258A&PID_0049&MI_00\\7", "Class": "Keyboard"}]}
    found = inventory.parse(raw).peripherals
    window._periph_done(found)
    window.go(f"periph:{found[0].key}")
    reader = window.periph_page.k619
    monkeypatch.setattr(config, "config_dir", lambda: tmp_path)
    calls = []
    monkeypatch.setattr(k619_hid, "read_keyboard", lambda: calls.append(1) or k619_hid.Dump(note="sem teclado"))

    monkeypatch.setattr(dialogs, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    reader.start()
    assert calls == [] and not reader.busy                      # sem confirmação, nada acontece

    from PySide6.QtCore import QThread

    where = []
    orig = reader._done
    monkeypatch.setattr(reader, "_done", lambda text: (where.append(QThread.currentThread() is qapp.thread()), orig(text)))
    reader._bridge.done.disconnect()
    reader._bridge.done.connect(reader._done)
    monkeypatch.setattr(dialogs, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    reader.start()
    assert _wait(qapp, lambda: not reader.busy)
    assert where == [True]                                       # o resultado chega na thread da interface
    assert calls == [1] and "sem teclado" in reader.out.toPlainText()
    saved = list(tmp_path.glob("k619-leitura-*.txt"))
    assert len(saved) == 1 and "sem teclado" in saved[0].read_text(encoding="utf-8")
    assert k619_box is not None


def _k619_light(qapp, window, tmp_path, monkeypatch):
    from syntra_studio import k619_model as km
    from syntra_studio.gui import k619_light

    monkeypatch.setattr(km, "path", lambda: tmp_path / "k619-luz.json")
    page = k619_light.build(window)
    window.resize(1280, 900)
    page.show()
    return page, km


def test_k619_light_modes_paint_select_and_persist(qapp, window, tmp_path, monkeypatch):
    from syntra_studio.color import RGB

    page, km = _k619_light(qapp, window, tmp_path, monkeypatch)
    z = page.zone
    # o seletor tem os 22 modos e escolher um muda o rascunho
    assert len(page.tiles.buttons) == 22
    page._set_mode(5)
    assert page.draft.mode == 5 and page.speed.isEnabled() and not hasattr(page, "direction")   # o K619 não tem direção
    page._set_mode(1)
    assert not page.speed.isEnabled() and page.color.isEnabled()
    page._set_mode(3)
    assert not page.color.isEnabled()                      # arco-íris não tem cor
    # pintar uma tecla vira Personalizado e usa a cor escolhida
    page._set_mode(1)
    page.draft.color = "#ff0000"
    page._key_clicked(page.index["Q"])
    assert page.draft.mode == km.CUSTOM and page.draft.keys["Q"] == "#ff0000"
    # selecionar várias teclas e aplicar a cor
    page._set_tool("select")
    for k in ("W", "E", "R"):
        page._key_clicked(page.index[k])
    assert page.keys.selected == {page.index[k] for k in ("W", "E", "R")}
    page.draft.color = "#00ff00"
    page._apply_selection()
    assert [page.draft.keys[k] for k in "WER"] == ["#00ff00"] * 3 and page.draft.keys["Q"] == "#ff0000"
    page._select_all()
    assert len(page.keys.selected) == sum(1 for k in z.keys if k)
    page._select_none()
    assert not page.keys.selected and not page.btn_apply.isEnabled()
    # a tela mostra a cor de cada tecla
    assert page.keys.colors[page.index["Q"]] == RGB(255, 0, 0)
    # ferramentas em massa
    page._fill_all()
    assert set(page.draft.keys.values()) == {"#00ff00"} and len(page.draft.keys) == len(km.key_names())
    page._rainbow()
    assert len(set(page.draft.keys.values())) > 10
    page._clear_all()
    assert page.draft.keys == {}
    # persiste (com atraso) e volta igual
    page._set_mode(km.CUSTOM)
    page._save_timer.stop()
    page._save()
    assert km.load(tmp_path / "k619-luz.json").mode == km.CUSTOM


def test_k619_light_only_the_store_button_writes_and_only_after_confirming(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from syntra_studio import k619_hid

    page, km = _k619_light(qapp, window, tmp_path, monkeypatch)
    called = []
    for name in ("read_keyboard", "read_keyboard_light", "write_keyboard_light", "write_keyboard_custom", "restore_keyboard_light"):
        monkeypatch.setattr(k619_hid, name, lambda *a, _n=name, **k: called.append(_n))
    monkeypatch.setattr(k619_hid.WinTransport, "send_command", lambda *a, **k: called.append("send") or False, raising=False)
    for _ in range(5):                           # editar a tela, pintar, trocar de modo: nada vai ao teclado
        page._set_mode(21)
        page._fill_all()
        page._set_mode(5)
        page._set("brightness", 0.3)
        page._set("speed", 0.8)
    assert not called
    monkeypatch.setattr(dialogs, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    page._set_mode(21)
    assert page.store_btn.isEnabled()            # o Personalizado também grava, mas só pelo botão e depois de confirmar
    page.store()
    assert not called and not page.busy          # sem confirmar, nada acontece
    page._set_mode(5)
    assert page.store_btn.isEnabled()
    page.store()
    assert not called and not page.busy


def test_k619_light_store_read_and_restore_flow(qapp, window, tmp_path, monkeypatch):
    from pathlib import Path

    from PySide6.QtWidgets import QMessageBox

    from syntra_studio import k619_hid, k619_proto as kp

    page, km = _k619_light(qapp, window, tmp_path, monkeypatch)
    monkeypatch.setattr(dialogs, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    dump = (Path(__file__).parent / "fixtures" / "k619-leitura-real.txt").read_text(encoding="utf-8")
    original = kp.data_of(kp.parse_dump(dump, "C6"))
    seen = []

    def fake_write(mode, look, custom, backup):
        seen.append((mode, look, dict(custom)))
        return k619_hid.WriteResult(True, "Gravado e conferido na memória do teclado", original, original, True, bool(custom))

    monkeypatch.setattr(k619_hid, "write_keyboard_light", fake_write)
    page._set_mode(5)
    page.draft.color = "#ff8000"
    page._set("brightness", 0.5)
    page._set("speed", 1.0)
    page.store()
    assert _wait(qapp, lambda: not page.busy)
    assert seen == [(5, kp.Look(speed=4, bright=4, color=0), {5: (255, 128, 0)})]
    assert page.pill.text() == "Gravado no teclado" and page.pill.property("tone") == "ok"
    assert page.restore_data == original and page.undo_btn.isEnabled() and page.draft.mode_colors == {5: "#ff8000"}
    page._set("brightness", 0.9)                                  # mexer na tela de novo volta a ser rascunho
    assert page.pill.text().startswith("Rascunho")
    # falha: avisa e não esconde
    monkeypatch.setattr(k619_hid, "write_keyboard_light", lambda *a, **k: k619_hid.WriteResult(False, "Nada foi gravado: x"))
    page.store()
    assert _wait(qapp, lambda: not page.busy)
    assert page.pill.text() == "Não gravou" and page.pill.property("tone") == "error" and "Nada foi gravado" in page.result.text()
    # ler do teclado passa o modo e a luz para a tela
    monkeypatch.setattr(k619_hid, "read_keyboard_light", lambda *a, **k: (original, ""))
    page.read_from_keyboard()
    assert _wait(qapp, lambda: not page.busy)
    assert page.draft.mode == 11 and page.pill.text() == "Lido do teclado" and page.draft.brightness == 1.0
    monkeypatch.setattr(k619_hid, "read_keyboard_light", lambda *a, **k: (None, "sem teclado"))
    page.read_from_keyboard()
    assert _wait(qapp, lambda: not page.busy)
    assert page.pill.text() == "Não consegui ler o teclado" and page.result.text() == "sem teclado"
    # voltar ao que estava devolve o bloco guardado
    got = []
    monkeypatch.setattr(k619_hid, "restore_keyboard_light", lambda data: got.append(data) or k619_hid.WriteResult(True, "Luz restaurada e conferida", b"", data, True))
    page.restore()
    assert _wait(qapp, lambda: not page.busy)
    assert got == [original] and page.pill.text() == "Gravado no teclado"


def test_k619_page_shows_light_editor_first(qapp, window):
    from syntra_studio import inventory
    from syntra_studio import k619_model as km

    raw = {"pnp": [{"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_258A&PID_0049&MI_00\\7", "Class": "Keyboard"}]}
    found = inventory.parse(raw).peripherals
    window._periph_done(found)
    window.go(f"periph:{found[0].key}")
    page = window.periph_page
    assert page.k619_light.draft.mode in {i for i, _ in km.MODES}
    assert len(page.k619_light.tiles.buttons) == 22 and page.k619_light.store_btn.isEnabled()
    assert page.tabs.value == "light" and list(page.tabs.buttons) == ["light", "keys", "macros", "click", "read"]
    assert not page.tab_pages["light"].isHidden() and page.tab_pages["macros"].isHidden()   # só a aba escolhida aparece
    page.show_tab("macros")
    assert not page.tab_pages["macros"].isHidden() and page.tab_pages["light"].isHidden()


def test_k619_light_mouse_press_and_moves_over_one_key_count_once(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    page, km = _k619_light(qapp, window, tmp_path, monkeypatch)
    page.resize(1280, 1400)
    page.show()
    qapp.processEvents()
    keys = page.keys
    rect = dict(keys._cells())
    center = lambda name: rect[page.index[name]].center()

    def ev(kind, pos, buttons=Qt.LeftButton):
        return QMouseEvent(kind, QPointF(pos), QPointF(pos), Qt.LeftButton, buttons, Qt.NoModifier)

    page._set_tool("select")
    q = center("Q")
    keys.mousePressEvent(ev(QEvent.MouseButtonPress, q))
    for dx in (1, 2, 3, 2, 1):                       # treme alguns pixels em cima da mesma tecla
        keys.mouseMoveEvent(ev(QEvent.MouseMove, q + QPointF(dx, 0)))
    keys.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, q, Qt.NoButton))
    assert keys.selected == {page.index["Q"]}
    # arrastar de Q até E soma W e E (sem desfazer o Q)
    keys.mousePressEvent(ev(QEvent.MouseButtonPress, center("Q")))
    for name in ("W", "E"):
        keys.mouseMoveEvent(ev(QEvent.MouseMove, center(name)))
    keys.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, center("E"), Qt.NoButton))
    assert {page.index[k] for k in ("W", "E")} <= keys.selected
    # pintar: um clique com tremida refaz o desenho uma vez só por tecla
    page._set_tool("paint")
    calls = []
    orig = page._changed
    monkeypatch.setattr(page, "_changed", lambda: (calls.append(1), orig()))
    a = center("A")
    keys.mousePressEvent(ev(QEvent.MouseButtonPress, a))
    for dx in (1, 2, 1, 2):
        keys.mouseMoveEvent(ev(QEvent.MouseMove, a + QPointF(dx, 0)))
    keys.mouseReleaseEvent(ev(QEvent.MouseButtonRelease, a, Qt.NoButton))
    assert len(calls) == 1 and page.draft.keys["A"] == page.draft.color


def test_k619_light_custom_start_does_not_apply_brightness_twice(qapp, window, tmp_path, monkeypatch):
    page, km = _k619_light(qapp, window, tmp_path, monkeypatch)
    page._set_mode(1)
    page.draft.color = "#ff0000"
    page._set("brightness", 0.5)
    page._key_clicked(page.index["Q"])                        # entra no Personalizado a partir do Fixo
    assert page.draft.mode == km.CUSTOM
    assert page.draft.keys["W"] == "#ff0000"                  # cor cheia; no Personalizado vale a cor exata de cada tecla
    shown = page.keys.colors[page.index["W"]]
    assert (shown.r, shown.g, shown.b) == (255, 0, 0)
    assert not page.bright.isEnabled()                         # sem barra de brilho nesse modo


def _rapoo_found(pid="1200"):
    from syntra_studio import inventory

    raw = {"pnp": [{"FriendlyName": "Dispositivo de Entrada USB", "InstanceId": f"USB\\VID_24AE&PID_{pid}\\5", "Class": "HIDClass",
                    "Desc": "2.4G Wireless Receiver"},
                   {"FriendlyName": "Teclado HID", "InstanceId": f"HID\\VID_24AE&PID_{pid}&MI_00\\6", "Class": "Keyboard"},
                   {"FriendlyName": "Mouse compatível com HID", "InstanceId": f"HID\\VID_24AE&PID_{pid}&MI_01\\7", "Class": "Mouse"}]}
    return inventory.parse(raw).peripherals


def test_rapoo_receiver_is_a_mouse_card_and_survives_the_keyboard_rule(qapp, window, monkeypatch):
    """O receptor 24AE:1200 também expõe teclado: continua o mouse, mesmo quando o Syntra já controla um teclado."""
    found = _rapoo_found()
    monkeypatch.setattr(window, "_controls_keyboard", lambda: True)
    window._periph_done(found)
    assert [(p.kind, p.name) for p in window.peripherals] == [("mouse", "Rapoo VT9 PRO")]
    assert f"periph:{found[0].key}" in window.nav_items


def test_rapoo_page_is_a_draft_that_never_writes_and_follows_the_variant(qapp, window):
    from pathlib import Path

    from syntra_studio import rapoo_model as rm
    from syntra_studio.gui import device_photos as dp
    from syntra_studio.gui.rapoo_panel import RapooPanel

    found = _rapoo_found("1200")
    window._periph_done(found)
    window.go(f"periph:{found[0].key}")
    page = window.periph_page
    panel = page.panel
    assert isinstance(panel, RapooPanel) and panel.variant.key == "hsdm"
    assert not panel.write_btn.isEnabled() and "rascunho" in panel.state_pill.text().lower()
    assert set(panel.polling.buttons) == {"125", "250", "500", "1000", "2000", "4000", "8000"}
    assert Path(dp.library_photo(found[0].name, found[0].location)).name == "rapoo-vt9-pro.png"
    # editar: DPI, polling, botão e macro; sair da página não perde a edição
    panel.polling.buttons["8000"].click()
    panel.dpi_rows[1]["x"].setValue(1250)
    panel._macro_new()
    ix = panel.button_rows[13]["act"].findData(rm.MACRO_FUNC)
    panel.button_rows[13]["act"].setCurrentIndex(ix)
    panel.dpi_rows[0]["on"].setChecked(False)
    window.go("all")
    saved = rm.Library.from_dict(window.prefs.devices[found[0].key]["rapoo"], panel.variant).draft
    assert saved.polling == 8000 and saved.dpi[1].x == 1250 and not saved.dpi[0].enabled
    assert saved.buttons[13] == rm.MACRO_FUNC and saved.macro_of[13] == 0 and len(saved.macros) == 1
    window.go(f"periph:{found[0].key}")
    again = window.periph_page.panel
    assert again.draft.polling == 8000 and again.polling.buttons["8000"].isChecked()
    assert again.dpi_rows[1]["x"].value() == 1250 and not again.dpi_rows[0]["on"].isChecked()
    # o último estágio ligado não desliga
    for i in range(1, 7):
        again.dpi_rows[i]["on"].setChecked(False)
    assert again.draft.enabled_dpi() == [6] and again.draft.dpi_active == 6 and again.dpi_rows[6]["on"].isChecked()
    # a página nunca abre HID
    import sys

    assert "hidwin" not in vars(sys.modules["syntra_studio.gui.rapoo_panel"])
    again.flush()


def test_rapoo_classic_variant_has_only_1000_hz_and_restore_resets_the_draft(qapp, window):
    from syntra_studio import rapoo_model as rm

    found = _rapoo_found("418A")
    window._periph_done(found)
    window.go(f"periph:{found[0].key}")
    panel = window.periph_page.panel
    assert panel.variant.key == "classic" and set(panel.polling.buttons) == {"125", "250", "500", "1000"}
    panel.polling.buttons["250"].click()
    panel.straight.setChecked(True)
    assert panel.draft.polling == 250 and panel.draft.straight_line
    panel._restore()
    assert panel.draft.to_dict() == rm.Draft.defaults(panel.variant).to_dict() and not panel.straight.isChecked()
    panel.flush()


def _rapoo_panel(window, pid="1200"):
    found = _rapoo_found(pid)
    window._periph_done(found)
    window.go(f"periph:{found[0].key}")
    return found[0], window.periph_page.panel


def test_rapoo_view_shows_front_and_back_side_by_side_and_hotspots_select_the_button(qapp, window):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from syntra_studio.gui import rapoo_view as rv

    _p, panel = _rapoo_panel(window)
    view = panel.view
    view.resize(700, 640)
    front, back = view._rects()
    assert front.right() < back.left() and abs(front.width() - back.width()) < 0.01   # lado a lado, mesmo tamanho
    for key in rv.TOP_ORDER + rv.BOTTOM_ORDER:   # cada área acerta a si mesma e nenhuma outra
        assert view.hit(view.anchor(key)) == key, key
    assert front.contains(view.anchor(rv.LEFT)) and back.contains(view.anchor(rv.DIY))
    assert view.hit(QPoint(2, 2)) is None
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, view.anchor(rv.SIDE_FWD).toPoint())
    assert panel.sel_key == rv.SIDE_FWD and view.sel == rv.SIDE_FWD and "Avançar" in panel.sel_title.text()
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, view.anchor(rv.DIY).toPoint())   # nas costas, sem trocar de vista
    assert panel.sel_key == 13 and "DIY" in panel.sel_title.text()


def test_rapoo_test_mode_lights_buttons_but_never_selects_or_writes(qapp, window):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest

    from syntra_studio.gui import rapoo_view as rv

    _p, panel = _rapoo_panel(window)
    view = panel.view
    view.resize(700, 640)
    before = panel.draft.to_dict()
    panel.test.setChecked(True)
    assert view.testing and not panel.test_note.isHidden()
    pt = view.anchor(rv.LEFT).toPoint()
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, pt)
    assert rv.LEFT in view.pressed and view.sel != rv.LEFT          # no teste clicar não escolhe o botão
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, pt)
    assert not view.pressed and rv.LEFT in view.seen
    QTest.mousePress(view, Qt.BackButton, Qt.NoModifier, QPoint(5, 5))   # lateral: vem de qualquer ponto do widget
    assert rv.SIDE_BACK in view.pressed
    QTest.mouseRelease(view, Qt.BackButton, Qt.NoModifier, QPoint(5, 5))
    ev = QWheelEvent(QPointF(50, 50), QPointF(50, 50), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    view.wheelEvent(ev)
    assert rv.WHEEL_UP in view.seen and rv.WHEEL_UP in view._flash
    panel.test.setChecked(False)
    assert not view.testing and not view.seen and panel.draft.to_dict() == before


def test_rapoo_animation_timer_stops_when_hidden_or_idle_and_view_follows_the_draft(qapp, window):
    from syntra_studio.gui import rapoo_view as rv

    _p, panel = _rapoo_panel(window)
    view = panel.view
    view.hide()
    assert not view._timer.isActive()                     # escondido: sem temporizador
    view.show()
    view.select(0)
    view._glow = {k: view._target(k) for k in rv.NAMES}   # sem transição pendente
    view._tick()
    assert view._timer.isActive() == view._pulse_ok()     # só pulsa com a janela ativa
    panel.polling.buttons["8000"].click()
    panel.dpi_rows[3]["x"].setValue(2000)
    assert view.polling == 8000 and view.stages[3] == (True, 2000) and panel.dpi_bars.stages[3] == (True, 2000)
    panel._set_func(rv.LEFT, panel.draft.buttons[rv.RIGHT])
    assert view.functions[rv.LEFT] == "Botão direito"


def test_rapoo_combo_disable_macros_and_profiles(qapp, window):
    from syntra_studio import rapoo_model as rm

    found, panel = _rapoo_panel(window)
    # combinação de teclas: capturada, gravada na função do botão e mostrada no desenho
    panel._select(1)
    panel._combo_captured("Ctrl+Shift+X")
    assert panel.draft.buttons[1] == rm.COMBO_FUNC and panel.draft.combo_of[1] == "Ctrl+Shift+X"
    assert panel.view.functions[1] == "Combinação: Ctrl+Shift+X"
    panel._set_func(1, rm.OFF_FUNC)                         # desativar
    assert panel.draft.buttons[1] == rm.OFF_FUNC and panel.view.functions[1] == "Botão desativado"
    panel._factory()
    assert panel.draft.buttons[1] == 11 and 1 not in panel.draft.combo_of
    # macro: nomes únicos, eventos gravados, modos de repetição
    panel._macro_new()
    panel._macro_new()
    assert [m.name for m in panel.draft.macros] == ["Macro 1", "Macro 2"]
    panel.macro_list.setCurrentRow(0)
    panel._record("Shift", True, 0)
    panel._record("A", True, 35)
    panel._record("A", False, 50)
    m = panel.draft.macros[0]
    assert [(e.key, e.down, e.delay) for e in m.events] == [("Shift", True, 0), ("A", True, 35), ("A", False, 50)]
    assert panel.event_list.count() == 3 and "3 de 200" in panel.event_count.text()
    panel.repeat.buttons["toggle"].click()
    assert m.repeat == "toggle" and not panel.times.isEnabled()
    panel.repeat.buttons["times"].click()
    assert panel.times.isEnabled()
    panel.ignore_ev.setChecked(True)
    panel.first_delay.setValue(120)
    assert m.ignore_event_delay and m.first_delay == 120
    panel.event_list.setCurrentRow(1)
    panel._event_remove()
    assert len(m.events) == 2
    panel._events_clear()
    assert not m.events
    # perfis: o ativo é o que se edita; apagar mantém pelo menos um
    panel.polling.buttons["8000"].click()
    panel._profile_copy()
    assert len(panel.library.profiles) == 2 and panel.library.active == 1 and panel.draft.polling == 8000
    panel.polling.buttons["500"].click()
    panel.profile_list.setCurrentRow(0)
    assert panel.library.active == 0 and panel.draft.polling == 8000
    panel.profile_list.setCurrentRow(1)
    assert panel.draft.polling == 500 and panel.polling.buttons["500"].isChecked()
    panel._profile_delete()
    assert len(panel.library.profiles) == 1 and panel.draft.polling == 8000
    panel._profile_delete()                                   # o último não sai
    assert len(panel.library.profiles) == 1
    panel.flush()
    again = rm.Library.from_dict(window.prefs.devices[found.key]["rapoo"], panel.variant)
    assert again.draft.polling == 8000 and len(again.profiles) == 1
    # o formato antigo (um rascunho solto) continua abrindo
    window.prefs.devices[found.key]["rapoo"] = rm.Draft.defaults(panel.variant).to_dict()
    window.go("all")
    window.go(f"periph:{found.key}")
    assert window.periph_page.panel.library.names == ["Padrão"]
    window.periph_page.panel.flush()


def test_rapoo_key_capture_and_recorder_widgets(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from syntra_studio.gui.rapoo_widgets import KeyCapture, RecordButton, combo_name, key_name

    assert key_name(Qt.Key_Shift) == "" and key_name(Qt.Key_A) == "A" and key_name(Qt.Key_F5) == "F5"
    assert combo_name(Qt.ControlModifier | Qt.ShiftModifier, Qt.Key_X) == "Ctrl+Shift+X"
    assert combo_name(Qt.ControlModifier, Qt.Key_Control) == ""
    cap = KeyCapture()
    got = []
    cap.captured.connect(got.append)
    cap.show()
    QTest.keyClick(cap, Qt.Key_A)                              # sem armar, nada é capturado
    assert not got
    cap.arm()
    QTest.keyClick(cap, Qt.Key_Shift)                          # só modificadora: continua esperando
    assert cap.armed
    QTest.keyClick(cap, Qt.Key_C, Qt.ControlModifier)
    assert got == ["Ctrl+C"] and not cap.armed
    cap.arm()
    QTest.keyClick(cap, Qt.Key_Escape)
    assert not cap.armed and got == ["Ctrl+C"]
    rec = RecordButton()
    ev = []
    rec.recorded.connect(lambda k, d, ms: ev.append((k, d)))
    rec.show()
    QTest.keyClick(rec, Qt.Key_B)
    assert not ev
    rec.setChecked(True)
    QTest.keyClick(rec, Qt.Key_B)
    assert ev == [("B", True), ("B", False)]
    QTest.keyClick(rec, Qt.Key_Escape)
    assert not rec.isChecked()


def test_home_survives_fps_monitor_running_without_a_game(qapp, window, monkeypatch):
    """Overlay ligado e nenhum jogo desenhando: ``fps.current()`` dá (pid, None); o Início abria com AttributeError.

    Usa um medidor falso: ligar o real (ETW) no teste derruba o Windows ao encerrar a janela."""
    class FakeFps:
        running = True
        stats = None

        def current(self):
            return 4242, self.stats

        def stop(self):
            pass

    fake = FakeFps()
    monkeypatch.setattr(window.overlay, "fps", fake)
    window.go("home")
    window.home_page.refresh()
    assert window.home_page.fps_text.text() == "—"
    fake.stats = {"fps": 143.6}
    window.home_page.refresh()
    assert window.home_page.fps_text.text() == "144"


def test_generic_keyboard_card_is_hidden_next_to_a_named_keyboard_like_the_k619(qapp, window):
    """Interface extra do mesmo teclado (outro VID:PID) não vira um segundo card ao lado do K619."""
    from syntra_studio import inventory

    win = window
    win.devices = [d for d in win.devices if getattr(d, "kind", "") != "openrgb"]   # nenhum teclado com luz pelo OpenRGB
    raw = {"pnp": [{"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_258A&PID_0049&MI_00\\7", "Class": "Keyboard"},
                   {"FriendlyName": "Teclado HID padrão", "InstanceId": "HID\\VID_1234&PID_5678&MI_00\\8", "Class": "Keyboard"}]}
    found = inventory.parse(raw).peripherals
    assert {p.name for p in found} == {"Redragon Horus K619 RGB", "Teclado Genérico"}
    win._periph_done(found)
    assert [p.name for p in win.peripherals] == ["Redragon Horus K619 RGB"]
    win._periph_done([p for p in found if p.name == "Teclado Genérico"])          # K619 desligado: o genérico volta
    assert [p.name for p in win.peripherals] == ["Teclado Genérico"]


def test_mouse_already_controlled_by_syntra_is_not_listed_again_from_windows(qapp, window, monkeypatch):
    """OpenRGB já mostra o G203 como aparelho com luz: o mesmo mouse (mesmo ID) e o "2.4G Mouse" não viram cards à parte."""
    from syntra_studio import inventory

    win = window
    kb = next(d for d in win.devices)
    controlled: list = []
    monkeypatch.setattr(win, "_controlled_mice", lambda: list(controlled))
    raw = {"pnp": [
        {"FriendlyName": "HID-compliant mouse", "InstanceId": "HID\\VID_046D&PID_C092&MI_00\\7", "Class": "Mouse",
         "Desc": "G203 LIGHTSYNC Gaming Mouse"},
        {"FriendlyName": "HID-compliant mouse", "InstanceId": "HID\\VID_1A2C&PID_0001&MI_00\\8", "Class": "Mouse", "Desc": "2.4G Mouse"},
        {"FriendlyName": "HID-compliant mouse", "InstanceId": "HID\\VID_1234&PID_0002&MI_00\\9", "Class": "Mouse", "Desc": "Trackball Pro X"},
    ]}
    found = inventory.parse(raw).peripherals
    win._periph_done(found)
    assert {p.name for p in win.peripherals} == {"G203 LIGHTSYNC Gaming Mouse", "2.4G Mouse", "Trackball Pro X"}   # sem mouse controlado
    controlled.append(kb)                                                     # agora o OpenRGB entrega um mouse com luz
    monkeypatch.setattr(kb, "usb_ids", (0x046D, 0xC092), raising=False)
    win._periph_apply(win._periph_raw)
    assert [p.name for p in win.peripherals] == ["Trackball Pro X"]          # só some o duplicado e o genérico
    monkeypatch.setattr(kb, "usb_ids", None, raising=False)
    monkeypatch.setattr(kb, "name", "Logitech G203 Lightsync", raising=False)   # sem ID: o mesmo nome (sem marca) também junta
    win._periph_apply(win._periph_raw)
    assert [p.name for p in win.peripherals] == ["Trackball Pro X"]


# ------------------------------------------------------------ cartão do mouse (foto, contornos, logo, ajustes do Windows)
def _g203_page(win, monkeypatch):
    from syntra_studio import winmouse
    from syntra_studio.gui import mouse_card as mc, pages

    class Fake:
        calls = []

        def read(self):
            return winmouse.MouseSettings(speed=7, scroll=4, double_click=450, precision=False)

        def set_speed(self, v):
            self.calls.append(("speed", v)); return True

        def __getattr__(self, name):
            return lambda *a: True

    fake = Fake()
    monkeypatch.setattr(winmouse, "supported", lambda: True)
    monkeypatch.setattr(winmouse, "WinMouse", lambda: fake)
    monkeypatch.setattr(mc, "spec_for", lambda d: mc.g203())
    mouse = next(d for d in win.devices if d.type_name == "Mouse")
    win.go(f"dev:{mouse.id}")
    page = next(p for p in win.findChildren(pages.DevicePage) if p.device is mouse)
    return page, fake


def test_mouse_device_page_has_card_and_light_and_pointer_tabs(qapp, window, monkeypatch):
    win = window
    page, fake = _g203_page(win, monkeypatch)
    assert page.mouse_card is not None and page.mouse_tabs is not None and page.pointer_box is not None
    page.show_mouse_tab("light")
    assert not page.main.isHidden() and page.pointer_section.isHidden()
    page.show_mouse_tab("mouse")
    assert page.main.isHidden() and not page.pointer_section.isHidden()
    sl = page.pointer_box.rows[0][0]
    assert sl.value() == 7 and not page.pointer_box.precision.isChecked()      # lê o que o Windows tem
    assert fake.calls == []                                                   # abrir a página não grava nada
    sl.setValue(12)
    assert ("speed", 12) in fake.calls
    page.refresh()
    assert page.main.isHidden()                                              # atualizar não traz a aba da luz de volta
    page.mouse_card.set_colors(list(win.frames.get(page.device.id, {0: []}).get(0, [])) or ["#112233"])


def test_mouse_card_outlines_light_on_click_and_scroll_arrows(qapp):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest

    from syntra_studio.gui import mouse_card as mc

    card = mc.MouseCard(mc.g203())
    card.show()
    shot = card.shot
    for name in shot.spec.buttons:                                            # cada contorno está sobre a foto
        r = shot.path(name).boundingRect()
        assert r.width() > 4 and r.height() > 4 and r.left() > -2 and r.right() < shot.width() + 2
    pos = lambda n: shot.path(n).boundingRect().center().toPoint()            # noqa: E731
    assert [shot.hit(QPointF(pos(n))) for n in ("Esquerdo", "Direito", "Roda", "DPI", "Lateral 1", "Lateral 2")] == [
        "Esquerdo", "Direito", "Roda", "DPI", "Lateral 1", "Lateral 2"]
    QTest.mousePress(shot, Qt.LeftButton, Qt.NoModifier, pos("Esquerdo"))
    assert shot.pressed == {"Esquerdo"}
    card._refresh_legend()
    assert card.legend["Esquerdo"].text().startswith("●")
    QTest.mouseRelease(shot, Qt.LeftButton, Qt.NoModifier, pos("Esquerdo"))
    assert shot.pressed == set() and "Esquerdo" in shot.seen
    QTest.mousePress(shot, Qt.MiddleButton, Qt.NoModifier, pos("Roda"))
    assert "Roda" in shot.pressed
    QTest.mouseRelease(shot, Qt.MiddleButton, Qt.NoModifier, pos("Roda"))
    QTest.mousePress(shot, Qt.ForwardButton, Qt.NoModifier, pos("Lateral 1"))
    assert "Lateral 1" in shot.pressed
    QTest.mouseRelease(shot, Qt.ForwardButton, Qt.NoModifier, pos("Lateral 1"))
    ev = QWheelEvent(QPointF(pos("Roda")), QPointF(pos("Roda")), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    shot.wheelEvent(ev)
    assert shot._scroll is not None and shot._scroll[0] == 1                  # setinha para cima
    shot.wheelEvent(QWheelEvent(QPointF(pos("Roda")), QPointF(pos("Roda")), QPoint(0, 0), QPoint(0, -120), Qt.NoButton,
                                Qt.NoModifier, Qt.NoScrollPhase, False))
    assert shot._scroll[0] == -1
    card.test.setChecked(False)                                               # teste desligado: nada acende
    QTest.mousePress(shot, Qt.LeftButton, Qt.NoModifier, pos("Esquerdo"))
    assert shot.pressed == set() and shot._scroll is None
    shot.grab()                                                               # desenha sem erro


def test_mouse_card_logo_color_stays_inside_the_g(qapp):
    """A luz do logo só pinta dentro do desenho do G (máscara tirada da própria foto), nada vaza para fora."""
    from PySide6.QtGui import QColor

    from syntra_studio.gui import mouse_card as mc

    spec = mc.g203()
    photo, mask, box = mc._prepare(spec)
    covered = sum(1 for y in range(mask.height()) for x in range(mask.width()) if mask.pixelColor(x, y).alpha() > 0)
    assert 800 < covered < mask.width() * mask.height() * 0.6                # o G, não a caixa inteira
    layer = mc._colorize(mask, [QColor("#ff0000"), QColor("#0000ff")]).toImage()
    for y in range(mask.height()):
        for x in range(mask.width()):
            if mask.pixelColor(x, y).alpha() == 0:
                assert layer.pixelColor(x, y).alpha() == 0               # fora do G: transparente
    assert mc.spec_for(type("D", (), {"name": "Logitech G502 HERO"})()) is None
    assert mc.spec_for(type("D", (), {"name": "Logitech G203 Lightsync"})()) is not None


def test_mouse_calibration_is_one_row_until_opened(qapp, window, monkeypatch):
    win = window
    page, _ = _g203_page(win, monkeypatch)
    cal = page.calibration
    assert cal is not None and cal.toggle.isVisibleTo(cal) and not cal.body.isVisibleTo(cal)
    assert "100%" in cal.summary.text() and "(padrão)" in cal.summary.text()
    cal.toggle.click()
    assert cal.body.isVisibleTo(cal)
    cal.sliders[0].setValue(80)
    assert cal.summary.text().startswith("80%") and "(padrão)" not in cal.summary.text()
    cal.toggle.click()
    assert not cal.body.isVisibleTo(cal)
    page.show_mouse_tab("mouse")
    assert cal.isHidden()                                            # na aba do ponteiro só a caixa do Windows


def test_active_profile_is_remembered_and_marked_modified(qapp, window, tmp_path):
    from syntra_studio.gui import app as gui
    from syntra_studio.gui.store import UiPrefs

    p = window.profiles.create("Jogo", window.manager)
    window.current_profile = p.id
    assert UiPrefs.load().active_profile == p.id and not UiPrefs.load().profile_dirty
    d = window.devices[0]
    window.manager.settings(d).colors = ["#112233"]
    window.request_apply([d], "dev", True)                  # mexeu nas luzes depois de aplicar o perfil
    assert window.current_profile == p.id and window.profile_dirty
    window._update_status()
    assert "\u2022" in window.titlebar.profile_btn.text() and "Jogo" in window.titlebar.profile_btn.text()
    assert "alteradas" in window.titlebar.profile_btn.toolTip()
    assert UiPrefs.load().profile_dirty
    window.update_current_profile()                          # grava as luzes atuais no perfil
    assert not window.profile_dirty and "#112233" in window.profiles.get(p.id).devices[d.id].settings["colors"]
    # reabrir o app: o perfil em uso continua o mesmo; perfil apagado vira "nenhum"
    win2 = gui.MainWindow(window.manager)
    try:
        assert win2.current_profile == p.id and not win2.profile_dirty
    finally:
        win2._quitting = True
        win2.close()
    window.profiles.delete(p.id)
    win3 = gui.MainWindow(window.manager)
    try:
        assert win3.current_profile is None
    finally:
        win3._quitting = True
        win3.close()


def test_side_cards_show_version_and_update(qapp, window):
    from syntra_studio import __version__, updater

    window._status_key = None
    window._update_status()
    assert __version__ in window.version_card._title and "aparelho" in window.status._title
    window.last_update_check = 1.0
    window._status_key = None
    window._update_status()
    assert "atualizado" in window.version_card._detail
    window.updates.release = updater.Release("99.0.0", "", "", None, None)
    window._status_key = None
    window._update_status()
    assert "99.0.0" in window.version_card._detail and window.version_card._tag == "NOVA"


def test_conflict_close_keeps_button_enabled_and_finishes(qapp, window, monkeypatch):
    from syntra_studio import conflicts

    monkeypatch.setattr(conflicts, "close", lambda exes, name="": (True, "Fechado."))
    monkeypatch.setattr(window, "scan", lambda rescan=False: None)
    bar = window.conflict_bar
    bar.update_found([("Razer Synapse", ["razerappengine.exe"])])
    btn = bar.buttons[0]
    btn.click()
    assert btn.isEnabled()  # desabilitado, o clique iria para a barra de título e arrastaria a janela
    _wait(qapp, lambda: not bar._closing, 3000)
    assert not bar._closing


def test_fans_page_tabs_and_fan_icon(qapp, window):
    from syntra_studio import fans
    from syntra_studio.gui.fan_icons import default_icon

    page = window.fans_page
    snap = fans.Snapshot(available=True, admin=True,
                         fans=[fans.FanChannel("/x/control/1", "Pump Fan", "Placa", 2500, 90, 0, 100)],
                         temps=[fans.Temp("t1", "CPU", "CPU", 50.0)])
    window.fans.snapshot = lambda: snap
    page.refresh()
    assert default_icon("Pump Fan") == "pump" and default_icon("System Fan") == "fan"
    page._set_tab("sens")
    assert page.temps_box.isHidden() is False and page.fans_area.isHidden()
    page._set_tab("fans")
    assert page.fans_area.isHidden() is False and page.temps_box.isHidden()
    fan = snap.fans[0]
    page._set_fan_icon(fan, "fan")
    assert fans.fan_settings(window.manager.config.fans, fan)["icon"] == "fan"
    assert page.cards[fan.id].icon_kind() == "fan"


def test_header_notice_button_receives_real_click(qapp, window, monkeypatch):
    """O contêiner dos avisos era transparente ao mouse (vale para os filhos): o clique no botão ia para a barra
    de título e arrastava a janela. Manda o clique pelo caminho real (mensagem do Windows)."""
    import ctypes
    import sys

    from PySide6.QtCore import Qt
    from syntra_studio import conflicts

    if sys.platform != "win32":
        return
    calls = []
    monkeypatch.setattr(conflicts, "close", lambda exes, name="": calls.append(name) or (True, "ok"))
    monkeypatch.setattr(window, "scan", lambda rescan=False: None)
    bar = window.conflict_bar
    bar.update_found([("Razer Synapse", ["razerappengine.exe"])])
    window.show()
    qapp.processEvents()
    btn = bar.buttons[0]
    assert not window.titlebar.notices.parentWidget().testAttribute(Qt.WA_TransparentForMouseEvents)
    assert window.childAt(btn.mapTo(window, btn.rect().center())) is btn


def test_resize_cursor_does_not_stick_over_children(qapp, window, monkeypatch):
    from PySide6.QtCore import QPoint, Qt

    window.show()
    qapp.processEvents()
    edge = window.root.mapToGlobal(QPoint(300, 1))  # na borda de cima
    window._edge_cursor(edge)
    assert window.root.cursor().shape() == Qt.SizeVerCursor
    inside = window.titlebar.mapToGlobal(QPoint(300, 30))  # em cima do cabeçalho
    where = [edge]
    monkeypatch.setattr("syntra_studio.gui.app.QCursor", type("C", (), {"pos": staticmethod(lambda: where[0])}))
    window._edge_timer.timeout.emit()
    assert window._edge_timer.isActive() and window.root.cursor().shape() == Qt.SizeVerCursor
    where[0] = inside
    window._edge_timer.timeout.emit()
    assert window.root.cursor().shape() == Qt.ArrowCursor and not window._edge_timer.isActive()
    window._edge_cursor(edge)
    where[0] = window.root.mapToGlobal(QPoint(300, -40))  # saiu da janela por cima
    window._edge_timer.timeout.emit()
    assert not window._edge_timer.isActive()
    assert window.root.cursor().shape() == Qt.ArrowCursor


def test_late_game_cover_after_the_page_is_gone(qapp, window, monkeypatch):
    """A capa carrega em outra thread e pode chegar depois de a tela ser destruída: não pode levantar erro."""
    import sys

    from PySide6.QtCore import QCoreApplication, QEvent

    from syntra_studio.gui.games_page import GamesPage

    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: errors.append(exc[1]))
    page = GamesPage(window)
    art, game = page.art, page.cards[0].info.id
    page.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    art.loaded.emit(game)
    qapp.processEvents()
    assert not errors


def test_controller_with_empty_ports_still_shows_as_a_light(qapp, window):
    """Controladora com 0 LEDs em todas as saídas aparece mesmo assim, com o aviso para informar os LEDs."""
    from syntra_studio.devices import openrgb as o
    from tests.test_openrgb import FakeBackend as Backend, mode

    zones = [o.ORGBZone(f"Port {i + 1}", o.ZONE_LINEAR, 0, 204, 0, None) for i in range(6)]
    ctrl = o.ORGBController(0, 5, "Controladora ARGB", "Corsair", "", "1", "XT1", "HID: x", 0,
                            [mode("Direct", o.FLAG_HAS_PER_LED_COLOR)], zones, [], [])
    backend = Backend(controllers_data=[ctrl])
    backend.start()
    dev = o.OpenRGBDevice(backend, backend.controller(0))
    window.manager.devices = [*window.manager.devices, dev]
    window.devices = window.manager.devices
    assert any(entry[3] == dev.id for entry in window.home_page._entries())
    window.home_page.rebuild()
    window.go(f"dev:{dev.id}")
    qapp.processEvents()
    from PySide6.QtWidgets import QLabel
    texts = " ".join(w.text() for w in window.device_page.findChildren(QLabel))
    assert "0 LEDs" in texts


def test_commander_core_xt_fan_type_per_port(qapp, window):
    from PySide6.QtWidgets import QComboBox

    from syntra_studio.devices import openrgb as o
    from tests.test_openrgb import FakeBackend as Backend, mode

    def ctrl():
        zones = [o.ORGBZone("Corsair RGB Header", o.ZONE_LINEAR, 0, 204, 0, None)]
        zones += [o.ORGBZone(f"Corsair Fan Header {i + 1}", o.ZONE_LINEAR, 0, 34, 0, None) for i in range(6)]
        return o.ORGBController(0, 5, "Corsair Commander Core XT", "Corsair", "", "1", "XT1", "HID: x", 0,
                                [mode("Direct", o.FLAG_HAS_PER_LED_COLOR)], zones, [], [])

    m = window.manager
    old = m.openrgb

    def build():
        m.openrgb = Backend(controllers_data=[ctrl()])
        m.openrgb.start()
        return m.build_devices([m.openrgb.controller(0)])[0]

    def leds(d):
        return [z.leds_count for z in d.ctrl.zones]

    try:
        dev = build()
        assert leds(dev) == [0] + [16] * 6                      # LL, como no iCUE dele
        m.config.zone_sizes[dev.id], m.config.xt_ports = [20] + [34] * 6, 0
        dev = build()                                           # números de antes da escolha de tipo: recomeça em LL
        assert leds(dev) == [20] + [16] * 6
        m.resize_zones(dev, {1: 34, 2: 9, 3: 0})                # 9 não é um tipo: vai para o que comporta
        assert leds(build()) == [20, 34, 10, 0, 16, 16, 16]     # a escolha continua depois de reabrir

        m.devices = [*m.devices, dev]
        window.devices = m.devices
        window.go(f"dev:{dev.id}")
        qapp.processEvents()
        boxes = {b.accessibleName(): b for b in window.device_page.findChildren(QComboBox)}
        every = boxes["Tipo das fans em todas as portas"]
        assert every.currentIndex() == -1 and boxes["Tipo de fan da saída 2"].currentData() == 34
        every.activated.emit(every.findData(8))
        assert _wait(qapp, lambda: leds(dev)[1:] == [8] * 6)
        assert leds(dev)[0] == 20
    finally:
        m.openrgb = old


def test_corsair_blocked_by_icue_option_is_offered_in_one_click(qapp, window, monkeypatch):
    from syntra_studio.config import Config

    bar, m = window.restart_bar, window.manager
    m.corsair_off, m.config.icue_enabled = True, True
    window._offer_native_corsair()
    assert not bar.isHidden() and any(b.text() == "Usar sem o iCUE" for b in bar.buttons)
    bar.hide()                                  # "Agora não"
    window._offer_native_corsair()
    assert bar.isHidden()

    restarted = []
    monkeypatch.setattr(window, "restart_app", lambda: restarted.append(Config.load(m.config_path).icue_enabled))
    window.use_native_corsair()
    assert restarted == [False]                 # gravado antes de reabrir

    window._offer_native_corsair()              # opção desligada, núcleo ainda sem a Corsair: falta reiniciar
    assert not bar.isHidden() and [b.text() for b in bar.buttons] == ["Reiniciar o Syntra"]


def test_output_cards_pick_and_swap(qapp, window):
    win = window
    mb = win.devices[1]
    win.prefs.set_zone(mb.id, 1, name="Bomba")
    win.manager.config.isengard["rgb_output"] = f"{mb.id}|1"
    win.go(f"dev:{mb.id}")
    page = win.device_page
    assert page.use_cards and len(page.cards) == 2 and page.cards[1].name == "Bomba"
    page.cards[1].click()
    assert page.zone_rows[1].isVisibleTo(page) and not page.zone_rows[0].isVisibleTo(page)
    page.cards[1].swapped.emit(1, 0)
    assert _wait(qapp, lambda: win.device_page is not page)
    idle(qapp, win)
    page = win.device_page
    assert mb.order == [1, 0] and page.cards[0].name == "Bomba" and page.cards[0].isChecked()
    assert win.manager.config.isengard["rgb_output"] == f"{mb.id}|0"
    assert not page.cards[0].grab().isNull()


def test_dominator_stick_photo_shows_live_colors(qapp):
    from types import SimpleNamespace

    from syntra_studio.color import RGB
    from syntra_studio.gui import outputs

    dev = SimpleNamespace(name="Corsair Dominator Platinum RGB DDR4", id="x")
    card = outputs.OutputCard(dev, 0, "1")
    card.set_info("Pente 1", "12 LEDs", "ram", False)
    card.resize(270, 176)

    def red(img):
        return sum(img.pixelColor(x, y).red() > 200 and img.pixelColor(x, y).green() < 60
                   for x in range(0, img.width(), 2) for y in range(0, img.height(), 2))

    assert outputs._STICK.is_file() and red(card.grab().toImage()) == 0
    card.set_colors([RGB(255, 0, 0)] * 12)
    assert red(card.grab().toImage()) > 50


def test_m686_photo_lights_each_zone(qapp):
    from syntra_studio.color import RGB
    from syntra_studio.gui import mouse_card

    shot = mouse_card.MouseShot(mouse_card.m686(), 400)

    def seen(img, test):
        return sum(test(img.pixelColor(x, y)) for x in range(0, img.width(), 2) for y in range(0, img.height(), 2))

    tests = {"strips": lambda c: c.red() > 200 and c.green() < 60 and c.blue() < 60,
             "wheel": lambda c: c.green() > 200 and c.red() < 60 and c.blue() < 60,
             "logo": lambda c: c.blue() > 200 and c.red() < 60 and c.green() < 60}
    colors = {"strips": [RGB(255, 0, 0)] * 4, "wheel": [RGB(0, 255, 0)] * 2, "logo": [RGB(0, 0, 255)] * 2}
    off = shot.grab().toImage()
    assert all(seen(off, t) == 0 for t in tests.values())          # a foto base vem com a luz apagada
    for zone, t in tests.items():
        shot.set_light(lambda _t, zone=zone: {zone: colors[zone]}, False)
        img = shot.grab().toImage()
        assert {z: seen(img, k) > 10 for z, k in tests.items()} == {z: z == zone for z in tests}
    shot.set_light(lambda _t: colors, True)
    assert not shot._light_timer.isActive()                        # escondido não gasta nada
    shot.show()
    assert shot._light_timer.isActive()
    shot.hide()
    assert not shot._light_timer.isActive()


def test_m686_wheel_follows_the_mouse_and_eco_keeps_only_the_wheel(qapp, window):
    from syntra_studio import mouse_mem
    from syntra_studio.color import RGB
    from syntra_studio.gui import mouse_panel

    panel = mouse_panel.MousePanel(window, "periph:m686-eco")
    colors = bytes.fromhex("ff000056 0000ff56 00ff0056 ffff0057 ff8000d6".replace(" ", ""))
    panel._asked_at = panel._events
    panel._status_done((None, None, 1, mouse_mem.dpi_look(colors, bytes((1, 0x54)))))
    lit = lambda: panel.card.shot.light(0.0)
    assert lit()["wheel"] == [RGB(0, 0, 255)] * 2 and set(lit()) == {"wheel", "strips", "logo"}
    panel._status_done((None, None, None))                      # leitura que falha não muda a cor
    assert lit()["wheel"] == [RGB(0, 0, 255)] * 2
    panel._status_busy = True                                   # há uma leitura no meio do caminho
    panel._mouse_event(bytes.fromhex("0a0000000a0102e1000000000000000054"))   # botão de DPI: estágio 3
    assert lit()["wheel"] == [RGB(0, 255, 0)] * 2
    panel._status_done((None, None, 1))                         # leitura começada antes do aviso: descartada
    assert lit()["wheel"] == [RGB(0, 255, 0)] * 2
    panel._eco("eco")
    assert set(lit()) == {"wheel"}
    assert set(mouse_panel.MousePanel(window, "periph:m686-eco").card.shot.light(0.0)) == {"wheel"}
    panel._eco("on")
    assert set(lit()) == {"wheel", "strips", "logo"}


def test_g7_pro_live_view_uses_the_real_photo(qapp):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage, QRegion
    from PySide6.QtWidgets import QWidget

    from syntra_studio import gamepad as gp
    from syntra_studio import gamepads as gs
    from syntra_studio.gui import pad_view

    pro = gs.Pad("x", "GameSir-G7 Pro", "xbox", "XInput")
    assert pad_view.photo_model(pro) == "g7pro"
    assert pad_view.photo_model(gs.Pad("y", "GameSir-G7 SE", "xbox", "XInput")) is None
    assert pad_view.photo_model(gs.Pad("z", "Controle Xbox Series X|S", "xbox", "XInput")) is None
    assert pad_view._g7_pieces() is not None

    def shot(**kw):
        view = pad_view.PadView()
        view.setMinimumHeight(0)
        view.resize(1000, 640)
        view.set_pad(pro, gp.PadState(**kw))
        img = QImage(1000, 640, QImage.Format_RGB32)
        img.fill(0)
        view.render(img, QPoint(), QRegion(), QWidget.DrawChildren)
        return img

    def changed(a, b):
        pts = [(x, y) for x in range(0, 1000, 3) for y in range(0, 640, 3) if a.pixel(x, y) != b.pixel(x, y)]
        return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))

    rest = shot()
    boxes = {name: changed(rest, shot(buttons={name})) for name in
             ("south", "east", "west", "north", "up", "down", "select", "start", "home", "l1", "r1")}
    for name, (x0, y0, x1, y1) in boxes.items():
        assert x1 - x0 < 200 and y1 - y0 < 100, name                  # só a peça apertada muda
    assert boxes["west"][0] < boxes["east"][0] and boxes["north"][1] < boxes["south"][1]
    assert boxes["up"][1] < boxes["down"][1]
    for name in ("share", "m", "l4", "r4", "l5", "r5"):           # contornados; acendem só com o botão apertado
        assert changed(rest, shot(buttons={name}))
    # LB/RB só na frente (à esquerda); nada deles no desenho de costas
    assert boxes["l1"][2] < boxes["r1"][0] < boxes["r1"][2] < 540
    assert changed(rest, shot(lx=-1.0))[2] < changed(rest, shot(rx=1.0))[0] < 540
    lt, rt = changed(rest, shot(lt=1.0)), changed(rest, shot(rt=1.0))
    assert 540 < rt[0] and rt[2] < 780 < lt[0]


def test_controller_battery_gauge_says_when_the_value_is_only_a_band(qapp):
    from syntra_studio.gui.battery import BatteryGauge

    gauge = BatteryGauge(low=35, middle=70)                      # como na página do controle
    assert gauge.tone(30) == "#FF5A6E" and gauge.tone(65) == "#FFB648" and gauge.tone(100) == "#3DE28B"
    gauge.set_level(65)
    assert gauge.text() == "65%"
    gauge.set_level(None, True, "Com fio")
    assert gauge.text() == "Com fio"
    gauge.set_level(40)
    assert gauge.text() == "40%"


def test_battery_shows_on_home_cards_and_warns(window, monkeypatch):
    shown = []
    monkeypatch.setattr(window, "toast", lambda text, kind="info": shown.append(text))
    dev = window.devices[0]
    window.go("home")
    window.battery_watch.take(dev.id, "Mouse de teste", 12, False)
    window.home_page.refresh()
    assert window.home_page.bars[dev.id].battery == (12, False, False)
    assert window.nav_items[f"dev:{dev.id}"].battery == (12, False, False)      # e na faixa de Dispositivos
    assert shown == ["Mouse de teste: bateria em 12%"]


def test_installer_quit_request_is_consumed_once(tmp_path, monkeypatch):
    from syntra_studio.gui import app as app_mod

    monkeypatch.setattr(app_mod, "config_dir", lambda: tmp_path)
    assert not app_mod.take_quit_request()
    (tmp_path / app_mod.QUIT_REQUEST).write_text("setup", encoding="utf-8")
    assert app_mod.take_quit_request()
    assert not app_mod.take_quit_request()
