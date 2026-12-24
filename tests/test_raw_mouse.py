import struct

from syntra_studio.gui import raw_mouse as rm


def _packet(kind: int, body: bytes) -> bytes:
    return struct.pack("<II", kind, rm.HEADER + len(body)) + bytes(rm.HEADER - 8) + body


def test_only_the_m686_and_only_key_presses_count():
    assert rm.from_mouse(r"\\?\HID#VID_25A7&PID_FA34&MI_00#x") and rm.from_mouse(r"\\?\hid#vid_3554&pid_fa09#x")
    assert not rm.from_mouse(r"\\?\HID#VID_046D&PID_C08B&MI_00#x")
    assert rm.key_down(_packet(rm.KEYBOARD, struct.pack("<HHHHII", 30, 0, 0, 65, 0x100, 0)))
    assert not rm.key_down(_packet(rm.KEYBOARD, struct.pack("<HHHHII", 30, 1, 0, 65, 0x101, 0)))
    assert rm.key_down(_packet(rm.HID, struct.pack("<II", 3, 1) + bytes([2, 0xCD, 0])))
    assert not rm.key_down(_packet(rm.HID, struct.pack("<II", 3, 1) + bytes([2, 0, 0])))
    assert not rm.key_down(b"")


def test_controller_keys_give_code_and_state():
    assert rm.from_mouse(r"\\?\HID#VID_3537&PID_6701&MI_01&Col01#x", rm.GAMESIR_IDS)
    assert rm.key_event(_packet(rm.KEYBOARD, struct.pack("<HHHHII", 0x1E, 0, 0, 65, 0x100, 0))) == ("1e", True)
    assert rm.key_event(_packet(rm.KEYBOARD, struct.pack("<HHHHII", 0x48, 3, 0, 38, 0x101, 0))) == ("e048", False)
    assert rm.key_event(_packet(rm.HID, struct.pack("<II", 3, 1) + bytes([2, 0xCD, 0]))) is None
