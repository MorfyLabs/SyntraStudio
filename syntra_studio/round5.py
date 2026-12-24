"""Suporte ao display LCD ROUND5/HT Player (controlador serial 33C3:7788/7791).

O modelo só é anunciado ao restante do aplicativo depois de responder ao comando
de identificação 0x06 e apresentar o modelo TXW818-ST7701S-4.0inch.
"""
from __future__ import annotations

import json
import logging
import math
import re
import sys
import threading
import time
from dataclasses import dataclass, replace

log = logging.getLogger(__name__)

USB_VID = 0x33C3
# VID/PID OEM da família Hongtai: referência 7788 e SKUs 7791..7810.
# A identidade do modelo ainda é validada pelo comando 0x06 antes de anunciar ROUND5.
USB_PIDS = frozenset({0x7788, *range(0x7791, 0x7811)})
PIPELINE_RESET = bytes.fromhex("FF D9 FF D9 00 00 00 00")
SUPPORTED_MODEL = "TXW818-ST7701S-4.0inch"
SERIAL_BAUDRATE = 2_000_000
SERIAL_TIMEOUT = 0.05
SERIAL_WRITE_TIMEOUT = 1.0
# Enumerar portas (SetupAPI no Windows) a cada ciclo de 5–80 ms disputava o GIL
# com a interface durante o vídeo. Falhas de escrita já detectam a desconexão.
PRESENCE_CHECK_INTERVAL = 1.0

PACKET_MAGIC = b"\x55\xAA"
CMD_GET_DEVICE_INFO = 0x06
CMD_SET_BRIGHTNESS = 0x03
CMD_REALTIME_DISPLAY = 0x11
STOP_IMAGE_MARKER = b"\xFF\xD9\xFF\xD9"

DEFAULT_MAX_FRAME_KB = 30
DEFAULT_LIVE_RATE = 25
MAX_FRAME_KB = 80
MAX_LIVE_RATE = 60

RENDER_MODES = {
    "highPerformance": {"max_frame_kb": 30, "live_rate": 25},
    "balanced": {"max_frame_kb": 60, "live_rate": 30},
    "highQuality": {"max_frame_kb": 80, "live_rate": 60},
}
DEFAULT_RENDER_MODE = "balanced"

# Perfis extraídos da região do controlador usada pelo R5ync 2.0.44.
# O firmware especial de 4" aceita limites diferentes conforme região e modo.
LOVIN_COOL_REGION_PROFILES = {
    "": {
        "highPerformance": (30, 25), "balanced": (60, 30), "highQuality": (80, 60),
    },
    "lm_v2": {
        "highPerformance": (30, 25), "balanced": (60, 30), "highQuality": (80, 60),
    },
    "lm_v3": {
        "highPerformance": (30, 25), "balanced": (60, 30), "highQuality": (80, 60),
    },
    "lm_v1": {
        "highPerformance": (200, 25), "balanced": (240, 30), "highQuality": (260, 60),
    },
    "lm_v6": {
        "highPerformance": (200, 25), "balanced": (240, 30), "highQuality": (260, 60),
    },
}


@dataclass(frozen=True)
class SerialCandidate:
    device: str
    name: str
    vid: int | None
    pid: int | None
    hwid: str = ""


@dataclass(frozen=True)
class Round5Status:
    detected: bool = False
    port: str = ""
    port_name: str = ""
    model: str = ""
    firmware: str = ""
    width: int = 0
    height: int = 0
    max_frame_kb: int = DEFAULT_MAX_FRAME_KB
    live_rate: int = DEFAULT_LIVE_RATE
    render_mode: str = DEFAULT_RENDER_MODE
    region: str = ""
    angle: int = 0
    region_profile: dict | None = None
    state: str = "Procurando o controlador ROUND5…"
    error: str = ""


