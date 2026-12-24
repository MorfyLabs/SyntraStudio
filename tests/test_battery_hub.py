from syntra_studio.battery_hub import BatteryBook


def test_warns_once_per_discharge_and_rearms_after_charging(tmp_path):
    book = BatteryBook(tmp_path / "battery.json")
    assert not book.update("m", "Mouse", 50, now=0)
    assert book.update("m", "Mouse", 20, now=100)
    assert not book.update("m", "Mouse", 19, now=200)           # já avisou
    assert not book.update("m", "Mouse", 90, True, now=300)     # carregando
    assert book.update("m", "Mouse", 15, now=400)               # nova descarga
    assert not book.update("x", "X", None, now=0) and "x" not in book.items
    assert not book.update("m", "Mouse", 5, now=500, low=0)     # aviso desligado


def test_estimate_needs_time_and_survives_reload(tmp_path):
    path = tmp_path / "battery.json"
    book = BatteryBook(path)
    book.update("m", "Mouse", 80, now=1000)
    assert book.hours_left("m") is None
    book.update("m", "Mouse", 70, now=1000 + 3600)              # 10% por hora
    assert round(book.hours_left("m")) == 7
    assert "7 h restantes" in book.describe("m", now=1000 + 3600)
    assert "lida há" in book.describe("m", now=1000 + 7200)
    book.save()
    assert BatteryBook(path).items["m"]["level"] == 70
    path.write_text("[1]", encoding="utf-8")
    assert BatteryBook(path).items == {}


def test_coarse_levels_give_no_estimate():
    book = BatteryBook()
    book.update("p", "Controle", 65, now=0, coarse=True)
    book.update("p", "Controle", 30, now=3600, coarse=True)
    assert book.hours_left("p") is None


def test_jittering_level_warns_only_once_and_real_recharge_rearms():
    book = BatteryBook()
    warns = [book.update("mouse-x", "Mouse", level, now=i * 60, coarse=True)
             for i, level in enumerate([20, 30, 20, 30, 20, 30, 20])]
    assert warns.count(True) == 1
    for i in range(3):                                           # subiu e ficou: recarregou
        book.update("mouse-x", "Mouse", 90, now=1000 + i * 60)
    assert book.update("mouse-x", "Mouse", 20, now=2000)
