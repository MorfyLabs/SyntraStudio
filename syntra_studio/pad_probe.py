"""Diagnóstico só de leitura do GameSir: as pás, o M e o Share não chegam pelo XInput.

Enquanto a página do controle está aberta, abre as coleções HID do fabricante, anota no registro quais existem e o que
muda nelas. Serve para descobrir se há algum sinal desses botões; nada é enviado ao controle.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

log = logging.getLogger(__name__)

GAMESIR = 0x3537
MAX_LINES = 600      # por sessão
PER_KEY = 150        # por coleção
GAMEPAD_LINES = 30   # a coleção do próprio gamepad muda o tempo todo (analógicos)
MIN_GAP = 0.25       # no máximo 4 linhas por segundo em cada coleção


class Journal:
    """Decide o que vale anotar: só relatório diferente do anterior, sem encher o registro."""

    def __init__(self, limit: int = MAX_LINES) -> None:
        self.left = limit
        self._last: dict[str, tuple[bytes, float]] = {}
        self._count: dict[str, int] = {}

    def note(self, key: str, report: bytes, now: float, cap: int = PER_KEY) -> bool:
        data, when = self._last.get(key, (None, -MIN_GAP))
        if self.left <= 0 or self._count.get(key, 0) >= cap or report == data or now - when < MIN_GAP:
            return False
        self._last[key] = (bytes(report), now)
        self._count[key] = self._count.get(key, 0) + 1
        self.left -= 1
        return True


class PadProbe:
    def __init__(self) -> None:
        self.journal = Journal()
        self._stop: threading.Event | None = None

    def start(self) -> None:
        if self._stop is not None or sys.platform != "win32" or self.journal.left <= 0:
            return
        self._stop = threading.Event()
        threading.Thread(target=self._run, args=(self._stop,), name="pad-probe", daemon=True).start()

    def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
            self._stop = None

    def _run(self, stop: threading.Event) -> None:
        handles = []
        try:
            from . import gamepad_win as gw
            from .devices import hidwin

            for path in hidwin._paths():
                if f"vid_{GAMESIR:04x}" not in path.lower():
                    continue
                h = hidwin.open_path(path)
                if h is None:
                    log.info("GameSir: coleção que não abre: %s", path)
                    continue
                try:
                    caps = hidwin.caps(h)
                finally:
                    hidwin.close(h)
                if caps is None:
                    continue
                tag = f"{caps.UsagePage:04X}:{caps.Usage:04X} #{len(handles)}"
                log.info("GameSir: coleção %s, entrada %d, saída %d, feature %d, %s", tag, caps.InputReportByteLength,
                         caps.OutputReportByteLength, caps.FeatureReportByteLength, path)
                if caps.InputReportByteLength:
                    pad = gw.HidPad(path, GAMESIR, 0, "", "", caps.Usage, caps.InputReportByteLength, 0, 0)
                    try:
                        cap = GAMEPAD_LINES if "&ig_" in path.lower() else PER_KEY
                        handles.append((tag, gw.HidHandle(pad), cap))
                    except OSError as exc:
                        log.info("GameSir: %s", exc)
            if not handles:
                log.info("GameSir: nenhuma coleção HID para ler")
            from .trigger_rumble import TriggerRumble

            windows = TriggerRumble()              # o Windows.Gaming.Input tem bits próprios para as pás
            while not stop.is_set() and self.journal.left > 0:
                for i, value in enumerate(windows.buttons()):
                    if self.journal.note(f"wgi{i}", value.to_bytes(4, "big"), time.monotonic()):
                        log.info("GameSir Windows controle %d botões: 0x%05X", i, value)
                for entry in list(handles):
                    tag, handle, cap = entry
                    try:
                        report = handle.read(20)
                    except OSError as exc:
                        log.info("GameSir %s: %s", tag, exc)
                        handles.remove(entry)
                        handle.close()
                        continue
                    if report and self.journal.note(tag, report, time.monotonic(), cap):
                        log.info("GameSir %s mudou: %s", tag, report.hex(" "))
                stop.wait(.02)
        except Exception:  # noqa: BLE001 - diagnóstico nunca derruba o app
            log.exception("GameSir: diagnóstico")
        finally:
            for _tag, handle, _cap in handles:
                handle.close()
