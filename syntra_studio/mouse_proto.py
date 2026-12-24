"""Moldura dos relatórios do Redragon Vampire Elite M686 (sem Qt, sem I/O).

Tudo vem da leitura estática do ``OemDrv.exe`` do software oficial v3.1 (nada executado); ver
``docs/hardware/redragon-m686-mouse.md``. **Só há montagem de comandos de leitura**: não existe construtor de escrita
aqui de propósito, até o mapa de memória estar confirmado e o usuário concordar com gravações.
(Atualização 10/12/2026: ``build_write`` existe, mas só os blocos da lista branca de ``mouse_mem`` podem ser enviados.)

- Comando: Feature Report de 17 bytes, ``ID 0x08`` + 16 bytes; o último é ``(0x55 − soma(bytes 0..15)) & 0xFF``.
- Resposta: Input Report de 17 bytes, ``ID 0x09`` + 16 bytes; o primeiro dos 16 repete o comando.
- ``0x0A`` no lugar do comando é um evento que o mouse manda sozinho.
"""
from __future__ import annotations

from dataclasses import dataclass

OUT_REPORT_ID = 0x08
IN_REPORT_ID = 0x09
REPORT_LEN = 17
CMD_READ = 0x08          # "ReadEEPROM" do software oficial
CMD_BATTERY = 0x04       # consulta de bateria do software oficial (rotina 0x440530): comando 4 sem argumentos
CMD_WRITE = 0x07         # "WriteEEPROM": [07, 00, endHi, endLo, tam, dados<=10] (rotina 0x440620 do OemDrv.exe)
EVENT = 0x0A
READ_CHUNK = 10          # o software lê/escreve em blocos de 10 bytes
USAGE_PAGE_FEATURE, USAGE_FEATURE = 0xFF02, 0x02    # coleção por onde o software envia
USAGE_PAGE_INPUT = 0xFF01                            # coleção de onde o software lê as respostas
SENSORS = {0: 0x3325, 1: 0x3335, 2: 0x3330}          # nibble alto da versão do firmware -> sensor PixArt


def checksum(first_16: bytes) -> int:
    """``0x55 − soma`` dos 16 primeiros bytes do relatório (inclui o ID 0x08)."""
    if len(first_16) != 16:
        raise ValueError("o checksum cobre exatamente os 16 primeiros bytes")
    return (0x55 - sum(first_16)) & 0xFF


def build_command(cmd: int, args: bytes = b"") -> bytes:
    """Relatório de 17 bytes: ID, comando, até 14 bytes de argumentos, zeros e checksum no byte 16."""
    if not 0 <= cmd <= 0xFF or len(args) > 14:
        raise ValueError("comando inválido")
    body = bytes([OUT_REPORT_ID, cmd]) + bytes(args)
    body = body.ljust(16, b"\0")
    return body + bytes([checksum(body)])


def build_read(addr: int, length: int) -> bytes:
    """Leitura da memória do mouse: ``[08] 08 00 hi lo len …`` (``length`` até 10)."""
    if not 0 <= addr <= 0xFFFF or not 1 <= length <= READ_CHUNK:
        raise ValueError("endereço ou tamanho fora do que o software oficial usa")
    return build_command(CMD_READ, bytes([0, addr >> 8, addr & 0xFF, length]))


def build_write(addr: int, data: bytes) -> bytes:
    """Gravação na memória do mouse: ``[08] 07 00 hi lo len dados…`` (``data`` de 1 a 10 bytes)."""
    if not 0 <= addr <= 0xFFFF or not 1 <= len(data) <= READ_CHUNK:
        raise ValueError("endereço ou tamanho fora do que o software oficial usa")
    return build_command(CMD_WRITE, bytes([0, addr >> 8, addr & 0xFF, len(data)]) + bytes(data))


@dataclass
class Reply:
    cmd: int
    payload: bytes   # os 16 bytes depois do ID

    @property
    def is_event(self) -> bool:
        return self.cmd == EVENT

    @property
    def ok(self) -> bool:
        """Para escrita/leitura o byte 1 é o status e 0 significa sucesso (o software confere assim)."""
        return len(self.payload) > 1 and self.payload[1] == 0


def parse_reply(report: bytes) -> Reply | None:
    """Input Report de 17 bytes com ID 9; qualquer outra coisa (tamanho, ID) é ignorada."""
    if len(report) != REPORT_LEN or report[0] != IN_REPORT_ID:
        return None
    return Reply(report[1], bytes(report[1:]))


def parse_read_reply(reply: Reply, length: int) -> bytes | None:
    """Dados de uma resposta de leitura: ``[08, status, …, …, …, dados…]``.

    Como o software oficial, só confere o comando (8) e o status (0); os dados começam no byte 5. O eco de endereço/tamanho
    nos bytes 2-4 **não** é conferido (hipótese, ver docs)."""
    p = reply.payload
    if reply.cmd != CMD_READ or not reply.ok or len(p) < 5 + length:
        return None
    return bytes(p[5:5 + length])


def sensor_from_version(word: int) -> int | None:
    """O software escolhe o sensor pelo nibble alto da versão do firmware (0→3325, 1→3335, 2→3330)."""
    return SENSORS.get((word & 0xFFFF) >> 12)


def hexdump(base: int, data: bytes) -> str:
    return " ".join(f"{b:02x}" for b in data) if not base else f"{base:04x}: " + " ".join(f"{b:02x}" for b in data)


def write_acked(reply: Reply) -> bool:
    """Confirmação de uma gravação: resposta do comando 7 com status 0 (como o software oficial confere)."""
    return reply.cmd == CMD_WRITE and reply.ok


def build_battery() -> bytes:
    """Consulta de bateria: ``[08] 04`` e zeros. O software oficial a repete a cada redesenho da tela principal."""
    return build_command(CMD_BATTERY)


def parse_battery(reply: Reply) -> int | None:
    """Percentual (10 a 100) de uma resposta de bateria; ``None`` se não é resposta de bateria válida.

    Como o software oficial (0x440530 e 0x40F420): comando 4, status (byte 1) 0 e nível no byte 5, de 0 a 10; o texto da tela é
    nível x 10 e o nível 0 é desenhado como 1 (10 %)."""
    p = reply.payload
    if reply.cmd != CMD_BATTERY or not reply.ok or len(p) < 6 or p[5] > 10:
        return None
    return max(1, p[5]) * 10


def parse_charging(reply: Reply) -> bool | None:
    """Byte seguinte ao nível: na família CompX é o estado de carga. 1 = carregando (mesmo formato no projeto OpenMouse; não visto neste mouse)."""
    if parse_battery(reply) is None or len(reply.payload) < 7:
        return None
    return reply.payload[6] == 1
