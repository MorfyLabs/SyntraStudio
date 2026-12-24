from syntra_studio import mouse_mem as mem

# Leitura real da memória do M686 do usuário (10/12/2026), 0x00..0xAF.
REAL = """0000: 01 54 05 50 01 54 00 55 00 55
000a: 00 55 0b 0b 00 3f 17 17 00 27
0014: 2f 2f 00 f7 5f 5f 00 97 bd bd
001e: 00 db bd bd 00 db bd bd 00 db
0028: bd bd 00 db ff 00 00 56 00 00
0032: ff 56 00 ff 00 56 ff ff 00 57
003c: ff 80 00 d6 ff 00 ff 57 ff 7d
0046: 7d 5c 7d 7d ff 5c 02 53 80 d5
0050: 03 52 00 55 ff 00 ff 57 03 52
005a: 80 d5 03 52 00 55 01 01 00 53
0064: 01 02 00 52 01 04 00 50 05 00
006e: 00 50 01 08 00 4c 00 00 00 55
0078: 09 00 00 4c 02 01 00 52 01 10
0082: 00 44 03 02 00 50 02 02 00 51
008c: 02 03 00 50 00 00 00 55 00 00
0096: 00 55 00 00 00 55 00 00 00 55
00a0: 00 ff 00 00 13 ff 44 00 55 01
00aa: 54 ff ff ff ff ff"""


def blocks():
    return {int(l[:4], 16): bytes.fromhex(l[6:].replace(" ", "")) for l in REAL.split("\n")}


def test_every_block_of_a_real_dump_has_the_55_minus_sum_checksum():
    img = mem.image_from_blocks(blocks())
    assert img is not None and len(img) == mem.IMAGE_SIZE
    dec = mem.decode(img)
    assert len(dec) == 46 and all(b.ok for b in dec)
    led = next(b for b in dec if b.addr == 0xA0)
    assert led.data == bytes([0, 0xFF, 0, 0, 0x13, 0xFF]) and led.check == 0x44


def test_corrupted_block_is_flagged_and_missing_range_gives_no_report():
    b = blocks()
    b[0xA0] = bytes([0x00, 0xFE]) + b[0xA0][2:]
    assert "NÃO CONFERE" in mem.report(b) and "45 de 46" in mem.report(b)
    b2 = blocks()
    b2[0x28] = None
    assert "incompleta" in mem.report(b2)


def test_dpi_table_matches_the_real_dump_and_round_trips():
    assert [mem.dpi_to_byte(d) for d in (1000, 4000, 8000, 16000)] == [0x0B, 0x2F, 0x5F, 0xBD]
    assert mem.dpi_to_byte(2000) == 0x17
    assert mem.byte_to_dpi(0x17) == 2000 and mem.byte_to_dpi(1) is None
    assert len(mem.DPI_BYTES) == 160 and list(mem.DPI_BYTES) == sorted(set(mem.DPI_BYTES))
    assert mem.dpi_to_byte(50) == mem.dpi_to_byte(100) and mem.dpi_to_byte(99999) == 0xBD
    assert all(mem.byte_to_dpi(mem.dpi_to_byte(d)) == d for d in range(100, 16001, 100))


def test_summary_reads_the_dpi_and_color_of_the_real_dump():
    lines = mem.summary(mem.image_from_blocks(blocks()))
    assert lines[0] == "estágio 1: DPI 1000, cor #ff0000"
    assert lines[1] == "estágio 2: DPI 2000, cor #0000ff"
    assert lines[4] == "estágio 5: DPI 16000, cor #ff8000"


