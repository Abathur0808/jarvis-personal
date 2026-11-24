"""Diagnóstico de audio independiente del micrófono y del sistema operativo.

Solo usa NumPy y PCM mono/16 kHz, entregable por PortAudio, AVAudioEngine,
Android AudioRecord o un transporte remoto. NO identifica hablantes:
el detector de energía es exclusivamente una ayuda diagnóstica y
no autoriza identidades, cambia umbrales ni almacena muestras PCM.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class VoiceSignalReport:
    seconds: float
    rms: float
    peak: float
    floor_rms: float
    active_fraction: float
    active_seconds: float
    envelope_contrast_db: float

    def to_dict(self) -> dict[str, float]:
        return {
            "seconds": round(self.seconds, 3),
            "rms": round(self.rms, 6),
            "peak": round(self.peak, 6),
            "floor_rms": round(self.floor_rms, 6),
            "active_fraction": round(self.active_fraction, 3),
            "active_seconds": round(self.active_seconds, 3),
            "envelope_contrast_db": round(self.envelope_contrast_db, 2),
        }


def _frames(audio: np.ndarray, sample_rate: int) -> tuple[np.ndarray, int]:
    if sample_rate <= 0:
        raise ValueError("sample_rate debe ser positivo")
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not samples.size or not np.all(np.isfinite(samples)):
        raise ValueError("PCM vacío o con valores no finitos")
    if float(np.max(np.abs(samples))) > 1.05:
        raise ValueError("PCM fuera del rango [-1,1]")
    frame_size = max(1, round(sample_rate * 0.025))
    count = (len(samples) + frame_size - 1) // frame_size
    padded = np.pad(samples.astype(np.float64), (0, count * frame_size - len(samples)))
    frames = padded.reshape(count, frame_size)
    return frames, frame_size


def _active_frames(audio: np.ndarray, sample_rate: int) -> tuple[np.ndarray, int, np.ndarray, float]:
    frames, frame_size = _frames(audio, sample_rate)
    energy = np.sqrt(np.mean(frames * frames, axis=1))
    floor = float(np.percentile(energy, 20))
    # Estimación de *actividad de amplitud*, NO VAD humano: un golpe
    # o una TV también pueden ser activos; no sirve para autenticar.
    threshold = max(0.0015, floor * 1.8)
    active = energy >= threshold
    return active, frame_size, energy, floor


def analyze_voice_signal(audio: np.ndarray, sample_rate: int = 16000) -> VoiceSignalReport:
    """Devuelve métricas escalares sin retener PCM ni presuponer marca de mic."""
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    active, frame_size, energy, floor = _active_frames(samples, sample_rate)
    hi = float(np.percentile(energy, 90))
    contrast_db = 20 * math.log10(max(hi, 1e-8) / max(floor, 1e-8))
    return VoiceSignalReport(
        seconds=len(samples) / sample_rate,
        rms=float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))),
        peak=float(np.max(np.abs(samples))),
        floor_rms=floor,
        active_fraction=float(np.mean(active)),
        active_seconds=float(active.sum() * frame_size / sample_rate),
        envelope_contrast_db=contrast_db,
    )


def focus_active_region(
    audio: np.ndarray,
    sample_rate: int = 16000,
    *,
    min_active_seconds: float = 0.75,
    margin_seconds: float = 0.20,
    min_output_seconds: float = 1.20,
) -> np.ndarray | None:
    """Recorta silencio de extremos como experimento diagnóstico.

    No es un VAD entrenado: conserva todo el rango entre el primer y último
    frame energético (pausas internas incluidas). Nunca usar por sí solo
    para aceptar una identidad: debe validarse contra voces impostoras.
    """
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    active, frame_size, _energy, _floor = _active_frames(samples, sample_rate)
    if active.sum() * frame_size / sample_rate < min_active_seconds:
        return None
    positions = np.flatnonzero(active)
    if not positions.size:
        return None
    pad = int(margin_seconds * sample_rate)
    start = max(0, int(positions[0]) * frame_size - pad)
    end = min(samples.size, (int(positions[-1]) + 1) * frame_size + pad)
    if end - start < int(min_output_seconds * sample_rate):
        return None
    # Solo hay valor diagnóstico si se eliminó un silencio significativo.
    if (start + samples.size - end) < int(0.25 * sample_rate):
        return None
    return samples[start:end].copy()
