"""Diálogos dentro da janela: texto inteiro, teclado preso no diálogo e nenhuma janela do Windows."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,  # noqa: E402
                               QScrollArea, QWidget)

from syntra_studio.gui import dialogs  # noqa: E402

from tests.test_gui import qapp  # noqa: E402,F401


@pytest.fixture
def host(qapp):  # noqa: F811
    w = QWidget()
    lay = QHBoxLayout(w)
    w.outside = QPushButton("fora")
    lay.addWidget(w.outside)
    w.resize(900, 600)
    w.show()
    w.activateWindow()
    qapp.processEvents()
    yield w
    w.close()
    w.deleteLater()
    qapp.processEvents()


def overlays(host):
    return [o for o in host.findChildren(QWidget) if type(o).__name__ == "_Overlay" and o.isVisible()]


def during(call, *steps, timeout=3000):
    """Abre o diálogo com ``call`` e roda ``steps`` (um por volta do laço) com ele aberto."""
    errors, todo = [], list(steps)

    def step():
        if not todo:
            return
        try:
            todo.pop(0)()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            todo.clear()
            for w in QApplication.allWidgets():
                if type(w).__name__ == "_Overlay" and w.isVisible():
                    w._done(False)
            return
        QTimer.singleShot(30, step)

    QTimer.singleShot(30, step)
    guard = QTimer(singleShot=True, interval=timeout)
    guard.timeout.connect(lambda: [w._done(False) for w in QApplication.allWidgets()
                                   if type(w).__name__ == "_Overlay" and w.isVisible()])
    guard.start()
    result = call()
    guard.stop()
    if errors:
        raise errors[0]
    assert not todo, "o diálogo fechou antes da hora"
    return result


def key(k, mods=Qt.NoModifier):
    QTest.keyClick(QApplication.focusWidget(), k, mods)


def buttons(o):
    return {b.text(): b for b in o.findChildren(QPushButton) if b.isVisible()}


LONG = "\n\n".join(f"Parágrafo {i}: o teclado só recebe a nova lista depois de gravar, confira com calma antes."
                   for i in range(4))


def _body(o, start):
    return next(lbl for lbl in o.findChildren(QLabel) if lbl.text().startswith(start))


def test_body_text_is_fully_visible(host):
    def check():
        body = _body(overlays(host)[0], "Parágrafo 0")
        assert body.textFormat() == Qt.PlainText
        assert body.height() >= body.heightForWidth(body.width())
        area = body.parentWidget().parentWidget()
        assert not isinstance(area, QScrollArea) or area.verticalScrollBar().maximum() == 0
        overlays(host)[0]._done(False)

    during(lambda: dialogs.ask(host, "Título", LONG), check)


def test_very_long_text_scrolls_and_buttons_stay_on_screen(host):
    def check():
        o = overlays(host)[0]
        body = _body(o, "Parágrafo 0")
        area = body.parentWidget().parentWidget()
        assert isinstance(area, QScrollArea) and area.verticalScrollBar().maximum() > 0
        assert body.height() >= body.heightForWidth(body.width())
        b = buttons(o)["Continuar"]
        assert o.rect().contains(b.mapTo(o, b.rect().bottomRight()))
        o._done(False)

    during(lambda: dialogs.ask(host, "Título", "\n\n".join([LONG] * 12)), check)


def test_tab_stays_inside_and_shortcuts_do_not_fire(host):
    fired = []
    QShortcut(QKeySequence("F5"), host, activated=lambda: fired.append(1))
    host.outside.setFocus()

    def check():
        o = overlays(host)[0]
        for _ in range(5):
            key(Qt.Key_Tab)
            assert o.isAncestorOf(QApplication.focusWidget())
        key(Qt.Key_Backtab, Qt.ShiftModifier)
        assert o.isAncestorOf(QApplication.focusWidget())
        key(Qt.Key_F5)
        assert not fired
        host.outside.setFocus()  # algo tentou roubar o foco

    def after():
        assert overlays(host)[0].isAncestorOf(QApplication.focusWidget())
        key(Qt.Key_Escape)

    assert during(lambda: dialogs.ask(host, "t", "x"), check, after) is False


def test_return_clicks_the_focused_button(host):
    # o foco começa em "Cancelar": Enter não pode confirmar uma ação destrutiva
    assert during(lambda: dialogs.ask(host, "t", "x"), lambda: key(Qt.Key_Return)) is False
    assert during(lambda: dialogs.ask(host, "t", "x"), lambda: key(Qt.Key_Tab), lambda: key(Qt.Key_Return)) is True
    assert during(lambda: dialogs.ask(host, "t", "x"), lambda: key(Qt.Key_Tab), lambda: key(Qt.Key_Space)) is True


def test_parent_destroyed_while_open_cancels(host, qapp):  # noqa: F811
    page = QWidget(host)
    page.show()
    assert during(lambda: dialogs.ask(page, "t", "x"), page.deleteLater) is False
    assert not overlays(host)


def test_nested_dialogs(host):
    inner = []

    def open_inner():
        def check():
            top = overlays(host)[-1]
            assert len(overlays(host)) == 2 and top.isAncestorOf(QApplication.focusWidget())
            key(Qt.Key_Escape)

        inner.append(during(lambda: dialogs.ask(host, "dentro", "y"), check))

    def after():
        assert len(overlays(host)) == 1 and overlays(host)[0].isAncestorOf(QApplication.focusWidget())
        key(Qt.Key_Escape)

    during(lambda: dialogs.ask(host, "fora", "x"), open_inner, after)
    assert inner == [False]


def test_overlay_leaves_the_title_bar_free(qapp):  # noqa: F811
    w = QWidget()
    w.titlebar = QWidget(w)
    w.titlebar.setGeometry(0, 0, 900, 60)
    w.resize(900, 600)
    w.show()

    def check():
        o = overlays(w)[0]
        assert o.geometry().top() == 60 and o.geometry().bottom() == w.rect().bottom()
        o._done(False)

    during(lambda: dialogs.ask(w, "t", "x"), check)
    w.close()
    # destruída pelo Qt, como no fixture ``host``: deixar para o coletor do Python derrubava o processo no CI
    w.deleteLater()
    qapp.processEvents()


def test_name_and_text_prompts_are_inside_the_window(host):
    def type_name():
        o = overlays(host)[0]
        edit = o.findChild(QLineEdit)
        assert QApplication.focusWidget() is edit
        assert not [t for t in QApplication.topLevelWidgets() if isinstance(t, QDialog) and t.isVisible()]
        edit.setText("  Meu nome ")
        key(Qt.Key_Return)

    assert during(lambda: dialogs.NameDialog.ask(host, "Salvar", "Nome"), type_name) == "Meu nome"
    assert during(lambda: dialogs.get_text(host, "Renomear", "Nome:", "a"), type_name) == ("Meu nome", True)
    assert during(lambda: dialogs.get_text(host, "Renomear", "Nome:", "a"), lambda: key(Qt.Key_Escape)) == ("", False)


def test_download_dialog_ignores_escape(host):
    from syntra_studio.gui.update_ui import _DownloadDialog

    dlg = _DownloadDialog(host)
    dlg.show()
    o = overlays(host)[0]
    QApplication.processEvents()
    QTest.keyClick(QApplication.focusWidget() or o, Qt.Key_Escape)
    assert overlays(host) == [o]
    dlg.set_percent(40)
    dlg.installing()
    dlg.close()
    loop = QEventLoop()
    QTimer.singleShot(30, loop.quit)
    loop.exec()
    assert not overlays(host)


def test_no_text_prompt_windows_left_in_the_gui():
    from pathlib import Path

    root = Path(dialogs.__file__).parent
    assert not [p.name for p in root.rglob("*.py")
                if p.name != "dialogs.py" and "QInputDialog.get" in p.read_text(encoding="utf-8")]
