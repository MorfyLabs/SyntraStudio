"""Ações de cada jogo no RGB ON GAME: teclas, efeitos, dados de Dota/LoL/CS2/Forza/Rocket League."""

import json
import os
import struct
import sys

import pytest

from syntra_studio import game_actions as ga
from syntra_studio import game_fx, games, hud, screen_fx
from syntra_studio.color import BLACK, RGB
from syntra_studio.devices import ucal
from syntra_studio.devices.base import Zone


class Dev:
    def __init__(self, zones):
        self.zones = zones


def keyboard():
    names = ["Escape", "Q", "W", "E", "R", "A", "S", "D", "1", "4", "Space", "Left Shift", "F"]
    return Zone("Teclado", len(names), matrix=(1, len(names)), labels=names, keys=names)


def test_every_game_has_its_own_actions_with_known_keys():
    ids = [g.id for g in games.GAMES if g.id != "chroma"]
    assert set(ids) == set(ga.ACTIONS)
    for gid in ids:
        acts = ga.ACTIONS[gid]
        assert len(acts) >= 5 and len({a.id for a in acts}) == len(acts)
        for a in acts:
            assert a.keys and set(a.keys) <= set(ga.KEYS), (gid, a.id)
            assert a.kind in ga.KINDS and set(a.pad) <= set(ga.PAD_LABELS), (gid, a.id)
    assert len({ga.ACTIONS[g] for g in ids}) == len(ids)  # nenhum jogo é cópia de outro


def test_person_can_change_key_and_color():
    acts = {a.id: a for a in ga.game_actions("genshin", {"map": {"ult": ["g", "nada"]}, "colors": {"ult": "#00ff00"}})}
    assert acts["ult"].keys == ("g",) and acts["ult"].color == RGB(0, 255, 0)
    assert acts["skill"].keys == ("e",)


def test_press_starts_once_holds_and_expires():
    acts = ga.game_actions("overwatch")
    q = ga.KEYS["q"][1]
    t = ga.Tracker()
    presses, held = t.update(acts, {q}, set(), 10.0)
    assert [p.action.id for p in presses] == ["ult"] and held["ult"] == {"q"}
    presses, _ = t.update(acts, {q}, set(), 10.5)  # segurando não dispara de novo
    assert [round(p.age, 1) for p in presses] == [0.5]
    assert t.update(acts, set(), set(), 12.0) == ([], {})


def test_controller_button_fires_the_action():
    t = ga.Tracker()
    presses, _ = t.update(ga.game_actions("genshin"), set(), {"north"}, 1.0)
    assert [p.action.id for p in presses] == ["ult"]


def test_every_effect_changes_a_strip():
    strip = Zone("Fita", 30)
    base = [RGB(20, 20, 20)] * 30
    for acts in ga.ACTIONS.values():
        for a in acts:
            if ga.KINDS[a.kind]:
                assert any(ga.paint_presses(strip, base, [ga.Press(a, ga.KINDS[a.kind] * f)]) != base
                           for f in (0.05, 0.3, 0.6)), a


def scene_for(gid, keys=(), front=None, state=None, config=None, monkeypatch=None):
    svc = games.GameService({"enabled": {gid: True}, "rgb_on_game": True, **(config or {})})
    svc._snap.running = {gid}
    info = games.GAMES_BY_ID[gid]
    svc.inputs.front_process = lambda: front if front is not None else info.processes[0].lower()
    svc.inputs.down = lambda vks: {ga.KEYS[k][1] for k in keys}
    if state is not None:
        svc.push(state)
    return svc, svc.scene()


def test_ult_lights_every_device_and_only_with_the_game_in_front():
    strip = Zone("Fita", 20)
    frame = {0: [BLACK] * 20}
    _, calm = scene_for("genshin")
    calm.t = 1.0
    _, hit = scene_for("genshin", keys=("q",))
    hit.t = 1.0
    assert hit.apply(Dev([strip]), frame) != calm.apply(Dev([strip]), frame)
    _, away = scene_for("genshin", keys=("q",), front="discord.exe")
    assert away.presses == [] and away.held == {}


