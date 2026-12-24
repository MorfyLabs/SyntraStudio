import os
import time

from syntra_studio import optimizer as opt


LATER = 2 * 24 * 3600


def _tree(tmp_path):
    temp = tmp_path / "Temp"
    (temp / "sub").mkdir(parents=True)
    old, new = time.time() - 7200, time.time() + LATER  # a data de criação é a de agora: o teste "avança" o relógio
    for name, size, when in (("a.tmp", 1000, old), ("sub/b.tmp", 500, old), ("fresh.tmp", 300, new)):
        f = temp / name
        f.write_bytes(b"x" * size)
        os.utime(f, (when, when))
    return temp


def test_scan_and_clean_respect_min_age(tmp_path):
    temp = _tree(tmp_path)
    roots = lambda cid: [temp] if cid == "temp" else []  # noqa: E731
    now = time.time() + LATER
    rep = opt.scan(["temp"], roots, now=now)
    assert rep.files == 2 and rep.bytes == 1500          # o arquivo novo (instalador aberto?) fica de fora
    done = opt.clean(["temp"], roots, now=now)
    assert done.files == 2 and done.bytes == 1500
    assert (temp / "fresh.tmp").exists() and not (temp / "a.tmp").exists() and not (temp / "sub").exists()


def test_clean_pattern_and_missing_folder(tmp_path):
    folder = tmp_path / "Explorer"
    folder.mkdir()
    (folder / "thumbcache_32.db").write_bytes(b"x" * 100)
    (folder / "keep.txt").write_bytes(b"x" * 50)
    roots = lambda cid: [folder, tmp_path / "nao_existe"]  # noqa: E731
    rep = opt.clean(["thumbs"], roots)
    assert rep.bytes == 100 and (folder / "keep.txt").exists()


def test_hotkey_flag_math_and_settings():
    assert opt.with_hotkey(510, False) == 506 and opt.with_hotkey(506, True) == 510   # Teclas de Aderência
    assert opt.with_hotkey(126, False) == 122 and opt.with_hotkey(62, False) == 58
    cfg = opt.settings({"game_mode": True, "game_ram": "sim", "clean": ["temp", "lixo"]})
    assert cfg["game_mode"] is True and cfg["game_ram"] is True and cfg["clean"] == ["temp"]
    assert opt.format_bytes(1536 * 1024) == "1,5 MB" and opt.format_bytes(10) == "10 B"


def test_game_booster_triggers_once_per_game_and_ignores_running_at_start():
    events = []
    done = []

    class Booster(opt.GameBooster):
        def _run(self, name, cfg):  # sem tocar no PC
            self._on_start(name)
            self._busy = False
            self._on_done(opt.BoostReport(game=name))

    cfg = {"game_mode": True}
    b = Booster(lambda: cfg, events.append, done.append)
    b.tick({"cs2"})                 # app abriu com o jogo rodando: não limpa
    assert not events
    b.tick(set())
    b.tick({"cs2"})
    time.sleep(0.2)
    assert events == ["cs2"]
    b.tick({"cs2"})                 # continua aberto: não repete
    time.sleep(0.1)
    assert events == ["cs2"]
    cfg["game_mode"] = False
    b.tick(set())
    b.tick({"valorant"})
    time.sleep(0.1)
    assert events == ["cs2"]        # modo jogo desligado


def test_real_pc_readonly_calls_do_not_crash():
    total, avail = opt.memory_status()
    assert total >= avail >= 0
    assert opt.hotkey_enabled("sticky") in (True, False, None)
    assert opt.scan(["recycle"]).items["recycle"].bytes >= 0
