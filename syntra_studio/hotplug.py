"""Aviso do Windows de que um aparelho entrou ou saiu, para não ficar perguntando a cada 2 segundos.

A janela liga ``enabled`` quando passa a receber ``WM_DEVICECHANGE`` e chama ``changed()`` a cada aviso. Sem a janela
(testes, linha de comando) tudo continua sendo relido no ritmo antigo.
"""
from __future__ import annotations

import threading
import time

SETTLE_S = 12.0  # depois de um aviso, o aparelho pode levar alguns segundos para ficar pronto
SAFETY_S = 30.0  # releitura de segurança, caso algum aviso se perca

enabled = False
_changed_at = time.monotonic()  # a abertura do app conta como mudança
_count = 0  # avisos recebidos (o relógio do Windows anda de 15 em 15 ms: não serve para saber o que veio antes)
_lock = threading.Lock()
_ports: tuple = ()
_ports_at = float("-inf")
_ports_count = -1


def changed() -> None:
    global _changed_at, _count
    _changed_at = time.monotonic()
    _count += 1


def count() -> int:
    return _count


def interval(fast: float) -> float:
    """De quanto em quanto tempo vale a pena reler agora."""
    if not enabled or time.monotonic() - _changed_at < SETTLE_S:
        return fast
    return SAFETY_S


def serial_ports() -> tuple:
    """Portas seriais do Windows, numa leitura só para o Isengard e o ROUND5 (cada um lia a sua)."""
    global _ports, _ports_at, _ports_count
    with _lock:
        now = time.monotonic()
        if _ports_count != _count or now - _ports_at >= interval(0.9):
            from serial.tools import list_ports

            _ports_at, _ports_count = now, _count  # antes de ler: um aviso que chegue durante a leitura vale para a próxima
            _ports = tuple(list_ports.comports())
        return _ports
