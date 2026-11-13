"""Telemetría temporal acotada y no bloqueante para callbacks de audio.

MARK 7.4 TAREA 1 — Diagnóstico temporal.

Propósito: medir el comportamiento REAL del callback de entrada/salida de
sounddevice/PortAudio en Windows, sin modificar el motor full-duplex ni
los parámetros de producción.

Mide (todo acotado y no bloqueante):
- Intervalo entre callbacks consecutivos.
- Jitter (intervalo - periodo esperado): media, máx, percentiles.
- Discontinuidades reportadas por PortAudio (overflow/underflow/priming).
- Bloques recibidos y frames procesados.
- Tiempo de procesamiento por bloque (si se aporta).
- Tiempos de PortAudio (``currentTime``, ``inputBufferAdcTime``,
  ``outputBufferDacTime``) si están disponibles, SIN mezclarlos con
  ``time.monotonic()`` (se guardan en crudo para análisis offline).

NO se integra en el camino de producción por defecto: es una utilidad de
diagnóstico que puede conectarse a los callbacks o usarse de forma
independiente en las herramientas de calibración.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

import numpy as np


def extract_pa_timestamps(time_info: Any) -> dict[str, float | None]:
    """Extrae timestamps de PortAudio desde ``time_info`` de sounddevice.

    ``time_info`` es un objeto CFFI ``_CDataBase`` con atributos
    camelCase (``currentTime``, ``inputBufferAdcTime``,
    ``outputBufferDacTime``), NO un diccionario. Este helper es la única
    vía soportada para acceder a ellos; nunca usa ``.get()``.

    Devuelve un dict con claves ``current_time``, ``input_buffer_adc``,
    ``output_buffer_dac``. Cada valor es ``float`` o ``None`` si el
    atributo no existe o es nulo/no finito.
    """
    out: dict[str, float | None] = {
        "current_time": None,
        "input_buffer_adc": None,
        "output_buffer_dac": None,
    }
    if time_info is None:
        return out
    # currentTime -> current_time
    try:
        v = getattr(time_info, "currentTime", None)
        if v is not None:
            fv = float(v)
            if np.isfinite(fv):
                out["current_time"] = fv
    except (AttributeError, TypeError, ValueError):
        pass
    # inputBufferAdcTime -> input_buffer_adc
    try:
        v = getattr(time_info, "inputBufferAdcTime", None)
        if v is not None:
            fv = float(v)
            if np.isfinite(fv):
                out["input_buffer_adc"] = fv
    except (AttributeError, TypeError, ValueError):
        pass
    # outputBufferDacTime -> output_buffer_dac
    try:
        v = getattr(time_info, "outputBufferDacTime", None)
        if v is not None:
            fv = float(v)
            if np.isfinite(fv):
                out["output_buffer_dac"] = fv
    except (AttributeError, TypeError, ValueError):
        pass
    return out


class TemporalTelemetry:
    """Recolector acotado de métricas temporales de callbacks de audio.

    Thread-safe, con secciones críticas mínimas. Los deques están
    acotados (``max_samples``) para no crecer sin límite. ``snapshot()``
    calcula estadísticas bajo lock breve; los callbacks solo añaden.
    """

    def __init__(self, max_samples: int = 4096) -> None:
        self._lock = threading.Lock()
        self._max = int(max_samples)
        # Intervalos entre callbacks consecutivos (s).
        self._intervals: deque[float] = deque(maxlen=self._max)
        # Tiempos de PortAudio en crudo (no mezclados con monotonic).
        self._pa_current: deque[float] = deque(maxlen=self._max)
        self._pa_buffer: deque[float] = deque(maxlen=self._max)
        # Contadores.
        self._blocks = 0
        self._frames = 0
        self._input_overflow = 0
        self._input_underflow = 0
        self._output_overflow = 0
        self._output_underflow = 0
        self._priming = 0
        self._other_flags = 0
        # Tiempo de procesamiento por bloque (s), si se aporta.
        self._proc_times: deque[float] = deque(maxlen=self._max)
        self._last_cb_ts: float | None = None
        self._t0: float | None = None

    # -- registro (llamado desde el callback; debe ser barato) ----------

    def record_callback(
        self,
        monotonic_ts: float,
        *,
        frames: int = 0,
        proc_time_s: float | None = None,
        time_info: Any = None,
        status: Any = None,
        buffer_timestamp: str | None = None,
    ) -> None:
        """Registra un callback. Nunca lanza; acotado y no bloqueante."""
        try:
            ts = float(monotonic_ts)
            with self._lock:
                if self._t0 is None:
                    self._t0 = ts
                if self._last_cb_ts is not None:
                    self._intervals.append(ts - self._last_cb_ts)
                self._last_cb_ts = ts
                self._blocks += 1
                self._frames += int(frames)
                if proc_time_s is not None:
                    self._proc_times.append(float(proc_time_s))
                # PortAudio time_info (crudo, sin conversión).
                # MARK 7.9: time_info es CFFI _CDataBase con atributos
                # camelCase, NO un dict. Usar extract_pa_timestamps.
                if time_info is not None:
                    pa = extract_pa_timestamps(time_info)
                    ct = pa.get("current_time")
                    if ct is not None:
                        self._pa_current.append(ct)
                    # input_buffer_adc para entrada, output_buffer_dac para salida.
                    # Se guarda el que esté disponible (no se mezclan relojes).
                    if buffer_timestamp == "output_buffer_dac":
                        bt = pa.get("output_buffer_dac")
                    elif buffer_timestamp == "input_buffer_adc":
                        bt = pa.get("input_buffer_adc")
                    else:
                        bt = pa.get("input_buffer_adc")
                        if bt is None:
                            bt = pa.get("output_buffer_dac")
                    if bt is not None:
                        self._pa_buffer.append(bt)
                # Flags de PortAudio.
                if status is not None:
                    try:
                        if getattr(status, "input_overflow", False):
                            self._input_overflow += 1
                        if getattr(status, "input_underflow", False):
                            self._input_underflow += 1
                        if getattr(status, "output_overflow", False):
                            self._output_overflow += 1
                        if getattr(status, "output_underflow", False):
                            self._output_underflow += 1
                        if getattr(status, "priming_output", False):
                            self._priming += 1
                    except Exception:  # noqa: BLE001
                        self._other_flags += 1
        except Exception:  # noqa: BLE001 - telemetría nunca rompe audio
            pass

    # -- estadísticas ----------------------------------------------------

    @staticmethod
    def _percentiles(values: list[float]) -> dict[str, float]:
        if not values:
            return {}
        arr = np.asarray(values, dtype=np.float64)
        return {
            "mean": float(arr.mean()),
            "max": float(arr.max()),
            "p50": float(np.percentile(arr, 50)),
            "p95": float(np.percentile(arr, 95)),
            "p99": float(np.percentile(arr, 99)),
        }

    def snapshot(self, expected_period_s: float | None = None) -> dict[str, Any]:
        """Devuelve un resumen acotado. ``expected_period_s`` permite
        calcular jitter (intervalo - periodo esperado)."""
        with self._lock:
            intervals = list(self._intervals)
            proc = list(self._proc_times)
            pa_current = list(self._pa_current)
            pa_buffer = list(self._pa_buffer)
            counts = {
                "blocks": self._blocks,
                "frames": self._frames,
                "input_overflow": self._input_overflow,
                "input_underflow": self._input_underflow,
                "output_overflow": self._output_overflow,
                "output_underflow": self._output_underflow,
                "priming": self._priming,
                "other_flags": self._other_flags,
            }
            t0 = self._t0
        out: dict[str, Any] = {"counts": counts}
        if intervals:
            out["interval_s"] = self._percentiles(intervals)
            if expected_period_s and expected_period_s > 0:
                jitter = [i - expected_period_s for i in intervals]
                out["jitter_s"] = self._percentiles(jitter)
        if proc:
            out["proc_time_s"] = self._percentiles(proc)
        if pa_current:
            out["pa_current_time"] = {
                "n": len(pa_current),
                "first": pa_current[0],
                "last": pa_current[-1],
            }
        if pa_buffer:
            out["pa_buffer_time"] = {
                "n": len(pa_buffer),
                "first": pa_buffer[0],
                "last": pa_buffer[-1],
            }
        if t0 is not None:
            out["elapsed_s"] = round(time.monotonic() - t0, 3)
        return out

    def reset(self) -> None:
        with self._lock:
            self._intervals.clear()
            self._pa_current.clear()
            self._pa_buffer.clear()
            self._proc_times.clear()
            self._blocks = 0
            self._frames = 0
            self._input_overflow = 0
            self._input_underflow = 0
            self._output_overflow = 0
            self._output_underflow = 0
            self._priming = 0
            self._other_flags = 0
            self._last_cb_ts = None
            self._t0 = None