def normalize_version(value) -> float:
    """Converte versões como 3.1 ou '3.1' em número; valores desconhecidos viram 0."""
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def normalize_render_mode(value) -> str:
    mode = str(value or DEFAULT_RENDER_MODE).strip()
    aliases = {
        "highperformance": "highPerformance", "performance": "highPerformance",
        "balanced": "balanced", "equilibrado": "balanced",
        "highquality": "highQuality", "quality": "highQuality",
    }
    return aliases.get(mode.casefold(), mode if mode in RENDER_MODES else DEFAULT_RENDER_MODE)


def region_value(info: dict) -> str:
    region = info.get("region")
    if isinstance(region, dict):
        return str(region.get("value") or region.get("label") or "")
    return str(region or "")


def device_profile(info: dict, render_mode: str = DEFAULT_RENDER_MODE) -> tuple[int, int]:
    """Reproduz maxSize/liveRate por região e perfil do R5ync 2.0.44."""
    model = str(info.get("model") or "").strip()
    version = normalize_version(info.get("version"))
    mode = normalize_render_mode(render_mode)
    region_data = info.get("region") if isinstance(info.get("region"), dict) else {}
    region = region_value(info)

    if model == SUPPORTED_MODEL and version == 3.1:
        # O R5ync mescla o region.json local com os dados da região retornada pelo painel.
        profile = region_data.get(mode) if isinstance(region_data, dict) else None
        if isinstance(profile, dict):
            try:
                max_size = int(profile.get("maxSize", profile.get("max_size")))
                live_rate = int(profile.get("liveRate", profile.get("live_rate", profile.get("fps"))))
                if 1 <= max_size <= 1024 and 1 <= live_rate <= 60:
                    return max_size, live_rate
            except (TypeError, ValueError):
                pass

        if region in LOVIN_COOL_REGION_PROFILES:
            return LOVIN_COOL_REGION_PROFILES[region][mode]

        # Regiões LOVIN_COOL sem perfil específico usam o fallback do R5ync
        # (DEVICE_CONFIG.LOVIN_COOL_PROBLEM): 30 KiB e 25 FPS.
        if bool(region_data.get("isLovinCoolDevice")) or region == "lm_v4" or not region:
            return 30, 25

    if version > 2.8:
        return MAX_FRAME_KB, MAX_LIVE_RATE
    return 50, 30


def normalize_hardware_angle(value) -> int:
    try:
        angle = int(float(value or 0)) % 360
    except (TypeError, ValueError):
        return 0
    return angle if angle in (0, 90, 180, 270) else 0


def resolve_display_rotation(hardware_angle, override="auto", default_rotate=None) -> int:
    """Compensa a montagem do Zephyro; o modo manual sempre prevalece."""
    if str(override).casefold() != "auto":
        try:
            value = int(override) % 360
        except (TypeError, ValueError):
            value = 0
        return value if value in (0, 90, 180, 270) else 0
    if default_rotate is not None:
        try:
            value = int(float(default_rotate)) % 360
            if value in (0, 90, 180, 270):
                return value
        except (TypeError, ValueError):
            pass
    angle = normalize_hardware_angle(hardware_angle)
    # O Zephyro do usuário aparece 90° no sentido horário quando o firmware
    # não informa o ângulo. O fallback corrige isso; o controle manual permite 0/90/180/270.
    return (-angle) % 360 if angle else 270

def serial_frame_interval(frame_size: int, live_rate: int, baudrate: int = SERIAL_BAUDRATE) -> float:
    """Limita o FPS ao tempo real necessário para drenar o JPEG pelo UART 8N1."""
    size = max(0, int(frame_size))
    rate = max(1, min(MAX_LIVE_RATE, int(live_rate)))
    baud = max(1, int(baudrate))
    # 8N1 usa dez bits por byte. 15% de margem cobre latência do driver USB/serial.
    wire_time = (size * 10 / baud) * 1.15
    return max(1.0 / rate, wire_time)


def is_supported_device(info: dict) -> bool:
    """Não confunde outro LCD do mesmo fabricante com o ROUND5 suportado."""
    return str(info.get("model") or "").strip() == SUPPORTED_MODEL


