"""Estados del asistente de voz.

El frontend (orbe holográfico, Fase 5) consultará estos estados
vía GET /voice/status para animar la esfera.
"""

from __future__ import annotations

import threading
from enum import Enum


class VoiceState(str, Enum):
    STANDBY = "standby"        # escuchando en espera de wake word
    LISTENING = "listening"    # capturando la consulta del usuario
    PROCESSING = "processing"  # transcribiendo audio
    THINKING = "thinking"      # esperando respuesta del cerebro
    SPEAKING = "speaking"      # reproduciendo respuesta TTS
    ERROR = "error"            # problema recuperable
    DISABLED = "disabled"      # escucha desactivada


class VoiceStateManager:
    """Estado thread-safe con notificación a suscriptores."""

    def __init__(self, initial: VoiceState = VoiceState.DISABLED) -> None:
        self._state = initial
        self._lock = threading.Lock()
        self._listeners: list = []

    @property
    def state(self) -> VoiceState:
        with self._lock:
            return self._state

    def set(self, new_state: VoiceState) -> None:
        with self._lock:
            if self._state == new_state:
                return
            self._state = new_state
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(new_state)
            except Exception:  # noqa: BLE001 - un listener no rompe el estado
                pass

    def subscribe(self, listener) -> None:
        with self._lock:
            self._listeners.append(listener)

    def is_listening(self) -> bool:
        return self.state in (
            VoiceState.STANDBY,
            VoiceState.LISTENING,
            VoiceState.PROCESSING,
            VoiceState.THINKING,
            VoiceState.SPEAKING,
        )
