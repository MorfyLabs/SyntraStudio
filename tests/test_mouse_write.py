from syntra_studio import mouse_hid as mh
from syntra_studio import mouse_mem as mem
from syntra_studio import mouse_proto as mp
from tests.test_mouse_mem import blocks

STAGES = [(True, 1000, "#ff0000"), (True, 2000, "#0000ff"), (True, 4000, "#00ff00"), (True, 8000, "#ffff00"),
          (True, 16000, "#ff8000")]       # exatamente o que a leitura real tinha


def real_memory() -> bytes:
    b = blocks()
    img = bytearray(256)
    for a, d in b.items():
        img[a:a + len(d)] = d
    return bytes(img)


class WriteMouse:
    """Mouse falso que lê e grava; ``mode`` escolhe como responde às gravações."""

    def __init__(self, mem_: bytes | None = None, mode: str = "ok") -> None:
        self.mem = bytearray(mem_ or real_memory())
        self.mode, self.queue, self.writes, self.closed = mode, [], [], False
        self.battery: int | None = 8
        self.online = False

    def send(self, report: bytes) -> bool:
        assert len(report) == 17 and report[16] == mp.checksum(report[:16])
        cmd, hi, lo, n = report[1], report[3], report[4], report[5]
        addr = hi << 8 | lo
        if cmd == mp.CMD_BATTERY:
            assert report[2:16] == bytes(14)                        # sem argumentos
            self.queue.append(bytes([9, 0x0A]) + bytes(15))         # evento solto no meio
            if self.battery is not None:
                self.queue.append(bytes([9, 4, 0, 0, 0, 0, self.battery]) + bytes(10))
        elif cmd == mp.CMD_READ:
            self.queue.append(bytes([9, 8, 0, hi, lo, n]) + bytes(self.mem[addr:addr + n]) + bytes(11 - n))
        elif cmd in (0x01, 0x02):
            self.online = cmd == 0x02 and report[6] == 1
        else:
            assert cmd == mp.CMD_WRITE and self.online             # sem o aviso de conectado não grava
            data = report[6:6 + n]
            self.writes.append((addr, bytes(data)))
            if self.mode == "ok":
                self.mem[addr:addr + n] = data
            if self.mode == "ghost":                                # confirma mas não grava
                pass
            if self.mode != "silent":
                status = 2 if self.mode == "refuse" else 0
                if self.mode == "busy":                             # ocupado uma vez, depois aceita
                    status, self.mode = 1, "ok"
                self.queue.append(bytes([9, 7, status]) + bytes(14))
        return True

    def recv(self, timeout_ms: int):
        return self.queue.pop(0) if self.queue else None

    def close(self) -> None:
        self.closed = True


def run(m, stages, **kw):
    send, recv = (mh.Collection("s", 0x25A7, 0xFA34, 0xFF02, 2, 0, 0, 17), mh.Collection("r", 0x25A7, 0xFA34, 0xFF01, 0, 17, 0, 0))
    return mh.write_and_verify(lambda img: mem.plan_dpi(img, stages), lambda s, r: m, lambda: [send, recv], timeout_ms=20, ack_ms=20, **kw)


def test_write_changes_only_what_differs_and_verifies_by_rereading():
    m = WriteMouse()
    stages = [(True, 1000, "#ff0000"), (True, 2500, "#0000ff"), (True, 4000, "#00ff00"), (True, 8000, "#ffff00"),
              (False, 16000, "#ff8000")]
    res = run(m, stages)
    assert res.ok and "gravados e conferidos" in res.message
    assert {a for a, _ in m.writes} == {0x02, 0x10}                   # contagem e estágio 2; o resto ficou como estava
    assert m.mem[0x02:0x04] == bytes([4, 0x51]) and mem.byte_to_dpi(m.mem[0x10]) == 2500
    assert res.after[0x02] == 4 and m.closed
    adopted = mem.adopt_dpi(res.after)
    assert adopted[1][1] == 2500 and [s[0] for s in adopted] == [True, True, True, True, False]


