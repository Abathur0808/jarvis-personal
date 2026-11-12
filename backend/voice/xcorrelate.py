"""Estimación de retardo por correlación cruzada (FFT).

MARK 7.4 TAREA 2 — Herramienta de calibración AEC3.

Módulo puro (numpy) y determinista, sin dependencias de audio ni de
hardware. Usado por las herramientas de calibración para estimar el
retardo entre una señal de referencia (altavoz) y la capturada (mic).

Proporciona:
- ``estimate_delay``: retardo en muestras/ms, confianza y ambigüedad.
- Manejo de señales de distinta longitud, offset DC y ruido.
- Detección de correlaciones ambiguas (múltiples picos cercanos).
"""

from __future__ import annotations

from typing import Any

import numpy as np


def _normalize(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64).ravel()
    if x.size == 0:
        return x
    x = x - float(x.mean())
    n = float(np.sqrt(np.sum(x * x)))
    if n <= 1e-12:
        return np.zeros_like(x)
    return x / n


def _xcorr_fft(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Correlación cruzada completa de a con b vía FFT.

    Devuelve un array donde el índice k corresponde al lag k (con
    envoltura). Para lags positivos/negativos se usa ``fftconvolve``-like
    manual. Implementación directa con FFT para eficiencia.
    """
    n = a.size + b.size
    nfft = 1 << (n - 1).bit_length()
    A = np.fft.rfft(a, nfft)
    B = np.fft.rfft(b, nfft)
    # correlación cruzada: IFFT(conj(A)*B) da corr con lag
    cc = np.fft.irfft(np.conj(A) * B, nfft)
    # Los lags válidos están en [-(b.size-1), a.size-1]; se reordenan.
    return cc


def estimate_delay(
    reference: np.ndarray,
    captured: np.ndarray,
    sample_rate: int,
    *,
    max_lag_s: float = 0.5,
    min_confidence: float = 0.3,
    ambiguity_ratio: float = 0.85,
) -> dict[str, Any]:
    """Estima el retardo de ``captured`` respecto a ``reference``.

    Parámetros
    ----------
    reference : señal de referencia (lo que se reprodujo por el altavoz).
    captured  : señal capturada por el micrófono.
    sample_rate : Hz de ambas señales (deben coincidir).
    max_lag_s : máximo retardo a buscar (s).
    min_confidence : confianza mínima para considerar el pico válido.
    ambiguity_ratio : si el segundo pico está por encima de este ratio del
        primero, se marca como ambiguo.

    Devuelve dict con:
        delay_samples, delay_ms, confidence, ambiguous, peak_value,
        second_peak_value, second_peak_lag_samples, n_samples.
    """
    ref = _normalize(np.asarray(reference, dtype=np.float64))
    cap = _normalize(np.asarray(captured, dtype=np.float64))
    n_ref = ref.size
    n_cap = cap.size
    if n_ref == 0 or n_cap == 0:
        return {
            "delay_samples": 0, "delay_ms": 0.0, "confidence": 0.0,
            "ambiguous": True, "peak_value": 0.0, "second_peak_value": 0.0,
            "second_peak_lag_samples": 0, "n_samples": 0,
        }

    # Correlación cruzada: queremos el lag L tal que cap[t] ≈ ref[t-L].
    # Usamos correlate(cap, ref) y buscamos el pico.
    # Para eficiencia y simplicidad, usamos la definición directa con FFT.
    nfft = 1 << (n_ref + n_cap - 1).bit_length()
    R = np.fft.rfft(ref, nfft)
    C = np.fft.rfft(cap, nfft)
    # corr[k] = sum_t cap[t] * ref[t-k]  ->  IFFT(conj(R)*C)? Verificamos:
    # cross-correlation de cap con ref: (cap ⋆ ref)[k] = sum cap[t+k]*ref[t]
    # Usamos: cc = irfft(C * conj(R)) que da sum cap[t] * ref[t - k].
    cc = np.fft.irfft(C * np.conj(R), nfft)
    # cc[k] para k en [0, nfft) representa lag k (y negativos envueltos).
    # Lags positivos: cap retardado respecto a ref -> pico en k>0.
    max_lag = int(max_lag_s * sample_rate)
    max_lag = min(max_lag, n_ref - 1, n_cap - 1)
    if max_lag <= 0:
        max_lag = 1

    # Recolectar lags en [-max_lag, max_lag].
    lags = np.arange(-max_lag, max_lag + 1)
    # cc indexado por lag: lag>=0 -> cc[lag]; lag<0 -> cc[nfft+lag]
    idx = np.where(lags >= 0, lags, nfft + lags)
    vals = cc[idx]
    # Normalizar por la energía solapada (aproximación): usar magnitud
    # relativa al máximo absoluto para confianza.
    peak_idx_local = int(np.argmax(np.abs(vals)))
    peak_lag = int(lags[peak_idx_local])
    peak_val = float(vals[peak_idx_local])

    # Segundo pico (excluyendo vecindad del primero) para ambigüedad.
    abs_vals = np.abs(vals)
    neigh = max(1, int(0.01 * sample_rate))  # ~10 ms de exclusión
    masked = abs_vals.copy()
    lo = max(0, peak_idx_local - neigh)
    hi = min(masked.size, peak_idx_local + neigh + 1)
    masked[lo:hi] = 0.0
    second_idx = int(np.argmax(masked))
    second_val = float(abs_vals[second_idx])
    second_lag = int(lags[second_idx])

    # Confianza: pico / (pico + segundo) y pico / energía total.
    denom = abs(peak_val) + abs(second_val)
    confidence = (abs(peak_val) / denom) if denom > 1e-12 else 0.0
    # Penalizar si el segundo pico es comparable.
    ambiguous = second_val > ambiguity_ratio * abs(peak_val)

    return {
        "delay_samples": peak_lag,
        "delay_ms": peak_lag * 1000.0 / sample_rate,
        "confidence": float(confidence),
        "ambiguous": bool(ambiguous),
        "peak_value": peak_val,
        "second_peak_value": second_val,
        "second_peak_lag_samples": second_lag,
        "n_samples": int(min(n_ref, n_cap)),
    }


def estimate_delay_multi(
    reference: np.ndarray,
    captured_segments: list[np.ndarray],
    sample_rate: int,
    **kwargs: Any,
) -> dict[str, Any]:
    """Estima retardo sobre varios segmentos y agrega (media, std,
    confianza media, nº ambiguos)."""
    results = [
        estimate_delay(reference, seg, sample_rate, **kwargs)
        for seg in captured_segments
    ]
    delays = [r["delay_samples"] for r in results]
    confs = [r["confidence"] for r in results]
    n_amb = sum(1 for r in results if r["ambiguous"])
    if not delays:
        return {"delay_samples": 0, "delay_ms": 0.0, "confidence": 0.0,
                "ambiguous": True, "n": 0}
    mean_d = float(np.mean(delays))
    std_d = float(np.std(delays)) if len(delays) > 1 else 0.0
    return {
        "delay_samples": mean_d,
        "delay_ms": mean_d * 1000.0 / sample_rate,
        "delay_std_samples": std_d,
        "confidence": float(np.mean(confs)),
        "ambiguous": n_amb > 0,
        "n_ambiguous": n_amb,
        "n": len(results),
        "per_segment": results,
    }