def test_keyboard_shows_each_action_in_its_color_and_can_be_turned_off():
    z = keyboard()
    _, sc = scene_for("genshin")
    out = sc.apply(Dev([z]), {0: [BLACK] * z.led_count})[0]
    assert out[z.keys.index("E")].g > 100 and out[z.keys.index("E")].r < 40       # habilidade: ciano
    assert out[z.keys.index("Q")].r > out[z.keys.index("Q")].b                    # ultimate: dourado
    _, off = scene_for("genshin", config={"actions": {"genshin": {"on": False}}})
    assert off.actions == () and off.apply(Dev([z]), {0: [BLACK] * z.led_count})[0][z.keys.index("E")] != out[3]


def test_works_on_the_ucal_keyboard():
    zone = ucal.layout_zone()
    leds = ga.key_leds(zone, ga.game_actions("genshin"), {})
    assert leds["ult"]["q"] and leds["sprint"]["lshift"] and len(leds["move"]) == 4


def gsi_cs2(**extra):
    data = {"provider": {"name": "Counter-Strike: Global Offensive", "steamid": "1"},
            "player": {"steamid": "1", "team": "CT", "state": {"health": 100, "round_kills": 0, "round_killhs": 0},
                       "weapons": {"weapon_0": {"name": "weapon_ak47", "state": "active", "ammo_clip": 30,
                                                "ammo_clip_max": 30}}},
            "round": {"phase": "live"}}
    for key, value in extra.items():
        data["player"][key] = {**data["player"].get(key, {}), **value} if isinstance(value, dict) else value
    return games.parse_gsi(data)


def test_cs2_shots_kills_headshots_and_reload():
    a = gsi_cs2()
    b = gsi_cs2(state={"round_kills": 1, "round_killhs": 1},
                weapons={"weapon_0": {"name": "weapon_ak47", "state": "reloading", "ammo_clip": 5, "ammo_clip_max": 30}})
    assert b.reloading and b.ammo == pytest.approx(1 / 6)
    assert {e[0] for e in game_fx.events_between(a, b, 1.0)} >= {"shot", "kill", "headshot"}


def test_cs2_spectating_after_death_does_not_copy_the_other_player():
    st = gsi_cs2(steamid="2", state={"health": 80, "flashed": 255, "round_kills": 3})
    assert not st.alive and st.flashed == 0 and st.kills is None


def test_dota_ready_abilities_and_cfg():
    ab = {"ability0": {"name": "a", "level": 1, "can_cast": True, "cooldown": 0},
          "ability1": {"name": "b", "level": 1, "can_cast": True, "cooldown": 5},
          "ability2": {"name": "p", "passive": True},
          "ability3": {"name": "r", "level": 1, "can_cast": True, "cooldown": 0, "ultimate": True}}
    assert games.dota_ready(ab) == {"q": True, "w": False, "ult": True}
    assert '"abilities"' in games.gsi_cfg_text("dota2") and '"abilities"' not in games.gsi_cfg_text("cs2")


def test_lol_events_do_not_replay_old_ones():
    data = {"activePlayer": {"riotId": "Eu#BR1"},
            "events": {"Events": [{"EventID": 0, "EventName": "GameStart"}]}}
    lights, last = games.riot_events(data, None, "ORDER")
    assert lights == [] and last == 0
    data["events"]["Events"] += [{"EventID": 1, "EventName": "DragonKill"},
                                 {"EventID": 2, "EventName": "Multikill", "KillerName": "Eu"},
                                 {"EventID": 3, "EventName": "Multikill", "KillerName": "Outro"}]
    assert games.riot_events(data, last, "ORDER") == (["dragon", "multikill"], 3)


def test_forza_packet_drives_the_tachometer():
    packet = bytearray(324)
    struct.pack_into("<i", packet, 0, 1)
    struct.pack_into("<fff", packet, 8, 8000.0, 1000.0, 7900.0)
    struct.pack_into("<f", packet, 256, 50.0)
    packet[316], packet[319] = 255, 3
    st = games.parse_forza(bytes(packet))
    assert st.rpm > 0.95 and st.gear == 3 and st.speed == pytest.approx(180) and st.brake == 1
    assert games.parse_forza(bytes(324)) is None and games.parse_forza(b"123") is None
    assert len(game_fx.render_drive(Zone("Fita", 12), st, 0.0)) == 12


