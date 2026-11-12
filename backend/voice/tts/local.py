"""TTS local con Piper (voz neuronal offline, ONNX).

- Voces en español disponibles en rhasspy/piper-voices (HuggingFace).
- Voz por defecto: es_ES-davefx-medium (masculina, tono profesional).
- Sintetiza a 22050Hz; la reproducción se hace con AudioManager.
- No bloquea el backend: la síntesis corre en un hilo del VoiceManager.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np

from backend.voice.tts.base import TTSError

DEFAULT_VOICE_NAME = "es_ES-davefx-medium"


class PiperTTS:
    name = "piper"
    sample_rate = 22050

    def __init__(
        self,
        voice_path: str | Path,
        *,
        length_scale: float = 1.0,
        noise_scale: float = 0.667,
        noise_w_scale: float = 0.8,
    ) -> None:
        self.voice_path = Path(voice_path)
        self.length_scale = length_scale
        self.noise_scale = noise_scale
        self.noise_w_scale = noise_w_scale
        self._voice = None

    def is_ready(self) -> bool:
        return self.voice_path.exists()

    def load(self) -> None:
        if self._voice is not None:
            return
        if not self.voice_path.exists():
            raise TTSError(
                f"voz no encontrada: {self.voice_path}. "
                "Descárgala desde rhasspy/piper-voices (ver docs/runbook.md)"
            )
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise TTSError("piper-tts no está instalado") from exc
        self._voice = PiperVoice.load(str(self.voice_path))

    def synthesize(self, text: str) -> np.ndarray:
        """Sintetiza texto a audio float32 mono."""
        text = text.strip()
        if not text:
            return np.zeros(0, dtype=np.float32)
        if self._voice is None:
            self.load()
        try:
            # Piper sintetiza a WAV en memoria
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                self._voice.synthesize_wav(text, wf)
            buf.seek(0)
            with wave.open(buf, "rb") as wf:
                sr = wf.getframerate()
                frames = wf.readframes(wf.getnframes())
                audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            if sr != self.sample_rate:
                audio = _resample(audio, sr, self.sample_rate)
            return audio
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"error de síntesis: {exc}") from exc


def _resample(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or audio.size == 0:
        return audio
    ratio = dst_sr / src_sr
    n_out = int(len(audio) * ratio)
    x_old = np.linspace(0, 1, len(audio), endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)
