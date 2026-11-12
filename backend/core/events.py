"""Bus de eventos tipado y mínimo.

Inspirado en dodaios/core/bus.py (Apache-2.0): eventos inmutables,
suscriptores que nunca propagan excepciones. Implementación propia,
~60 líneas, suficiente para la Fase 1.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Event:
    """Evento base inmutable con trazabilidad."""

    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp_ns: int = field(default_factory=time.time_ns)


Subscriber = Callable[[Event], None]


class EventBus:
    """Pub/sub síncrono y seguro: un suscriptor roto no afecta a los demás."""

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, subscriber: Subscriber) -> None:
        self._subscribers.append(subscriber)

    def publish(self, event: Event) -> None:
        for sub in list(self._subscribers):
            try:
                sub(event)
            except Exception:  # noqa: BLE001 - el bus nunca propaga
                pass


# Eventos de dominio de la Fase 1
@dataclass(frozen=True)
class UserMessageEvent(Event):
    user_id: str = ""
    text: str = ""


@dataclass(frozen=True)
class AssistantReplyEvent(Event):
    user_id: str = ""
    text: str = ""
    provider: str = ""


@dataclass(frozen=True)
class ProviderFallbackEvent(Event):
    failed_provider: str = ""
    next_provider: str = ""
    error: str = ""


# Instancia global del proceso
bus = EventBus()
