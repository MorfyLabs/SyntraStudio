from syntra_studio import mouse_hid as mh
from syntra_studio import mouse_proto as mp


class FakeMouse:
    """Responde às leituras como o software oficial espera: [09][08 00 hi lo len dados…]."""

    def __init__(self, mem: bytes, silent_from: int = 10**9, noisy: bool = True, echo: bool = True) -> None:
        self.mem, self.silent_from, self.noisy, self.echo = mem, silent_from, noisy, echo
        self.sent: list[bytes] = []
        self.queue: list[bytes] = []
        self.closed = False

    def send(self, report: bytes) -> bool:
        self.sent.append(report)
        assert len(report) == 17 and report[0] == 8 and report[1] in (8, 4)  # só comandos de leitura (memória e bateria)
        assert report[16] == mp.checksum(report[:16])
        if report[1] == 4:
            return True                                                      # este mouse não responde à bateria
        hi, lo, n = report[3], report[4], report[5]
        addr = hi << 8 | lo
        if addr >= self.silent_from:
            return True
        if self.noisy:
            self.queue.append(bytes([9, 0x0A]) + bytes(15))                   # evento solto no meio
        data = self.mem[addr:addr + n]
        head = bytes([9, 8, 0, hi, lo, n]) if self.echo else bytes([9, 8, 0, 0xEE, 0xEE, 0xEE])
        self.queue.append(head + data + bytes(11 - n))
        return True

    def recv(self, timeout_ms: int):
        return self.queue.pop(0) if self.queue else None

    def close(self) -> None:
        self.closed = True


def test_dump_reads_whole_range_ignoring_events():
    mem = bytes(range(256))
    m = FakeMouse(mem)
    d = mh.dump(m, timeout_ms=50)
    assert len(d.blocks) == 18 and all(v is not None for v in d.blocks.values())
    assert b"".join(d.blocks[a] for a in sorted(d.blocks)) == mem[:0xB0]
    assert len(d.events) == 18 and not d.errors
    assert all(s[1] == 8 for s in m.sent)


def test_dump_stops_after_three_silent_blocks():
    m = FakeMouse(bytes(256), silent_from=0x14)
    d = mh.dump(m, timeout_ms=20)
    assert d.blocks[0x00] is not None and d.blocks[0x14] is None
    assert len(m.sent) == 2 + 3 and d.errors and "3 blocos" in d.errors[0]


def test_dump_stops_when_send_is_refused():
    class Refuse(FakeMouse):
        def send(self, report):
            return False
    d = mh.dump(Refuse(b""), timeout_ms=20)
    assert not d.blocks and "recusou" in d.errors[0]


def col(page, usage, in_len=0, out_len=0, feat=0, pid=0xFA34, vid=0x25A7):
    return mh.Collection(f"\\\\?\\hid#vid_{vid:04x}&pid_{pid:04x}#{page:x}", vid, pid, page, usage, in_len, out_len, feat)


def test_pick_matches_the_official_software_collections():
    mouse = col(0x01, 0x02, 8)
    send, recv = col(0xFF02, 2, feat=17), col(0xFF01, 0, in_len=17)
    assert mh.pick([mouse, send, recv]) == (send, recv)
    assert mh.pick([mouse]) == (None, None)


