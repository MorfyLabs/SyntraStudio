"""Telas refeitas: faixa de aparelhos, lateral em ícones, overlay com cenário, telas vazias, cor e avisos no lugar."""
import pytest

pytest.importorskip("PySide6")

from tests.test_gui import _wait, qapp, window  # noqa: F401


def qapp_of(_window):
    from PySide6.QtWidgets import QApplication

    return QApplication.instance()


def _periphs(window, *args):
    from syntra_studio import inventory

    _wait(qapp_of(window), lambda: not window._periph_busy)  # a busca de verdade não troca a lista no meio do teste
    window._visible_peripherals = lambda r: r
    window._periph_apply([inventory.Peripheral(kind, name, ids, known=True) for kind, name, ids in args])
    return window.peripherals


def test_sidebar_becomes_icons_only_when_narrow(qapp, window):  # noqa: F811
    window.show()
    window.resize(1240, 820)
    _wait(qapp, lambda: False, 60)
    item = window.nav_items["overlay"]
    assert window.side.width() == 272 and not item.compact and not item.toolTip()
    window.resize(900, 600)
    _wait(qapp, lambda: False, 60)
    assert window.side.width() == 68 and item.compact and item.toolTip() == "Overlay"
    assert "aparelho" in window.status.toolTip() and window.version_card.compact
    window.resize(1240, 820)
    _wait(qapp, lambda: False, 60)
    assert window.side.width() == 272 and not item.compact


def test_device_count_is_the_same_everywhere(qapp, window):  # noqa: F811
    from syntra_studio import inventory

    _periphs(window, ("mouse", inventory.RAPOO_NAME, "24AE:1200"))
    window.go("home")
    total, lit = window.device_counts()
    assert total == len(window.home_page._entries()) and lit == len(window.devices) and total > lit
    assert f"{total} aparelho" in window.openrgb_state()[1] and f"{total} aparelho" in window.status.toolTip()
    assert f"{total} aparelho" in window.home_page.count_btn.text()


def test_tabs_wrap_instead_of_being_cut(qapp):  # noqa: F811
    from syntra_studio.gui.widgets import SegmentedTabs

    tabs = SegmentedTabs([(str(i), f"Uma aba comprida {i}", "gear") for i in range(6)], "0")
    tabs.resize(1600, tabs.height())
    tabs.show()
    one_row = tabs.height()
    tabs.resize(320, one_row)
    _wait(qapp, lambda: False, 30)
    assert tabs.height() > one_row
    for b in tabs.buttons.values():
        assert b.geometry().right() <= tabs.width() and b.geometry().bottom() <= tabs.height()
    tabs.close()


def test_strip_scrolls_to_the_open_device(qapp, window):  # noqa: F811
    from syntra_studio import inventory

    window.show()
    window.resize(900, 600)
    _periphs(window, *[("mouse", f"Mouse comprido número {i}", f"1111:{i:04X}") for i in range(8)],
             ("mouse", inventory.RAPOO_NAME, "24AE:1200"))
    key = f"periph:{window.peripherals[-1].key}"
    window.go(key)
    _wait(qapp, lambda: False, 80)
    tile = window.nav_items[key]
    left = tile.x() - window.track.horizontalScrollBar().value()
    assert 0 <= left and left + tile.width() <= window.track.viewport().width()


def test_mouse_pages_never_enable_writing_by_themselves(qapp, window):  # noqa: F811
    """Os botões mudaram de lugar; a regra de gravação não: o Rapoo nunca grava e o M686 só depois de lido."""
    from syntra_studio import inventory

    rapoo, m686 = _periphs(window, ("mouse", inventory.RAPOO_NAME, "24AE:1200"), ("mouse", inventory.M686_NAME, "25A7:FA34"))
    window.go(f"periph:{rapoo.key}")
    page = window.periph_page
    assert page.isAncestorOf(page.panel.write_btn) and not page.panel.write_btn.isEnabled()
    assert "rascunho" in page.panel.state_pill.text().lower()
    window.go(f"periph:{m686.key}")
    page = window.periph_page
    assert page.isAncestorOf(page.panel.write_btn) and not page.panel.write_btn.isEnabled()
    assert page.panel.write_request() is None and "DPI" in page.panel.state_pill.text()


def test_overlay_preview_position_themes_and_items(qapp, window):  # noqa: F811
    window.show()
    window.resize(1240, 820)
    window.go("overlay")
    page, cfg = window.overlay_page, window.overlay.cfg
    _wait(qapp, lambda: False, 60)
    page._preset("matrix")
    assert [k for k, t in page.themes.tiles.items() if t.isChecked()] == ["matrix"]
    page.scene.cells["br"].click()
    _wait(qapp, lambda: False, 30)
    pv, pk = page.preview.geometry(), page.scene.picker.geometry()
    assert cfg["position"] == "br" and pv.center().x() > page.scene.width() / 2 and not pv.intersects(pk)
    page.checks["clock"].click()
    assert "clock" in cfg["items"] and any(r[0] == "HORA" for r in page.preview.rows)
    cfg["items"].remove("clock")  # mudou pelo celular
    page.refresh()
    assert not page.checks["clock"].isChecked()
    page._set("scale", 2.0)
    page._set("layout", "horizontal")
    assert page.preview.width() <= page.scene.width() and cfg["scale"] == 2.0
    for tile in page.themes.tiles.values():
        assert not tile._art().isNull()