def candidate_matches(candidate) -> bool:
    """Aceita a família USB OEM Hongtai, inclusive HWIDs do Windows sem vid/pid separados."""
    try:
        vid = getattr(candidate, "vid", None)
        pid = getattr(candidate, "pid", None)
        vid = int(vid) if vid is not None else None
        pid = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        vid = pid = None

    if vid is None or pid is None:
        hwid = str(getattr(candidate, "hwid", "") or "")
        match = re.search(r"VID:PID=([0-9A-F]{4}):([0-9A-F]{4})", hwid, re.IGNORECASE)
        if not match:
            match = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", hwid, re.IGNORECASE)
        if match:
            vid, pid = (int(value, 16) for value in match.groups())

    return vid == USB_VID and pid in USB_PIDS


def build_packet(command: int, payload: bytes = b"") -> bytes:
    """Monta o frame R5ync: 55 AA, tamanho LE, comando, payload e soma LE."""
    payload = bytes(payload or b"")
    total_length = len(payload) + 7
    if total_length > 0xFFFF:
        raise ValueError("Pacote serial maior que o limite do protocolo.")
    frame = PACKET_MAGIC + total_length.to_bytes(2, "little") + bytes((int(command) & 0xFF,)) + payload
    checksum = sum(frame) & 0xFFFF
    return frame + checksum.to_bytes(2, "little")


def parse_packet(frame: bytes) -> tuple[int, bytes]:
    """Valida enquadramento, tamanho e checksum e devolve comando e payload."""
    frame = bytes(frame)
    if len(frame) < 7 or frame[:2] != PACKET_MAGIC:
        raise ValueError("Resposta serial não contém o cabeçalho 55 AA.")
    declared = int.from_bytes(frame[2:4], "little")
    if declared != len(frame):
        raise ValueError("Tamanho da resposta serial inválido.")
    expected = sum(frame[:-2]) & 0xFFFF
    received = int.from_bytes(frame[-2:], "little")
    if expected != received:
        raise ValueError("Checksum da resposta serial inválido.")
    return frame[4], frame[5:-2]


def parse_device_info_response(frame: bytes) -> dict:
    command, payload = parse_packet(frame)
    if command != CMD_GET_DEVICE_INFO:
        raise ValueError(f"Resposta inesperada ao comando de identificação: 0x{command:02X}.")
    try:
        result = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("O controlador não retornou identificação JSON válida.") from exc
    if not isinstance(result, dict):
        raise ValueError("A identificação retornada pelo controlador não é um objeto.")
    result.setdefault("status", 200)
    return result


def encode_live_frame(jpeg: bytes, firmware: str | float) -> bytes:
    """Empacota o JPEG para transmissão em tempo real conforme firmware do painel."""
    jpeg = bytes(jpeg)
    if not jpeg:
        raise ValueError("O quadro JPEG está vazio.")
    if normalize_version(firmware) > 2.8:
        body = len(jpeg).to_bytes(4, "little") + jpeg
        checksum = sum(body) & 0xFFFF
        return body + checksum.to_bytes(2, "little")
    return jpeg


def enumerate_serial_ports() -> list[SerialCandidate]:
    if sys.platform != "win32":
        return []
    from . import hotplug

    return [
        SerialCandidate(
            device=str(port.device),
            name=str(port.description or port.device),
            vid=port.vid,
            pid=port.pid,
            hwid=str(port.hwid or ""),
        )
        for port in hotplug.serial_ports()
    ]


