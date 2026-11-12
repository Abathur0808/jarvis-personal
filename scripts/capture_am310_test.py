"""Captura controlada del micrófono AVerMedia AM310 (WASAPI).

MARK 7.10.3-C2: Prueba ejecutable para validar el flujo real de audio
desde el dispositivo físico hasta el remuestreo a 16 kHz.

SEGURIDAD:
- NO abre dispositivos de salida.
- NO reproduce audio.
- NO guarda audio crudo ni muestras de voz.
- NO modifica configuración de producción.
- La captura permanece únicamente en memoria y se descarta.

USO:
    .\.venv\Scripts\python.exe scripts\capture_am310_test.py [--duration 10]
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import sounddevice as sd

from backend.voice.device_manager import DeviceManager
from backend.voice.temporal_diag import TemporalTelemetry, extract_pa_timestamps


@dataclass
class CaptureMetrics:
    """Métricas de la captura controlada."""
    duration_s: float = 0.0
    sample_rate_native: int = 0
    sample_rate_target: int = 16000
    channels: int = 0
    frames_per_callback: int = 0
    callbacks_count: int = 0
    total_samples: int = 0
    total_samples_resampled: int = 0
    clipping_count: int = 0
    clipping_peak: float = 0.0
    peak_amplitude: float = 0.0  # Pico real de la señal (no solo clipping)
    rms_amplitude: float = 0.0   # RMS de la señal
    silence_detected: bool = False  # True si toda la captura es silencio
    nonzero_samples: int = 0     # Muestras distintas de cero
    nan_inf_count: int = 0       # Valores NaN o infinitos detectados
    input_overflow_count: int = 0
    input_underflow_count: int = 0
    priming_count: int = 0
    other_flags_count: int = 0
    callback_intervals_ms: list[float] = field(default_factory=list)
    callback_interval_stats: dict[str, float] = field(default_factory=dict)
    pa_timestamps: dict[str, Any] = field(default_factory=dict)
    resample_ratio: float = 0.0
    resample_error: str | None = None
    stream_opened: bool = False
    stream_closed: bool = False
    errors: list[str] = field(default_factory=list)


class AM310CaptureTest:
    """Prueba de captura controlada del AVerMedia AM310."""

    def __init__(self, duration_s: float = 10.0):
        self.duration_s = duration_s
        self._dm = DeviceManager()
        self._metrics = CaptureMetrics(duration_s=duration_s)
        self._captured_chunks: list[np.ndarray] = []
        self._last_callback_ts: float | None = None
        self._telem = TemporalTelemetry()

    def _find_am310_wasapi(self) -> tuple[int | None, str | None]:
        """Encuentra el índice del AVerMedia AM310 via WASAPI."""
        devices = self._dm.list_devices()
        for d in devices:
            if d.is_input and "am310" in d.name.lower() and "WASAPI" in d.hostapi_name:
                return d.index, d.stable_id
        return None, None

    def _resample_to_16k(self, audio: np.ndarray, src_sr: int) -> np.ndarray:
        """Remuestrea audio de src_sr a 16 kHz usando interpolación lineal."""
        if src_sr == 16000 or audio.size == 0:
            return audio
        n_out = max(1, int(round(len(audio) * 16000 / src_sr)))
        x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        return np.interp(x_new, x_old, audio).astype(np.float32)

    def run(self) -> CaptureMetrics:
        """Ejecuta la captura controlada."""
        # 1. Encontrar el dispositivo
        device_idx, stable_id = self._find_am310_wasapi()
        if device_idx is None:
            self._metrics.errors.append("AM310 WASAPI no encontrado")
            return self._metrics

        self._metrics.stream_opened = True

        # 2. Obtener frecuencia nativa del dispositivo
        try:
            dev_info = sd.query_devices(device_idx)
            native_sr = int(dev_info["default_samplerate"])
            self._metrics.sample_rate_native = native_sr
            self._metrics.channels = int(dev_info["max_input_channels"])
        except Exception as exc:
            self._metrics.errors.append(f"Error al consultar dispositivo: {exc}")
            return self._metrics

        # 3. Configurar callback
        block_size = 512  # ~10.7ms a 48kHz

        def _callback(indata, frames, time_info, status):
            """Callback de captura."""
            nonlocal block_size
            try:
                # Extraer canal mono
                block = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                
                # Detectar clipping y métricas de señal
                if block.size > 0:
                    # Verificar NaN/Inf
                    if not np.all(np.isfinite(block)):
                        self._metrics.nan_inf_count += int(np.sum(~np.isfinite(block)))
                    
                    # Pico real de la señal
                    peak = float(np.max(np.abs(block)))
                    self._metrics.peak_amplitude = max(self._metrics.peak_amplitude, peak)
                    
                    # RMS de la señal
                    rms = float(np.sqrt(np.mean(block ** 2)))
                    self._metrics.rms_amplitude = max(self._metrics.rms_amplitude, rms)
                    
                    # Contar muestras no nulas
                    nonzero = int(np.count_nonzero(block))
                    self._metrics.nonzero_samples += nonzero
                    
                    # Clipping (solo si peak > 1.0)
                    if peak > 1.0:
                        self._metrics.clipping_count += 1
                        self._metrics.clipping_peak = max(self._metrics.clipping_peak, peak)
                
                # Contar flags de PortAudio
                if status is not None:
                    try:
                        if getattr(status, "input_overflow", False):
                            self._metrics.input_overflow_count += 1
                        if getattr(status, "input_underflow", False):
                            self._metrics.input_underflow_count += 1
                        if getattr(status, "priming_output", False):
                            self._metrics.priming_count += 1
                    except Exception:
                        self._metrics.other_flags_count += 1
                
                # Medir intervalo entre callbacks
                now = time.monotonic()
                if self._last_callback_ts is not None:
                    interval_ms = (now - self._last_callback_ts) * 1000
                    self._metrics.callback_intervals_ms.append(interval_ms)
                self._last_callback_ts = now
                
                # Guardar chunk para remuestreo posterior
                self._captured_chunks.append(block.copy())
                self._metrics.callbacks_count += 1
                self._metrics.total_samples += block.size
                self._metrics.frames_per_callback = frames
                
                # Telemetría de PortAudio
                pa_ts = extract_pa_timestamps(time_info)
                if pa_ts:
                    self._telem.record_callback(
                        now,
                        frames=frames,
                        time_info=time_info,
                        status=status,
                    )
            except Exception as exc:
                self._metrics.errors.append(f"Error en callback: {exc}")

        # 4. Abrir stream de entrada
        try:
            stream = sd.InputStream(
                samplerate=native_sr,
                blocksize=block_size,
                device=device_idx,
                channels=1,  # Mono para simplificar
                dtype="float32",
                callback=_callback,
            )
            stream.start()
        except Exception as exc:
            self._metrics.errors.append(f"Error al abrir stream: {exc}")
            self._metrics.stream_opened = False
            return self._metrics

        # 5. Capturar durante la duración especificada
        try:
            time.sleep(self.duration_s)
        except KeyboardInterrupt:
            self._metrics.errors.append("Captura interrumpida por usuario")
        finally:
            # 6. Cerrar stream
            try:
                stream.stop()
                stream.close()
                self._metrics.stream_closed = True
            except Exception as exc:
                self._metrics.errors.append(f"Error al cerrar stream: {exc}")

        # 7. Procesar métricas de intervalos
        if self._metrics.callback_intervals_ms:
            intervals = np.array(self._metrics.callback_intervals_ms)
            self._metrics.callback_interval_stats = {
                "mean_ms": float(np.mean(intervals)),
                "min_ms": float(np.min(intervals)),
                "max_ms": float(np.max(intervals)),
                "std_ms": float(np.std(intervals)),
                "p50_ms": float(np.percentile(intervals, 50)),
                "p95_ms": float(np.percentile(intervals, 95)),
                "p99_ms": float(np.percentile(intervals, 99)),
            }

        # 8. Remuestrear a 16 kHz
        try:
            if self._captured_chunks:
                full_audio = np.concatenate(self._captured_chunks)
                resampled = self._resample_to_16k(full_audio, native_sr)
                self._metrics.total_samples_resampled = resampled.size
                self._metrics.resample_ratio = resampled.size / full_audio.size if full_audio.size > 0 else 0.0
            else:
                self._metrics.resample_error = "No se capturaron muestras"
        except Exception as exc:
            self._metrics.resample_error = str(exc)

        # 9. Obtener timestamps de PortAudio
        try:
            pa_snapshot = self._telem.snapshot()
            self._metrics.pa_timestamps = pa_snapshot
        except Exception as exc:
            self._metrics.errors.append(f"Error al obtener timestamps: {exc}")

        # 10. Limpiar chunks capturados (no guardar audio)
        self._captured_chunks.clear()

        # 11. Determinar si la captura fue silencio
        if self._metrics.total_samples > 0:
            self._metrics.silence_detected = (
                self._metrics.nonzero_samples == 0 or
                self._metrics.peak_amplitude < 1e-6
            )

        return self._metrics

    def print_report(self) -> None:
        """Imprime el informe de la captura."""
        m = self._metrics
        print("=" * 60)
        print("CAPTURA CONTROLADA AM310 — RESULTADOS")
        print("=" * 60)
        print(f"Duración solicitada: {m.duration_s:.1f}s")
        print(f"Frecuencia nativa: {m.sample_rate_native} Hz")
        print(f"Frecuencia objetivo: {m.sample_rate_target} Hz")
        print(f"Canales: {m.channels}")
        print(f"Frames por callback: {m.frames_per_callback}")
        print(f"Callbacks recibidos: {m.callbacks_count}")
        print(f"Muestras totales: {m.total_samples}")
        print(f"Muestras remuestreadas: {m.total_samples_resampled}")
        print(f"Ratio remuestreo: {m.resample_ratio:.4f}")
        print()
        print("--- SEÑAL DE AUDIO ---")
        print(f"Pico real: {m.peak_amplitude:.6f}")
        print(f"RMS: {m.rms_amplitude:.6f}")
        print(f"Muestras no nulas: {m.nonzero_samples}")
        print(f"NaN/Inf detectados: {m.nan_inf_count}")
        print(f"Silencio detectado: {m.silence_detected}")
        print()
        print("--- CLIPPING ---")
        print(f"Clipping detectado: {m.clipping_count} bloques")
        print(f"Pico de clipping: {m.clipping_peak:.4f}")
        print()
        print("--- FLAGS PORTAUDIO ---")
        print(f"Input overflow: {m.input_overflow_count}")
        print(f"Input underflow: {m.input_underflow_count}")
        print(f"Priming output: {m.priming_count}")
        print(f"Otros flags: {m.other_flags_count}")
        print()
        print("--- INTERVALOS ENTRE CALLBACKS ---")
        if m.callback_interval_stats:
            stats = m.callback_interval_stats
            print(f"Media: {stats['mean_ms']:.2f} ms")
            print(f"Mínimo: {stats['min_ms']:.2f} ms")
            print(f"Máximo: {stats['max_ms']:.2f} ms")
            print(f"Desviación estándar: {stats['std_ms']:.2f} ms")
            print(f"P50: {stats['p50_ms']:.2f} ms")
            print(f"P95: {stats['p95_ms']:.2f} ms")
            print(f"P99: {stats['p99_ms']:.2f} ms")
        else:
            print("No hay datos de intervalos")
        print()
        print("--- TIMESTAMPS PORTAUDIO ---")
        if m.pa_timestamps:
            for key, value in m.pa_timestamps.items():
                if isinstance(value, (int, float)):
                    print(f"{key}: {value:.6f}")
                else:
                    print(f"{key}: {value}")
        else:
            print("No hay datos de timestamps")
        print()
        print("--- ESTADO DEL STREAM ---")
        print(f"Stream abierto: {m.stream_opened}")
        print(f"Stream cerrado: {m.stream_closed}")
        print()
        if m.errors:
            print("--- ERRORES ---")
            for err in m.errors:
                print(f"  - {err}")
        print("=" * 60)


def main() -> int:
    """Punto de entrada principal."""
    parser = argparse.ArgumentParser(
        description="Captura controlada del micrófono AVerMedia AM310 (WASAPI)"
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=10.0,
        help="Duración de la captura en segundos (default: 10)",
    )
    args = parser.parse_args()

    print(f"Iniciando captura controlada del AM310 por {args.duration}s...")
    print("NOTA: No se abre salida, no se reproduce audio, no se guarda audio.")
    print()

    test = AM310CaptureTest(duration_s=args.duration)
    metrics = test.run()
    test.print_report()

    # Determinar estado final
    if metrics.errors:
        print("\nESTADO: FAIL (errores detectados)")
        return 1
    elif metrics.clipping_count > 0 or metrics.input_overflow_count > 0:
        print("\nESTADO: WARNING (clipping u overflow detectado)")
        return 2
    elif metrics.callbacks_count == 0:
        print("\nESTADO: FAIL (no se recibieron callbacks)")
        return 1
    elif metrics.silence_detected:
        print("\nESTADO: WARNING (captura silenciosa - sin señal acústica)")
        return 3
    else:
        print("\nESTADO: PASS (captura exitosa con señal)")
        return 0


if __name__ == "__main__":
    sys.exit(main())
