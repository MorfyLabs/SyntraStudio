"""Detecção, telemetria e comunicação serial com o display SuperFrame Isengard.

O transporte usa o CH340 (VID:PID 1A86:7523). O enquadramento serial foi
implementado a partir do protocolo público do projeto super-monitor-ch340,
testado pelo autor em um Isengard Smart 240 mm. O Isengard Smart 360 mm ainda
precisa de validação física do ACK e dos valores apresentados.
"""
from __future__ import annotations

import logging
import math
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace

from .fans import FanService, Snapshot, component_display_name, rpm_sensor_name

log = logging.getLogger(__name__)

USB_VID = 0x1A86
USB_PID = 0x7523
DISPLAY_NAME = "SuperFrame Isengard"

# Protocolo serial comunitário: CH340, 115200 8N1.
SERIAL_BAUDRATE = 115200
SERIAL_TIMEOUT = 0.15
SERIAL_WRITE_TIMEOUT = 1.0
SERIAL_RESPONSE_SIZE = 16
SERIAL_RESPONSE_DELAY = 0.1

CMD_STATUS = 0x01
REG_TEMPERATURE = 0x01
CMD_KEEPALIVE = bytes((0x02, 0x01, 0x00))
ACK_WRITE = 0x21
KEEPALIVE_INTERVAL = 69.0
# o keepalive público é "tela ligada" (02 01 00); a mesma referência define 02 00 01 como desligar, sem usar: não
# verificado no display
CMD_SCREEN_ON = CMD_KEEPALIVE
CMD_SCREEN_OFF = bytes((0x02, 0x00, 0x01))
SCREEN_ACTIONS = ("on", "off", "pulse", "usb")

HOLD_SECONDS = 120.0      # leitura que some por um instante: repete o último valor por até este tempo
MAX_MISSED_ACKS = 5       # a tela respondia e parou: reabre a porta e manda ligar de novo
DEFAULT_DISPLAY_REFRESH_INTERVAL = 1.0
MIN_DISPLAY_REFRESH_INTERVAL = 0.5
MAX_DISPLAY_REFRESH_INTERVAL = 10.0


class ProtocolNotVerifiedError(RuntimeError):
    """Mantido para compatibilidade com chamadas antigas; não bloqueia o protocolo experimental."""


