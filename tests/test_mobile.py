"""Syntra Mobile: a ponte na rede local, o pareamento e os comandos que chegam ao app (sem hardware)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from syntra_studio import mobile_server as ms
from syntra_studio.config import Config
from syntra_studio.manager import Manager


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def request(server, path, body=None, token="", headers=None, raw=None):
    """(status, corpo) falando com o servidor de verdade em 127.0.0.1."""
    req = urllib.request.Request(f"http://127.0.0.1:{server.port}{path}", method="GET")
    if body is not None or raw is not None:
        req.data = raw if raw is not None else json.dumps(body).encode()
        req.method = "POST"
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=10) as res:
            return res.status, res.read(), res.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


@pytest.fixture
def server(tmp_path):
    calls = []

    def action(name, args):
        if name == "boom":
            raise RuntimeError("falha interna com detalhe")
        if name == "no":
            raise ms.ActionError("Não dá agora.")
        calls.append((name, args))
        return "feito"

    srv = ms.MobileServer(ms.Pairing(tmp_path / "mobile.json"), lambda view: {"view": view}, action, port=0,
                          host="127.0.0.1", assets=lambda: {"icons": {}}, image=lambda k: b"png" if k == "a" else None)
    srv.calls = calls
    srv.start()
    yield srv
    srv.stop()


def pair(server):
    status, body, _ = request(server, "/api/pair", {"pin": server.pairing.pin, "name": "Teste"})
    assert status == 200
    return json.loads(body)["token"]


def test_nothing_is_served_without_pairing(server):
    for path in ("/api/state", "/api/assets", "/api/image?id=a"):
        assert request(server, path)[0] == 401
        assert request(server, path, token="chute")[0] == 401
    assert request(server, "/api/action", {"action": "lights"})[0] == 401
    assert server.calls == []


def test_pairing_token_works_and_is_stored_only_as_hash(server, tmp_path):
    first_pin = server.pairing.pin
    token = pair(server)
    assert server.pairing.pin != first_pin  # cada PIN pareia um celular só
    saved = (tmp_path / "mobile.json").read_text(encoding="utf-8")
    assert token not in saved and "Teste" in saved
    status, body, _ = request(server, "/api/state?view=fans", token=token)
    assert status == 200 and json.loads(body) == {"view": "fans"}
    assert request(server, "/api/image?id=a", token=token)[1] == b"png"
    assert request(server, "/api/image?id=b", token=token)[0] == 404
    status, body, _ = request(server, "/api/action", {"action": "lights", "args": {"x": 1}}, token=token)
    assert status == 200 and json.loads(body)["message"] == "feito"
    assert server.calls == [("lights", {"x": 1})]
    assert ms.Pairing(tmp_path / "mobile.json").valid(token)  # continua pareado depois de reabrir o app
    server.pairing.forget_all()
    assert request(server, "/api/state", token=token)[0] == 401


def test_wrong_pin_locks_and_changes_the_pin(tmp_path):
    clock = Clock()
    pairing = ms.Pairing(tmp_path / "m.json", clock=clock)
    pin = pairing.pin
    wrong = "000000" if pin != "000000" else "111111"
    for _ in range(ms.PIN_TRIES):
        with pytest.raises(ms.ActionError, match="incorreto"):
            pairing.pair(wrong, "x")
    assert pairing.pin != pin
    with pytest.raises(ms.ActionError, match="Muitas tentativas"):
        pairing.pair(pairing.pin, "x")  # nem o PIN certo entra durante a espera
    clock.now += ms.PIN_LOCK + 1
    assert pairing.valid(pairing.pair(pairing.pin, "x"))


def test_errors_reach_the_phone_without_internal_detail(server):
    token = pair(server)
    status, body, _ = request(server, "/api/action", {"action": "no"}, token=token)
    assert status == 400 and json.loads(body)["message"] == "Não dá agora."
    status, body, _ = request(server, "/api/action", {"action": "boom"}, token=token)
    assert status == 500 and b"detalhe" not in body


def test_refuses_other_sites_and_odd_requests(server):
    token = pair(server)
    assert request(server, "/", headers={"Host": "evil.example.com"})[0] == 403  # DNS rebinding
    assert request(server, "/api/state", token=token, headers={"Host": "evil.example.com:37900"})[0] == 403
    # um formulário de outro site não manda JSON
    assert request(server, "/api/action", raw=b'{"action":"lights"}', token=token,
                   headers={"Content-Type": "text/plain"})[0] == 400
    assert request(server, "/api/action", raw=b"x" * (ms.MAX_BODY + 1), token=token)[0] in (400, 413)
    for path in ("/../config.py", "/assets/mobile/app.js", "/%2e%2e/mobile_server.py", "/app.js/.."):
        assert request(server, path)[0] == 404
    assert server.calls == []


def test_page_files_are_served_with_strict_headers(server):
    for path in ms.STATIC:
        status, body, headers = request(server, path)
        assert status == 200 and body, path
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert "default-src 'self'" in headers["Content-Security-Policy"]


def test_only_local_addresses_are_accepted():
    for ip in ("192.168.0.20", "10.0.0.4", "172.16.5.1", "127.0.0.1", "::ffff:192.168.1.9", "fe80::1%eth0"):
        assert ms._local_client(ip), ip
    for ip in ("8.8.8.8", "2606:4700::1111", "lixo"):
        assert not ms._local_client(ip), ip


# ===================================================================== dentro do app
pytest.importorskip("PySide6")

from tests.test_gui import FakeBackend, _wait, qapp, window  # noqa: E402,F401


def ask(qapp, win, fn):
    """Chama a ponte de outra thread (como o servidor faz) enquanto a interface processa eventos."""
    out = {}

    def work():
        try:
            out["ok"] = fn()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    t = threading.Thread(target=work, daemon=True)
    t.start()
    assert _wait(qapp, lambda: not t.is_alive())
    if "error" in out:
        raise out["error"]
    return out["ok"]


def test_mobile_is_off_until_turned_on(window):
    assert window.prefs.mobile is False and not window.mobile.server.running


def test_every_screen_can_be_read(qapp, window):
    for view in ("home", "devices", f"devices:{window.devices[0].id}", "fans", "games", "overlay", "optimize",
                 "profiles", "extras", "settings"):
        data = ask(qapp, window, lambda v=view: window.mobile._state(v))
        json.dumps(data)  # tudo tem de virar JSON
        assert data["deviceCount"] == 3 and data["theme"] == "syntra"
    assets = ask(qapp, window, window.mobile._assets)
    assert assets["icons"]["home"].startswith("M") and set(assets["themes"]) == {"syntra", "black", "light"}
    assert assets["backdrop"].startswith("data:image/jpeg;base64,")
    home = ask(qapp, window, lambda: window.mobile._state("home"))
    for d in home["devices"]:
        assert ask(qapp, window, lambda k=d["image"]: window.mobile._image(k)).startswith(b"\x89PNG")
    assert ask(qapp, window, lambda: window.mobile._image("thumb:rainbow")).startswith(b"\x89PNG")
    assert ask(qapp, window, lambda: window.mobile._image("thumb:../x")) is None


def test_lighting_commands_change_the_app(qapp, window):
    do = lambda name, args: ask(qapp, window, lambda: window.mobile._action(name, args))  # noqa: E731
    do("effect", {"target": "all", "effect": "rainbow"})
    assert window.manager.config.global_settings.mode == "sw:rainbow"
    assert all(window.manager.settings(d).mode == "sw:rainbow" for d in window.included_devices())
    d = window.devices[0]
    do("effect", {"target": d.id, "effect": "static"})
    do("color", {"target": d.id, "color": "#112233"})
    do("level", {"target": d.id, "brightness": 40, "speed": 100})
    s = window.manager.settings(d)
    assert (s.mode, s.colors[0], s.brightness) == ("sw:static", "#112233", 0.4) and s.speed > 3.9
    assert window.lights_on
    do("lights", {})
    assert not window.lights_on and window.manager.settings(d).mode == "sw:off"
    do("lights", {})
    assert window.lights_on
    do("effect", {"target": d.id, "effect": "fx:matrix"})
    assert window.manager.settings(d).mode == "sw:canvas" and window.manager.canvas.source == "matrix"


@pytest.mark.parametrize("name,args", [
    ("effect", {"target": "all", "effect": "custom"}),
    ("effect", {"target": "all", "effect": "hw:1"}),
    ("effect", {"target": "nao-existe", "effect": "static"}),
    ("color", {"target": "all", "color": "red;x"}),
    ("level", {"target": "all", "brightness": "muito"}),
    ("clean", {"ids": ["temp"]}),                          # sem confirmar não apaga
    ("clean", {"ids": ["C:\\Windows"], "confirm": True}),  # só categorias conhecidas
    ("fan_mode", {"id": "x", "mode": "fixed"}),
    ("overlay", {"on": "sim"}),
    ("macro", {"id": "inexistente"}),
    ("apagar_tudo", {}),
])
def test_bad_commands_are_refused(qapp, window, monkeypatch, name, args):
    from syntra_studio import optimizer

    monkeypatch.setattr(optimizer, "clean", lambda *_a: pytest.fail("não podia limpar"))
    with pytest.raises(ms.ActionError):
        ask(qapp, window, lambda: window.mobile._action(name, args))


def test_fan_commands_write_the_same_settings_as_the_pc(qapp, window):
    from syntra_studio.fans import FanChannel, FanService, Temp, fan_settings

    class Fake:
        def read(self):
            return ([FanChannel("/lpc/c/control/2", "System Fan #1", "placa", 1050, 40, 0, 100),
                     FanChannel("/lpc/c/control/9", "Pump", "placa", 2600, 100, 0, 100)],
                    [Temp("/lpc/c/temperature/0", "CPU", "placa", 47.0)])

        def set_percent(self, *_a):
            pass

        def set_default(self, *_a):
            pass

        def identify(self, *_a):
            pass

        def close(self):
            pass

    window.fans.stop()
    window.fans = FanService(window.manager.config, backend_factory=Fake, interval=0.05)
    window.fans.start()
    assert _wait(qapp, lambda: len(window.fans.snapshot().fans) == 2)
    do = lambda name, args: ask(qapp, window, lambda: window.mobile._action(name, args))  # noqa: E731
    cfg = window.manager.config.fans
    do("fan_preset", {"preset": "silent"})
    assert cfg["controls"]["/lpc/c/control/2"]["preset"] == "silent"
    assert cfg["controls"]["/lpc/c/control/2"]["source"] == "/lpc/c/temperature/0"
    assert "/lpc/c/control/9" not in cfg["controls"]  # a bomba não acompanha o perfil
    assert ask(qapp, window, lambda: window.mobile._state("fans"))["preset"] == "silent"
    do("fan_fixed", {"id": "/lpc/c/control/2", "value": 250})
    s = fan_settings(cfg, window.fans.snapshot().fans[0])
    assert (s["mode"], s["fixed"]) == ("fixed", 100)
    do("fan_mode", {"id": "/lpc/c/control/2", "mode": "auto"})
    assert cfg["controls"]["/lpc/c/control/2"]["mode"] == "auto"


def test_profiles_and_keyboard_from_the_phone(qapp, window):
    do = lambda name, args: ask(qapp, window, lambda: window.mobile._action(name, args))  # noqa: E731
    do("profile_save", {"name": "Do celular"})
    profile = window.profiles.profiles[-1]
    assert profile.name == "Do celular" and window.current_profile == profile.id
    do("effect", {"target": "all", "effect": "breathing"})
    assert window.profile_dirty
    do("profile_apply", {"id": profile.id})
    assert _wait(qapp, lambda: not window.profile_dirty)
    do("autoclick", {"on": False})
    assert window.manager.config.keyboard["autoclick"]["enabled"] is False


def test_firewall_rule_is_local_private_and_replaced():
    ran = []

    class Done:
        returncode = 0

    from syntra_studio.gui import mobile

    real = mobile.sys.platform
    mobile.sys.platform = "win32"
    try:
        assert mobile.firewall(True, 37900, run=lambda cmd, **_k: ran.append(cmd) or Done())
        assert mobile.firewall(False, 37900, run=lambda cmd, **_k: ran.append(cmd) or Done())
    finally:
        mobile.sys.platform = real
    assert [c[3] for c in ran] == ["delete", "add", "delete"]
    add = ran[1]
    assert "remoteip=localsubnet" in add and "profile=private,domain" in add and "localport=37900" in add


def test_switch_in_settings_starts_and_stops_the_bridge(qapp, window):
    rules = []
    window.mobile.firewall = lambda allow, port: rules.append((allow, port)) or True
    window.mobile.server.host, window.mobile.server.port = "127.0.0.1", 0
    window.mobile.set_enabled(True)
    assert window.prefs.mobile and window.mobile.server.running
    token = window.mobile.pairing.pair(window.mobile.pairing.pin, "Teste")
    out = {}
    t = threading.Thread(target=lambda: out.update(r=request(window.mobile.server, "/api/state?view=home",
                                                            token=token)), daemon=True)
    t.start()
    assert _wait(qapp, lambda: not t.is_alive())
    assert out["r"][0] == 200 and window.mobile.watching()
    window.mobile.set_enabled(False)
    assert not window.mobile.server.running and not window.mobile.watching()
    assert _wait(qapp, lambda: [a for a, _p in rules] == [True, False])


# ===================================================================== controle total (a janela no celular)
def spot(win, widget, dx=None, dy=None):
    """Onde o componente está na imagem da tela (0..1), como o celular tocaria."""
    from PySide6.QtCore import QPoint

    p = widget.mapTo(win, QPoint(widget.width() // 2 if dx is None else dx, widget.height() // 2 if dy is None else dy))
    return {"x": p.x() / (win.width() - 1), "y": p.y() / (win.height() - 1)}


@pytest.fixture
def remote(qapp, window):
    from PySide6.QtCore import Qt

    window.prefs.mobile_screen = True
    window.resize(1280, 800)
    window.show()
    qapp.processEvents()
    do = lambda name, args: ask(qapp, window, lambda: window.mobile._action(name, args))  # noqa: E731

    def send(**args):
        do("input", args)
        for _ in range(20):
            qapp.processEvents()

    window.send = send
    yield window
    window.mobile.screen.release()
    assert not qapp.testAttribute(Qt.AA_DontUseNativeDialogs)


def frame(qapp, win, since=0):
    return ask(qapp, win, lambda: win.mobile._screen(since))


def test_screen_frames_only_when_something_changes(qapp, remote):
    number, jpeg = frame(qapp, remote)
    assert jpeg.startswith(b"\xff\xd8") and len(jpeg) > 5000
    assert remote.mobile.screen.active
    remote.go("settings")
    qapp.processEvents()
    changed = frame(qapp, remote, number)
    assert changed is not None and changed[0] > number


def test_screen_can_be_turned_off_on_the_pc(qapp, remote):
    remote.mobile.set_screen_enabled(False)
    with pytest.raises(ms.ActionError, match="Controle total"):
        frame(qapp, remote)
    with pytest.raises(ms.ActionError, match="Controle total"):
        remote.send(type="tap", x=.5, y=.5)
    assert ask(qapp, remote, lambda: remote.mobile._state("home"))["remote"] is False


def test_tap_text_and_keys_work_like_on_the_pc(qapp, remote):
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QPushButton, QVBoxLayout, QWidget

    page = QWidget(remote)
    lay = QVBoxLayout(page)
    edit, box, button = QLineEdit(), QCheckBox("marcar"), QPushButton("vai")
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    for w in (edit, box, button):
        lay.addWidget(w)
    page.setAutoFillBackground(True)
    page.setGeometry(300, 200, 300, 200)
    page.show()
    page.raise_()
    qapp.processEvents()
    remote.send(type="tap", **spot(remote, button))
    remote.send(type="tap", **spot(remote, box, dx=8))
    assert clicks == [1] and box.isChecked()
    remote.send(type="tap", **spot(remote, edit))
    remote.send(type="text", text="Olá PC 42")
    remote.send(type="key", key="backspace")
    remote.send(type="key", key="a", mods=["ctrl"])
    remote.send(type="text", text="novo")
    assert edit.text() == "novo"


def test_sidebar_scroll_and_drag(qapp, remote):
    from PySide6.QtCore import QMimeData
    from PySide6.QtWidgets import QLabel, QScrollArea, QSlider, QVBoxLayout, QWidget
    from PySide6.QtCore import Qt

    from syntra_studio.gui.mobile_screen import take_drag

    area = QScrollArea(remote)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    for i in range(60):
        lay.addWidget(QLabel(f"linha {i}"))
    area.setWidget(inner)
    area.setGeometry(300, 100, 300, 300)
    area.show()
    area.raise_()
    qapp.processEvents()
    remote.send(type="wheel", dy=-480, **spot(remote, area))
    assert area.verticalScrollBar().value() > 0
    area.hide()

    slider = QSlider(Qt.Horizontal, remote)
    slider.setRange(0, 100)
    slider.setGeometry(300, 450, 400, 30)
    slider.show()
    slider.raise_()
    qapp.processEvents()
    remote.send(type="down", **spot(remote, slider, dx=6))
    remote.send(type="move", **spot(remote, slider, dx=390))
    remote.send(type="up", **spot(remote, slider, dx=390))
    assert slider.value() > 90 and not slider.isSliderDown()

    dropped = []

    class Source(QWidget):
        def mouseMoveEvent(self, _ev):
            mime = QMimeData()
            mime.setData("application/x-teste", b"carta")
            assert take_drag(mime)

    class Target(QWidget):
        def dragEnterEvent(self, ev):
            ev.acceptProposedAction()

        def dropEvent(self, ev):
            dropped.append(bytes(ev.mimeData().data("application/x-teste")))

    a, b = Source(remote), Target(remote)
    b.setAcceptDrops(True)
    a.setGeometry(300, 500, 100, 100)
    b.setGeometry(600, 500, 100, 100)
    for w in (a, b):
        w.show()
        w.raise_()
    qapp.processEvents()
    remote.send(type="down", **spot(remote, a))
    remote.send(type="move", **spot(remote, b))
    remote.send(type="up", **spot(remote, b))
    assert dropped == [b"carta"]
    assert not take_drag(QMimeData())  # fora de um toque do celular o arrasto do PC continua normal


def test_dialogs_opened_by_a_tap_can_be_answered(qapp, remote):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton

    from syntra_studio.gui.dialogs import ask as confirm

    answers = []
    button = QPushButton("apagar", remote)
    button.setGeometry(300, 200, 120, 40)
    button.clicked.connect(lambda: answers.append(confirm(remote, "Certeza?", "Texto", "Sim")))
    button.show()
    button.raise_()
    qapp.processEvents()

    def touch_ok():  # o segundo toque chega enquanto o diálogo do primeiro ainda está aberto
        ok = next((b for b in remote.findChildren(QPushButton) if b.text() == "Sim" and b.isVisible()), None)
        if ok is None:
            QTimer.singleShot(50, touch_ok)
        else:
            remote.mobile.screen.input({"type": "tap", **spot(remote, ok)})

    QTimer.singleShot(100, touch_ok)
    remote.send(type="tap", **spot(remote, button))
    assert _wait(qapp, lambda: answers == [True])


@pytest.mark.parametrize("ignored_by_qt", [False, True])
def test_menus_appear_and_receive_taps(qapp, remote, ignored_by_qt):
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QComboBox

    class Swallow(QObject):  # como no Windows do CI: a lista recebe o toque e não escolhe nada
        def eventFilter(self, _obj, ev):
            return ev.type() == QEvent.MouseButtonRelease

    combo = QComboBox(remote)
    combo.addItems(["um", "dois", "três"])
    chosen = []
    combo.activated.connect(chosen.append)
    combo.setGeometry(300, 200, 200, 32)
    combo.show()
    combo.raise_()
    qapp.processEvents()
    remote.send(type="tap", **spot(remote, combo))
    layers = remote.mobile.screen.layers()
    assert len(layers) == 2
    popup, at = layers[-1]
    view = combo.view()
    rect = view.visualRect(view.model().index(2, 0))
    p = view.viewport().mapTo(popup, rect.center()) + at
    swallow = Swallow()
    if ignored_by_qt:
        view.viewport().installEventFilter(swallow)
    # diagnóstico: onde o segundo toque cai (só aparece se o teste falhar)
    screen, hits = remote.mobile.screen, []
    real_hit = screen._hit

    def spy(fx, fy):
        hit = real_hit(fx, fy)
        hits.append(hit and (type(hit[0]).__name__, type(hit[1]).__name__, hit[2].toTuple()))
        return hit

    screen._hit = spy
    before = dict(platform=qapp.platformName(), style=qapp.style().name(), win=remote.geometry().getRect(),
                  screen=qapp.primaryScreen().geometry().getRect(), popup=type(popup).__name__,
                  geo=popup.geometry().getRect(), at=at.toTuple(), p=p.toTuple(), rect=rect.getRect(),
                  active=type(qapp.activePopupWidget()).__name__,
                  item_global=view.viewport().mapToGlobal(rect.center()).toTuple())
    remote.send(type="tap", x=p.x() / (remote.width() - 1), y=p.y() / (remote.height() - 1))
    after = dict(hits=hits, visible=popup.isVisible(), row=view.currentIndex().row(), chosen=chosen)
    assert combo.currentText() == "três" and len(remote.mobile.screen.layers()) == 1, f"{before} {after}"
    assert chosen == [2]  # escolhido uma vez só


def test_hidden_window_is_used_without_appearing_and_goes_back(qapp, remote):
    from PySide6.QtCore import Qt

    remote.hide()
    qapp.processEvents()
    assert frame(qapp, remote)[1]
    assert remote.isVisible() and remote.testAttribute(Qt.WA_DontShowOnScreen)
    assert qapp.testAttribute(Qt.AA_DontUseNativeDialogs)
    remote.mobile.screen.release()
    qapp.processEvents()
    assert not remote.isVisible() and not remote.testAttribute(Qt.WA_DontShowOnScreen)
    frame(qapp, remote)
    remote._show()  # a pessoa abriu pelo ícone da bandeja
    qapp.processEvents()
    assert remote.isVisible() and not remote.testAttribute(Qt.WA_DontShowOnScreen)
    assert not remote.mobile.screen.active


def test_screen_session_expires(qapp, remote):
    frame(qapp, remote)
    remote.mobile.screen._seen -= 60
    remote.mobile.screen._expire()
    assert not remote.mobile.screen.active


@pytest.mark.parametrize("args", [{"type": "tap", "x": 2, "y": 0}, {"type": "tap", "x": "0", "y": 0},
                                  {"type": "text", "text": "x" * 501}, {"type": "key", "key": "power"},
                                  {"type": "key", "key": "a", "mods": ["super"]}, {"type": "exec"}])
def test_bad_screen_input_is_refused(qapp, remote, args):
    with pytest.raises(ms.ActionError):
        remote.send(**args)


def test_screen_route(server):
    token = pair(server)
    assert request(server, "/api/screen?since=0")[0] == 401
    assert request(server, "/api/screen?since=0", token=token)[0] == 204
    server.screen = lambda since: (7, b"\xff\xd8jpeg")
    status, body, headers = request(server, "/api/screen?since=abc", token=token)
    assert status == 200 and body.startswith(b"\xff\xd8") and headers["X-Frame"] == "7"