def test_nothing_is_written_when_memory_already_matches():
    m = WriteMouse()
    res = run(m, STAGES)
    assert res.ok and "nada a gravar" in res.message and not m.writes


def test_refused_block_stops_the_write_and_reports_what_the_mouse_holds():
    m = WriteMouse(mode="refuse")
    res = run(m, [(True, 3000, "#ff0000")] + STAGES[1:])
    assert not res.ok and "recusou" in res.message and len(m.writes) == 1


def test_no_ack_is_a_failure_but_the_memory_is_reread():
    m = WriteMouse(mode="silent")
    res = run(m, [(True, 3000, "#ff0000")] + STAGES[1:])
    assert not res.ok and "não confirmou" in res.message and res.after is not None
    assert len(m.writes) == 3 and len(set(m.writes)) == 1            # reenviou o mesmo bloco, como o software oficial


def test_ack_without_change_in_memory_is_caught_by_the_reread():
    m = WriteMouse(mode="ghost")
    res = run(m, [(True, 3000, "#ff0000")] + STAGES[1:])
    assert not res.ok and "releitura difere" in res.message


def test_plan_problem_sends_nothing_and_bad_checksum_memory_is_refused():
    m = WriteMouse()
    res = run(m, [STAGES[0], (False, 2000, "#0000ff")] + STAGES[2:])    # desligado no meio não cabe no mouse
    assert not res.ok and "em sequência" in res.message and not m.writes
    bad = bytearray(real_memory())
    bad[0x0C] ^= 0xFF
    m2 = WriteMouse(bytes(bad))
    res = run(m2, STAGES)
    assert not res.ok and "checksum errado" in res.message and not m2.writes


def test_only_whitelisted_blocks_can_be_sent():
    m = WriteMouse()
    for addr, data in ((0x60, bytes([1, 1, 0, 0x53])), (0xA0, mem._entry(3, 0, 0) + bytes(3)),
                       (0x0C, bytes([0x0B, 0x0B, 0, 0x00])), (0x0C, bytes([0x01, 0x01, 0, 0x52])), (0x02, bytes([9, 0x4C]))):
        assert not mem.allowed(addr, data)
        assert mh._write_one(m, mem.Op(addr, data, "x"), 20, 1).endswith("nada foi enviado") and not m.writes
    assert mem.allowed(0x0C, bytes([0x0B, 0x0B, 0, 0x3F])) and mem.allowed(0x2C, bytes([0xFF, 0, 0, 0x56])) and mem.allowed(0x02, bytes([5, 0x50]))


def test_restore_plan_brings_the_blocks_back_and_the_write_frame_is_the_official_one():
    base = real_memory()
    changed = bytearray(base)
    changed[0x10:0x14] = mem._entry(0x23, 0x23, 0)
    ops = mem.plan_restore(bytes(changed), base)
    assert [(o.addr, o.data) for o in ops] == [(0x10, base[0x10:0x14])]
    f = mp.build_write(0x0C, bytes([0x0B, 0x0B, 0, 0x3F]))
    assert f[:10] == bytes([8, 7, 0, 0, 0x0C, 4, 0x0B, 0x0B, 0, 0x3F]) and f[16] == mp.checksum(f[:16])


def test_a_missing_ack_is_retried_and_a_late_ack_still_counts():
    class LateAck(WriteMouse):
        def send(self, report):
            r = super().send(report)
            if len(self.writes) == 1 and report[1] == mp.CMD_WRITE:
                self.queue.pop()                      # a primeira confirmação se perde
            return r
    m = LateAck()
    res = run(m, [(True, 3000, "#ff0000")] + STAGES[1:])
    assert res.ok and len(m.writes) == 2 and len(set(m.writes)) == 1