# leitura real do mouse do usuário (24/12/2026): o fim da memória veio em branco (FF)
BLANK_TAIL = """01 54 05 50 01 54 00 55 00 55 00 55 0b 0b 00 3f 1d 1d 00 1b 2f 2f 00 f7 5f 5f 00 97 bd bd 00 db
bd bd 00 db bd bd 00 db bd bd 00 db ff 00 00 56 00 00 ff 56 00 ff 00 56 ff ff 00 57 ff 80 00 d6 ff 00 ff 57 ff 7d 7d 5c
7d 7d ff 5c 01 54 ff 56 03 52 00 55 ff 00 ff 57 03 52 80 d5 03 52 00 55 01 01 00 53 01 02 00 52 01 04 00 50 05 00 00 50
01 08 00 4c 09 00 00 4c 09 00 00 4c 00 00 00 55 01 10 00 44 00 00 00 55 02 02 00 51 02 03 00 50 00 00 00 55 00 00 00 55
00 00 00 55 00 00 00 55 00 ff 00 ff 1e ff 3a 00 55 ff ff ff ff ff ff ff"""


def test_blank_tail_of_the_memory_does_not_lock_the_writing():
    img = bytes.fromhex("".join(BLANK_TAIL.split()))
    assert len(img) == mem.IMAGE_SIZE
    assert all(b.ok for b in mem.decode(img)) and mem.adopt_dpi(img) is not None
    broken = bytearray(img)
    broken[0x0C + 3] ^= 1
    assert not all(b.ok for b in mem.decode(bytes(broken)))


def _real():
    return bytes.fromhex("".join(BLANK_TAIL.split()))


def _actions(img):
    return ["keep" if (k := mem.button_at(img, i)) == "combo" else k for i in range(8)]


def test_buttons_of_the_real_mouse_are_read_and_change_nothing():
    img = _real()
    assert [mem.button_at(img, i) for i in range(8)] == ["left", "right", "middle", "forward", "back", "combo",
                                                         "dpi_up", "dpi_down"]
    assert mem.plan_buttons(img, _actions(img)) == ([], None)


def test_one_button_change_writes_one_block_and_restores_byte_by_byte():
    img = _real()
    wanted = _actions(img)
    wanted[5] = "middle"                         # o 3º lateral, que guardava uma combinação
    ops, problem = mem.plan_buttons(img, wanted)
    assert problem is None and [(o.addr, o.data) for o in ops] == [(0x6C, bytes([1, 4, 0, 0x50]))]
    assert all(mem.allowed(o.addr, o.data) for o in ops)
    after = bytearray(img)
    after[0x6C:0x70] = ops[0].data
    assert not mem.same_blocks(img, bytes(after))
    for op in mem.plan_restore(bytes(after), img):
        after[op.addr:op.addr + len(op.data)] = op.data
    assert bytes(after) == img


def test_left_click_cannot_disappear_and_unknown_records_are_never_written():
    img = _real()
    wanted = _actions(img)
    wanted[0] = "right"
    assert mem.plan_buttons(img, wanted)[0] == [] and mem.plan_buttons(img, wanted)[1]
    assert not mem.allowed(0x6C, bytes([6, 1, 1, (0x55 - 8) & 0xFF]))          # macro
    assert not mem.allowed(0x74, bytes([1, 1, 0, 0x53]))                       # vaga sem botão físico
    assert not mem.allowed(0x160, bytes([1, 1, 0, 0x53]))                      # conteúdo das combinações


def test_key_combo_is_described():
    payload = bytes.fromhex("048001008106004001004106 00c1".replace(" ", ""))
    assert mem.combo_text(payload) == "Ctrl+C"
    assert mem.combo_text(bytes.fromhex("0282e20042e200cb")) == "multimídia: mudo"
    assert mem.combo_text(b"\xff" * 20) == ""


def test_dpi_look_reads_colors_and_mode():
    from syntra_studio import mouse_mem

    colors = bytes.fromhex("ff0000560000ff5600ff0056ffff0057ff800000")   # o último com checksum errado
    assert mouse_mem.dpi_look(colors, bytes((1, 0x54))) == (["#ff0000", "#0000ff", "#00ff00", "#ffff00", None], "steady")
    assert mouse_mem.dpi_look(colors, bytes((9, 9)))[1] is None
