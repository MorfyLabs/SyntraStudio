"""Leitura de RPM/temperaturas e controle de fans (placa-mãe e placa de vídeo).

Usa a LibreHardwareMonitorLib (.NET, via pythonnet), que fala com o chip de
monitoramento da placa-mãe pelo driver PawnIO. As fans da placa-mãe só
aparecem com o app rodando como administrador; as da GPU, sempre.

Segurança (o controle é desligado por padrão, cada fan começa em "auto"):
  * mínimo por fan (bomba 50%, fan da CPU 30% por padrão);
  * qualquer temperatura usada acima do limite, ou sensor sem leitura,
    leva todas as fans controladas a 100%;
  * ao encerrar (ou se o laço falhar), as fans voltam ao controle da placa/GPU.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

MODES = ("auto", "fixed", "curve")
DEFAULT_CURVE = [(30, 30), (50, 45), (65, 65), (80, 100)]
# Curvas prontas (temperatura °C -> %). Os mínimos de segurança continuam valendo por cima.
PRESETS = {
    "silent": [(30, 20), (50, 30), (65, 45), (80, 75), (90, 100)],
    "balanced": [(30, 30), (50, 45), (65, 65), (80, 100)],
    "performance": [(30, 45), (50, 65), (65, 85), (75, 100)],
    "max": [(30, 100), (80, 100)],
}
PRESET_NAMES = [("silent", "Silenciosa"), ("balanced", "Equilibrada"), ("performance", "Desempenho"),
                ("max", "Máxima"), ("custom", "Personalizada")]
DEFAULT_FAILSAFE = 85.0
MAX_STEP_DOWN = 4.0  # %/s ao descer (subir é imediato): evita sobe-e-desce
MAX_READ_MISSES = 5  # leituras seguidas com erro antes de devolver as fans para a placa


# ============================================================== dados
@dataclass
class Temp:
    id: str
    name: str
    hardware: str
    value: float | None


@dataclass
class FanChannel:
    id: str             # id do controle (ex.: /lpc/nct6687d/0/control/1)
    name: str
    hardware: str
    rpm: float | None
    percent: float | None
    min_pct: float
    max_pct: float


@dataclass
class RpmSensor:
    """Leitura de RPM, sem pressupor que exista um canal de controle gravável."""
    id: str
    name: str
    hardware: str
    rpm: float | None


@dataclass
class Metric:
    """Leitura genérica (uso, clock, memória, potência...) para o overlay."""
    name: str
    hardware: str
    hw_type: str   # Cpu, GpuNvidia, GpuAmd, GpuIntel, Memory...
    kind: str      # Load, Clock, Temperature, Data, SmallData, Power
    value: float | None


@dataclass
class Snapshot:
    available: bool = False
    error: str = ""
    admin: bool = False
    fans: list[FanChannel] = field(default_factory=list)
    temps: list[Temp] = field(default_factory=list)
    failsafe: bool = False
    targets: dict[str, float] = field(default_factory=dict)
    # Todos os sensores de rotação, inclusive os somente-leitura.
    rpm_sensors: list[RpmSensor] = field(default_factory=list)
    metrics: list[Metric] = field(default_factory=list)


# ===================================================== lógica (testável)
def default_floor(name: str) -> float:
    n = name.lower()
    if "pump" in n or "bomba" in n:
        return 50.0
    if "cpu" in n:
        return 30.0
    return 0.0


def fan_settings(cfg: dict, control: FanChannel) -> dict:
    """Configuração de uma fan, com padrões seguros (modo automático)."""
    c = dict((cfg.get("controls") or {}).get(control.id) or {})
    c.setdefault("mode", "auto")
    if c["mode"] not in MODES:
        c["mode"] = "auto"
    c.setdefault("fixed", 50.0)
    c.setdefault("curve", [list(p) for p in DEFAULT_CURVE])
    c.setdefault("preset", "balanced" if c["curve"] == [list(p) for p in DEFAULT_CURVE] else "custom")
    c.setdefault("source", "")
    c.setdefault("floor", default_floor(control.name))
    c.setdefault("name", "")
    return c


def visible_fan_channels(fans: list[FanChannel], cfg: dict, show_stopped: bool = False) -> list[FanChannel]:
    """Mantém canais com RPM desconhecido; oculta apenas saídas que reportam zero."""
    visible = []
    for fan in fans:
        if show_stopped or "gpu" in fan.id.lower():
            visible.append(fan)
            continue
        if fan.rpm is None or fan.rpm > 0 or fan_settings(cfg, fan)["mode"] != "auto":
            visible.append(fan)
    return visible


def rpm_control_identifier(sensor_id: str) -> str:
    """Converte o ID de leitura /fan/ para o ID de controle /control/ correspondente."""
    sid = str(sensor_id)
    if sid.endswith("#rpm"):
        sid = sid[:-4]
    return sid.replace("/fan/", "/control/")


def rpm_sensor_name(cfg: dict, sensor_id: str, default: str) -> str:
    """Nome personalizado do RPM, compartilhado entre cards, sensores e Isengard."""
    controls = cfg.get("controls") or {}
    candidates = (str(sensor_id), rpm_control_identifier(sensor_id))
    for control_id in candidates:
        settings = controls.get(control_id) or {}
        custom = str(settings.get("name") or "").strip()
        if custom:
            return custom
    return default


def component_display_name(cfg: dict, hardware: str) -> str:
    """Apelido global do componente de hardware, independente da página."""
    raw = str(hardware or "Outros")
    custom = str((cfg.get("components") or {}).get(raw) or "").strip()
    return custom or raw


def curve_value(points: list, temp: float) -> float:
    """Interpola a curva (temperatura -> %). Fora da faixa usa o ponto mais próximo."""
    pts = sorted((float(t), float(p)) for t, p in points)
    if not pts:
        return 100.0
    if temp <= pts[0][0]:
        return pts[0][1]
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        if temp <= t1:
            return p0 + (p1 - p0) * (temp - t0) / max(1e-6, t1 - t0)
    return pts[-1][1]


def compute_targets(cfg: dict, fans: list[FanChannel], temps: list[Temp],
                    previous: dict[str, float], dt: float = 1.0) -> tuple[dict[str, float | None], bool]:
    """% desejado por controle (None = devolver ao automático) e se o modo de segurança está ativo."""
    by_id = {t.id: t.value for t in temps}
    limit = float(cfg.get("failsafe_temp", DEFAULT_FAILSAFE))
    settings = {f.id: fan_settings(cfg, f) for f in fans}
    controlled = [f for f in fans if settings[f.id]["mode"] != "auto"]
    failsafe = False
    for f in controlled:
        s = settings[f.id]
        if s["mode"] == "curve":
            v = by_id.get(s["source"])
            if v is None or v <= 0:  # sensor sumiu ou não lê: não arrisca
                failsafe = True
            elif v >= limit:
                failsafe = True
    out: dict[str, float | None] = {}
    for f in fans:
        s = settings[f.id]
        if s["mode"] == "auto":
            out[f.id] = None
            continue
        if failsafe:
            target = 100.0
        elif s["mode"] == "fixed":
            target = float(s["fixed"])
        else:
            target = curve_value(s["curve"], float(by_id[s["source"]]))
        target = max(target, float(s["floor"]), f.min_pct)
        target = min(target, f.max_pct, 100.0)
        prev = previous.get(f.id)
        if prev is not None and target < prev and not failsafe:
            target = max(target, prev - MAX_STEP_DOWN * dt)  # desce devagar
        out[f.id] = round(target, 1)
    return out, failsafe


# ============================================================ biblioteca
def find_library() -> Path | None:
    candidates = []
    if os.environ.get("SYNTRA_LHM_DIR"):
        candidates.append(Path(os.environ["SYNTRA_LHM_DIR"]))
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates += [base / "lhm", Path(sys.executable).parent / "lhm"]
    root = Path(__file__).resolve().parent.parent
    candidates.append(root / "native" / "third_party" / "lhm")
    return next((c for c in candidates if (c / "LibreHardwareMonitorLib.dll").is_file()), None)


def _enable_sensor_groups(computer) -> None:
    """Habilita também o grupo DIMM (temperaturas via SPD) e o de armazenamento (temperatura de SSD/NVMe/HD)."""
    computer.IsMotherboardEnabled = True
    computer.IsGpuEnabled = True
    computer.IsCpuEnabled = True
    computer.IsMemoryEnabled = True
    computer.IsStorageEnabled = True


class LhmBackend:
    """Acesso à LibreHardwareMonitorLib. Só é usado na thread do serviço."""

    def __init__(self, lib_dir: Path) -> None:
        if str(lib_dir) not in sys.path:
            sys.path.append(str(lib_dir))
        from pythonnet import load

        try:
            load("netfx")
        except RuntimeError:
            pass  # já carregado
        import clr  # noqa: F401  (registra os assemblies .NET)

        clr.AddReference(str(lib_dir / "LibreHardwareMonitorLib.dll"))
        from LibreHardwareMonitor.Hardware import Computer, SensorType

        self.SensorType = SensorType
        self.computer = Computer()
        _enable_sensor_groups(self.computer)
        self.computer.Open()
        self.metrics: list[Metric] = []
        self._controls = {}
        self.rpm_sensors: list[RpmSensor] = []
        self.slow_gpu = False   # ninguém olhando: a placa de vídeo é lida volta sim, volta não
        self._skip_gpu = False
        self.gpu_every = 1      # a placa de vídeo só é lida a cada N leituras (ninguém precisa do valor novo)
        self.other_every = 1    # idem para CPU, placa-mãe, memória e discos
        self._n = 0
        self._slow_logged: dict[str, float] = {}

    @staticmethod
    def _items(coll) -> list:
        """Lista de uma coleção .NET; às vezes o pythonnet devolve a propriedade em vez da lista."""
        try:
            return list(coll)
        except TypeError:
            try:
                return [coll[i] for i in range(int(coll.Count))]
            except Exception:
                return []

    def _all(self):
        stack = self._items(self.computer.Hardware)
        while stack:
            hw = stack.pop(0)
            # ler a placa de vídeo é quase todo o custo; sem atualizar, ela mantém a última leitura
            is_gpu = str(hw.HardwareType).startswith("Gpu")
            due = self._n % max(1, self.gpu_every if is_gpu else self.other_every) == 0
            if due and not (self.slow_gpu and self._skip_gpu and is_gpu):
                t0 = time.monotonic()
                hw.Update()
                self._note_slow(hw, time.monotonic() - t0)
            yield hw
            stack[0:0] = self._items(hw.SubHardware)

    def _note_slow(self, hw, seconds: float) -> None:
        """Leitura que passa de 1 s vira uma linha no registro (no máximo uma a cada 5 min por componente).

        Quem costuma atrasar é o acesso ao barramento da placa (SMBus/PCI) disputado com outro programa,
        como o Synapse, o iCUE ou uma segunda cópia do LibreHardwareMonitor.
        """
        if seconds < 1.0:
            return
        name = str(hw.Name)
        now = time.monotonic()
        if now - self._slow_logged.get(name, -1e9) > 300:
            self._slow_logged[name] = now
            log.warning("leitura lenta de %s (%s): %.1f s", name, str(hw.HardwareType), seconds)

    def read(self) -> tuple[list[FanChannel], list[Temp]]:
        st = self.SensorType
        fans, temps, rpm = [], [], {}
        rpm_sensors: list[RpmSensor] = []
        controls = []
        metrics = []
        kinds = {st.Load: "Load", st.Clock: "Clock", st.Temperature: "Temperature", st.Data: "Data",
                 st.SmallData: "SmallData", st.Power: "Power", st.Control: "Control"}
        for hw in self._all():
            for s in hw.Sensors:
                sid = str(s.Identifier)
                val = None if s.Value is None else float(s.Value)
                kind = kinds.get(s.SensorType)
                if kind is not None:
                    metrics.append(Metric(str(s.Name), str(hw.Name), str(hw.HardwareType), kind, val))
                if s.SensorType == st.Temperature:
                    temps.append(Temp(sid, str(s.Name), str(hw.Name), val))
                elif s.SensorType == st.Fan:
                    rpm[sid] = val
                    rpm_sensors.append(RpmSensor(sid, str(s.Name), str(hw.Name), val))
                elif s.SensorType == st.Control and s.Control is not None:
                    controls.append((s, hw, val))
        self._controls = {}
        for s, hw, val in controls:
            sid = str(s.Identifier)
            self._controls[sid] = s.Control
            fans.append(FanChannel(sid, str(s.Name), str(hw.Name), rpm.get(sid.replace("/control/", "/fan/")), val,
                                   float(s.Control.MinSoftwareValue), float(s.Control.MaxSoftwareValue)))
        self.rpm_sensors = rpm_sensors
        self.metrics = metrics
        self._skip_gpu = not self._skip_gpu  # a primeira leitura sempre inclui a placa de vídeo
        self._n += 1
        return fans, temps

    def set_percent(self, control_id: str, value: float) -> None:
        self._controls[control_id].SetSoftware(float(value))

    def set_default(self, control_id: str) -> None:
        c = self._controls.get(control_id)
        if c is not None:
            c.SetDefault()

    def close(self) -> None:
        self.computer.Close()


class RemoteLhmBackend:
    """Mesma interface do ``LhmBackend``, mas a biblioteca roda em outro processo (``fans_worker``).

    Assim uma leitura lenta do driver (segundos) não congela a interface do Syntra. Só é usado na thread do
    serviço de fans (uma chamada por vez).
    """

    START_TIMEOUT = 120.0
    READ_TIMEOUT = 90.0

    def __init__(self, command: list[str] | None = None) -> None:
        self.rpm_sensors: list[RpmSensor] = []
        self.metrics: list[Metric] = []
        self.slow_gpu = False
        self.gpu_every = 1
        self.other_every = 1
        self._command = command or self.default_command()
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.generation = 0  # sobe a cada processo novo: quem comanda as fans precisa mandar tudo de novo
        self._start()

    @staticmethod
    def default_command() -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--lhm-worker"]
        return [sys.executable, "-m", "syntra_studio.fans_worker"]

    def _start(self) -> None:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        self._proc = subprocess.Popen(self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1,
                                      creationflags=flags)
        self._lines = queue.Queue()
        threading.Thread(target=self._listen, args=(self._proc, self._lines), name="syntra-fans-leitura",
                         daemon=True).start()
        hello = self._reply(self.START_TIMEOUT)
        if not hello.get("ready"):
            self._kill()
            raise RuntimeError(hello.get("error") or "o processo dos sensores não iniciou")
        self.generation += 1

    @staticmethod
    def _listen(proc, lines: "queue.Queue[str]") -> None:
        """Uma thread por processo dos sensores (antes era criada uma a cada leitura)."""
        try:
            for line in iter(proc.stdout.readline, ""):
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put("")  # o processo terminou

    def _reply(self, timeout: float) -> dict:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            self._kill()
            raise TimeoutError(f"o processo dos sensores não respondeu em {timeout:.0f} s") from None
        if not line:
            self._kill()
            raise RuntimeError("o processo dos sensores terminou")
        return json.loads(line)

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _call(self, msg: dict, timeout: float | None = None) -> dict:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()  # caiu: sobe de novo
            try:
                self._proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
                self._proc.stdin.flush()
            except (OSError, ValueError):
                self._kill()
                raise RuntimeError("o processo dos sensores terminou")
            res = self._reply(timeout or self.READ_TIMEOUT)
        if "error" in res:
            raise RuntimeError(res["error"])
        return res

    def read(self) -> tuple[list[FanChannel], list[Temp]]:
        res = self._call({"op": "read", "slow_gpu": self.slow_gpu, "gpu_every": self.gpu_every,
                          "other_every": self.other_every})
        self.rpm_sensors = [RpmSensor(**x) for x in res.get("rpm", [])]
        self.metrics = [Metric(**x) for x in res.get("metrics", [])]
        return [FanChannel(**x) for x in res["fans"]], [Temp(**x) for x in res["temps"]]

    def set_percent(self, control_id: str, value: float) -> None:
        self._call({"op": "set", "id": control_id, "value": float(value)}, 15.0)

    def set_default(self, control_id: str) -> None:
        self._call({"op": "default", "id": control_id}, 15.0)

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            proc.stdin.write('{"op":"close"}\n')
            proc.stdin.flush()
            proc.wait(timeout=10)  # devolve as fans para a placa antes de sair
        except Exception:
            self._kill()
        self._proc = None


# ================================================================ serviço
class FanService:
    """Laço de 1 s numa thread própria: lê sensores, aplica curvas, devolve ao sair."""

    def __init__(self, config, backend_factory=None, interval: float = 1.0) -> None:
        self.config = config          # objeto Config (usa config.fans)
        self.interval = interval
        self.background = False  # janela escondida e overlay desligado (a interface é quem avisa)
        self.relaxed = False     # ninguém olha os sensores (nem janela nas telas deles, overlay, LCD ou display)
        self._factory = backend_factory
        self._lock = threading.Lock()
        self._snap = Snapshot()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._touched: set[str] = set()
        self._applied: dict[str, float] = {}
        self._identify: dict[str, float] = {}  # controle -> até quando fica em 100%
        self.recover_backoff = 5.0  # espera antes de recomeçar depois de várias leituras falhas (dobra até 5 min)
        self._backoff = self.recover_backoff
        self._resumed = threading.Event()
        self._rescan = threading.Event()
        self._last_good: dict[str, Temp] = {}   # fonte de curva -> última leitura válida
        self._missing: dict[str, int] = {}
        self._failsafe_cause: frozenset = frozenset()

    def cadence(self, fans: list[FanChannel]) -> tuple[int, int]:
        """A cada quantas leituras atualizar (placa de vídeo, o resto). Sem ninguém olhando, só o que as curvas das
        fans usam continua a cada segundo; o resto fica mais espaçado (e volta ao normal assim que alguém olha)."""
        if not (self.relaxed or self.background):
            return 1, 1
        cfg = self.config.fans or {}
        sources = []
        for f in fans:
            s = fan_settings(cfg, f)
            if s["mode"] == "curve":
                sources.append(str(s["source"]))
        gpu_needed = any(src.startswith("/gpu") for src in sources)
        return (1 if gpu_needed else 4), (1 if sources else 2)

    def identify(self, control_id: str, seconds: float = 5.0) -> None:
        """Acelera a fan a 100% por alguns segundos para achá-la no gabinete."""
        self._identify[control_id] = time.monotonic() + seconds

    def on_resume(self) -> None:
        """PC voltou da suspensão: a placa pode ter esquecido os valores (quem limpa é a thread das fans)."""
        self._resumed.set()

    def rescan(self) -> None:
        """Procura o hardware de novo: a leitura recomeça do zero (até lá, ``snapshot`` diz que ainda não leu)."""
        self._rescan.set()
        with self._lock:
            self._snap = Snapshot(admin=self._snap.admin)
        self.start()  # se nem tinha começado (a biblioteca falhou ao abrir), tenta de novo

    def _targets(self, cfg: dict, fans: list[FanChannel], temps: list[Temp], dt: float):
        """``compute_targets`` tolerando até 2 leituras seguidas sem o sensor (temperatura alta age na hora)."""
        limit = float(cfg.get("failsafe_temp", DEFAULT_FAILSAFE))
        sources = set()
        for f in fans:
            s = fan_settings(cfg, f)
            if s["mode"] == "curve":
                sources.add(s["source"])
        by_id = {t.id: t for t in temps}
        for src in sources:
            temp = by_id.get(src)
            if temp is not None and temp.value is not None and temp.value > 0:
                self._last_good[src], self._missing[src] = temp, 0
                continue
            self._missing[src] = self._missing.get(src, 0) + 1
            if self._missing[src] <= 2 and src in self._last_good:
                by_id[src] = self._last_good[src]
        targets, failsafe = compute_targets(cfg, fans, list(by_id.values()), self._applied, dt)
        causes = {}
        for src in sources:
            value = by_id[src].value if src in by_id else None
            if value is None or value <= 0:
                causes[(src, "sem leitura")] = value
            elif value >= limit:
                causes[(src, "temperatura alta")] = value
        if frozenset(causes) != self._failsafe_cause:  # anota ao entrar e quando a causa muda
            self._failsafe_cause = frozenset(causes)
            for (src, why), value in causes.items():
                log.warning("fans: modo de segurança (%s): sensor %s = %s (limite %g °C)", why, src, value, limit)
        return targets, failsafe

    def identifying(self, control_id: str) -> bool:
        return self._identify.get(control_id, 0) > time.monotonic()

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snap

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="syntra-fans", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _make_backend(self):
        if self._factory is not None:
            return self._factory()
        lib = find_library()
        if lib is None:
            raise RuntimeError("biblioteca de sensores não encontrada")
        if os.environ.get("SYNTRA_LHM_INPROC"):
            return LhmBackend(lib)  # no mesmo processo (só para depuração)
        try:
            return RemoteLhmBackend()
        except Exception as exc:  # o processo à parte não subiu: volta ao jeito antigo em vez de ficar sem sensores
            log.warning("sensores em processo separado falharam (%s); lendo no próprio processo", exc)
            return LhmBackend(lib)

    def _run(self) -> None:
        from . import elevation

        admin = elevation.is_admin()
        try:
            backend = self._make_backend()
        except Exception as exc:
            log.warning("fans indisponíveis: %s", exc)
            with self._lock:
                self._snap = Snapshot(available=False, error=str(exc), admin=admin)
            return
        self._rescan.clear()
        remote = isinstance(backend, RemoteLhmBackend)
        self._backoff = self.recover_backoff
        while True:
            try:
                self._control(backend, admin)
            except Exception as exc:
                log.exception("laço das fans falhou: %s", exc)
                with self._lock:
                    self._snap = Snapshot(False, f"falha na leitura: {exc}", admin)
            finally:
                self._release_fans(backend)
            asked = False  # a pessoa pediu para procurar de novo: o erro precisa aparecer na tela
            backend = None
            while backend is None:  # recomeça com espera crescente: as curvas não podem ficar paradas para sempre
                end = time.monotonic() + self._backoff
                while not self._rescan.is_set() and time.monotonic() < end:
                    if self._stop.wait(min(0.25, max(0.0, end - time.monotonic()))):
                        return
                if self._stop.is_set():
                    return
                if self._rescan.is_set():  # não espera o resto (a pausa chega a 5 minutos)
                    self._rescan.clear()
                    asked, self._backoff = True, self.recover_backoff
                self._backoff = min(self._backoff * 2, 300.0)
                try:
                    # o que rodava em processo separado não volta para dentro da interface
                    backend = RemoteLhmBackend() if remote else self._make_backend()
                except Exception as exc:
                    log.warning("fans: não recomeçou: %s", exc)
                    if asked:
                        with self._lock:
                            self._snap = Snapshot(False, str(exc), admin)  # não fica em "procurando" para sempre

    def _release_fans(self, backend) -> None:
        for cid in list(self._touched):  # nunca deixa uma fan presa num valor
            try:
                backend.set_default(cid)
                self._touched.discard(cid)
            except Exception:  # fica anotado: o próximo backend tenta de novo
                pass
        self._applied.clear()
        try:
            backend.close()
        except Exception:
            pass

    def _control(self, backend, admin: bool) -> None:
        last = time.monotonic()
        first = True
        misses = 0
        seen_generation = None
        prev_fans: list[FanChannel] = []
        self._last_good.clear()
        self._missing.clear()
        while not self._stop.is_set():
            now = time.monotonic()
            dt, last = now - last, now
            try:
                backend.gpu_every, backend.other_every = self.cadence(prev_fans)
                fans, temps = backend.read()
                rpm_sensors = list(getattr(backend, "rpm_sensors", ()) or ())
                known_rpm_ids = {sensor.id for sensor in rpm_sensors}
                # Algumas versões do LHM expõem RPM diretamente e outras também o associam
                # ao canal /control/. Une as fontes para não perder bomba/fan nem duplicar leituras.
                for fan in fans:
                    if fan.rpm is None:
                        continue
                    sensor_id = fan.id.replace("/control/", "/fan/")
                    if sensor_id not in known_rpm_ids:
                        rpm_sensors.append(RpmSensor(sensor_id, fan.name, fan.hardware, fan.rpm))
                        known_rpm_ids.add(sensor_id)
                misses = 0
            except Exception as exc:  # leitura falhou uma vez: tenta de novo em vez de derrubar o controle
                misses += 1
                log.warning("leitura das fans falhou (%d/%d): %s", misses, MAX_READ_MISSES, exc)
                if misses >= MAX_READ_MISSES:
                    raise
                self._stop.wait(self.interval)
                continue
            if self._rescan.is_set():
                return
            prev_fans = fans
            if first:
                first = False
                log.info("fans: %s (administrador: %s)", [f.name for f in fans] or "nenhuma", admin)
            cfg = self.config.fans or {}
            generation = getattr(backend, "generation", 0)
            if self._resumed.is_set():
                self._resumed.clear()
                self._applied.clear()
                self._last_good.clear()
            elif generation != seen_generation:  # o processo dos sensores reiniciou: manda tudo de novo
                self._applied.clear()
            seen_generation = generation
            targets, failsafe = self._targets(cfg, fans, temps, dt)
            for cid, until in list(self._identify.items()):
                if until > now:
                    targets[cid] = 100.0
                else:
                    self._identify.pop(cid, None)
            for f in fans:
                t = targets.get(f.id)
                try:
                    if t is None:
                        if f.id in self._touched:  # voltou para automático
                            backend.set_default(f.id)
                            self._touched.discard(f.id)
                            self._applied.pop(f.id, None)
                    elif self._applied.get(f.id) != t:
                        backend.set_percent(f.id, t)
                        self._touched.add(f.id)
                        self._applied[f.id] = t
                except Exception as exc:
                    log.warning("falha ao ajustar %s: %s", f.name, exc)
            with self._lock:
                self._snap = Snapshot(
                    available=True, admin=admin, fans=fans, temps=temps, failsafe=failsafe,
                    targets={k: v for k, v in targets.items() if v is not None},
                    rpm_sensors=rpm_sensors, metrics=list(getattr(backend, "metrics", [])),
                )
            self._backoff = self.recover_backoff  # só uma volta completa zera a espera
            self._stop.wait(self.interval)
