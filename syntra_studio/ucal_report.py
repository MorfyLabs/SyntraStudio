"""Relatório do Ucal Pro: o que o teclado responde, byte a byte, mais o que a pessoa vê. Só leitura, sem Qt."""

from __future__ import annotations

from .devices import ucal


def _block(device, command: int, index: int, length: int) -> bytes:
    return bytes(device.io.read_feature(device._read_request(command, index, length))[8:8 + length])


def current_effect(device) -> tuple[int, str]:
    """(id, frase) do efeito que o teclado diz estar usando agora (bloco 0x84)."""
    config = _block(device, 0x84, 0, 0x80)
    if len(config) != 0x80 or not any(config):
        raise OSError("o teclado não devolveu a configuração")
    effect = config[0x0A]
    if effect == ucal.CUSTOM_EFFECT_ID:
        return effect, f"efeito {effect}: personalizado (cor por tecla)"
    name, offset, has_color = ucal.NATIVE_EFFECTS.get(effect, ("sem nome no Syntra", None, False))
    text = f"efeito {effect}: {name}"
    if offset is not None:
        level, speed, color = config[offset], config[offset + 1] >> 4, config[offset + 1] & 0x0F
        text += f" · brilho {level} de 4 · velocidade {speed} de 4"
        if has_color:
            text += " · várias cores" if color == ucal.MULTICOLOR_SLOT else f" · cor número {color + 1}"
    return effect, text


def dump(device) -> str:
    """Todos os blocos que dá para ler, em hexadecimal. Um bloco que falha é anotado e os outros seguem."""
    lines = [f"modelo: {device.name} · identidade: {device.signature.hex() if device.signature else 'não lida'}"]
    blocks = [("identidade 0x82", 0x82, 1, 6), ("configuração 0x84", 0x84, 0, 0x80),
              ("cores 0x8A", 0x8A, 0, ucal.COLOR_TABLE_LENGTH), ("por tecla 0x86", 0x86, 0, ucal.PER_KEY_LENGTH)]
    blocks += [(f"camada {n} 0x83", 0x83, n, ucal.KEYMAP_PAYLOAD_SIZE) for n in range(ucal.KEYMAP_LAYERS)]
    for title, command, index, length in blocks:
        try:
            data = _block(device, command, index, length)
        except Exception as exc:  # noqa: BLE001 - o relatório é justamente para ver o que falha
            lines.append(f"[{title}] falhou: {exc}")
            continue
        lines.append(f"[{title}] {len(data)} bytes")
        lines += [data[i:i + 32].hex(" ") for i in range(0, len(data), 32)]
    return "\n".join(lines)


def build(device, notes: list[str], version: str) -> str:
    seen = "\n".join(notes) or "(nenhum efeito conferido)"
    return f"Syntra Studio {version} · relatório do Ucal Pro\n\nConferido no teclado:\n{seen}\n\n{dump(device)}\n"
