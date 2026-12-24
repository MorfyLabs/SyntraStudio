"""Sincronização do Ucal Pro com a memória do teclado (teclado simulado, sem hardware).

Cobre os fluxos do projeto: ler ao conectar (o teclado vale mais que a configuração antiga), editar sem gravar,
gravar com conferência por leitura, falhas que nunca viram sucesso, mudança externa (Fn + teclas) e rascunho
protegido."""

import types

import pytest

from syntra_studio.color import RGB
from syntra_studio.config import DeviceSettings
from syntra_studio.devices import ucal
from syntra_studio.gui import ucal_sync as sy
from syntra_studio.gui.ucal_sync import UcalSync
from tests.test_ucal import VENDOR_PALETTE, _native_io, _set_effect

VENDOR_HEX = [c.to_hex() for c in VENDOR_PALETTE]
_REAL_LOCATE = ucal.locate


@pytest.fixture(autouse=True)
def _no_usb_listing(monkeypatch):
    """Sem enumeração HID real: no Windows de verdade ``locate`` não acharia o teclado simulado."""
    def unavailable():
        raise OSError("lista de dispositivos HID indisponível neste sistema")
    monkeypatch.setattr(ucal, "locate", unavailable)


class _Worker:
    """Como o worker real (uma fila), mas na hora: o resultado volta pela mesma chamada."""

    def submit(self, fn, done=None):
        try:
            result, exc = fn(), None
        except BaseException as e:  # noqa: BLE001 - o erro volta para quem pediu, como no worker real
            result, exc = None, e
        if done:
            done(result, exc)


class _Manager:
    canvas = None
    add_ucal = None  # os testes de teclado ligado com o app aberto trocam por uma função

    def __init__(self):
        self._settings = {}

    def settings(self, device):
        return self._settings.setdefault(device.id, DeviceSettings())


class _Win:
    def mark_profile_dirty(self):
        self.profile_dirty = True

    def __init__(self, *devices):
        self.worker, self.manager = _Worker(), _Manager()
        self.devices = list(devices)
        self.toasts, self.saves, self.current_profile = [], 0, "perfil"
        self._save_timer = types.SimpleNamespace(start=self._saved)
        self.scanning, self.current, self.device_page = False, "", None
        self.visible = True
        self.profile_dirty = False
        self.list_changes = []

    def isVisible(self):  # noqa: N802 - como o QWidget
        return self.visible

    def isMinimized(self):  # noqa: N802
        return False

    def device_list_changed(self, devices):
        self.devices = list(devices)
        self.list_changes.append(len(self.devices))

    def _saved(self):
        self.saves += 1

    def toast(self, text, kind="info"):
        self.toasts.append((kind, text))


def _keyboard(tmp_path, monkeypatch, effect=6, level=3, speed=2, color=7, supported=True):
    """Teclado simulado com o efeito ativo escolhido; ``states`` anota cada estado mostrado, na ordem."""
    monkeypatch.setattr(ucal, "config_dir", lambda: tmp_path)  # backups das gravações
    io = _native_io(marker=False)
    _set_effect(io, effect, level, speed, color)
    device = ucal.UcalProDevice(io, {})
    device.signature, device.macro_supported = ucal.UCAL_PRO_SIGNATURE, supported
    win = _Win(device)
    states = []
    sync = UcalSync(win, notify=lambda dev_id, values: states.append(sync.state(device)))
    return io, device, win, sync, states, win.manager.settings(device)


