"""Interfaz del motor de transcripción (STT)."""

from __future__ import annotations

from typing import Protocol

import numpy as np


class STTEngine(Protocol):
    """Convierte audio float32 mono en texto."""

    name: str

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int,
        initial_prompt: str | None = None,
    ) -> str:
        """Devuelve la transcripción en texto. Lanza STTError si falla."""
        ...

    def is_ready(self) -> bool:
        """True si el modelo está cargado y disponible."""
        ...


class STTError(RuntimeError):
    pass