def test_rocket_league_stream_split_in_pieces_and_goal():
    reader = games.RocketLeague("Eu")
    state = {"Event": "UpdateState", "Data": json.dumps({"Players": [
        {"Name": "Eu", "TeamNum": 1, "Boost": 50}, {"Name": "Amigo", "TeamNum": 1, "Boost": 90}]})}
    goal = {"Event": "GoalScored", "Data": {"Scorer": {"TeamNum": 0}}}
    raw = json.dumps(state) + json.dumps(goal)
    msgs = reader.feed(raw[:20]) + reader.feed(raw[20:])
    lights = [x for e, d in msgs for x in reader.handle(e, d)]
    assert (reader.team, reader.boost, lights) == ("orange", 0.5, ["goal_blue"])


def test_rocket_league_ini_keeps_the_rest():
    old = "[Other]\nA=1\n\n[TAGame.MatchStatsExporter_TA]\nPort=1\nPacketSendRate=0\n[Fim]\nB=2\n"
    new = games.rl_ini_text(old)
    assert "A=1" in new and "B=2" in new and "PacketSendRate=10" in new and "PacketSendRate=0" not in new
    assert new.count("Port=49123") == 1 and games.rl_ini_text(new) == new
    assert games.rl_ini_text("") == "[TAGame.MatchStatsExporter_TA]\nPort=49123\nPacketSendRate=10\n"


def test_chroma_custom_key_and_created_effect():
    base = [[0x0000FF] * 22 for _ in range(6)]
    keys = [[0] * 22 for _ in range(6)]
    keys[1][2] = 0x01000000 | 0x00FF00
    grid = games.chroma_frame("keyboard", {"effect": "CHROMA_CUSTOM_KEY", "param": {"color": base, "key": keys}})
    assert grid[0][0] == RGB(255, 0, 0) and grid[1][2] == RGB(0, 255, 0)
    svc = games.GameService({"enabled": {"chroma": True}})
    eid = svc.chroma_create("keyboard", {"effect": "CHROMA_STATIC", "param": {"color": 0x00FF00}})
    assert svc._state is None
    svc.chroma_apply([eid])
    assert svc._state.grid[0][0] == RGB(0, 255, 0)


def frame(color, edge=None):
    w, h = screen_fx.WIDTH, screen_fx.HEIGHT
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(edge if edge and (x < 6 or x >= w - 6 or y < 6 or y >= h - 6) else color)
    return bytes(out)


def test_screen_damage_death_and_respawn():
    an = screen_fx.Analyzer()
    assert an.feed(frame((0, 0, 0)), 0.0) == (None, [])  # tela cheia exclusiva: fica o tema
    for i in range(10):
        look, ev = an.feed(frame((40, 90, 60)), 1 + i / 10)
        assert ev == []
    assert look.columns[0].g > look.columns[0].r and len(look.columns) == screen_fx.COLUMNS
    assert an.feed(frame((40, 90, 60), edge=(160, 20, 20)), 2.1)[1] == ["damage"]
    events = [e for i in range(10) for e in an.feed(frame((2, 2, 2)), 2.3 + i / 10)[1]]
    assert events == ["death"] and an.dead
    assert an.feed(frame((40, 90, 60)), 4.0)[1] == ["respawn"]


def test_screen_darkness_without_damage_is_not_death():
    an = screen_fx.Analyzer()
    an.feed(frame((80, 80, 80)), 0.0)
    assert [e for i in range(20) for e in an.feed(frame((0, 0, 0)), 1 + i / 10)[1]] == []


def test_screen_paints_every_device_only_in_games_without_data():
    svc, _ = scene_for("tlou1")
    an = screen_fx.Analyzer()
    look, _ = an.feed(frame((200, 40, 10)), 0.0)
    svc.screen.read = lambda now=None, m=None: (look, [("death", now)])
    strip = Zone("Fita", 24)
    out = svc.scene().apply(Dev([strip]), {0: [BLACK] * 24})[0]
    assert all(c.r > c.g and c.r > c.b for c in out)
    assert not games.GameService({}).screen_on("dota2") and games.GameService({}).screen_on("eldenring")
    svc.set_screen_on("tlou1", False)
    assert svc.scene().screen is None


def test_damage_in_an_already_dark_scene_is_not_death():
    an = screen_fx.Analyzer()
    an.feed(frame((60, 60, 60)), 0.0)
    for i in range(20):
        an.feed(frame((6, 6, 6)), 1 + i / 10)
    assert an.feed(frame((6, 6, 6), edge=(90, 5, 5)), 4.0)[1] == ["damage"]
    assert [e for i in range(20) for e in an.feed(frame((6, 6, 6)), 4.1 + i / 10)[1]] == []


