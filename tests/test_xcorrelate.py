"""Tests del módulo de correlación cruzada (MARK 7.4)."""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.xcorrelate import estimate_delay, estimate_delay_multi

SR = 16000


def _impulse_train(n: int, period: int = 1600, amp: float = 0.8) -> np.ndarray:
    x = np.zeros(n, dtype=np.float32)
    x[::period] = amp
    return x


def _sweep(n: int, f0: float = 200.0, f1: float = 4000.0) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / SR
    # barrido logarítmico aproximado
    k = np.log(f1 / f0) / n
    phase = 2 * np.pi * f0 * (np.exp(k * np.arange(n)) - 1) / k
    return (0.5 * np.sin(phase)).astype(np.float32)


def test_estimate_delay_known_positive():
    ref = _impulse_train(16000)
    delay = 480  # 30 ms
    cap = np.zeros_like(ref)
    cap[delay:] = ref[:-delay]
    rng = np.random.default_rng(0)
    cap = cap + 0.01 * rng.standard_normal(cap.size).astype(np.float32)
    r = estimate_delay(ref, cap, SR, max_lag_s=0.2)
    assert r["delay_samples"] == delay
    assert abs(r["delay_ms"] - delay * 1000 / SR) < 1.0
    assert r["confidence"] > 0.5


def test_estimate_delay_known_negative():
    # captured adelantado respecto a reference (lag negativo)
    ref = _impulse_train(16000)
    advance = 320
    cap = np.zeros_like(ref)
    cap[:-advance] = ref[advance:]
    r = estimate_delay(ref, cap, SR, max_lag_s=0.2)
    assert r["delay_samples"] == -advance


def test_estimate_delay_sweep():
    ref = _sweep(32000)
    delay = 800  # 50 ms
    cap = np.zeros_like(ref)
    cap[delay:] = ref[:-delay]
    r = estimate_delay(ref, cap, SR, max_lag_s=0.3)
    assert r["delay_samples"] == delay


def test_estimate_delay_with_noise():
    ref = _impulse_train(16000)
    delay = 640
    cap = np.zeros_like(ref)
    cap[delay:] = ref[:-delay]
    rng = np.random.default_rng(1)
    # ruido fuerte pero señal aún detectable
    cap = cap + 0.05 * rng.standard_normal(cap.size).astype(np.float32)
    r = estimate_delay(ref, cap, SR, max_lag_s=0.2)
    assert r["delay_samples"] == delay


def test_estimate_delay_zero():
    ref = _impulse_train(16000)
    cap = ref.copy()
    r = estimate_delay(ref, cap, SR, max_lag_s=0.1)
    assert r["delay_samples"] == 0


def test_estimate_delay_empty():
    r = estimate_delay(np.zeros(0), np.zeros(0), SR)
    assert r["ambiguous"] is True
    assert r["n_samples"] == 0


def test_estimate_delay_different_lengths():
    # Usar barrido (aperiódico) para evitar ambigüedad por periodicidad.
    # cap[t] = ref[t - delay] (retardo real), longitudes distintas.
    ref = _sweep(16000)
    delay = 480
    cap = np.zeros(12000, dtype=np.float32)
    cap[delay:] = ref[:cap.size - delay]
    r = estimate_delay(ref, cap, SR, max_lag_s=0.2)
    assert r["delay_samples"] == delay


def test_estimate_delay_ambiguous_periodic():
    # Señal puramente periódica con delay = periodo -> cap idéntica a ref
    # desplazada un periodo: lag 0 y lag=periodo son igual de válidos.
    # Debe marcarse como ambiguo (no se puede decidir el retardo real).
    ref = _impulse_train(16000, period=800)
    delay = 800  # = periodo -> señal ambigua
    cap = np.zeros_like(ref)
    cap[delay:] = ref[:-delay]
    r = estimate_delay(ref, cap, SR, max_lag_s=0.3, ambiguity_ratio=0.99)
    assert r["ambiguous"] is True


def test_estimate_delay_multi_aggregation():
    ref = _impulse_train(16000)
    delay = 480
    segs = []
    for _ in range(3):
        cap = np.zeros_like(ref)
        cap[delay:] = ref[:-delay]
        segs.append(cap)
    r = estimate_delay_multi(ref, segs, SR, max_lag_s=0.2)
    assert r["n"] == 3
    assert abs(r["delay_samples"] - delay) < 1.0
    assert r["delay_std_samples"] < 1.0


def test_estimate_delay_dc_offset():
    ref = _impulse_train(16000) + 0.5  # offset DC
    delay = 480
    cap = np.zeros_like(ref)
    cap[delay:] = ref[:-delay]
    r = estimate_delay(ref, cap, SR, max_lag_s=0.2)
    assert r["delay_samples"] == delay