def test_scan_reads_the_keyboard_and_hardware_wins_over_old_local_settings(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    s.mode, s.brightness, s.speed, s.palette, s.color_slot = "hw:native_2", 0.1, 3.9, ["#000000"] * 7, 1
    sync.on_scan(win.devices)
    assert states[0] == sy.READING and states[-1] == sy.SYNCED
    assert (s.mode, s.brightness, s.speed, s.color_slot) == ("hw:native_6", 0.75, 2.0, 7)
    assert s.palette == VENDOR_HEX and s.colors[0] == VENDOR_HEX[0]
    assert io.sent == []                            # ler nunca grava
    assert win.saves >= 1 and win.profile_dirty
    info = sync.info(device)
    assert info.title == "Sincronizado" and info.tone == "ok" and not info.can_save and info.can_read


def test_unknown_keyboard_mode_is_unsupported_and_settings_stay_untouched(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    io.config[0x0A] = 19
    s.mode, s.brightness = "hw:native_2", 0.4
    before = DeviceSettings(**vars(s))
    sync.on_scan(win.devices)
    info = sync.info(device)
    assert info.title == "Recurso não suportado" and "modo 19" in info.detail and not info.can_save
    assert vars(s) == vars(before)                  # nada foi inventado nem sobrescrito


def test_empty_color_block_is_not_replaced_by_invented_colors(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch, effect=14, level=2, speed=1, color=0)
    sync.on_scan(win.devices)
    assert sync.state(device) == sy.SYNCED
    assert s.palette == ["#000000"] * 7             # o teclado não tem cores gravadas: nada de cores de fábrica
    assert "não tem cores gravadas" in sync.palette_note(device)


def test_editing_never_writes_and_pending_follows_the_draft(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    s.brightness = 0.25
    sync.edited(device)
    info = sync.info(device)
    assert info.title == "Alterações pendentes" and info.can_save and "No teclado agora: Roda de arco-íris" in info.detail
    s.brightness = 0.75                              # voltou ao que o teclado tem: de novo sincronizado
    sync.edited(device)
    assert sync.state(device) == sy.SYNCED
    s.speed = 2.4                                    # a barra tem mais passos que o teclado (0-4): mesmo nível
    sync.edited(device)
    assert sync.state(device) == sy.SYNCED
    assert io.sent == []                             # nenhuma edição mandou nada ao USB


def test_save_writes_then_reads_back_before_showing_synchronized(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    reads = []
    original = device.read_state
    device.read_state = lambda: (reads.append(1), original())[1]
    sync.on_scan(win.devices)
    s.brightness, s.speed = 0.25, 3.0
    s.palette = ["#112233"] + s.palette[1:]
    sync.edited(device)
    states.clear()
    sync.save(device)
    assert states == [sy.SAVING, sy.VERIFYING, sy.SYNCED]
    assert len(reads) == 2                           # a leitura do início e a de conferência depois de gravar
    assert io.sent == [0x0A, 0x04]                   # uma gravação: tabela de cores e configuração
    assert io.config[0x38 + 2 * 6] == 1 and io.config[0x38 + 2 * 6 + 1] >> 4 == 3
    assert win.toasts[-1][0] == "info" and "conferido" in win.toasts[-1][1]
    assert not sync.record(device).edited and sync.info(device).title == "Sincronizado"


def test_failed_write_is_never_shown_as_synchronized(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)

    def boom(reports):
        raise OSError("USB caiu")
    io.send = boom
    s.brightness = 0.25
    sync.edited(device)
    states.clear()
    sync.save(device)
    assert sy.SYNCED not in states and states[-1] == sy.SAVE_FAILED
    info = sync.info(device)
    assert info.title == "Falha de gravação" and "USB caiu" in info.detail and info.can_save  # dá para tentar de novo
    assert win.toasts[-1][0] == "error" and sync.record(device).edited and s.brightness == 0.25


def test_keyboard_that_answers_differently_after_the_write_is_flagged(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    stored = device.store_native_effect

    def store_then_firmware_changes(*args, **kwargs):
        result = stored(*args, **kwargs)
        io.config[0x38 + 2 * 6] = 4                  # o firmware mexeu no brilho depois da gravação
        return result
    device.store_native_effect = store_then_firmware_changes
    s.brightness = 0.25
    sync.edited(device)
    sync.save(device)
    info = sync.info(device)
    assert info.title == "Falha de gravação" and "diferentes" in info.detail
    assert win.toasts[-1][0] == "error" and sync.record(device).edited


def test_unreadable_keyboard_is_a_read_failure_not_a_default(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    s.mode, s.brightness = "hw:native_2", 0.4

    def unreadable(request):
        raise OSError("sem resposta do teclado")
    io.read_feature = unreadable
    sync.on_scan(win.devices)
    info = sync.info(device)
    assert info.title == "Falha de leitura" and "Sem resposta do teclado." in info.detail and not info.can_save and info.can_read
    assert (s.mode, s.brightness) == ("hw:native_2", 0.4)   # o rascunho local fica como estava


def test_external_change_on_the_keyboard_is_picked_up_on_reread(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    _set_effect(io, 3, 2, 3, 7)                      # a pessoa apertou Fn + teclas: Arco-íris
    sync.read(device, "teste")
    assert s.mode == "hw:native_3" and s.brightness == 0.5 and s.speed == 3.0
    assert sync.state(device) == sy.SYNCED and io.sent == []


def test_unsaved_draft_is_not_overwritten_by_a_reread_unless_discarded(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    s.brightness = 0.25
    sync.edited(device)
    _set_effect(io, 3, 2, 3, 7)                      # o teclado mudou por fora
    sync.read(device, "teste")
    assert s.mode == "hw:native_6" and s.brightness == 0.25   # o rascunho desta sessão não some em silêncio
    info = sync.info(device)
    assert info.title == "Alterações pendentes" and "No teclado agora: Ciclo de cores" in info.detail
    sync.read(device, "teste", discard=True)         # a pessoa pediu para descartar
    assert s.mode == "hw:native_3" and sync.state(device) == sy.SYNCED and not sync.record(device).drafts


def test_changes_made_outside_the_page_count_as_a_draft(tmp_path, monkeypatch):
    """Perfil e "Todos" mexem nas configurações sem passar pela página: o teclado não sobrescreve isso."""
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    s.mode = "sw:rainbow"                            # aplicar "Todos"
    sync.attach(device)
    assert sync.record(device).edited and sync.state(device) == sy.PENDING
    sync.read(device, "teste")
    assert s.mode == "sw:rainbow"


def test_switching_effect_loads_that_effects_stored_values_and_keeps_the_draft(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    io.config[0x38 + 2 * 2], io.config[0x38 + 2 * 2 + 1] = 1, (4 << 4) | 5   # Respiração: brilho 1, vel. 4, cor 6
    sync.on_scan(win.devices)
    s.mode = "hw:native_2"
    sync.edited(device)
    assert (s.brightness, s.speed, s.color_slot, s.palette) == (0.25, 4.0, 5, VENDOR_HEX)
    assert s.colors[0] == VENDOR_HEX[5]
    s.brightness = 0.5
    sync.edited(device)
    s.mode = "hw:native_6"
    sync.edited(device)
    assert (s.brightness, s.speed, s.color_slot) == (0.75, 2.0, 7)           # valores do outro efeito, do teclado
    s.mode = "hw:native_2"
    sync.edited(device)
    assert s.brightness == 0.5                                                # o rascunho dele voltou


def test_per_key_image_is_adopted_compared_and_saved(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    io.config[0x0A], io.config[0x09] = 21, 1
    zone = device.zones[0]
    frame = [RGB((i * 8) % 256, (i * 16) % 256, 8 * (i % 30)) for i in range(zone.led_count)]
    io.per_key[:] = ucal.encode_per_key(device.slots_for(frame))
    s.brightness = 0.4
    sync.on_scan(win.devices)
    assert s.mode == "sw:custom" and s.brightness == 1.0 and len(s.custom) == zone.led_count
    assert sync.state(device) == sy.SYNCED
    cell = zone.keys.index("A")
    s.custom[cell] = "#123456"
    sync.edited(device)
    assert sync.state(device) == sy.PENDING
    sync.save(device)
    assert sync.state(device) == sy.SYNCED and 0x06 in io.sent
    slot = device.mapping.get("A", ucal.default_mapping()["A"])
    assert ucal.decode_per_key(bytes(io.per_key))[slot] == RGB(0x10, 0x38, 0x58)  # #123456 em degraus de 8


def test_unidentified_keyboard_stays_a_local_draft_and_reading_retries_the_identity(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch, supported=False)
    sync.on_scan(win.devices)           # a identidade não chega (o teclado simulado não responde ao 0x82)
    info = sync.info(device)
    assert info.title == "Falha de leitura" and info.can_read and not info.can_save   # dá para tentar de novo
    assert "identificar" in info.detail and io.sent == []


def test_answers_from_a_replaced_keyboard_object_are_dropped(tmp_path, monkeypatch):
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch)
    pending = []
    win.worker = types.SimpleNamespace(submit=lambda fn, done=None: pending.append((fn, done)))
    sync.read(device, "teste")
    win.devices = []                                 # uma nova busca trocou o objeto do teclado
    fn, done = pending.pop()
    done(fn(), None)
    assert sync.record(device).snapshot is None and s.mode != "hw:native_6"


# ------------------------------------------------------------- releitura de rotina e reconexão
class _Clock:
    """Relógio dos testes: a releitura de rotina é espaçada por tempo."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _identity(io, signature=ucal.UCAL_PRO_SIGNATURE):
    """O teclado simulado passa a responder à leitura de identidade (0x82)."""
    original = io.read_feature

    def read(request):
        if request[1] == 0x82:
            frame = bytearray(520)
            frame[0:8] = request[:8]
            frame[8:14] = signature
            return bytes(frame)
        return original(request)
    io.read_feature = read


def _watched(tmp_path, monkeypatch, **kwargs):
    """``_keyboard`` com relógio controlado e o que a tela recebeu em cada aviso: (estado, valores trocados)."""
    io, device, win, sync, states, s = _keyboard(tmp_path, monkeypatch, **kwargs)
    clock, notes = _Clock(), []
    sync.clock = clock
    sync._notify = lambda dev_id, values: notes.append((sync.state(device), values))
    return io, device, win, sync, notes, s, clock


def test_routine_refresh_picks_up_a_change_made_with_fn_keys_without_flashing_reading(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    notes.clear()
    _set_effect(io, 3, 2, 3, 7)                      # a pessoa apertou Fn + teclas: Arco-íris
    sync.refresh(device, "teste")
    assert s.mode == "hw:native_6" and notes == []   # menos de 4 s desde a última leitura: nada é lido
    clock.advance(sy.REFRESH_MIN_INTERVAL + 1)
    sync.refresh(device, "teste")
    assert s.mode == "hw:native_3" and s.brightness == 0.5 and s.speed == 3.0
    assert notes == [(sy.SYNCED, True)]              # sem "Lendo memória" no meio; a tela redesenha os valores
    assert io.sent == []                             # ler nunca grava


def test_routine_refresh_of_an_unchanged_keyboard_leaves_the_editor_alone(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    notes.clear()
    clock.advance(10)
    sync.refresh(device, "teste")
    assert notes == [(sy.SYNCED, False)]             # só o horário da leitura muda: o editor não é redesenhado
    assert sync.record(device).read_at > 0


def test_routine_refresh_keeps_the_draft_and_updates_what_the_keyboard_has_now(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    s.brightness = 0.25
    sync.edited(device)
    _set_effect(io, 3, 2, 3, 7)
    clock.advance(10)
    sync.refresh(device, "teste")
    assert s.mode == "hw:native_6" and s.brightness == 0.25      # o rascunho desta sessão não some em silêncio
    info = sync.info(device)
    assert info.title == "Alterações pendentes" and "No teclado agora: Ciclo de cores" in info.detail
    assert io.sent == []


def test_routine_refresh_never_overlaps_a_read_or_a_write(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    queued = []
    win.worker = types.SimpleNamespace(submit=lambda fn, done=None: queued.append((fn, done)))
    clock.advance(10)
    sync.refresh(device, "teste")
    sync.refresh(device, "teste")                    # a primeira ainda não voltou: não empilha outra
    clock.advance(10)
    sync.refresh(device, "teste")
    assert len(queued) == 1
    rec = sync.record(device)
    rec.phase = sy.SAVING                            # gravando: ninguém lê no meio
    rec.busy_device = None
    sync.refresh(device, "teste")
    assert len(queued) == 1


def test_failed_read_with_the_keyboard_still_listed_is_a_read_failure_not_a_disconnection(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    io.path = "hid#principal"
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")   # o Windows ainda lista o teclado

    def silent(request):
        raise OSError("sem resposta do teclado")
    io.read_feature = silent
    sync.on_scan(win.devices)
    info = sync.info(device)
    assert info.title == "Falha de leitura" and "Sem resposta do teclado." in info.detail and info.can_read


def test_failed_read_without_a_way_to_check_the_usb_list_is_no_evidence_of_disconnection(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)

    def no_list():
        raise OSError("lista de dispositivos HID indisponível neste sistema")
    monkeypatch.setattr(ucal, "locate", no_list)

    def silent(request):
        raise OSError("sem resposta do teclado")
    io.read_feature = silent
    sync.on_scan(win.devices)
    assert sync.info(device).title == "Falha de leitura"


def test_keyboard_missing_from_the_usb_list_is_disconnected_and_comes_back_by_reading(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    s.brightness = 0.25                              # rascunho local
    sync.edited(device)
    original = io.read_feature

    def unplugged(request):
        raise OSError("não foi possível abrir o Ucal Pro (desconectado ou em uso)")
    io.read_feature = unplugged
    monkeypatch.setattr(ucal, "locate", lambda: None)               # o Windows não lista mais o teclado
    clock.advance(10)
    sync.refresh(device, "teste")
    info = sync.info(device)
    assert info.title == "Desconectado" and info.tone == "muted" and not info.can_save and info.can_read
    assert "rascunho local" in info.detail and s.brightness == 0.25   # nada foi apagado nem inventado
    io.read_feature = original                       # cabo de volta
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")
    _set_effect(io, 3, 2, 3, 7)                      # e alguém mexeu no teclado enquanto estava solto
    sync.read(device, "botão")
    assert sync.state(device) == sy.PENDING and sync.info(device).can_save   # o rascunho continua protegido
    sync.read(device, "botão", discard=True)
    assert sync.state(device) == sy.SYNCED and s.mode == "hw:native_3"
    assert io.sent == []


def test_usb_change_notice_marks_disconnected_only_when_the_list_has_no_keyboard(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    notes.clear()

    def no_list():
        raise OSError("lista de dispositivos HID indisponível neste sistema")
    monkeypatch.setattr(ucal, "locate", no_list)
    sync.recheck()
    assert notes == [] and sync.state(device) == sy.SYNCED          # sem evidência, nada muda
    monkeypatch.setattr(ucal, "locate", lambda: None)
    sync.recheck()
    assert sync.state(device) == sy.DISCONNECTED and notes[-1][0] == sy.DISCONNECTED
    assert io.sent == []


def test_usb_change_notice_rereads_a_keyboard_that_came_back(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    monkeypatch.setattr(ucal, "locate", lambda: None)
    sync.recheck()
    assert sync.state(device) == sy.DISCONNECTED
    _set_effect(io, 3, 2, 3, 7)                      # mudou enquanto estava desconectado
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")
    sync.recheck()                                   # o Windows avisa que o teclado voltou
    assert sync.state(device) == sy.SYNCED and s.mode == "hw:native_3"    # o teclado vale mais que o local
    assert io.sent == []


def test_usb_change_notice_does_not_interrupt_a_write(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    sync.record(device).phase = sy.SAVING
    monkeypatch.setattr(ucal, "locate", lambda: None)
    sync.recheck()
    assert sync.record(device).phase == sy.SAVING    # o resultado da própria gravação é que decide


def test_keyboard_that_comes_back_on_another_usb_port_is_followed(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    io.path = "hid#porta-1"
    io.retarget = lambda path: setattr(io, "path", path)
    original = io.read_feature

    def by_port(request):
        if io.path != "hid#porta-2":
            raise OSError("não foi possível abrir o Ucal Pro (desconectado ou em uso)")
        return original(request)
    io.read_feature = by_port
    monkeypatch.setattr(ucal, "locate", lambda: "hid#porta-2")      # o teclado reapareceu em outra porta
    sync.on_scan(win.devices)
    assert io.path == "hid#porta-2" and sync.state(device) == sy.SYNCED and io.sent == []


def test_usb_change_with_the_window_hidden_is_checked_when_it_comes_back(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    monkeypatch.setattr(ucal, "locate", lambda: None)
    win.visible = False                              # na bandeja: nada de USB em segundo plano
    sync.recheck()
    assert sync.state(device) == sy.SYNCED
    win.visible = True
    sync.on_activate()                               # a janela voltou: agora confere
    assert sync.state(device) == sy.DISCONNECTED


def test_usb_change_during_suspension_is_ignored(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    monkeypatch.setattr(ucal, "locate", lambda: None)
    win._suspended = True                            # o USB some e volta sozinho ao suspender: não é desconexão
    sync.recheck()
    assert sync.state(device) == sy.SYNCED


def test_window_activation_rereads_only_the_open_ucal_page(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    _set_effect(io, 3, 2, 3, 7)
    clock.advance(10)
    sync.on_activate()                               # página do Ucal fechada: nenhuma leitura em segundo plano
    assert s.mode == "hw:native_6"
    win.device_page, win.current = types.SimpleNamespace(device=device), f"dev:{device.id}"
    sync.on_activate()
    assert s.mode == "hw:native_3" and sync.state(device) == sy.SYNCED


def test_page_open_rereads_when_the_last_read_is_old(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)
    _set_effect(io, 3, 2, 3, 7)
    sync.attach(device)                              # acabou de ler: não lê de novo
    assert s.mode == "hw:native_6"
    clock.advance(10)
    sync.attach(device)
    assert s.mode == "hw:native_3"


def test_unidentified_keyboard_is_identified_by_reading_and_the_page_is_rebuilt(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch, supported=False)
    rebuilt = []
    sync._rebuild = rebuilt.append
    _identity(io)                                    # o teclado só respondeu depois (estava em uso, ou dormindo)
    sync.read(device, "botão")
    assert device.macro_supported and sync.state(device) == sy.SYNCED
    assert rebuilt == [device.id] and s.mode == "hw:native_6"
    sync.read(device, "botão")
    assert rebuilt == [device.id]                    # só a primeira identificação reconstrói a página


def test_keyboard_with_another_identity_is_unsupported_and_not_reread_by_routine(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch, supported=False)
    _identity(io, bytes(6))                          # um controlador que não é o K673WB-RGB-PRO
    sync.on_scan(win.devices)
    info = sync.info(device)
    assert info.title == "Recurso não suportado" and not info.can_save and "não confere" in info.detail
    reads = []
    original = io.read_feature
    io.read_feature = lambda request: (reads.append(request[1]), original(request))[1]
    clock.advance(10)
    sync.refresh(device, "teste")
    assert reads == []                               # a identidade já foi respondida: reler não muda isso


def test_keyboard_plugged_in_after_start_is_added_without_a_full_scan(tmp_path, monkeypatch):
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    win.devices = []                                 # o app abriu sem o teclado (cabo trocado por Bluetooth)
    added = []

    def add_ucal():
        added.append(1)
        win.manager_devices = [device]
        return device
    win.manager.add_ucal = add_ucal
    win.manager.devices = [device]
    monkeypatch.setattr(ucal, "locate", lambda: "hid#principal")
    win.device_list_changed = lambda devices: (setattr(win, "devices", list(devices)), sync.on_scan(win.devices))
    sync.recheck()
    assert added == [1] and win.devices == [device]
    assert sync.state(device) == sy.SYNCED and s.mode == "hw:native_6" and io.sent == []
    win.scanning = True                              # uma busca completa em andamento já procura o teclado
    win.devices, added[:] = [], []
    sync.recheck()
    assert added == []


def test_keyboard_listed_but_unopenable_is_not_a_disconnection(tmp_path, monkeypatch):
    """O Windows lista o teclado, mas outro programa o segura: ``locate`` não tem evidência de ausência."""
    io, device, win, sync, notes, s, clock = _watched(tmp_path, monkeypatch)
    sync.on_scan(win.devices)

    def listed_but_busy():
        raise OSError("o teclado está na lista do Windows, mas a coleção HID não pôde ser aberta (em uso?)")
    monkeypatch.setattr(ucal, "locate", listed_but_busy)
    sync.recheck()
    assert sync.state(device) == sy.SYNCED
    io.read_feature = lambda request: (_ for _ in ()).throw(OSError("não foi possível abrir o Ucal Pro"))
    clock.advance(10)
    sync.refresh(device, "teste")
    assert sync.info(device).title == "Falha de leitura"


def test_locate_separates_absent_from_listed_but_busy(monkeypatch):
    import sys
    import types
    monkeypatch.setattr(sys, "platform", "win32")
    fake = types.SimpleNamespace(find=lambda *a, **k: None, _paths=lambda: [])
    monkeypatch.setattr("syntra_studio.devices.hidwin.find", fake.find)
    monkeypatch.setattr("syntra_studio.devices.hidwin._paths", fake._paths)
    monkeypatch.setattr(ucal, "locate", _REAL_LOCATE)
    assert ucal.locate() is None                                   # nenhum caminho do Ucal: ausente de verdade
    listed = "\\\\?\\hid#vid_258a&pid_010c&mi_01&col03#7&1&0&0002"
    monkeypatch.setattr("syntra_studio.devices.hidwin._paths", lambda: ["\\\\?\\hid#vid_046d&pid_c077&mi_00", listed])
    with pytest.raises(OSError, match="em uso"):
        ucal.locate()