def test_respawn_in_a_dark_place_does_not_stay_dead():
    an = screen_fx.Analyzer()
    for i in range(10):
        an.feed(frame((80, 90, 80)), i / 10)
    an.feed(frame((80, 90, 80), edge=(160, 20, 20)), 1.1)
    events = [e for i in range(120) for e in an.feed(frame((10, 10, 10)), 1.3 + i / 10)[1]]
    assert events == ["death", "respawn"] and not an.dead


def test_cs2_round_result_still_shows_when_dead():
    svc = games.GameService({"enabled": {"cs2": True}})
    svc.push(gsi_cs2())
    svc.push(gsi_cs2(steamid="2"))
    dead = gsi_cs2(steamid="2")
    dead.round_phase, dead.win_team = "over", "CT"
    svc.push(dead)
    assert svc._state.team == "CT" and svc._result[0] == (games.WIN_GREEN, games.WIN_LIGHT)


def test_forza_neutral_keeps_the_gear():
    packet = bytearray(324)
    struct.pack_into("<i", packet, 0, 1)
    struct.pack_into("<fff", packet, 8, 8000.0, 1000.0, 3000.0)
    svc = games.GameService({"enabled": {"forza5": True}})
    for gear in (2, 11):
        packet[319] = gear
        svc.push(games.parse_forza(bytes(packet)))
    assert svc._state.gear == 2 and [e[0] for e in svc._events] == []


@pytest.mark.skipif(sys.platform != "win32", reason="só no Windows")
def test_windows_screen_grab_and_front_window():
    gdi = screen_fx._Gdi()
    try:
        data = gdi.grab()
    finally:
        gdi.close()
    assert len(data) in (0, screen_fx.WIDTH * screen_fx.HEIGHT * 3)  # sem monitor no servidor: vazio
    assert isinstance(ga.Inputs(games.process_name).front_process(), str)
    assert games.process_name(os.getpid()).endswith(".exe")


def all_white(svc):
    kb = Zone("Teclado", 126, matrix=(6, 21), keys=[""] * 126, labels=[""] * 126)
    zones = [kb, Zone("Fan", 16), Zone("Fita", 30)]
    out = svc.scene().apply(Dev(zones), {i: [BLACK] * z.led_count for i, z in enumerate(zones)})
    return all(min(c.r, c.g, c.b) >= 250 for leds in out.values() for c in leds)


def cs2_json(flashed=0, bangs=0, hand=False, phase="live"):
    data = {"provider": {"name": "CS2", "steamid": "1"}, "round": {"phase": phase},
            "player": {"steamid": "1", "team": "CT", "state": {"health": 100, "flashed": flashed}, "weapons": {}}}
    if bangs:
        data["player"]["weapons"]["weapon_0"] = {"name": "weapon_flashbang", "ammo_reserve": bangs,
                                                 "state": "active" if hand else "holstered"}
    return data


@pytest.mark.parametrize("amount", [40, 255])
def test_cs2_any_flashbang_turns_everything_white(monkeypatch, amount):
    svc = games.GameService({"enabled": {"cs2": True}, "rgb_on_game": True})
    monkeypatch.setattr(svc, "current_game", lambda: "cs2")
    svc.push(games.parse_gsi(cs2_json()))
    assert not all_white(svc)
    svc.push(games.parse_gsi(cs2_json(flashed=amount)))
    assert all_white(svc)
    svc.push(games.parse_gsi(cs2_json(flashed=0)))  # passou a cegueira: o branco ainda segura um instante
    assert all_white(svc)
    svc._flash_at -= 5
    assert not all_white(svc)


def test_cs2_own_flashbang_pops_white_after_the_fuse(monkeypatch):
    svc = games.GameService({"enabled": {"cs2": True}, "rgb_on_game": True})
    monkeypatch.setattr(svc, "current_game", lambda: "cs2")
    svc.push(games.parse_gsi(cs2_json(bangs=2, hand=True)))
    svc.push(games.parse_gsi(cs2_json(bangs=1)))
    assert not all_white(svc)
    svc._flash_at -= games.FLASH_FUSE
    assert all_white(svc)