def test_same_blocks_compares_only_what_syntra_can_write():
    a = real_memory()
    b = bytearray(a)
    b[0x60] ^= 0xFF                      # botões o Syntra não grava: não importa
    assert mem.same_blocks(a, bytes(b))
    b[0x10] ^= 0x01
    assert not mem.same_blocks(a, bytes(b))


def test_battery_query_is_command_4_and_shows_level_times_ten():
    assert mp.build_battery()[:3] == bytes([8, 4, 0]) and mp.build_battery()[16] == mp.checksum(mp.build_battery()[:16])
    m = WriteMouse()
    assert mh.query_battery(m, 50) == 80 and not m.writes
    m.battery = 0
    assert mh.query_battery(m, 50) == 10           # o software desenha o nível 0 como 1 (10 %)
    m.battery = None
    assert mh.query_battery(m, 20) is None          # sem resposta
    m.battery = 11
    assert mh.query_battery(m, 50) is None          # nível fora de 0..10 não vale


def test_battery_reply_needs_command_4_status_0():
    ok = mp.parse_reply(bytes([9, 4, 0, 0, 0, 0, 7]) + bytes(10))
    assert mp.parse_battery(ok) == 70
    assert mp.parse_battery(mp.parse_reply(bytes([9, 4, 1, 0, 0, 0, 7]) + bytes(10))) is None
    assert mp.parse_battery(mp.parse_reply(bytes([9, 8, 0, 0, 0, 0, 7]) + bytes(10))) is None


def test_current_dpi_stage_is_read_planned_and_limited():
    from syntra_studio import mouse_mem as mem
    assert mem.active_stage(bytes([1, 0x54])) == 1
    assert mem.active_stage(bytes([1, 0])) is None and mem.active_stage(bytes([9, 0x4C])) is None
    assert mem.allowed(mem.ACTIVE_ADDR, bytes([0, 0x55]))
    assert not mem.allowed(mem.ACTIVE_ADDR, bytes([5, 0x50])) and not mem.allowed(0x00, bytes([3, 0x52]))


def test_light_polling_and_dpi_led_match_the_real_dump_and_round_trip():
    img = real_memory()
    now = mem.read_settings(img)
    assert now["polling"] == 1000 and now["dpi_effect"] == "breathing"
    assert (now["effect"], now["color"], now["speed"], now["brightness"]) == ("streaming", "#ff0000", 60, 100)
    same = mem.plan_settings(img, ("streaming", "#ff0000", 100, 60), "breathing", 1000)
    assert same == []                                                  # o que foi lido não gera gravação
    ops = mem.plan_settings(img, ("steady", "#00ff00", 50, 50), "off", 500)
    assert [o.addr for o in ops] == [0x00, 0x4C, 0xA0] and all(mem.allowed(o.addr, o.data) for o in ops)
    assert ops[2].data[:6] == bytes([2, 0, 0xFF, 0, 0xAA, 0x7D])
    off = mem.plan_settings(img, ("off", "#00ff00", 50, 50), "breathing", 1000)
    assert off[0].data[:6] == bytes([4]) + img[0xA1:0xA6]
    assert mem.plan_settings(img, ("neon", "#00ff00", 50, 50), "breathing", 1000) == []


def test_write_announces_the_program_before_any_block():
    m = WriteMouse()
    res = run(m, [(True, 2500, "#ff0000")] + STAGES[1:])
    assert res.ok and m.online and m.writes


def test_busy_reply_is_retried_and_the_dpi_button_does_not_block_the_write():
    m = WriteMouse(mode="busy")
    res = run(m, [(True, 2500, "#ff0000")] + STAGES[1:])
    assert res.ok and mem.byte_to_dpi(m.mem[0x0C]) == 2500
    a = real_memory()
    b = bytearray(a)
    b[mem.ACTIVE_ADDR:mem.ACTIVE_ADDR + 2] = bytes([3, 0x52])      # apertou o botão de DPI depois de ler
    assert mem.same_blocks(a, bytes(b))
