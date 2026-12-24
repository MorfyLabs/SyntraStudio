"""Layout na janela pequena, otimização em andamento e textos compridos."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QScrollArea  # noqa: E402

from syntra_studio import optimizer  # noqa: E402
from syntra_studio.gui.widgets import Toast  # noqa: E402

from tests.test_gui import _wait, idle, qapp, window  # noqa: E402,F401


def test_optimization_refresh_keeps_a_running_scan_busy(window):  # noqa: F811
    page = window.optimize_page
    page._busy = "manual"
    page._busy_ui(True)
    page.clean_sweep.run(True)
    page.refresh()
    assert page._busy and not page.scan_btn.isEnabled() and page.clean_sweep._timer.isActive()
    page._busy = False


def test_optimization_failure_releases_the_page(qapp, window, monkeypatch):  # noqa: F811
    def boom(*_a, **_k):
        raise OSError("negado")

    monkeypatch.setattr(optimizer, "scan", boom)
    page = window.optimize_page
    page._scan()
    assert _wait(qapp, lambda: not page._busy, 3000) is not False
    assert page.scan_btn.isEnabled() and not page.clean_sweep._timer.isActive()


def test_rescan_after_cleaning_keeps_the_sweep(window, monkeypatch):  # noqa: F811
    page = window.optimize_page
    monkeypatch.setattr(page, "_run", lambda *a: None)
    page._rescan()
    assert page.clean_sweep._timer.isActive()
    page.clean_sweep.run(False)


def test_sidebar_does_not_overlap_in_the_smallest_window(qapp, window):  # noqa: F811
    window.show()
    window.resize(900, 600)
    _wait(qapp, lambda: False, 150)
    items = [window.nav_items[k] for k in ("games", "home", "devices", "fans", "overlay", "optimize", "profiles",
                                           "settings")] + [window.status, window.version_card]
    for a, b in zip(items, items[1:]):
        assert a.geometry().bottom() < b.geometry().top()


def test_toast_breaks_long_text(qapp, window):  # noqa: F811
    window.show()
    window.resize(900, 600)
    toast: Toast = window.toast_box
    for letter in "xW":  # W: a letra mais larga, para não depender da fonte do PC
        window.toast("C:\\" + letter * 300)
        _wait(qapp, lambda: False, 50)
        assert toast.minimumSizeHint().width() <= toast.width()


def test_pages_fit_the_default_window_width(qapp, window, monkeypatch):  # noqa: F811
    import dataclasses

    from syntra_studio import inventory

    from PySide6.QtGui import QFontMetrics

    fm = QFontMetrics(window.font())
    if fm.horizontalAdvance("iiii") == fm.horizontalAdvance("WWWW"):
        pytest.skip("offscreen sem fontes (larguras falsas): rodar com QT_QPA_FONTDIR=C:/Windows/Fonts")
    found = dataclasses.replace(window.round5.status(), detected=True)
    monkeypatch.setattr(window.round5, "status", lambda: found)

    window.show()
    window.resize(1240, 820)
    window._visible_peripherals = lambda r: r
    window._periph_apply([
        inventory.Peripheral("mouse", inventory.M686_NAME, "25A7:FA34", known=True),
        inventory.Peripheral("mouse", inventory.RAPOO_NAME, "24AE:1200", known=True),
    ])
    keys = ["games", "overlay", "round5"] + [f"periph:{p.key}" for p in window.peripherals]
    wide = []
    for key in keys:
        window.go(key)
        _wait(qapp, lambda: False, 120)
        page = window.stack.currentWidget()
        for sub in (["mine", "config"] if key == "games" else [None]):
            if sub:
                page._filter(sub)
            if key == "round5":
                page.tabs.setCurrentIndex(2)
            _wait(qapp, lambda: False, 80)
            for area in ([page] if isinstance(page, QScrollArea) else []) + page.findChildren(QScrollArea):
                if area.isVisible() and area.widget() and area.widget().width() > area.viewport().width() + 2:
                    wide.append((key, sub, area.widget().width(), area.viewport().width()))
    assert not wide, wide


def test_gamepad_page_scrolls_and_does_not_crush_the_live_card(qapp, window):  # noqa: F811
    from syntra_studio.gamepads import Pad
    from syntra_studio.gui.gamepad_page import GamepadPage

    window.gamepads._pads["ps5:y"] = Pad("ps5:y", "DualSense", "ps5", "Bluetooth")
    page = GamepadPage(window, "ps5:y")
    page.resize(628, 500)  # o espaço que sobra na janela mínima
    page.show()
    _wait(qapp, lambda: False, 150)
    area = page.findChildren(QScrollArea)[0]
    assert area.verticalScrollBar().maximum() > 0
    assert area.widget().width() <= area.viewport().width()
    assert page.view.height() >= 430
    page.close()
    page.deleteLater()