def normalize_display_refresh_interval(value) -> float:
    """Limita o intervalo configurável entre 0,5 e 10 segundos."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        seconds = DEFAULT_DISPLAY_REFRESH_INTERVAL
    if not math.isfinite(seconds):
        seconds = DEFAULT_DISPLAY_REFRESH_INTERVAL
    return round(min(MAX_DISPLAY_REFRESH_INTERVAL, max(MIN_DISPLAY_REFRESH_INTERVAL, seconds)), 1)


def serial_access_denied(exc: BaseException) -> bool:
    """Reconhece a porta CH340 ocupada/negada, inclusive quando o pyserial a encapsula."""
    detail = str(exc).casefold()
    return (
        isinstance(exc, PermissionError)
        or "permissionerror" in detail
        or "acesso negado" in detail
        or "winerror 5" in detail
    )


def serial_retry_delay(exc: BaseException, previous_delay: float = 0.0) -> float:
    """Evita tentar abrir COM3 a cada 100 ms quando outro processo mantém a porta ocupada."""
    if serial_access_denied(exc):
        try:
            previous = max(0.0, float(previous_delay))
        except (TypeError, ValueError):
            previous = 0.0
        return min(30.0, max(5.0, previous * 2.0))
    return 2.0


def encode_status_packet(temperature: float, pump_rpm: float, fan_rpm: float) -> bytes:
    """Monta [01 01][temperatura x10 BE][bomba BE][fans BE], sem checksum."""
    values = (float(temperature), float(pump_rpm), float(fan_rpm))
    if not all(math.isfinite(value) for value in values):
        raise ValueError("As três leituras do Isengard precisam ser números finitos.")

    temp = int(round(min(99.9, max(0.0, values[0])) * 10))
    pump = int(round(min(9999.0, max(0.0, values[1]))))
    fan = int(round(min(9999.0, max(0.0, values[2]))))

    return bytes((
        CMD_STATUS,
        REG_TEMPERATURE,
        (temp >> 8) & 0xFF,
        temp & 0xFF,
        (pump >> 8) & 0xFF,
        pump & 0xFF,
        (fan >> 8) & 0xFF,
        fan & 0xFF,
    ))


def restart_usb_adapter() -> bool:
    """Desativa e reativa o CH340 no Windows (o Syntra roda como administrador). Não corta a energia da telinha."""
    if sys.platform != "win32":
        return False
    script = ("$d = @(Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\\VID_1A86&PID_7523*' }); "
              "if (-not $d) { exit 2 }; $code = 0; foreach ($x in $d) { try { "
              "Disable-PnpDevice -InstanceId $x.InstanceId -Confirm:$false -ErrorAction Stop; Start-Sleep -Seconds 3 "
              "} catch { Write-Output $_.Exception.Message; $code = 1 } finally { "
              "Enable-PnpDevice -InstanceId $x.InstanceId -Confirm:$false -ErrorAction SilentlyContinue } }; "
              "if ($code -ne 0) { foreach ($x in $d) { pnputil /restart-device $x.InstanceId; $code = $LASTEXITCODE } }; "
              "exit $code")
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                              timeout=40, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        log.warning("Isengard: reinício do USB não terminou em 40 s")
        return False
    log.info("Isengard: reinício do USB terminou com código %s: %s", done.returncode,
             (done.stdout or b"").decode("utf-8", "replace").strip()[:300])
    return done.returncode == 0


class IsengardSerialTransport:
    """Transporte serial isolado. Não toca em PWM, RGB, iCUE ou OpenRGB."""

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
                raise OSError(f"A porta {port} não ficou aberta.")

    def exchange(self, packet: bytes) -> bytes:
        with self._lock:
            if not self.is_open:
                raise OSError("A porta serial do Isengard está fechada.")
            try:
                self._serial.reset_input_buffer()
                self._serial.write(packet)
                self._serial.flush()
                time.sleep(SERIAL_RESPONSE_DELAY)
                return bytes(self._serial.read(SERIAL_RESPONSE_SIZE))
            except Exception:
                self.close()
                raise

    def close(self) -> None:
        with self._lock:
            serial_port, self._serial = self._serial, None
            self._port = ""
            if serial_port is not None:
                try:
                    if getattr(serial_port, "is_open", False):
                        serial_port.close()
                except Exception:
                    log.debug("Falha ao fechar a porta serial do Isengard.", exc_info=True)


@dataclass(frozen=True)
class PortCandidate:
    device: str
    name: str
    vid: int | None
    pid: int | None
    hwid: str = ""


@dataclass(frozen=True)
class IsengardStatus:
    detected: bool = False
    port: str = ""
    port_name: str = ""
    candidates: tuple[PortCandidate, ...] = ()
    error: str = ""
    protocol_ready: bool = True
    transmission_state: str = "Aguardando adaptador CH340."


def enumerate_serial_ports() -> list[PortCandidate]:
    """Lista portas seriais USB no Windows sem abrir nenhuma delas."""
    if sys.platform != "win32":
        return []
    from serial.tools import list_ports

    return [
        PortCandidate(
            device=str(port.device),
            name=str(port.description or port.device),
            vid=port.vid,
            pid=port.pid,
            hwid=str(port.hwid or ""),
        )
        for port in list_ports.comports()
    ]


def temperature_options(snapshot: Snapshot, fan_config: dict | None = None) -> list[tuple[str, str]]:
    """Retorna exclusivamente temperaturas, aplicando apelidos globais de componentes."""
    cfg = fan_config or {}
    return [
        (sensor.id, f"{sensor.name} · {component_display_name(cfg, sensor.hardware)}")
        for sensor in snapshot.temps
    ]


def _all_rpm_options(snapshot: Snapshot, fan_config: dict | None = None) -> list[tuple[str, str]]:
    """Inventário completo de RPM. O usuário decide qual leitura é bomba ou fan."""
    cfg = fan_config or {}
    options = [
        (
            sensor.id,
            f"{rpm_sensor_name(cfg, sensor.id, sensor.name)} · "
            f"{component_display_name(cfg, sensor.hardware)}",
        )
        for sensor in snapshot.rpm_sensors
    ]
    return sorted(options, key=lambda item: item[1].casefold())


def pump_rpm_options(snapshot: Snapshot, fan_config: dict | None = None) -> list[tuple[str, str]]:
    """Todas as leituras RPM: algumas bombas são reportadas pelo LHM como SensorType.Fan."""
    return _all_rpm_options(snapshot, fan_config)


def fan_rpm_options(snapshot: Snapshot, fan_config: dict | None = None) -> list[tuple[str, str]]:
    """Todas as leituras RPM; a atribuição a fan é feita pelo usuário, não pelo nome do LHM."""
    return _all_rpm_options(snapshot, fan_config)


def selected_values(snapshot: Snapshot, settings: dict) -> dict[str, float | None]:
    """Resolve as três fontes salvas sem misturar unidades ou categorias."""
    temp_id = str(settings.get("temperature_sensor") or "")
    pump_id = str(settings.get("pump_rpm_sensor") or "")
    fan_id = str(settings.get("fan_rpm_sensor") or "")

    temps = {sensor.id: sensor.value for sensor in snapshot.temps}
    rpms = {sensor.id: sensor.rpm for sensor in snapshot.rpm_sensors}
    valid_rpm_ids = set(rpms)
    return {
        "temperature": temps.get(temp_id),
        "pump_rpm": rpms.get(pump_id) if pump_id in valid_rpm_ids else None,
        "fan_rpm": rpms.get(fan_id) if fan_id in valid_rpm_ids else None,
    }


class IsengardService:
    """Detecta o CH340, seleciona sensores e atualiza o display numa thread dedicada."""

    def __init__(
        self,
        fan_service: FanService,
        config,
        port_provider=None,
        interval: float = 2.0,
        serial_factory=None,
        usb_restart=None,
    ) -> None:
        self.fan_service = fan_service
        self.config = config
        self._port_provider = port_provider or enumerate_serial_ports
        self.interval = max(0.5, float(interval))
        self._lock = threading.Lock()
        self._display_schedule_lock = threading.Lock()
        self._last_display_update: float | None = None
        self._status = IsengardStatus()
        self._transport = IsengardSerialTransport(serial_factory=serial_factory)
        self._stop = threading.Event()
        self._command = ""
        self._held: dict[str, tuple[float, float]] = {}
        self._acked, self._missed = False, 0
        self._unanswered = 0
        self._lost: set[str] = set()
        self._keepalive_ack: bool | None = None
        self._usb_restart = usb_restart or restart_usb_adapter
        self._thread: threading.Thread | None = None
        self._tx_thread: threading.Thread | None = None

    @staticmethod
    def _normalize_port(port) -> PortCandidate:
        if isinstance(port, PortCandidate):
            return port
        return PortCandidate(
            device=str(getattr(port, "device", "")),
            name=str(getattr(port, "name", None) or getattr(port, "description", None) or
                     getattr(port, "device", "Porta serial")),
            vid=getattr(port, "vid", None),
            pid=getattr(port, "pid", None),
            hwid=str(getattr(port, "hwid", "") or ""),
        )

    def status(self) -> IsengardStatus:
        with self._lock:
            return self._status

    def _set_transmission_state(self, message: str) -> None:
        with self._lock:
            if self._status.transmission_state != message:
                self._status = replace(self._status, transmission_state=message)

    def transmission_enabled(self) -> bool:
        settings = getattr(self.config, "isengard", {}) or {}
        return bool(settings.get("transmission_enabled", True))

    def set_transmission_enabled(self, enabled: bool) -> None:
        settings = getattr(self.config, "isengard", None)
        if not isinstance(settings, dict):
            settings = {}
            setattr(self.config, "isengard", settings)
        settings["transmission_enabled"] = bool(enabled)
        if not enabled:
            self._transport.close()
            self._set_transmission_state("Transmissão pausada pelo usuário.")
        with self._display_schedule_lock:
            self._last_display_update = None

    def screen_on(self) -> bool:
        return bool((getattr(self.config, "isengard", {}) or {}).get("screen_on", True))

    def request(self, action: str) -> None:
        """Pede ligar, desligar, acordar ou reiniciar o USB; quem fala com a porta é a thread de envio."""
        if action not in SCREEN_ACTIONS:
            raise ValueError(f"ação desconhecida: {action}")
        settings = getattr(self.config, "isengard", None)
        if not isinstance(settings, dict):
            settings = {}
            setattr(self.config, "isengard", settings)
        settings["screen_on"] = action != "off"
        self._command = action

    def run_command(self, port: str) -> None:
        """Executa o pedido pendente (chamado pela thread de envio)."""
        action, self._command = self._command, ""
        if not action:
            return
        if action == "usb":
            self._transport.close()
            self._set_transmission_state("Reiniciando o USB da tela…")
            if not self._usb_restart():
                raise OSError("O Windows não reiniciou o USB da tela.")
            self._stop.wait(3.0)
        else:
            self._transport.open(port)
            if action == "off":
                self._transport.exchange(CMD_SCREEN_OFF)
            else:
                if action == "pulse":   # desliga, fecha a porta, reabre e liga
                    self._transport.exchange(CMD_SCREEN_OFF)
                    self._stop.wait(1.0)
                    self._transport.close()
                    self._stop.wait(0.5)
                    self._transport.open(port)
                self._transport.exchange(CMD_SCREEN_ON)
        with self._display_schedule_lock:
            self._last_display_update = None

    def hold_values(self, values: dict, now: float | None = None) -> dict:
        """Uma leitura que falha por um instante não pode deixar a tela sem dados: repete o último valor recente."""
        current = time.monotonic() if now is None else float(now)
        out = {}
        gone = {key for key, value in values.items() if value is None}
        if gone != self._lost:      # só na virada: serve para achar no registro o momento em que a tela apagou
            log.info("Isengard: leituras sem valor agora: %s", ", ".join(sorted(gone)) or "nenhuma")
            self._lost = gone
        for key, value in values.items():
            if value is not None:
                self._held[key] = (value, current)
            elif key in self._held and current - self._held[key][1] <= HOLD_SECONDS:
                value = self._held[key][0]
            out[key] = value
        return out

    def note_ack(self, ack: bool) -> None:
        """Se a tela respondia e parou de responder, fecha a porta; o ciclo reabre e manda ligar."""
        if ack:
            if self._missed or not self._acked:
                log.info("Isengard: a tela respondeu")
            self._acked, self._missed, self._unanswered = True, 0, 0
            return
        if not self._acked:
            self._unanswered += 1
            if self._unanswered == MAX_MISSED_ACKS:
                log.warning("Isengard: %s envios e a tela nunca respondeu", self._unanswered)
            return
        self._missed += 1
        if self._missed >= MAX_MISSED_ACKS:
            log.warning("Isengard: %s envios sem resposta; reabrindo a porta", self._missed)
            self._acked, self._missed = False, 0
            self._transport.close()

    def display_refresh_interval(self) -> float:
        settings = getattr(self.config, "isengard", {}) or {}
        return normalize_display_refresh_interval(settings.get(
            "display_refresh_interval", DEFAULT_DISPLAY_REFRESH_INTERVAL
        ))

    def set_display_refresh_interval(self, seconds: float) -> float:
        """Persiste o intervalo e libera a próxima atualização para ocorrer imediatamente."""
        value = normalize_display_refresh_interval(seconds)
        settings = getattr(self.config, "isengard", None)
        if not isinstance(settings, dict):
            settings = {}
            setattr(self.config, "isengard", settings)
        settings["display_refresh_interval"] = value
        with self._display_schedule_lock:
            self._last_display_update = None
        return value

    def display_update_due(self, now: float | None = None) -> bool:
        """Rate-limit central para o ciclo de transmissão."""
        current = time.monotonic() if now is None else float(now)
        if not math.isfinite(current):
            raise ValueError("o relógio da atualização precisa ser um número finito")
        interval = self.display_refresh_interval()
        with self._display_schedule_lock:
            if (self._last_display_update is None or current < self._last_display_update or
                    current - self._last_display_update >= interval):
                self._last_display_update = current
                return True
            return False

    def update_display_if_due(self, values: dict, now: float | None = None) -> bool:
        """Executa uma escrita respeitando o intervalo configurado."""
        if not self.display_update_due(now):
            return False
        self.write_display_update(values)
        return True

    def scan(self) -> IsengardStatus:
        """Atualiza a identificação por VID/PID."""
        try:
            ports = [self._normalize_port(p) for p in self._port_provider()]
            candidates = tuple(sorted(
                (p for p in ports if p.vid == USB_VID and p.pid == USB_PID),
                key=lambda p: p.device.casefold(),
            ))
            saved_port = str((getattr(self.config, "isengard", {}) or {}).get("port") or "")
            chosen = next((p for p in candidates if p.device == saved_port), None)
            if chosen is None and candidates:
                chosen = candidates[0]
            with self._lock:
                previous = self._status
                state = previous.transmission_state
                if not candidates and self._transport.is_open:
                    self._transport.close()
                    state = "Adaptador desconectado."
                self._status = IsengardStatus(
                    detected=chosen is not None,
                    port=chosen.device if chosen else "",
                    port_name=chosen.name if chosen else "",
                    candidates=candidates,
                    transmission_state=state if chosen else "Aguardando adaptador CH340.",
                )
                status = self._status
            if (previous.detected, previous.port) != (status.detected, status.port):
                if status.detected:
                    log.info("Isengard: CH340 detectado em %s (%s)", status.port, status.port_name)
                else:
                    log.info("Isengard: CH340 não encontrado")
            return status
        except Exception as exc:
            log.warning("Isengard: falha ao procurar CH340: %s", exc)
            with self._lock:
                self._status = replace(self._status, error=str(exc))
                return self._status

    def select_port(self, device: str) -> None:
        """Persiste a porta escolhida quando houver mais de um CH340 conectado."""
        status = self.status()
        if device and device not in {p.device for p in status.candidates}:
            raise ValueError("a porta selecionada não corresponde a um CH340 detectado")
        self.config.isengard["port"] = device
        self._transport.close()
        self.scan()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.scan()
        self._thread = threading.Thread(target=self._run, name="syntra-isengard-detect", daemon=True)
        self._tx_thread = threading.Thread(target=self._transmit_loop, name="syntra-isengard-display", daemon=True)
        self._thread.start()
        self._tx_thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in (self._thread, self._tx_thread):
            if thread and thread.is_alive():
                thread.join(timeout=3.0)
        self._transport.close()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.scan()

    def _transmit_loop(self) -> None:
        last_keepalive = time.monotonic()
        retry_delay = 0.0
        logged_failure = ""     # a mesma falha se repete a cada 2 s: só vai uma vez para o registro
        while not self._stop.is_set():
            status = self.status()
            if not status.detected or not status.port:
                self._transport.close()
                self._set_transmission_state("Aguardando adaptador CH340.")
                self._stop.wait(0.25)
                continue

            try:
                self.run_command(status.port)
                if not self.transmission_enabled() or not self.screen_on():
                    self._transport.close()
                    self._set_transmission_state("Tela desligada." if not self.screen_on()
                                                 else "Transmissão pausada pelo usuário.")
                    self._stop.wait(0.25)
                    continue
                if not self._transport.is_open:
                    # liga a tela assim que a porta abre, sem esperar os sensores (a CPU pode levar 30 s)
                    self._transport.open(status.port)
                    log.info("Isengard: porta %s aberta", status.port)
                    logged_failure = ""
                    self._transport.exchange(CMD_SCREEN_ON)
                    last_keepalive = time.monotonic()
                values = self.hold_values(selected_values(self.snapshot(), getattr(self.config, "isengard", {}) or {}))
                all_values_ready = all(values[key] is not None for key in ("temperature", "pump_rpm", "fan_rpm"))
                if all_values_ready and self.display_update_due():
                    ack = self.write_display_update(values)
                    retry_delay = 0.0
                    self._set_transmission_state(
                        f"Dados enviados para {status.port} · " +
                        ("ACK recebido." if ack else "sem ACK (bytes enviados).")
                    )
                    self.note_ack(ack)
                elif not all_values_ready:
                    retry_delay = 0.0
                    self._set_transmission_state(
                        "Aguardando seleção/leitura dos três sensores: temperatura, bomba e fans."
                    )

                # Keepalive continua mesmo quando uma leitura selecionada fica temporariamente indisponível.
                if self._transport.is_open and time.monotonic() - last_keepalive >= KEEPALIVE_INTERVAL:
                    response = self._transport.exchange(CMD_KEEPALIVE)
                    if (ACK_WRITE in response) != self._keepalive_ack:
                        self._keepalive_ack = ACK_WRITE in response
                        log.info("Isengard: keepalive %s", "com resposta" if self._keepalive_ack else "sem resposta")
                    self._set_transmission_state(
                        "Display conectado · keepalive " +
                        ("com ACK." if ACK_WRITE in response else "enviado sem ACK.")
                    )
                    last_keepalive = time.monotonic()
            except Exception as exc:
                self._transport.close()
                retry_delay = serial_retry_delay(exc, retry_delay)
                if serial_access_denied(exc):
                    message = (
                        f"Acesso negado à {status.port}. Feche outro aplicativo que esteja usando essa porta "
                        f"serial. Nova tentativa em {retry_delay:.0f} s."
                    )
                else:
                    message = f"Falha em {status.port}: {exc}. Nova tentativa em {retry_delay:.0f} s."
                if message != logged_failure:
                    logged_failure = message
                    log.warning("Isengard: %s", message)
                self._set_transmission_state(message)
                if self._stop.wait(retry_delay):
                    break
                continue
            self._stop.wait(0.1)

    def snapshot(self) -> Snapshot:
        return self.fan_service.snapshot()

    def write_display_update(self, values: dict) -> bool:
        """Envia os três indicadores pelo CH340 e informa se recebeu ACK 0x21."""
        required = ("temperature", "pump_rpm", "fan_rpm")
        if any(values.get(key) is None for key in required):
            raise ValueError("Selecione e aguarde leitura válida dos três sensores do display.")
        status = self.status()
        if not status.detected or not status.port:
            raise OSError("Adaptador CH340 do Isengard não detectado.")
        packet = encode_status_packet(values["temperature"], values["pump_rpm"], values["fan_rpm"])
        self._transport.open(status.port)
        response = self._transport.exchange(packet)
        return ACK_WRITE in response

    def send_keepalive(self) -> bool:
        """Envia o comando keepalive para manter o display acordado."""
        status = self.status()
        if not status.detected or not status.port:
            raise OSError("Adaptador CH340 do Isengard não detectado.")
        self._transport.open(status.port)
        response = self._transport.exchange(CMD_KEEPALIVE)
        return ACK_WRITE in response
