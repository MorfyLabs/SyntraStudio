"""Ordem das saídas (pentes, fans, placa-mãe) e nomes mostrados."""
import pytest

from syntra_studio.color import RGB
from syntra_studio.config import Config
from syntra_studio.devices import openrgb as o
from syntra_studio.devices.openrgb_fake import FakeBackend, mode
from syntra_studio.manager import Manager

L = o.ZONE_LINEAR
BOARD = "Gigabyte Technology Co., Ltd. Z390 AORUS ELITE-CF"


def ctrl(i, kind, name, zones, loc, desc=""):
    n = sum(z.leds_count for z in zones)
    return o.ORGBController(i, kind, name, "", desc, "", "", loc, 0, [mode("Direct", o.FLAG_HAS_PER_LED_COLOR)], zones,
                            [f"L{k}" for k in range(n)], [RGB(0, 0, 0)] * n)


def controllers():
    out = [ctrl(i, 1, "Corsair Dominator Platinum RGB DDR4", [o.ORGBZone("Corsair DRAM", L, 2, 2, 2)], f"I2C {i}")
           for i in range(4)]
    out.append(ctrl(4, 5, "Corsair Commander Core XT", [o.ORGBZone("Corsair RGB Header", L, 0, 204, 0)] +
                    [o.ORGBZone(f"Corsair Fan Header {i + 1}", L, 0, 34, 0) for i in range(6)], "HID x"))
    out.append(ctrl(5, 0, "", [o.ORGBZone("D_LED1", L, 0, 100, 3), o.ORGBZone("D_LED2", L, 0, 100, 0)] +
                    [o.ORGBZone(f"Name for Led {n}", o.ZONE_SINGLE, 1, 1, 1) for n in (1, 2, 8)], "HID y",
                    "IT8297-GIGABYTE V1.0.1.0"))
    return out


@pytest.fixture
def m(tmp_path):
    m = Manager(Config(), config_path=tmp_path / "config.json", openrgb_backend=FakeBackend(controllers_data=controllers()))
    m.scan()
    yield m
    for d in m.devices:
        m.engine.set_job(d, None)


def last(m, index):
    return m.openrgb.calls("leds")[-1].args[0] if index is None else \
        [r for r in m.openrgb.calls("leds") if r.index == index][-1].args[0]


def test_swapping_sticks_reaches_the_right_stick_and_survives_a_rescan(m):
    ram = m.devices[0]
    m.move_zone(ram, 0, 1)
    m.scan()
    ram = m.devices[0]
    assert ram.order == [1, 0, 2, 3] and [z.name for z in ram.zones] == [f"Pente {i}" for i in range(1, 5)]
    m.engine.set_job(ram, None)
    red, blue = RGB(255, 0, 0), RGB(0, 0, 255)
    ram.set_frame({0: [red] * 2, 1: [blue] * 2})
    assert last(m, 1) == [red] * 2 and last(m, 0) == [blue] * 2


def test_board_swap_keeps_sizes_with_the_piece(m):
    board = m.devices[2]
    m.move_zone(board, 0, 2)                       # ARGB 1 <-> primeira luz da placa
    assert [z.led_count for z in board.zones] == [1, 0, 3, 1, 1]
    assert [z for z, _lo, _hi in board.resizable_zones()] == [1, 2]
    m.resize_zones(board, {2: 5})
    assert m.config.zone_sizes[board.id] == [5, 0, 1, 1, 1]  # sempre na ordem do aparelho
    m.engine.set_job(board, None)
    red, blue = RGB(255, 0, 0), RGB(0, 0, 255)
    board.set_frame({0: [red], 2: [blue] * 5})
    assert last(m, 5)[:6] == [blue] * 5 + [red]
    m.restore_zones(board, [7, 0, 1, 1, 1])        # perfil guardado
    assert board.zones[2].led_count == 7
    m.scan()
    assert [z.led_count for z in m.devices[2].zones] == [1, 0, 7, 1, 1]


def test_commander_header_never_changes_place(m):
    xt = m.devices[1]
    assert xt.move_zone(0, 3) == list(range(7))
    m.resize_zones(xt, {1: 34})
    m.move_zone(xt, 1, 2)
    m.resize_zones(xt, {1: 8})
    assert m.config.zone_sizes[xt.id] == [0, 34, 8, 16, 16, 16, 16]


def test_broken_saved_order_is_ignored(m):
    ram = m.devices[0]
    for bad in ([0, 0, 1, 2], [3], None):
        ram.set_order(bad)
        assert ram.order == [0, 1, 2, 3]


def test_names_without_driver_jargon(m):
    from syntra_studio.gui import outputs

    _ram, xt, board = m.devices
    assert outputs.device_title(board, BOARD) == "Gigabyte Z390 AORUS ELITE"
    assert [outputs.output_name(board, i, BOARD) for i in range(5)] == \
        ["ARGB 1", "ARGB 2", "Tampa do I/O", "Luz da RAM", "LED 8"]
    assert outputs.output_name(board, 2, "outra placa") == "LED 1"
    assert [outputs.output_name(xt, i) for i in (0, 1, 6)] == ["Entrada RGB", "Fan 1", "Fan 6"]
