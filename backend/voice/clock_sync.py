"""Mapeo aislado entre el reloj de PortAudio y ``time.monotonic()``.

MARK 7.4 TAREA 1 — Conversión temporal (NO integrada en producción).

PortAudio expone ``current_time`` y ``input_buffer_ada`` /
``output_buffer_dac`` en su propio reloj (segundos). ``time.monotonic()``
es un reloj distinto del SO. NO son intercambiables.

Este módulo implementa una estrategia de calibración de relojes:
- Recoge pares ``(pa_time, monotonic_time)`` observados en callbacks.
- Ajusta un modelo lineal ``monotonic = a * pa_time + b`` por mínimos
  cuadrados.
- Reporta offset, deriva (``a - 1``), residual RMS y estabilidad.
- Solo se considera "listo" cuando hay suficientes muestras y el residual
  es bajo.

NO se usa en el camino de producción del motor full-duplex. Es una
utilidad de diagnóstico para las herramientas de calibración. La decisión
de integrarlo (si alguna vez) requiere evidencia de estabilidad en el
hardware real.
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Any

import numpy as np


class ClockMapper:
    """Calibra y aplica un mapeo lineal PortAudio -> monotonic.

    Uso:
        mapper = ClockMapper()
        # En cada callback, con time_info de PortAudio:
        mapper.observe(pa_time, time.monotonic())
        # Cuando haya suficientes muestras:
        if mapper.ready():
            mono = mapper.pa_to_monotonic(pa_time)
    """

    def __init__(self, max_samples: int = 2048, min_samples: int = 32,
                 max_residual_s: float = 0.001) -> None:
        self._lock = threading.Lock()
        self._max = int(max_samples)
        self._min_samples = int(min_samples)
        self._max_residual = float(max_residual_s)
        self._pairs: deque[tuple[float, float]] = deque(maxlen=self._max)
        self._a: float | None = None
        self._b: float | None = None
        self._residual_rms: float | None = None
        self._residual_max: float | None = None
        self._fitted = False

    def observe(self, pa_time: float, monotonic_time: float) -> None:
        """Registra un par de tiempos. Nunca lanza."""
        try:
            with self._lock:
                self._pairs.append((float(pa_time), float(monotonic_time)))
                self._fitted = False  # invalidar ajuste previo
        except Exception:  # noqa: BLE001
            pass

    def _fit(self) -> None:
        """Ajusta el modelo lineal. Debe llamarse con lock tomado."""
        pairs = list(self._pairs)
        if len(pairs) < self._min_samples:
            self._a = self._b = None
            self._fitted = False
            return
        pa = np.asarray([p[0] for p in pairs], dtype=np.float64)
        mono = np.asarray([p[1] for p in pairs], dtype=np.float64)
        # Rechazar pares no finitos o con rango degenerado.
        if not (np.all(np.isfinite(pa)) and np.all(np.isfinite(mono))):
            self._a = self._b = None
            self._fitted = False
            return
        if float(pa.max() - pa.min()) < 1e-6:
            self._a = self._b = None
            self._fitted = False
            return
        # mínimos cuadrados: mono = a*pa + b
        A = np.vstack([pa, np.ones_like(pa)]).T
        try:
            (a, b), *_ = np.linalg.lstsq(A, mono, rcond=None)
        except Exception:  # noqa: BLE001
            self._a = self._b = None
            self._fitted = False
            return
        pred = a * pa + b
        resid = mono - pred
        self._a = float(a)
        self._b = float(b)
        self._residual_rms = float(np.sqrt(np.mean(resid ** 2)))
        self._residual_max = float(np.max(np.abs(resid)))
        self._fitted = True

    def ready(self) -> bool:
        """True si hay ajuste válido con residual bajo."""
        with self._lock:
            if not self._fitted:
                self._fit()
            if self._a is None or self._residual_rms is None:
                return False
            return self._residual_rms <= self._max_residual

    def pa_to_monotonic(self, pa_time: float) -> float | None:
        """Convierte un tiempo PortAudio a monotonic. None si no listo."""
        with self._lock:
            if not self._fitted:
                self._fit()
            if self._a is None or self._b is None:
                return None
            return float(self._a * float(pa_time) + self._b)

    def monotonic_to_pa(self, monotonic_time: float) -> float | None:
        """Convierte monotonic a PortAudio. None si no listo o a==0."""
        with self._lock:
            if not self._fitted:
                self._fit()
            if self._a is None or self._b is None or abs(self._a) < 1e-12:
                return None
            return float((float(monotonic_time) - self._b) / self._a)

    def stats(self) -> dict[str, Any]:
        """Resumen del ajuste (para diagnóstico)."""
        with self._lock:
            if not self._fitted:
                self._fit()
            return {
                "samples": len(self._pairs),
                "min_samples": self._min_samples,
                "fitted": self._fitted,
                "ready": (
                    self._fitted
                    and self._residual_rms is not None
                    and self._residual_rms <= self._max_residual
                ),
                "a": self._a,
                "b": self._b,
                "drift_ppm": (
                    (self._a - 1.0) * 1e6 if self._a is not None else None
                ),
                "residual_rms_s": self._residual_rms,
                "residual_max_s": self._residual_max,
                "max_residual_s": self._max_residual,
            }

    def reset(self) -> None:
        with self._lock:
            self._pairs.clear()
            self._a = self._b = None
            self._residual_rms = self._residual_max = None
            self._fitted = False