def test_fans_empty_only_after_a_finished_reading(qapp, window, monkeypatch):  # noqa: F811
    from syntra_studio import fans

    snap = [fans.Snapshot(admin=True)]
    monkeypatch.setattr(window.fans, "snapshot", lambda: snap[0])
    monkeypatch.setattr(window.fans, "rescan", lambda: snap.__setitem__(0, fans.Snapshot(admin=True)))
    window.go("fans")
    page = window.fans_page
    page.refresh()
    assert page.searching.isVisibleTo(page) and not page.nothing.isVisibleTo(page)
    snap[0] = fans.Snapshot(available=True, admin=True)
    page.refresh()
    assert page.nothing.isVisibleTo(page) and not page.searching.isVisibleTo(page)
    assert not any(k.isVisibleTo(page) for k in page.kpis)
    page._look_again()
    assert page.searching.isVisibleTo(page) and not page.nothing.isVisibleTo(page)


def test_fans_rescan_opens_the_sensors_again():
    import time

    from syntra_studio.config import Config
    from syntra_studio.fans import FanChannel, FanService

    opened = []

    class Backend:
        metrics, rpm_sensors, generation = [], [], 0

        def __init__(self):
            assert not opened or opened[-1].closed  # nunca dois leitores disputando o hardware
            self.closed = False
            opened.append(self)
            self.fans = [FanChannel("/a/control/0", "Fan", "Placa", 900.0, 40.0, 0.0, 100.0)] if len(opened) > 1 else []

        def read(self):
            return self.fans, []

        def set_default(self, _i):
            pass

        def close(self):
            self.closed = True

    svc = FanService(Config(), backend_factory=Backend, interval=0.02)
    svc.start()

    def until(cond):
        end = time.monotonic() + 5
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        return cond()

    try:
        assert until(lambda: svc.snapshot().available) and not svc.snapshot().fans
        svc.rescan()
        assert until(lambda: bool(svc.snapshot().fans)) and len(opened) == 2
    finally:
        svc.stop()


def test_fans_rescan_does_not_wait_for_the_long_pause():
    import time

    from syntra_studio.config import Config
    from syntra_studio.fans import FanService

    opened = []

    class Backend:
        fans, metrics, rpm_sensors, generation = [], [], [], 0

        def __init__(self):
            opened.append(self)
            if len(opened) == 2:
                raise OSError("sem acesso")

        def read(self):
            return [], []

        def set_default(self, _i):
            pass

        def close(self):
            pass

    def until(cond):
        end = time.monotonic() + 5
        while not cond() and time.monotonic() < end:
            time.sleep(0.01)
        return cond()

    svc = FanService(Config(), backend_factory=Backend, interval=0.02)
    svc.recover_backoff = 200.0
    svc.start()
    try:
        assert until(lambda: svc.snapshot().available)
        svc.rescan()
        assert until(lambda: "sem acesso" in svc.snapshot().error)  # diz o motivo, não fica "procurando"
        svc.rescan()
        assert until(lambda: svc.snapshot().available) and len(opened) == 3
    finally:
        svc.stop()


def test_turbo_without_fans_explains_itself(qapp, window, monkeypatch):  # noqa: F811
    from syntra_studio import fans

    monkeypatch.setattr(window.fans, "snapshot", lambda: fans.Snapshot(available=True, admin=True))
    said = []
    monkeypatch.setattr(window, "toast", lambda text, kind="info": said.append((text, kind)))
    window.fans_page._apply_profile("turbo")
    assert said[0][0].startswith("Nenhuma fan para controlar") and "Turbo" in said[0][0]


def test_color_pickers_use_the_app_popup(qapp, window, monkeypatch):  # noqa: F811
    """Nenhuma cor abre mais a janela do Windows; a cor escolhida vai para o lugar certo."""
    from pathlib import Path

    import syntra_studio.gui as gui
    from syntra_studio import inventory
    from syntra_studio.gui.widgets import ColorPopup

    for f in Path(gui.__file__).parent.rglob("*.py"):
        assert "QColorDialog" not in f.read_text(encoding="utf-8"), f.name
    window.show()
    m686, = _periphs(window, ("mouse", inventory.M686_NAME, "25A7:FA34"))
    window.go(f"periph:{m686.key}")
    panel = window.periph_page.panel
    panel._dpi_color(1)
    pop, = window.findChildren(ColorPopup)
    pop.committed.emit("#12ab34")
    assert panel.prof.dpi[1].color == "#12ab34" and "#12ab34" in window.prefs.recent_colors
    panel._pick_profile("2")
    pop.committed.emit("#ff0000")  # o perfil trocou com o seletor aberto: não pinta o errado
    assert panel.prof.dpi[1].color != "#ff0000"
    pop.close()


def test_toast_sits_in_the_corner(qapp, window):  # noqa: F811
    window.show()
    window.resize(1240, 820)
    window.toast("Pronto", "ok")
    _wait(qapp, lambda: False, 40)
    box = window.toast_box
    assert box.parentWidget().width() - box.geometry().right() <= 26
    assert box.parentWidget().height() - box.geometry().bottom() <= 26


def test_media_pick_dialogs_open_inside_the_window(qapp, window, tmp_path):  # noqa: F811
    from PySide6.QtCore import QTimer

    from syntra_studio.gui.dialogs import Dialog, _Overlay
    from syntra_studio.gui.lcd.game_media import _PickDialog

    window.show()
    dlg = _PickDialog(window, [str(tmp_path / "a.png"), str(tmp_path / "b.gif")])
    assert isinstance(dlg, Dialog)
    seen = []

    def act():
        seen.append(bool(_Overlay.stack) and _Overlay.stack[-1].parentWidget() is window)
        dlg.list.setCurrentRow(1)
        dlg.primary.click()

    QTimer.singleShot(30, act)
    assert dlg.exec() and seen == [True] and dlg.chosen() == [str(tmp_path / "b.gif")]