def test_pick_never_uses_unconfirmed_collections():
    send, recv = col(0xFF02, 2, feat=17), col(0xFF01, 0, in_len=17)
    # sem alternativa por tamanho: outra página com Feature de 17 bytes não recebe comando
    assert mh.pick([col(0xFF0A, 7, feat=17), recv]) == (None, None)
    # tamanhos diferentes de 17 não servem (SetFeature falharia e a resposta seria descartada)
    assert mh.pick([col(0xFF02, 2, feat=20), recv]) == (None, None)
    assert mh.pick([send, col(0xFF01, 0, in_len=20)]) == (None, None)
    # o 3554:FA09 só aparece na lista, nunca recebe comando
    assert mh.pick([col(0xFF02, 2, feat=17, pid=0xFA09, vid=0x3554), col(0xFF01, 0, in_len=17, pid=0xFA09, vid=0x3554)]) == (None, None)
    # PIDs misturados (envio de um, resposta de outro) não formam par
    assert mh.pick([col(0xFF02, 2, feat=17, pid=0xFA35), col(0xFF01, 0, in_len=17, pid=0xFA34)]) == (None, None)
    # com os dois PIDs presentes, cada par fica no seu PID
    s35, r35 = col(0xFF02, 2, feat=17, pid=0xFA35), col(0xFF01, 0, in_len=17, pid=0xFA35)
    assert mh.pick([send, recv, s35, r35]) == (s35, r35)


def test_dump_accepts_replies_without_address_echo_and_shows_raw():
    d = mh.dump(FakeMouse(bytes(range(256)), echo=False), timeout_ms=50)
    assert all(v is not None for v in d.blocks.values()) and d.raw[0x00][2:5] == bytes([0xEE] * 3)
    assert "bruto:" in d.text() and "ee ee ee" in d.text()


def test_dump_marks_nonzero_status_without_waiting_for_another_reply():
    class Bad(FakeMouse):
        def send(self, report):
            self.queue.append(bytes([9, 8, 1]) + bytes(14))
            return True
    d = mh.dump(Bad(b""), ranges=((0, 4),), timeout_ms=50)
    assert d.blocks[0] is None and "status diferente de 0" in d.text()


def test_dump_terminates_when_the_collection_streams_events_forever():
    class Stream(FakeMouse):
        def recv(self, timeout_ms):
            return bytes([9, 0x0A]) + bytes(15)
    d = mh.dump(Stream(b""), ranges=((0, 4),), timeout_ms=30)
    assert d.blocks[0] is None and d.events


def test_read_memory_reports_missing_interfaces_and_closes_transport():
    d, msg = mh.read_memory(collections=lambda: [col(0x01, 0x02, 8)])
    assert d is None and "envio" in msg and "resposta" in msg
    m = FakeMouse(bytes(256))
    d, msg = mh.read_memory(open_transport=lambda s, r: m,
                            collections=lambda: [col(0xFF02, 2, feat=17), col(0xFF01, 0, in_len=17)])
    assert msg == "ok" and d and len(d.blocks) == 18 and m.closed


def test_read_memory_open_failure_is_reported():
    def boom(s, r):
        raise OSError("ocupado")
    d, msg = mh.read_memory(open_transport=boom, collections=lambda: [col(0xFF02, 2, feat=17), col(0xFF01, 0, in_len=17)])
    assert d is None and msg == "ocupado"


def test_list_collections_is_empty_off_windows(monkeypatch):
    monkeypatch.setattr(mh.sys, "platform", "linux")
    assert mh.list_collections() == []


def test_unplugged_mouse_stops_the_listening_loop(monkeypatch):
    """Erro 1167: antes o laço relia a cada 20 ms e enchia o registro."""
    import threading

    reads = []

    class Gone:
        dead = False

        def __init__(self, *_):
            pass

        def send(self, _b):
            return False

        def recv(self, _ms):
            reads.append(1)
            self.dead = len(reads) > 3
            return None

        def close(self):
            reads.append("fechou")

    monkeypatch.setattr(mh, "WinTransport", Gone)
    monkeypatch.setattr(mh, "list_collections", lambda: [])
    monkeypatch.setattr(mh, "pick", lambda _c: (object(), object()))
    assert mh._listen_once(threading.Event(), lambda _p: None) is True
    assert reads[-1] == "fechou" and len(reads) < 50


def test_alternating_answers_are_logged_once(caplog):
    mh._seen.clear()
    with caplog.at_level("INFO"):
        for i in range(10):
            mh._log_change("bateria", bytes([i % 2]))
    assert len(caplog.records) == 2
