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


def test_phone_lists_the_same_devices_as_the_pc_home(qapp, window, monkeypatch):
    """Mouse, teclado e fone que o Windows lista aparecem no celular mesmo sem nenhum aparelho com luz."""
    from syntra_studio.inventory import Peripheral

    peripherals = [Peripheral("mouse", "Mouse USB", "046D:C05A"), Peripheral("keyboard", "Teclado Genérico", "1A2C:0001")]
    monkeypatch.setattr(window, "refresh_peripherals", lambda *a, **k: None)
    assert _wait(qapp, lambda: not window._periph_busy)  # a leitura da abertura não pode apagar a lista do teste
    window.peripherals, window.devices = peripherals, []
    home = ask(qapp, window, lambda: window.mobile._state("home"))
    assert home["deviceCount"] == 2
    assert [(d["name"], d["kind"]) for d in home["devices"]] == [("Mouse USB", "other"), ("Teclado Genérico", "other")]
    for d in home["devices"]:
        assert ask(qapp, window, lambda k=d["image"]: window.mobile._image(k)).startswith(b"\x89PNG")
    mouse, keyboard = home["devices"]
    seen = ask(qapp, window, lambda: window.mobile._state(f"devices:{mouse['id']}"))["lighting"]
    assert seen["target"] == mouse["id"] and seen["other"]["name"] == "Mouse USB" and seen["panels"]
    seen = ask(qapp, window, lambda: window.mobile._state(f"devices:{keyboard['id']}"))["lighting"]
    assert {"Aparelho", "Auto clique", "Novo macro"} <= {s["title"] for s in seen["panels"]}
    json.dumps(seen)
    gone = ask(qapp, window, lambda: window.mobile._state("devices:periph:nao-existe"))["lighting"]
    assert gone["target"] == "all" and "other" not in gone
    with pytest.raises(ms.ActionError):  # sem luz para mudar
        ask(qapp, window, lambda: window.mobile._action("effect", {"target": mouse["id"], "effect": "static"}))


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


# ===================================================================== ajustes de cada aparelho
def _fields(qapp, win, target):
    """{id do campo: campo} que o celular recebe para este aparelho."""
    data = ask(qapp, win, lambda: win.mobile._state(f"devices:{target}"))
    json.dumps(data)
    return {f["id"]: f for s in data["lighting"]["panels"] for f in s["fields"] if f["id"]}


def _set(qapp, win, target, field, value=None, **extra):
    return ask(qapp, win, lambda: win.mobile._action("set", {"target": target, "field": field, "value": value, **extra}))


def _with_peripherals(qapp, win, monkeypatch, *peripherals):
    monkeypatch.setattr(win, "refresh_peripherals", lambda *a, **k: None)
    assert _wait(qapp, lambda: not win._periph_busy)
    win._periph_done(list(peripherals))


def test_light_device_settings_from_the_phone(qapp, window):
    d = next(x for x in window.devices if x.resizable_zones() or len(x.zones) > 1)
    fields = _fields(qapp, window, d.id)
    assert {"dev.name", "dev.control", "cal.0", "cal.reset"} <= set(fields)
    _set(qapp, window, d.id, "dev.name", "Controladora da mesa")
    assert window.device_name(d) == "Controladora da mesa"
    _set(qapp, window, d.id, "cal.1", 50)
    assert window.manager.config.calibration[d.id] == [1.0, 0.5, 1.0]
    _set(qapp, window, d.id, "cal.reset")
    assert d.id not in window.manager.config.calibration
    zi = next(int(k.split(".")[1]) for k in fields if k.startswith("zone."))
    _set(qapp, window, d.id, f"zone.{zi}.name", "Fan de cima")
    assert window.prefs.zone_meta(d.id, zi)["name"] == "Fan de cima"
    _set(qapp, window, d.id, f"zone.{zi}.own", True)
    _set(qapp, window, d.id, f"zone.{zi}.color", "#AA0000")
    assert window.manager.settings(d).zones[str(zi)]["colors"][0] == "#aa0000"
    _set(qapp, window, d.id, f"zone.{zi}.on", False)
    assert window.manager.settings(d).zones[str(zi)]["mode"] == "sw:off"
    if d.resizable_zones():
        rz, lo, hi = d.resizable_zones()[0]
        _set(qapp, window, d.id, f"zone.{rz}.leds", hi + 500)  # fora do limite: fica no máximo do aparelho
        assert _wait(qapp, lambda: next(x for x in window.devices if x.id == d.id).zones[rz].led_count == hi)
    _set(qapp, window, d.id, "dev.control", False)
    assert window.manager.settings(d).released