def test_white_screen_counts_only_when_sudden():
    an = screen_fx.Analyzer()
    an.feed(frame((60, 80, 60)), 0.0)
    assert an.feed(frame((250, 250, 250)), 0.1)[0].white == 1.0
    menu = screen_fx.Analyzer()
    assert menu.feed(frame((250, 250, 250)), 0.0)[0].white == 0.0


def test_sustained_red_edges_are_danger_and_a_red_place_is_not():
    an = screen_fx.Analyzer()
    for i in range(10):
        an.feed(frame((70, 90, 70)), i / 10)
    looks = [an.feed(frame((70, 90, 70), edge=(110, 40, 40)), 1 + i / 10)[0] for i in range(40)]
    assert looks[-1].danger and not looks[0].danger
    assert not an.feed(frame((70, 90, 70)), 6.0)[0].danger
    red = screen_fx.Analyzer()
    assert not any(red.feed(frame((150, 40, 30)), i / 10)[0].danger for i in range(40))


def bar_image(part, color=(40, 200, 60), w=640, h=360):
    """Foto com uma barra em (20, 320)-(220, 330), cheia até ``part``."""
    img = bytearray(bytes((30, 30, 40)) * (w * h))
    for y in range(320, 330):
        for x in range(20, 220):
            img[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes(color if x < 20 + 200 * part else (25, 25, 25))
    return w, h, bytes(img)


RECT = (20 / 640, 320 / 360, 200 / 640, 10 / 360)


def test_health_bar_reading_follows_the_bar():
    w, h, full = bar_image(1.0)
    size = hud.crop_size(RECT, w, h)
    mark = hud.calibrate(hud.crop(full, w, h, RECT, size), RECT, size)
    for part in (1.0, 0.5, 0.2):
        assert abs(hud.fill(hud.crop(bar_image(part)[2], w, h, RECT, size), mark) - part) < 0.05
    low = hud.crop(bar_image(0.2, (220, 30, 30))[2], w, h, RECT, size)  # barra que fica vermelha no fim
    assert abs(hud.fill(low, mark) - 0.2) < 0.05
    assert hud.fill(hud.crop(bar_image(0.0)[2], w, h, RECT, size), mark) is None
    reader = hud.HealthReader()
    assert reader.feed(0.5, 10.0) == 0.5 and reader.feed(None, 11.0) == 0.5 and reader.feed(None, 13.0) is None


def test_marked_bar_gives_damage_and_low_health_on_every_device():
    w, h, full = bar_image(1.0)
    size = hud.crop_size(RECT, w, h)
    mark = hud.calibrate(hud.crop(full, w, h, RECT, size), RECT, size)
    watch = screen_fx.ScreenWatcher()
    watch._mark = mark
    seen = []
    for i, part in enumerate([1.0, 1.0, 1.0, 0.2, 0.2, 0.2]):
        watch.feed(frame((60, 80, 60)), i / 10, hud.crop(bar_image(part)[2], w, h, RECT, size))
        seen = [k for k, _ in watch._events]
    look = watch._look
    assert "damage" in seen and look.danger and abs(look.health - 0.2) < 0.05
    svc, _ = scene_for("genshin")
    svc.set_health_mark("genshin", mark)
    assert svc.health_mark("genshin") == mark
    svc.screen.read = lambda now=None, m=None: (look, [])
    fan = Zone("Fan", 20)
    out = svc.scene().apply(Dev([fan]), {0: [BLACK] * 20})[0]
    assert out[0] != out[15]  # só o começo do anel fica aceso
    svc.set_health_mark("genshin", None)
    assert svc.health_mark("genshin") is None


def test_health_marker_card_saves_the_picked_bar():
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    from syntra_studio.gui.health_marker import HealthMarker

    QApplication.instance() or QApplication([])
    svc = games.GameService({})
    win = type("W", (), {"games": svc})()
    saved = []
    card = HealthMarker(win, games.GAMES_BY_ID["genshin"], lambda: saved.append(1))
    card.capture = lambda: bar_image(1.0)
    card.resize(640, 600)
    card.start()
    for _ in range(10):
        if card.timer.isActive():
            card._tick()
    card.picker.resize(640, 360)
    card.picker.choose(QRect(20, 320, 200, 10))
    assert svc.health_mark("genshin") is not None and saved


def pan(color, edge=None, frames=30, start=1.0, an=None):
    events, looks = [], []
    for i in range(frames):
        look, ev = an.feed(frame(color, edge), start + i / 10)
        events += ev
        looks.append(look)
    return events, looks


@pytest.mark.parametrize("scene", [((120, 85, 60), None), ((230, 110, 40), None), ((150, 30, 30), None),
                                   ((60, 80, 60), (120, 85, 60))])
def test_brown_sunset_and_red_room_are_not_damage(scene):
    an = screen_fx.Analyzer()
    pan((60, 90, 60), frames=10, start=0.0, an=an)
    events, looks = pan(scene[0], scene[1], an=an)
    assert "damage" not in events and not any(look.danger for look in looks)


def test_blood_vignette_over_a_brown_scene_is_damage():
    an = screen_fx.Analyzer()
    pan((120, 85, 60), frames=10, start=0.0, an=an)
    events, looks = pan((120, 85, 60), (130, 20, 20), an=an)
    assert "damage" in events and looks[-1].danger


def marked_watcher():
    w, h, full = bar_image(1.0)
    size = hud.crop_size(RECT, w, h)
    mark = hud.calibrate(hud.crop(full, w, h, RECT, size), RECT, size)
    assert len(mark["mask"]) <= 1500
    watch = screen_fx.ScreenWatcher()
    watch._mark = mark

    def feed(part, t, color=(40, 200, 60), back=(60, 80, 60)):
        watch.feed(frame(back), t, hud.crop(bar_image(part, color)[2], w, h, RECT, size))
        return [k for k, at in watch._events if at == t]

    return watch, feed


def test_bar_that_slides_down_gives_damage_and_death_in_the_dark():
    watch, feed = marked_watcher()
    for i in range(5):
        feed(1.0, i / 10)
    got = [k for i, part in enumerate([0.97, 0.94, 0.9, 0.87, 0.84, 0.8]) for k in feed(part, 1 + i / 10)]
    assert "damage" in got
    died = [k for i in range(15) for k in feed(0.8, 2 + i / 10, back=(2, 2, 2))]
    assert "death" in died


def test_character_swap_is_not_damage():
    watch, feed = marked_watcher()
    for i in range(5):
        feed(1.0, i / 10)
    watch.hold_health(0.5)
    assert [k for i in range(8) for k in feed(0.4, 0.6 + i / 10)] == []


def test_bar_that_turns_yellow_and_red_is_still_read():
    watch, feed = marked_watcher()
    for i, (part, color) in enumerate([(1.0, (40, 200, 60)), (0.6, (230, 200, 40)), (0.6, (240, 130, 20)),
                                       (0.2, (220, 30, 30))]):
        for j in range(3):
            feed(part, i + j / 10, color)
        assert abs(watch._look.health - part) < 0.05


def test_cs2_smoke_turns_everything_white(monkeypatch):
    svc = games.GameService({"enabled": {"cs2": True}, "rgb_on_game": True})
    monkeypatch.setattr(svc, "current_game", lambda: "cs2")
    data = cs2_json()
    data["player"]["state"]["smoked"] = 255
    svc.push(games.parse_gsi(data))
    assert all_white(svc)


def test_health_on_the_keyboard_is_not_dimmed_by_the_action_keys():
    watch, feed = marked_watcher()
    for i in range(3):
        feed(0.5, i / 10)
    svc, _ = scene_for("eldenring")
    svc.screen.read = lambda now=None, m=None: (watch._look, [])
    kb = Zone("Teclado", 126, matrix=(6, 21), keys=[""] * 126, labels=[""] * 126)
    out = svc.scene().apply(Dev([kb]), {0: [BLACK] * 126})[0]
    row = out[0:21]
    assert max(row[0].r, row[0].g) > 200 and max(row[-1].r, row[-1].g, row[-1].b) < 40


@pytest.mark.skipif(sys.platform != "win32", reason="só no Windows")
def test_windows_capture_of_a_part_and_of_the_whole_screen():
    gdi = screen_fx._Gdi(40, 8)
    try:
        data = gdi.grab((0.1, 0.8, 0.2, 0.05))
    finally:
        gdi.close()
    assert len(data) in (0, 40 * 8 * 3)
    shot = screen_fx.capture_full()
    assert shot is None or len(shot[2]) == shot[0] * shot[1] * 3
