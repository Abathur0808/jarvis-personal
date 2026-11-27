"""TTS con Fish Audio (api.fish.audio) — voz oficial de JARVIS.

- Autenticación: Bearer token desde la variable de entorno `FISH_API_KEY`.
  Nunca se lee de archivos ni se registra en logs.
- Voz: `reference_id` del modelo de voz seleccionado (identidad vocal JARVIS).
- Modelo: `s2.1-pro-free` (tier gratuito de desarrollo). `s2.1-pro` es de
  pago y NO se activa sin autorización.
- Formato: WAV 16-bit mono (decodificable con `soundfile`, ya dependencia).
- Sintetiza por fragmento: el orquestador (M6-1) ya segmenta por oraciones
  y reproduce en streaming; este adaptador recibe texto corto por llamada.
- Errores HTTP/red/decodificación -> TTSError (el orquestador hace fallback).
"""

from __future__ import annotations

import io
import os
from typing import Any

import httpx
import numpy as np

from backend.voice.tts.base import TTSError
from backend.voice.tts.fish_speech_text import FISH_LANGUAGE, FISH_TEMPERATURE, FISH_TOP_P, fish_speech_text

FISH_TTS_URL = "https://api.fish.audio/v1/tts"
FISH_DEFAULT_MODEL = "s2.1-pro-free"
FISH_SAMPLE_RATE = 44100

# Voice ID oficial de JARVIS (identidad vocal seleccionada).
JARVIS_FISH_REFERENCE_ID = "21adf3cda02a4aa88dc593353cc9d715"


class FishAudioTTS:
    name = "fish-audio"
    sample_rate = FISH_SAMPLE_RATE

    def __init__(
        self,
        reference_id: str = JARVIS_FISH_REFERENCE_ID,
        *,
        model: str = FISH_DEFAULT_MODEL,
        api_key: str | None = None,
        timeout_s: float = 30.0,
        base_url: str = FISH_TTS_URL,
    ) -> None:
        self.reference_id = reference_id
        self.model = model
        # La clave se lee de FISH_API_KEY; el parámetro existe solo para
        # tests. Nunca se almacena en logs ni se devuelve en status().
        self._api_key = api_key if api_key is not None else os.environ.get(
            "FISH_API_KEY", ""
        )
        self.timeout_s = timeout_s
        self.base_url = base_url
        self._available: bool | None = None

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------

    def is_ready(self) -> bool:
        """Disponible si hay API key y httpx instalado."""
        if self._available is None:
            try:
                import httpx as _httpx  # noqa: F401
            except ImportError:
                self._available = False
                return False
            self._available = bool(self._api_key)
        return self._available

    def status(self) -> dict[str, Any]:
        """Estado sin exponer la clave."""
        return {
            "engine": self.name,
            "ready": self.is_ready(),
            "model": self.model,
            "reference_id": self.reference_id,
            "has_api_key": bool(self._api_key),
            "sample_rate": self.sample_rate,
            "normalization_language": FISH_LANGUAGE,
            "temperature": FISH_TEMPERATURE,
            "top_p": FISH_TOP_P,
        }

    # ------------------------------------------------------------------
    # Síntesis
    # ------------------------------------------------------------------

    def synthesize(self, text: str) -> np.ndarray:
        text = fish_speech_text(text)
        if not text:
            return np.zeros(0, dtype=np.float32)
        if not self.is_ready():
            raise TTSError(
                "Fish Audio no configurado: falta FISH_API_KEY "
                "o httpx no está instalado"
            )
        payload = {
            "text": text,
            "reference_id": self.reference_id,
            "format": "wav",
            "sample_rate": self.sample_rate,
            "normalize": True,
            "language": FISH_LANGUAGE,
            "temperature": FISH_TEMPERATURE,
            "top_p": FISH_TOP_P,
            "latency": "normal",
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "model": self.model,
        }
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                resp = client.post(self.base_url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise TTSError(f"fish-audio: timeout tras {self.timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise TTSError(f"fish-audio: error de red: {exc}") from exc
        if resp.status_code != 200:
            # No incluir el body completo (podría reflejar datos); solo código
            raise TTSError(f"fish-audio: HTTP {resp.status_code}")
        audio_bytes = resp.content
        if not audio_bytes:
            raise TTSError("fish-audio devolvió audio vacío")
        return self._decode(audio_bytes)

    # ------------------------------------------------------------------
    # Decodificación
    # ------------------------------------------------------------------

    @staticmethod
    def _decode(wav_bytes: bytes) -> np.ndarray:
        try:
            import soundfile as sf
        except ImportError as exc:
            raise TTSError("soundfile no está instalado") from exc
        try:
            data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"no se pudo decodificar wav de fish-audio: {exc}") from exc
        if data.ndim > 1:
            data = data.mean(axis=1)
        audio = np.asarray(data, dtype=np.float32)
        if sr != FISH_SAMPLE_RATE:
            audio = _resample(audio, sr, FISH_SAMPLE_RATE)
        return audio


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or audio.size == 0:
        return audio
    ratio = dst_sr / src_sr
    n_out = int(len(audio) * ratio)
    x_old = np.linspace(0, 1, len(audio), endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)
