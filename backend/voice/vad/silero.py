"""Voice Activity Detection usando Silero VAD."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import torch


@dataclass
class VADResult:
    """Resultado de detección de actividad de voz."""
    
    is_speech: bool
    confidence: float
    timestamp: float
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "is_speech": self.is_speech,
            "confidence": self.confidence,
            "timestamp": self.timestamp,
        }


class SileroVAD:
    """Voice Activity Detection usando Silero VAD.
    
    Modelo: silero-vad
    Licencia: MIT
    """
    
    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        threshold: float = 0.5,
        device: str = "auto",
    ) -> None:
        self._sample_rate = sample_rate
        self._threshold = threshold
        self._device = self._resolve_device(device)
        self._model = None
        self._load_model()
    
    def _resolve_device(self, device: str) -> torch.device:
        """Resuelve el dispositivo de cómputo."""
        if device == "auto":
            if torch.cuda.is_available():
                return torch.device("cuda")
            return torch.device("cpu")
        return torch.device(device)
    
    def _load_model(self) -> None:
        """Carga el modelo Silero VAD."""
        try:
            from silero_vad import load_silero_vad
            
            self._model = load_silero_vad(onnx=False)
            self._model = self._model.to(self._device)
        except Exception as exc:
            raise RuntimeError(f"Failed to load Silero VAD model: {exc}") from exc
    
    def detect(self, audio: np.ndarray) -> VADResult:
        """Detecta actividad de voz en un segmento de audio.
        
        Args:
            audio: Array numpy de audio (float32, mono)
            
        Returns:
            VADResult con resultado de detección
        """
        if self._model is None:
            raise RuntimeError("VAD model not loaded")
        
        # Convertir a tensor
        waveform = torch.from_numpy(audio).float().unsqueeze(0).to(self._device)
        
        # Asegurar sample rate correcto
        if self._sample_rate != 16000:
            # Resamplear si es necesario
            import torchaudio
            waveform = torchaudio.functional.resample(waveform, self._sample_rate, 16000)
        
        # Detectar voz
        with torch.no_grad():
            speech_prob = self._model(waveform, 16000).item()
        
        is_speech = speech_prob >= self._threshold
        
        return VADResult(
            is_speech=is_speech,
            confidence=speech_prob,
            timestamp=0.0,  # Se puede agregar timestamp si es necesario
        )
    
    def detect_batch(self, audio: np.ndarray, window_size: int = 512) -> list[VADResult]:
        """Detecta actividad de voz en múltiples ventanas de audio.
        
        Args:
            audio: Array numpy de audio completo
            window_size: Tamaño de ventana en samples
            
        Returns:
            Lista de VADResult para cada ventana
        """
        results = []
        
        for i in range(0, len(audio), window_size):
            window = audio[i:i + window_size]
            if len(window) < window_size:
                # Padding si la última ventana es más pequeña
                window = np.pad(window, (0, window_size - len(window)))
            
            result = self.detect(window)
            result.timestamp = i / self._sample_rate
            results.append(result)
        
        return results
    
    def get_speech_segments(
        self,
        audio: np.ndarray,
        min_speech_duration: float = 0.25,
        min_silence_duration: float = 0.5,
    ) -> list[tuple[float, float]]:
        """Obtiene segmentos de habla del audio.
        
        Args:
            audio: Array numpy de audio completo
            min_speech_duration: Duración mínima de habla en segundos
            min_silence_duration: Duración mínima de silencio en segundos
            
        Returns:
            Lista de tuplas (start_time, end_time) en segundos
        """
        # Detectar en ventanas
        window_size = int(0.03 * self._sample_rate)  # 30ms windows
        results = self.detect_batch(audio, window_size)
        
        # Encontrar segmentos de habla
        segments = []
        in_speech = False
        speech_start = 0.0
        silence_start = 0.0
        
        for result in results:
            if result.is_speech and not in_speech:
                # Inicio de habla
                in_speech = True
                speech_start = result.timestamp
                silence_start = 0.0
            elif not result.is_speech and in_speech:
                # Posible fin de habla
                if silence_start == 0.0:
                    silence_start = result.timestamp
                elif result.timestamp - silence_start >= min_silence_duration:
                    # Fin de habla confirmado
                    speech_end = silence_start
                    if speech_end - speech_start >= min_speech_duration:
                        segments.append((speech_start, speech_end))
                    in_speech = False
                    speech_start = 0.0
                    silence_start = 0.0
            elif result.is_speech and in_speech:
                # Continuar habla, resetear silencio
                silence_start = 0.0
        
        # Manejar caso donde el audio termina en habla
        if in_speech:
            speech_end = results[-1].timestamp if results else 0.0
            if speech_end - speech_start >= min_speech_duration:
                segments.append((speech_start, speech_end))
        
        return segments
