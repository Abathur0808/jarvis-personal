"""Detección de Actividad de Voz (VAD).

Implementación ligera basada en energía RMS con histéresis:
- Umbral de entrada/salida configurable (reduce falsos positivos).
- Hangover configurable (evita cortes prematuros en pausas).
- Filtrado de ruido de fondo con ruido mínimo adaptativo.

Alternativa futura: Silero VAD (más preciso, requiere onnxruntime +
modelo ~2MB). La interfaz `VoiceActivityDetector` permite cambiarla
sin tocar el resto del sistema.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class VadConfig:
    sample_rate: int = 16000
    # Umbrales RMS (float32 -1..1). Entrada > salida para histéresis.
    threshold_start: float = 0.015
    threshold_end: float = 0.008
    # Milisegundos de silencio continuo para considerar fin de habla.
    silence_ms: int = 900
    # E3: endpointing adaptativo. En habla larga (>long_speech_ms) las
    # pausas de ~600ms suelen ser fin de turno real; en habla corta se
    # mantiene silence_ms completo para no cortar respuestas breves.
    silence_ms_long: int = 600
    long_speech_ms: int = 3000
    # Tope de segmento: fuerza speech_end para no enviar horas de audio
    # al STT (peor caso de latencia/memoria).
    max_segment_ms: int = 20000
    # Milisegundos mínimos de voz para considerar segmento válido.
    min_speech_ms: int = 250
    # Ventana de análisis en ms.
    frame_ms: int = 30
    conversation_pause_ms: int = 1500
    conversation_max_ms: int = 120000


class VoiceActivityDetector:
    """VAD por energía. Procesa bloques y reporta eventos."""

    def __init__(self, config: VadConfig | None = None) -> None:
        self.config = config or VadConfig()
        self._noise_floor = 0.0
        self._in_speech = False
        self._silence_samples = 0
        self._speech_samples = 0
        self._speech_rms = 0.0
        self._buffered_samples = 0
        self._buffer: list[np.ndarray] = []
        self._frame_size = int(self.config.sample_rate * self.config.frame_ms / 1000)
        self._min_silence = int(
            self.config.sample_rate * self.config.silence_ms / 1000
        )
        self._min_silence_long = int(
            self.config.sample_rate * self.config.silence_ms_long / 1000
        )
        self._long_speech = int(
            self.config.sample_rate * self.config.long_speech_ms / 1000
        )
        self._max_segment = int(
            self.config.sample_rate * self.config.max_segment_ms / 1000
        )
        self._min_speech = int(
            self.config.sample_rate * self.config.min_speech_ms / 1000
        )

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    def reset(self, *, keep_noise_floor: bool = False) -> None:
        if not keep_noise_floor:
            self._noise_floor = 0.0
        self._in_speech = False
        self._silence_samples = 0
        self._speech_samples = 0
        self._speech_rms = 0.0
        self._buffered_samples = 0
        self._buffer = []

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    @property
    def capture_token(self):
        """Opaque identity of the current utterance, changed by reset/end."""
        return self._buffer if self._in_speech else None

    def process(
        self, block: np.ndarray, *, conversational: bool = False, end_on_level_drop: bool = False,
    ) -> tuple[str | None, np.ndarray | None]:
        """Procesa un bloque de audio.

        Devuelve (evento, segmento):
        - ('speech_start', None) al detectar inicio de voz.
        - ('speech_end', audio) al detectar fin de habla; `audio` es el
          segmento completo float32 mono.
        - (None, None) en caso contrario.
        """
        rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
        self._update_noise_floor(rms)

        effective_start = max(self.config.threshold_start, self._noise_floor * 3)
        effective_end = max(self.config.threshold_end, self._noise_floor * 1.5)

        if not self._in_speech:
            if rms > effective_start:
                self._in_speech = True
                self._speech_samples = len(block)
                self._speech_rms = 0.0
                self._silence_samples = 0
                self._buffered_samples = len(block)
                self._buffer = [block.copy()]
                return "speech_start", None
            return None, None

        # Dentro de habla
        self._buffer.append(block.copy())
        self._buffered_samples += len(block)
        if end_on_level_drop:
            # Una caída sostenida de 12 dB también puede señalar una pausa
            # cuando el fondo está por encima del umbral fijo de silencio.
            effective_end = max(effective_end, self._speech_rms * 0.25)
        if rms > effective_end:
            if end_on_level_drop:
                # Suavizar en unos 200 ms para que un pico aislado no cambie
                # de golpe el nivel que usamos para detectar la pausa.
                alpha = min(1.0, 5.0 * len(block) / self.config.sample_rate)
                self._speech_rms += alpha * (rms - self._speech_rms)
            self._speech_samples += len(block)
            self._silence_samples = 0
        else:
            self._silence_samples += len(block)

        # Endpointing adaptativo: habla larga -> silencio objetivo menor
        min_silence = (
            self._min_silence_long
            if self._speech_samples > self._long_speech
            else self._min_silence
        )
        max_samples = self._max_segment
        if conversational:
            max_samples = max(max_samples, self.config.sample_rate * self.config.conversation_max_ms // 1000)
            if self._speech_samples > self._long_speech:
                pause = self.config.sample_rate * self.config.conversation_pause_ms // 1000
                min_silence = max(self._min_silence, pause)
        force_end = self._buffered_samples >= max_samples
        if self._silence_samples >= min_silence or force_end:
            segment = np.concatenate(self._buffer)
            self._in_speech = False
            self._buffer = []
            self._silence_samples = 0
            self._speech_samples = 0
            self._buffered_samples = 0
            if len(segment) >= self._min_speech:
                return "speech_end", segment
            return None, None
        return None, None

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    def _update_noise_floor(self, rms: float) -> None:
        """Ruido de fondo: media móvil lenta solo en tramos silenciosos."""
        if not self._in_speech and rms < self.config.threshold_start:
            alpha = 0.02
            self._noise_floor = (1 - alpha) * self._noise_floor + alpha * rms
