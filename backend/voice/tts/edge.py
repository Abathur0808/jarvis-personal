"""TTS neuronal online con Microsoft Edge TTS (edge-tts).

- Voces neuronales gratuitas de Azure Speech (API no oficial).
- Voz por defecto: es-CL-LorenzoNeural (hombre, chileno).
- Requiere internet; si falla, el orquestador hace fallback a Piper.
- Sintetiza a MP3 24kHz y lo decodifica a float32 con soundfile.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
from typing import Any

import numpy as np

from backend.voice.tts.base import TTSError

DEFAULT_EDGE_VOICE = "es-CL-LorenzoNeural"
EDGE_SAMPLE_RATE = 24000


class EdgeTTS:
    name = "edge-tts"
    sample_rate = EDGE_SAMPLE_RATE

    def __init__(
        self,
        voice: str = DEFAULT_EDGE_VOICE,
        *,
        rate: str = "+0%",
        pitch: str = "+0Hz",
        timeout_s: float = 30.0,
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        self.timeout_s = timeout_s
        self._available: bool | None = None

    def is_ready(self) -> bool:
        if self._available is None:
            try:
                import edge_tts  # noqa: F401
                self._available = True
            except ImportError:
                self._available = False
        return self._available

    def synthesize(self, text: str) -> np.ndarray:
        text = text.strip()
        if not text:
            return np.zeros(0, dtype=np.float32)
        if not self.is_ready():
            raise TTSError("edge-tts no está instalado")
        try:
            # asyncio.run no puede usarse dentro de un event loop activo
            # (p. ej. el endpoint async de FastAPI). Hilo dedicado con su
            # propio loop: funciona en ambos contextos.
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                mp3_bytes = pool.submit(asyncio.run, self._fetch(text)).result()
        except TTSError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"edge-tts: {exc}") from exc
        return self._decode(mp3_bytes)

    async def _fetch(self, text: str) -> bytes:
        import edge_tts

        communicate = edge_tts.Communicate(
            text, self.voice, rate=self.rate, pitch=self.pitch
        )
        chunks: list[bytes] = []

        async def _collect() -> None:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    chunks.append(chunk["data"])

        await asyncio.wait_for(_collect(), timeout=self.timeout_s)
        if not chunks:
            raise TTSError("edge-tts devolvió audio vacío")
        return b"".join(chunks)

    @staticmethod
    def _decode(mp3_bytes: bytes) -> np.ndarray:
        try:
            import soundfile as sf
        except ImportError as exc:
            raise TTSError("soundfile no está instalado (decodificación mp3)") from exc
        try:
            data, sr = sf.read(io.BytesIO(mp3_bytes), dtype="float32")
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"no se pudo decodificar mp3 de edge-tts: {exc}") from exc
        if data.ndim > 1:
            data = data.mean(axis=1)
        audio = np.asarray(data, dtype=np.float32)
        if sr != EDGE_SAMPLE_RATE:
            audio = _resample(audio, sr, EDGE_SAMPLE_RATE)
        return audio


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or audio.size == 0:
        return audio
    ratio = dst_sr / src_sr
    n_out = int(len(audio) * ratio)
    x_old = np.linspace(0, 1, len(audio), endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)