def test_only_listed_fields_with_valid_values_are_accepted(qapp, window):
    d = window.devices[0]
    for field, value in (("nao.existe", 1), ("dev.name", "x" * 61), ("dev.name", 5), ("cal.0", "muito"),
                         ("dev.control", "sim"), ("dev.icon", "../x"), ("", None)):
        with pytest.raises(ms.ActionError):
            _set(qapp, window, d.id, field, value)
    with pytest.raises(ms.ActionError):
        _set(qapp, window, "periph:nao-existe", "periph.name", "x")


def test_keyboard_locks_autoclick_and_macros_from_the_phone(qapp, window, monkeypatch):
    from syntra_studio.inventory import Peripheral
    from syntra_studio.keyboard_win import Keyboard
    from tests.test_gui import _KbApi

    api = _KbApi()
    window.kb_tools = Keyboard(api)
    kb = Peripheral("keyboard", "Teclado Genérico", "1A2C:0001")
    _with_peripherals(qapp, window, monkeypatch, kb)
    t = f"periph:{kb.key}"
    _set(qapp, window, t, "lock.caps", True)
    assert api.locks[0x14] is True
    _set(qapp, window, t, "click.combo", "ctrl+f7")
    _set(qapp, window, t, "click.interval", "250")
    _set(qapp, window, t, "click.button", "right")
    ac = window.manager.config.keyboard["autoclick"]
    assert (ac["combo"], ac["interval_ms"], ac["button"]) == ("Ctrl+F7", 250, "right")
    with pytest.raises(ms.ActionError):  # letra sozinha atrapalharia a digitação
        _set(qapp, window, t, "click.combo", "a")
    _set(qapp, window, t, "macro.add")
    mid = window.keyboard_service.cfg.macros[-1].id
    _set(qapp, window, t, f"macro.{mid}.name", "Assinatura")
    _set(qapp, window, t, f"macro.{mid}.combo", "Ctrl+Shift+K")
    _set(qapp, window, t, f"macro.{mid}.value", "obrigado")
    saved = window.manager.config.keyboard["macros"][-1]
    assert (saved["name"], saved["combo"], saved["value"]) == ("Assinatura", "Ctrl+Shift+K", "obrigado")
    with pytest.raises(ms.ActionError, match="confirmado"):
        _set(qapp, window, t, f"macro.{mid}.remove")
    remove = _fields(qapp, window, t)[f"macro.{mid}.remove"]
    with pytest.raises(ms.ActionError, match="mudaram"):
        _set(qapp, window, t, f"macro.{mid}.remove", confirm=True, seen="outra pergunta")
    _set(qapp, window, t, f"macro.{mid}.remove", confirm=True, seen=remove["confirm"])
    assert not window.keyboard_service.cfg.macros


def test_mouse_settings_and_m686_dpi_from_the_phone(qapp, window, monkeypatch):
    from syntra_studio import inventory, mouse_hid, winmouse

    calls = []

    class Fake:
        def read(self):
            return winmouse.MouseSettings()

        def __getattr__(self, name):
            return lambda *a: calls.append((name, a)) or True

    monkeypatch.setattr(winmouse, "supported", lambda: True)
    monkeypatch.setattr(winmouse, "WinMouse", Fake)
    monkeypatch.setattr(mouse_hid, "read_memory", lambda *a, **k: (None, "mouse não encontrado"))
    mouse = inventory.Peripheral("mouse", inventory.M686_NAME, "25A7:FA35")
    _with_peripherals(qapp, window, monkeypatch, mouse)
    t = f"periph:{mouse.key}"
    _set(qapp, window, t, "win.speed", 99)
    assert calls[-1] == ("set_speed", (20,))
    assert "mouse.read" not in _fields(qapp, window, t)  # ler e gravar passam pela página do PC
    _set(qapp, window, t, "mouse.open")
    assert window.current == t
    _set(qapp, window, t, "dpi.0.value", 1649)
    assert window.periph_page.panel.prof.dpi[0].value == 1600
    assert window.prefs.devices[mouse.key]["mouse"]["profiles"][0]["dpi"][0]["value"] == 1600
    fields = _fields(qapp, window, t)
    assert "mouse.write" not in fields  # sem leitura não há o que gravar
    with pytest.raises(ms.ActionError, match="confirmado"):
        _set(qapp, window, t, "mouse.read")
    _set(qapp, window, t, "mouse.read", confirm=True, seen=fields["mouse.read"]["confirm"])
    assert _wait(qapp, lambda: not window.periph_page.panel._diag_busy)


