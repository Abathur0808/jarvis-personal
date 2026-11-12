"""Interfaz del motor de síntesis de voz (TTS)."""

from __future__ import annotations

from typing import Protocol

import numpy as np


class TTSEngine(Protocol):
    """Convierte texto en audio reproducible."""

    name: str

    def synthesize(self, text: str) -> np.ndarray:
        """Devuelve audio float32 mono a 22050Hz (Piper) o sample_rate propio.

        Lanza TTSError si falla. Devuelve array vacío si el texto está vacío.
        """
        ...

    @property
    def sample_rate(self) -> int:
        """Frecuencia de muestreo del audio generado."""
        ...

    def is_ready(self) -> bool:
        ...


class TTSError(RuntimeError):
    pass
