"""TTS con fallback automático: prueba el primario y cae al secundario.

Útil para Edge TTS (online) -> Piper (offline) sin tocar el orquestador.
"""

from __future__ import annotations

import numpy as np

from backend.voice.tts.base import TTSError


class FallbackTTS:
    """Envuelve dos TTSEngine: usa `primary`; si falla, `secondary`."""

    def __init__(self, primary, secondary) -> None:
        self.primary = primary
        self.secondary = secondary
        self.name = f"{getattr(primary, 'name', '?')}+fallback:{getattr(secondary, 'name', '?')}"
        self._active = primary
        self.last_error: str | None = None

    @property
    def sample_rate(self) -> int:
        return self._active.sample_rate

    @property
    def active(self):
        """Motor efectivo, incluso dentro de Fish→(Edge→Piper)."""
        return getattr(self._active, "active", self._active)

    def is_ready(self) -> bool:
        return self.primary.is_ready() or self.secondary.is_ready()

    def synthesize(self, text: str) -> np.ndarray:
        try:
            audio = self.primary.synthesize(text)
            self._active = self.primary
            self.last_error = None
            return audio
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{getattr(self.primary, 'name', '?')}: {exc}"
            audio = self.secondary.synthesize(text)  # puede lanzar TTSError
            self._active = self.secondary
            return audio