class Round5SerialTransport:
    """Transporte serial exclusivo do LCD. Não altera PWM, bomba, RGB ou OpenRGB."""

    def __init__(self, serial_factory=None) -> None:
        self._serial_factory = serial_factory
        self._serial = None
        self._port = ""
        self._lock = threading.RLock()

    @property
    def is_open(self) -> bool:
        with self._lock:
            return bool(self._serial is not None and getattr(self._serial, "is_open", False))

    @property
    def port(self) -> str:
        return self._port

    def open(self, port: str) -> None:
        with self._lock:
            if self.is_open and self._port == port:
                return
            self.close()
            factory = self._serial_factory
            if factory is None:
                import serial
                factory = serial.Serial
            self._serial = factory(
                port=port,
                baudrate=SERIAL_BAUDRATE,
                bytesize=8,
                parity="N",
                stopbits=1,
                timeout=SERIAL_TIMEOUT,
                write_timeout=SERIAL_WRITE_TIMEOUT,
            )
            self._port = port
            if not self.is_open:
                raise OSError(f"A porta serial {port} não ficou aberta.")

    def _read_exact(self, length: int, deadline: float) -> bytes:
        result = bytearray()
        while len(result) < length:
            if time.monotonic() >= deadline:
                raise TimeoutError("Tempo esgotado aguardando resposta do LCD.")
            chunk = self._serial.read(length - len(result))
            if chunk:
                result.extend(chunk)
        return bytes(result)

    def read_packet(self, timeout: float = 1.5) -> bytes:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do ROUND5 está fechada.")
            deadline = time.monotonic() + max(0.1, float(timeout))
            previous = 0
            while True:
                current = self._read_exact(1, deadline)[0]
                if previous == 0x55 and current == 0xAA:
                    break
                previous = current
            size_bytes = self._read_exact(2, deadline)
            total_length = int.from_bytes(size_bytes, "little")
            if total_length < 7 or total_length > 1_000_000:
                raise ValueError(f"Tamanho de pacote serial fora do limite: {total_length}.")
            rest = self._read_exact(total_length - 4, deadline)
            return PACKET_MAGIC + size_bytes + rest

    def command(self, command: int, payload: bytes = b"", timeout: float = 1.5) -> dict:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do ROUND5 está fechada.")
            try:
                self._serial.reset_input_buffer()
                self._serial.write(build_packet(command, payload))
                self._serial.flush()
                response = self.read_packet(timeout)
                _response_command, response_payload = parse_packet(response)
                # O R5ync valida o JSON do corpo e não exige que o byte de resposta
                # repita o comando enviado. Mantemos a mesma compatibilidade.
                if command == CMD_GET_DEVICE_INFO:
                    try:
                        data = json.loads(response_payload.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise ValueError("Identificação do LCD não é JSON válido.") from exc
                    if not isinstance(data, dict):
                        raise ValueError("Identificação do LCD inválida.")
                    data.setdefault("status", 200)
                    return data
                return {"status": 200}
            except Exception:
                self.close()
                raise

    def send_command_no_wait(self, command: int, payload: bytes = b"") -> None:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do ROUND5 está fechada.")
            self._serial.write(build_packet(command, payload))
            self._serial.flush()

    def send_raw(self, payload: bytes) -> None:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do ROUND5 está fechada.")
            self._serial.write(bytes(payload))
            self._serial.flush()

    def send_jpeg(self, jpeg: bytes, firmware: str | float) -> None:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do ROUND5 está fechada.")
            # O serialport do R5ync usa write() assíncrono, sem drain/flush por quadro.
            # pyserial.flush() espera o UART esvaziar e acrescentava latência ao vídeo.
            self._serial.write(encode_live_frame(jpeg, firmware))

    def stop_live(self, firmware: str | float) -> None:
        with self._lock:
            if not self.is_open:
                return
            if normalize_version(firmware) >= 2.8:
                self._serial.write(STOP_IMAGE_MARKER)
                self._serial.flush()

    def close(self) -> None:
        with self._lock:
            serial_port, self._serial = self._serial, None
            self._port = ""
            if serial_port is not None:
                try:
                    if getattr(serial_port, "is_open", False):
                        serial_port.close()
                except Exception:
                    log.debug("Falha ao fechar a porta serial ROUND5.", exc_info=True)


class Round5Service:
    """Detecta o painel em segundo plano e transmite quadros JPEG ao LCD identificado."""

    def __init__(self, config, port_provider=None, serial_factory=None, scan_interval: float = 2.0):
        self.config = config
        self._port_provider = port_provider or enumerate_serial_ports
        self._transport = Round5SerialTransport(serial_factory=serial_factory)
        self._scan_interval = max(1.0, float(scan_interval))
        self._lock = threading.RLock()
        self._status = Round5Status()
        self._frame_lock = threading.Lock()
        self._latest_frame: bytes | None = None
        self._frame_pending = False
        self._frame_revision = 0
        self._streaming = False
        self._live_started = False
        self._next_keepalive_at = 0.0
        self._brightness_pending: int | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_frame_at = 0.0
        # A busca roda a cada 2 s sem o LCD. Repetir o mesmo INFO enchia o log
        # rotativo (512 KB) em ~15 min e apagava o registro de crashes.
        self._last_scan_log: dict[str, str] = {}
        self._next_presence_check = 0.0

    def _log_scan(self, kind: str, message: str) -> None:
        if self._last_scan_log.get(kind) == message:
            log.debug("ROUND5: %s", message)
            return
        self._last_scan_log[kind] = message
        log.info("ROUND5: %s", message)

    def status(self) -> Round5Status:
        with self._lock:
            return self._status

    def render_mode(self) -> str:
        settings = getattr(self.config, "round5", {}) or {}
        return normalize_render_mode(settings.get("render_mode", DEFAULT_RENDER_MODE))

    def set_render_mode(self, mode: str) -> str:
        mode = normalize_render_mode(mode)
        settings = getattr(self.config, "round5", None)
        if not isinstance(settings, dict):
            settings = {}
            setattr(self.config, "round5", settings)
        settings["render_mode"] = mode
        current = self.status()
        if current.detected:
            max_size, live_rate = device_profile({
                "model": current.model,
                "version": current.firmware,
                "region": current.region_profile or current.region,
            }, mode)
            self._set_status(replace(
                current,
                max_frame_kb=max_size,
                live_rate=live_rate,
                render_mode=mode,
                state=f"LCD identificado · perfil {mode} · até {live_rate} FPS",
            ))
        self._wake.set()
        return mode

    def _set_status(self, status: Round5Status) -> None:
        with self._lock:
            self._status = status

    def request_scan(self) -> None:
        self._wake.set()

    def set_frame(self, jpeg: bytes) -> None:
        if not jpeg:
            raise ValueError("Quadro vazio.")
        with self._frame_lock:
            self._latest_frame = bytes(jpeg)
            self._frame_revision += 1
            self._frame_pending = True
        self._wake.set()

    def set_streaming(self, enabled: bool) -> None:
        with self._frame_lock:
            self._streaming = bool(enabled)
            if not enabled:
                # Não deixa um quadro antigo reaparecer ao iniciar a próxima mídia.
                self._latest_frame = None
                self._frame_pending = False
        self._wake.set()

    def set_brightness(self, value: int) -> int:
        value = max(0, min(100, int(value)))
        with self._frame_lock:
            self._brightness_pending = value
        self._wake.set()
        return value

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.set()
        self._thread = threading.Thread(target=self._run, name="syntra-round5", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=4.0)
        try:
            if self._live_started:
                self._transport.stop_live(self.status().firmware)
        except Exception:
            log.debug("Falha ao encerrar transmissão ROUND5.", exc_info=True)
        self._transport.close()
        self._live_started = False

    def _normalize_candidate(self, value) -> SerialCandidate:
        if isinstance(value, SerialCandidate):
            return value
        return SerialCandidate(
            device=str(getattr(value, "device", "")),
            name=str(getattr(value, "name", None) or getattr(value, "description", None)
                     or getattr(value, "device", "Porta serial")),
            vid=getattr(value, "vid", None),
            pid=getattr(value, "pid", None),
            hwid=str(getattr(value, "hwid", "") or ""),
        )

    def _detect(self) -> None:
        try:
            ports = [self._normalize_candidate(item) for item in self._port_provider()]
        except Exception as exc:
            self._set_status(Round5Status(state="Falha ao consultar portas seriais.", error=str(exc)))
            return
        port_summary = ", ".join(
            f"{item.device} ({item.name}, {item.vid!s}:{item.pid!s}, {item.hwid})"
            for item in ports
        ) or "nenhuma porta serial COM/USB foi enumerada"
        self._log_scan("ports", f"portas seriais enumeradas: {port_summary}")
        candidates = [item for item in ports if candidate_matches(item)]
        failures: list[str] = []
        for candidate in candidates:
            if self._stop.is_set():
                return
            try:
                self._transport.open(candidate.device)
                # Handshake do R5ync/Hongtai: aguarda a CDC estabilizar, envia
                # o reset de pipeline em UMA escrita e aguarda antes do comando 0x06.
                time.sleep(0.2)
                self._transport.send_raw(PIPELINE_RESET)
                time.sleep(0.2)
                response = self._transport.command(CMD_GET_DEVICE_INFO)
                if int(response.get("status", 200)) != 200:
                    raise OSError("O controlador recusou a consulta de identificação.")
                info = response.get("data") if isinstance(response.get("data"), dict) else response
                if not is_supported_device(info):
                    model = str(info.get("model") or "desconhecido")
                    failures.append(f"{candidate.device}: modelo identificado como {model}")
                    self._transport.close()
                    log.info("ROUND5: dispositivo serial %s ignorado (modelo %s).", candidate.device, model)
                    continue
                width = int(info.get("width") or 0)
                height = int(info.get("height") or 0)
                firmware = str(info.get("version") or "")
                if width < 1 or height < 1 or width > 4096 or height > 4096:
                    raise ValueError("O LCD respondeu com uma resolução inválida.")
                mode = self.render_mode()
                max_kb, live_rate = device_profile(info, mode)
                angle = normalize_hardware_angle(
                    info.get("angle", info.get("rotation", info.get("defaultRotate", 0)))
                )
                state = Round5Status(
                    detected=True,
                    port=candidate.device,
                    port_name=candidate.name,
                    model=str(info.get("model") or ""),
                    firmware=firmware,
                    width=width,
                    height=height,
                    max_frame_kb=max_kb,
                    live_rate=live_rate,
                    render_mode=mode,
                    region=region_value(info),
                    angle=angle,
                    region_profile=info.get("region") if isinstance(info.get("region"), dict) else None,
                    state=f"LCD identificado · perfil {mode} · até {live_rate} FPS",
                )
                self._set_status(state)
                with self._frame_lock:
                    if self._streaming and self._latest_frame is not None:
                        self._frame_pending = True
                log.info("ROUND5 identificado em %s: %s · %sx%s · firmware %s",
                         candidate.device, state.model, width, height, firmware)
                self._wake.set()
                return
            except Exception as exc:
                failures.append(f"{candidate.device}: {exc}")
                self._transport.close()
                log.warning("ROUND5: %s não confirmou identidade: %s", candidate.device, exc)
        self._live_started = False
        self._transport.close()
        if not candidates:
            detail = (
                "Nenhuma porta COM da família Hongtai (VID 33C3, PID 7788 ou 7791–7810). "
                f"Portas seriais vistas: {port_summary}"
            )
        else:
            detail = "Controlador USB encontrado, mas a identificação do painel falhou: " + "; ".join(failures)
        self._log_scan("result", detail)
        self._set_status(Round5Status(
            state="Aguardando LCD ROUND5 compatível (identificação ainda não confirmada).",
            error=detail,
        ))

    def _disconnect(self, message: str = "LCD desconectado.") -> None:
        self._transport.close()
        self._live_started = False
        self._next_presence_check = 0.0
        self._set_status(Round5Status(state=message))

    def _stream_cycle(self, status: Round5Status, now: float | None = None) -> float:
        """Avança a transmissão sem desligar o LCD entre quadros consecutivos.

        O R5ync mantém o modo 0x11 ativo durante toda a mídia e reenvia esse
        comando como keepalive: primeiro após 2 s e depois a cada 1,5 s.
        """
        current = time.monotonic() if now is None else float(now)
        with self._frame_lock:
            brightness = self._brightness_pending
            self._brightness_pending = None
            streaming = self._streaming
            frame = self._latest_frame if streaming and self._frame_pending else None
            revision = self._frame_revision

        if brightness is not None:
            self._transport.send_command_no_wait(CMD_SET_BRIGHTNESS, bytes((brightness,)))

        if not streaming:
            if self._live_started:
                # O marcador FF D9 FF D9 é somente para Parar/trocar de mídia,
                # nunca para os intervalos normais entre os quadros do GIF/vídeo.
                self._transport.stop_live(status.firmware)
                self._live_started = False
                self._next_keepalive_at = 0.0
                self._set_status(Round5Status(**{
                    **status.__dict__,
                    "state": "Transmissão parada; conexão com o LCD mantida.",
                    "error": "",
                }))
            return 0.08

        if not self._live_started:
            self._transport.send_command_no_wait(CMD_REALTIME_DISPLAY)
            self._live_started = True
            self._last_frame_at = float("-inf")
            self._next_keepalive_at = current + 2.0

        with self._frame_lock:
            queued_size = len(self._latest_frame or b"")
        frame_interval = serial_frame_interval(queued_size, status.live_rate)
        if frame is not None and current - self._last_frame_at >= frame_interval:
            # Envia o JPEG (com prefixo de tamanho e checksum para firmware > 2.8).
            self._transport.send_jpeg(frame, status.firmware)
            self._last_frame_at = current
            with self._frame_lock:
                # Se chegou um quadro novo durante a escrita serial, ele continua pendente.
                if self._frame_revision == revision:
                    self._frame_pending = False
            self._set_status(Round5Status(**{
                **status.__dict__,
                "state": f"Transmitindo mídia para {status.port} · {status.live_rate} FPS máx.",
                "error": "",
            }))

        if current >= self._next_keepalive_at:
            self._transport.send_command_no_wait(CMD_REALTIME_DISPLAY)
            self._next_keepalive_at = current + 1.5

        # Dorme até o próximo quadro/keepalive, mas acorda imediatamente quando
        # set_frame() publica um novo JPEG.
        waits = [0.08, max(0.005, self._next_keepalive_at - current)]
        with self._frame_lock:
            has_pending_frame = self._streaming and self._frame_pending
        if has_pending_frame:
            waits.append(max(0.005, self._last_frame_at + frame_interval - current))
        return min(waits)

    def _lcd_still_present(self, status: Round5Status, now: float) -> bool:
        """Confere se a porta do LCD continua enumerada, no máximo 1x por segundo."""
        if now < self._next_presence_check:
            return True
        self._next_presence_check = now + PRESENCE_CHECK_INTERVAL
        candidates = (self._normalize_candidate(p) for p in self._port_provider())
        return any(c.device == status.port for c in candidates if candidate_matches(c))

    def _run(self) -> None:
        next_scan = 0.0
        while not self._stop.is_set():
            self._wake.clear()
            now = time.monotonic()
            status = self.status()
            if not status.detected:
                if now >= next_scan or self._wake.is_set():
                    self._wake.clear()
                    self._detect()
                    next_scan = time.monotonic() + self._scan_interval
                self._wake.wait(max(0.15, min(1.0, next_scan - time.monotonic())))
                continue

            try:
                if not self._lcd_still_present(status, now):
                    self._disconnect()
                    next_scan = 0.0
                    continue

                delay = self._stream_cycle(status)
                self._wake.wait(delay)
            except Exception as exc:
                log.warning("ROUND5: falha na comunicação serial: %s", exc)
                self._disconnect(f"Falha na comunicação com o LCD: {exc}")
                next_scan = time.monotonic() + self._scan_interval


__all__ = [
    "CMD_GET_DEVICE_INFO", "CMD_REALTIME_DISPLAY", "CMD_SET_BRIGHTNESS",
    "Round5Service", "Round5SerialTransport", "Round5Status", "SerialCandidate",
    "SUPPORTED_MODEL", "USB_PIDS", "USB_VID", "build_packet", "candidate_matches",
    "DEFAULT_RENDER_MODE", "RENDER_MODES", "device_profile", "encode_live_frame",
    "enumerate_serial_ports", "is_supported_device", "normalize_hardware_angle",
    "normalize_render_mode", "parse_device_info_response", "parse_packet",
    "region_value", "resolve_display_rotation", "serial_frame_interval",
]
