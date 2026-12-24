"""Coleta de lixo do Python só na thread da interface.

A coleta automática roda na thread que estiver criando objetos naquele instante. Quando era uma thread de trabalho
(sensores, luzes, detecção), ela destruía componentes do Qt fora da thread deles e o app fechava sozinho
(violação de acesso). Aqui a automática fica desligada e um temporizador da interface faz o mesmo serviço.
"""
from __future__ import annotations

import gc

from PySide6.QtCore import QObject, QTimer

EVERY_MS = 1000
YOUNG, MIDDLE, OLD = 700, 10, 10  # os mesmos limites que o Python usa sozinho


def due() -> int | None:
    """Qual geração precisa ser coletada agora (``None`` = nenhuma)."""
    young, middle, old = gc.get_count()
    if young < YOUNG and middle < MIDDLE:
        return None
    if old >= OLD and middle >= MIDDLE:
        return 2
    return 1 if middle >= MIDDLE else 0


class InterfaceGC(QObject):
    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        gc.disable()
        self._timer = QTimer(self, interval=EVERY_MS)
        self._timer.timeout.connect(self.collect)
        self._timer.start()

    @staticmethod
    def collect() -> None:
        gen = due()
        if gen is not None:
            gc.collect(gen)


def install(app: QObject) -> InterfaceGC:
    return InterfaceGC(app)