def test_k619_light_is_written_only_after_confirming(qapp, window, monkeypatch):
    from syntra_studio import inventory, k619_hid

    written = []
    monkeypatch.setattr(k619_hid, "write_keyboard_light",
                        lambda *a, **k: written.append(a) or k619_hid.WriteResult(True, "Gravado", verified=True))
    kb = inventory.Peripheral("keyboard", inventory.K619_NAME, "258A:0049")
    _with_peripherals(qapp, window, monkeypatch, kb)
    t = f"periph:{kb.key}"
    _set(qapp, window, t, "k619.open")
    _set(qapp, window, t, "k619.mode", "2")
    _set(qapp, window, t, "k619.bright", 5)
    fields = _fields(qapp, window, t)
    assert window.periph_page.k619_light.draft.mode == 2 and not written
    with pytest.raises(ms.ActionError, match="confirmado"):
        _set(qapp, window, t, "k619.store")
    _set(qapp, window, t, "k619.store", confirm=True, seen=fields["k619.store"]["confirm"])
    assert _wait(qapp, lambda: not window.periph_page.k619_light.busy) and len(written) == 1


def test_controller_settings_from_the_phone(qapp, window):
    from syntra_studio.gamepads import Pad

    pad = Pad("ps5:teste", "DualSense", "ps5", "Bluetooth")
    window.gamepads._pads[pad.id] = pad
    t = f"pad:{pad.id}"
    for field, value in (("pad.players", "2"), ("tl.preset", "resist"), ("tl.strength", 7), ("rumble_l", 30),
                         ("drift.on", True), ("drift.l.inner", 12), ("drift.lt", 5)):
        _set(qapp, window, t, field, value)
    cfg = window.prefs.devices[pad.id]["pad"]
    assert cfg["players"] == 2 and cfg["rumble_l"] == 30
    assert (cfg["tl"]["preset"], cfg["tl"]["strength"]) == ("resist", 7)
    assert cfg["drift"]["on"] and cfg["drift"]["l"]["inner"] == 0.12 and cfg["drift"]["lt"] == 0.05
    _set(qapp, window, t, "drift.calibrate")
    assert _wait(qapp, lambda: window.prefs.devices[pad.id]["pad"]["drift"]["l"]["inner"] != 0.12, ms=8000)
    window.gamepads._pads.pop(pad.id)


def test_jbl_headset_and_battery_reach_the_phone(qapp, window, monkeypatch):
    from syntra_studio import inventory
    from syntra_studio.gui import jbl_panel

    sent = []
    monkeypatch.setattr(jbl_panel.JblPanel, "_queue", lambda self, tag, action: sent.append(tag))
    head = inventory.Peripheral("headset", "JBL Quantum 610", "0ECB:205C")
    _with_peripherals(qapp, window, monkeypatch, head)
    t = f"periph:{head.key}"
    fields = _fields(qapp, window, t)
    assert {"jbl.on", "jbl.preset", "jbl.speed", "jbl.sidetone", "jbl.autooff"} <= set(fields)

    window.battery_watch.take(head.key, head.name, 80, True)
    card = next(d for d in ask(qapp, window, lambda: window.mobile._state("home"))["devices"] if d["id"] == t)
    assert card["battery"] == {"level": 80, "charging": True, "stale": False}

    _set(qapp, window, t, "jbl.preset", "custom")
    _set(qapp, window, t, "jbl.color", "#112233")
    saved = window.prefs.devices[head.key]["jbl_light"]
    assert saved["preset"] == "custom" and saved["keys"][0][0] == "#112233"
    assert "write" in sent
    _set(qapp, window, t, "jbl.preset", "spectrum")
    _set(qapp, window, t, "jbl.speed", "25")            # num estilo pronto, a velocidade tem de valer
    saved = window.prefs.devices[head.key]["jbl_light"]
    assert saved["preset"] == "custom" and saved["speed"] == 25 and len(saved["keys"]) == 5
    sent.clear()
    _set(qapp, window, t, "jbl.sidetone", "")   # "Escolher…" não manda nada
    assert "write" not in sent
    _set(qapp, window, t, "jbl.sidetone", "2")
    assert "write" in sent


def test_ucal_live_mode_and_fan_rescan_from_the_phone(qapp, window, monkeypatch):
    from syntra_studio.gui import mobile_panels

    calls = []

    def live(device, on):
        calls.append(on)
        return True

    monkeypatch.setattr(window, "set_ucal_live", live)
    monkeypatch.setattr(window.fans_page, "_look_again", lambda: calls.append("fans"))
    ucal = type("Ucal", (), {"id": "ucal:x", "live": False, "live_error": ""})()
    status = type("S", (), {"title": "Teclado", "detail": "", "can_read": False, "can_save": False})()
    record = type("R", (), {"edited": False, "drafts": {}})()
    monkeypatch.setattr(window.ucal_sync, "info", lambda d: status)
    monkeypatch.setattr(window.ucal_sync, "record", lambda d: record)
    section = mobile_panels._ucal_memory(window, ucal)
    next(f for f in section["fields"] if f["id"] == "ucal.live")["apply"](True)
    ask(qapp, window, lambda: window.mobile._action("fan_rescan", {}))
    assert calls == [True, "fans"]
