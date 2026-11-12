"""Tests del mapeo aislado PortAudio <-> monotonic (MARK 7.4)."""

from __future__ import annotations

import numpy as np

from backend.voice.clock_sync import ClockMapper


def test_clock_mapper_linear_fit():
    m = ClockMapper(min_samples=10, max_residual_s=1e-6)
    # monotonic = 1.000001 * pa + 5.0  (offset + deriva pequeña)
    a, b = 1.000001, 5.0
    for i in range(50):
        pa = 1000.0 + i * 0.032
        mono = a * pa + b
        m.observe(pa, mono)
    assert m.ready()
    stats = m.stats()
    assert stats["fitted"] is True
    assert abs(stats["a"] - a) < 1e-6
    assert abs(stats["b"] - b) < 1e-3
    # conversión round-trip
    pa = 1010.0
    mono = m.pa_to_monotonic(pa)
    assert mono is not None
    assert abs(mono - (a * pa + b)) < 1e-3
    pa_back = m.monotonic_to_pa(mono)
    assert pa_back is not None
    assert abs(pa_back - pa) < 1e-3


def test_clock_mapper_not_ready_insufficient_samples():
    m = ClockMapper(min_samples=32)
    for i in range(5):
        m.observe(1000.0 + i * 0.032, 2000.0 + i * 0.032)
    assert not m.ready()
    assert m.pa_to_monotonic(1000.0) is None


def test_clock_mapper_rejects_high_residual():
    m = ClockMapper(min_samples=10, max_residual_s=1e-6)
    # datos ruidosos -> residual alto -> no ready
    rng = np.random.default_rng(0)
    for i in range(50):
        pa = 1000.0 + i * 0.032
        mono = pa + 100.0 + rng.normal(0, 0.01)
        m.observe(pa, mono)
    # residual ~0.01 s > 1e-6 -> no ready
    assert not m.ready()


def test_clock_mapper_degenerate_pa_range():
    m = ClockMapper(min_samples=10)
    for _ in range(20):
        m.observe(1000.0, 2000.0)  # pa constante
    assert not m.ready()


def test_clock_mapper_reset():
    m = ClockMapper(min_samples=10, max_residual_s=1e-6)
    for i in range(20):
        pa = 1000.0 + i * 0.032
        m.observe(pa, pa + 5.0)
    assert m.ready()
    m.reset()
    assert not m.ready()
    assert m.stats()["samples"] == 0


def test_clock_mapper_drift_reported():
    m = ClockMapper(min_samples=10, max_residual_s=1e-6)
    # deriva de 100 ppm
    a = 1.0001
    for i in range(50):
        pa = 1000.0 + i * 0.032
        m.observe(pa, a * pa + 3.0)
    stats = m.stats()
    assert stats["drift_ppm"] is not None
    assert abs(stats["drift_ppm"] - 100.0) < 5.0
