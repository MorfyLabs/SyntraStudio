"""Coleta de lixo do Python só na thread da interface.

O coletor automático roda na thread que estiver criando objetos. Se for uma thread de fundo (luz, sensores,
gravação da configuração), as peças de tela já descartadas são destruídas ali: o Qt não consegue parar o
temporizador delas ("Timers cannot be stopped from another thread") e, no Windows, o próximo disparo cai num
objeto que não existe mais e derruba o programa.
"""

from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

INTERVAL_MS = 1000


class MainThreadGC(QObject):
    """Desliga a coleta automática e a refaz por temporizador, com os mesmos limites por geração do Python."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.limits = gc.get_threshold()
        gc.disable()
        self._timer = QTimer(self, interval=INTERVAL_MS)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    def check(self) -> int:
        """Coleta a geração mais velha que passou do limite; devolve qual foi (-1: nenhuma)."""
        young, middle, old = gc.get_count()
        if young <= self.limits[0]:
            return -1
        gen = 0 if middle <= self.limits[1] else 1 if old <= max(self.limits[2], 10) else 2
        gc.collect(gen)
        return gen

    def stop(self) -> None:
        self._timer.stop()
        gc.enable()
