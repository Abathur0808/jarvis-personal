"""Sistema de voz de JARVIS Personal (Fase 3).

Pipeline: micrófono -> wake word / push-to-talk -> VAD -> STT ->
cerebro (ConversationManager) -> TTS -> altavoces.

Todo el procesamiento es local: sin envío de audio a terceros.
"""

from backend.voice.engine_manager import (
    VoiceEngineManager,
    HardwareCapabilities,
    EngineConfig,
    EngineType,
    RuntimeType,
)

__all__ = [
    "VoiceEngineManager",
    "HardwareCapabilities",
    "EngineConfig",
    "EngineType",
    "RuntimeType",
]
