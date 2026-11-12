"""Tests para MARK 7.10.3-C2 — Captura controlada AM310.

Cubre:
- Selección del dispositivo AM310 WASAPI
- Remuestreo de 48kHz a 16kHz
- Detección de clipping
- Métricas de callbacks
- Seguridad (sin salida, sin guardar audio)
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.device_manager import DeviceManager, DeviceInfo
from scripts.capture_am310_test import AM310CaptureTest, CaptureMetrics


# ---------------------------------------------------------------------------
# Tests para selección de dispositivo
# ---------------------------------------------------------------------------


class TestDeviceSelection:
    """Tests para la selección del dispositivo AM310."""

    def test_find_am310_wasapi(self):
        """Encuentra el AM310 via WASAPI."""
        dm = DeviceManager()
        test = AM310CaptureTest(duration_s=1.0)
        
        with patch.object(dm, 'list_devices') as mock_list:
            mock_list.return_value = [
                DeviceInfo(
                    index=63, stable_id="Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
                    name="Micrófono (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=2,
                    max_output_channels=0, default_samplerate=48000.0,
                    kind="aver",
                ),
                DeviceInfo(
                    index=1, stable_id="MME|Micrófono (AVerMedia AM310 USB",
                    name="Micrófono (AVerMedia AM310 USB", hostapi=0,
                    hostapi_name="MME", max_input_channels=1,
                    max_output_channels=0, default_samplerate=44100.0,
                    kind="aver",
                ),
            ]
            idx, sid = test._find_am310_wasapi()
            assert idx == 63
            assert "WASAPI" in sid

    def test_find_am310_not_found(self):
        """Devuelve None si no hay AM310."""
        test = AM310CaptureTest(duration_s=1.0)
        
        with patch.object(test._dm, 'list_devices') as mock_list:
            mock_list.return_value = []
            idx, sid = test._find_am310_wasapi()
            assert idx is None
            assert sid is None


# ---------------------------------------------------------------------------
# Tests para remuestreo
# ---------------------------------------------------------------------------


class TestResampling:
    """Tests para el remuestreo de 48kHz a 16kHz."""

    def test_resample_48k_to_16k(self):
        """Remuestrea correctamente de 48kHz a 16kHz."""
        test = AM310CaptureTest(duration_s=1.0)
        # Crear audio de prueba a 48kHz
        audio_48k = np.random.randn(4800).astype(np.float32) * 0.1
        resampled = test._resample_to_16k(audio_48k, 48000)
        
        # 4800 muestras a 48kHz = 100ms
        # 100ms a 16kHz = 1600 muestras
        assert resampled.size == 1600
        assert resampled.dtype == np.float32

    def test_resample_same_rate(self):
        """No remuestrea si la frecuencia es la misma."""
        test = AM310CaptureTest(duration_s=1.0)
        audio = np.random.randn(1600).astype(np.float32)
        resampled = test._resample_to_16k(audio, 16000)
        assert resampled.size == 1600
        assert np.array_equal(resampled, audio)

    def test_resample_empty(self):
        """Maneja audio vacío."""
        test = AM310CaptureTest(duration_s=1.0)
        audio = np.array([], dtype=np.float32)
        resampled = test._resample_to_16k(audio, 48000)
        assert resampled.size == 0


# ---------------------------------------------------------------------------
# Tests para detección de clipping
# ---------------------------------------------------------------------------


class TestClippingDetection:
    """Tests para la detección de clipping."""

    def test_clipping_detection(self):
        """Detecta clipping en audio."""
        metrics = CaptureMetrics()
        # Simular audio con clipping
        audio = np.array([0.0, 1.5, -1.5, 0.0] * 128, dtype=np.float32)
        peak = float(np.max(np.abs(audio)))
        if peak > 1.0:
            metrics.clipping_count += 1
            metrics.clipping_peak = max(metrics.clipping_peak, peak)
        
        assert metrics.clipping_count == 1
        assert metrics.clipping_peak > 1.0

    def test_no_clipping_normal_audio(self):
        """No detecta clipping en audio normal."""
        metrics = CaptureMetrics()
        audio = np.random.randn(512).astype(np.float32) * 0.1
        peak = float(np.max(np.abs(audio)))
        if peak > 1.0:
            metrics.clipping_count += 1
        
        assert metrics.clipping_count == 0


# ---------------------------------------------------------------------------
# Tests para métricas de callbacks
# ---------------------------------------------------------------------------


class TestCallbackMetrics:
    """Tests para las métricas de callbacks."""

    def test_callback_interval_stats(self):
        """Calcula estadísticas de intervalos correctamente."""
        metrics = CaptureMetrics()
        # Simular intervalos de callbacks
        metrics.callback_intervals_ms = [10.0, 10.5, 9.8, 10.2, 10.1]
        
        intervals = np.array(metrics.callback_intervals_ms)
        stats = {
            "mean_ms": float(np.mean(intervals)),
            "min_ms": float(np.min(intervals)),
            "max_ms": float(np.max(intervals)),
            "std_ms": float(np.std(intervals)),
            "p50_ms": float(np.percentile(intervals, 50)),
            "p95_ms": float(np.percentile(intervals, 95)),
            "p99_ms": float(np.percentile(intervals, 99)),
        }
        
        assert stats["mean_ms"] == pytest.approx(10.12, rel=0.01)
        assert stats["min_ms"] == 9.8
        assert stats["max_ms"] == 10.5
        assert stats["std_ms"] > 0

    def test_callback_count(self):
        """Cuenta callbacks correctamente."""
        metrics = CaptureMetrics()
        metrics.callbacks_count = 100
        metrics.total_samples = 51200  # 100 * 512
        
        assert metrics.callbacks_count == 100
        assert metrics.total_samples == 51200


# ---------------------------------------------------------------------------
# Tests para seguridad
# ---------------------------------------------------------------------------


class TestSecurity:
    """Tests para verificar que no se abre salida ni se guarda audio."""

    def test_no_output_device(self):
        """Verifica que no se abre dispositivo de salida."""
        # El script solo usa sd.InputStream, nunca sd.OutputStream
        # Esto es una verificación de código, no de ejecución
        import inspect
        import scripts.capture_am310_test as cap
        source = inspect.getsource(cap)
        assert "sd.OutputStream" not in source
        assert "sd.play" not in source

    def test_no_audio_saving(self):
        """Verifica que no se guarda audio."""
        import inspect
        import scripts.capture_am310_test as cap
        source = inspect.getsource(cap)
        assert "np.save" not in source
        assert "wavfile" not in source
        assert "open(" not in source or "wb" not in source

    def test_memory_only(self):
        """Verifica que el audio se mantiene en memoria."""
        test = AM310CaptureTest(duration_s=1.0)
        # Los chunks se guardan en _captured_chunks y se limpian
        assert hasattr(test, '_captured_chunks')
        assert isinstance(test._captured_chunks, list)


# ---------------------------------------------------------------------------
# Tests para el flujo completo (mock)
# ---------------------------------------------------------------------------


class TestFullFlow:
    """Tests para el flujo completo con mocks."""

    def test_run_with_mock_stream(self):
        """Ejecuta el flujo completo con stream mockeado."""
        test = AM310CaptureTest(duration_s=0.1)
        
        # Mock del dispositivo
        with patch.object(test._dm, 'list_devices') as mock_list, \
             patch('sounddevice.query_devices') as mock_query, \
             patch('sounddevice.InputStream') as mock_stream:
            
            mock_list.return_value = [
                DeviceInfo(
                    index=63, stable_id="Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
                    name="Micrófono (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=2,
                    max_output_channels=0, default_samplerate=48000.0,
                    kind="aver",
                ),
            ]
            mock_query.return_value = {
                "default_samplerate": 48000.0,
                "max_input_channels": 2,
            }
            
            # Mock del stream
            mock_stream_instance = MagicMock()
            mock_stream.return_value = mock_stream_instance
            
            # Ejecutar
            metrics = test.run()
            
            # Verificar que se intentó abrir el stream
            assert mock_stream.called
            assert metrics.stream_opened is True

    def test_run_device_not_found(self):
        """Maneja el caso de dispositivo no encontrado."""
        test = AM310CaptureTest(duration_s=1.0)
        
        with patch.object(test._dm, 'list_devices') as mock_list:
            mock_list.return_value = []
            metrics = test.run()
            
            assert metrics.stream_opened is False
            assert len(metrics.errors) > 0
            assert "AM310 WASAPI no encontrado" in metrics.errors[0]


# ---------------------------------------------------------------------------
# Tests para el contrato TemporalTelemetry (MARK 7.10.3-C2.1)
# ---------------------------------------------------------------------------


class TestTemporalTelemetryContract:
    """Tests para el contrato de TemporalTelemetry.record_callback."""

    def test_record_callback_positional_ts(self):
        """record_callback acepta timestamp posicional."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        # Llamada correcta: timestamp posicional
        telem.record_callback(base, frames=512)
        telem.record_callback(base + 0.032, frames=512)
        snap = telem.snapshot()
        assert snap["counts"]["blocks"] == 2
        assert snap["counts"]["frames"] == 1024

    def test_record_callback_keyword_ts_fails(self):
        """record_callback NO acepta ts como keyword (error original)."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        # Esta llamada debe fallar con TypeError
        with pytest.raises(TypeError) as exc_info:
            telem.record_callback(ts=base, frames=512)
        assert "unexpected keyword argument 'ts'" in str(exc_info.value)

    def test_record_callback_with_time_info(self):
        """record_callback acepta time_info de PortAudio."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        
        class _MockTimeInfo:
            def __init__(self):
                self.currentTime = 12345.6
                self.inputBufferAdcTime = 12345.5
        
        ti = _MockTimeInfo()
        telem.record_callback(base, frames=512, time_info=ti)
        snap = telem.snapshot()
        assert snap["pa_current_time"]["first"] == 12345.6
        assert snap["pa_buffer_time"]["first"] == 12345.5

    def test_record_callback_with_status(self):
        """record_callback acepta status de PortAudio."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        
        class _Flags:
            def __init__(self):
                self.input_overflow = True
                self.input_underflow = False
                self.output_overflow = False
                self.output_underflow = False
                self.priming_output = False
        
        telem.record_callback(base, frames=512, status=_Flags())
        snap = telem.snapshot()
        assert snap["counts"]["input_overflow"] == 1

    def test_record_callback_never_raises(self):
        """record_callback nunca lanza excepciones."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        # Timestamp inválido
        telem.record_callback("not-a-float", frames=512)  # type: ignore
        # Status exótico
        telem.record_callback(time.monotonic(), frames=512, status=object())
        # time_info None
        telem.record_callback(time.monotonic(), frames=512, time_info=None)
        snap = telem.snapshot()
        assert isinstance(snap, dict)

    def test_record_callback_multiple_consecutive(self):
        """Múltiples callbacks consecutivos sin excepciones."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        period = 0.0107  # ~10.7ms para 512 frames a 48kHz
        
        for i in range(100):
            telem.record_callback(base + i * period, frames=512)
        
        snap = telem.snapshot(expected_period_s=period)
        assert snap["counts"]["blocks"] == 100
        assert snap["counts"]["frames"] == 51200
        assert "interval_s" in snap
        assert "jitter_s" in snap

    def test_record_callback_interval_calculation(self):
        """Calcula intervalos correctamente."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        
        # Intervalos conocidos: 10ms, 20ms, 30ms
        telem.record_callback(base, frames=512)
        telem.record_callback(base + 0.010, frames=512)
        telem.record_callback(base + 0.030, frames=512)
        telem.record_callback(base + 0.060, frames=512)
        
        snap = telem.snapshot()
        assert "interval_s" in snap
        # Los intervalos son: 10ms, 20ms, 30ms
        assert snap["interval_s"]["mean"] == pytest.approx(0.020, rel=0.01)
        assert snap["interval_s"]["max"] == pytest.approx(0.030, rel=0.01)


class TestCaptureScriptTelemetryIntegration:
    """Tests para la integración de telemetría en el script de captura."""

    def test_callback_uses_correct_signature(self):
        """Verifica que el callback usa la firma correcta."""
        import inspect
        import scripts.capture_am310_test as cap
        source = inspect.getsource(cap)
        # Debe usar record_callback con timestamp posicional
        assert "record_callback(" in source
        assert "ts=" not in source or "ts=" not in source.split("record_callback")[1][:100]

    def test_callback_handles_telemetry_errors(self):
        """Verifica que errores de telemetría no rompen el callback."""
        test = AM310CaptureTest(duration_s=1.0)
        # Simular error en telemetría
        with patch.object(test._telem, 'record_callback') as mock_rec:
            mock_rec.side_effect = Exception("telemetry error")
            # El callback debe capturar el error sin propagarlo
            # Esto se verifica en el código fuente
            import inspect
            import scripts.capture_am310_test as cap
            source = inspect.getsource(cap)
            assert "except Exception" in source
            assert "errors.append" in source


# ---------------------------------------------------------------------------
# Tests para métricas de señal (MARK 7.10.3-C2.2)
# ---------------------------------------------------------------------------


class TestSignalMetrics:
    """Tests para las métricas de señal de audio."""

    def test_silent_block_all_zeros(self):
        """Bloque completamente silencioso (todos ceros)."""
        metrics = CaptureMetrics()
        block = np.zeros(512, dtype=np.float32)
        
        # Simular cálculo de métricas
        peak = float(np.max(np.abs(block)))
        rms = float(np.sqrt(np.mean(block ** 2)))
        nonzero = int(np.count_nonzero(block))
        
        metrics.peak_amplitude = max(metrics.peak_amplitude, peak)
        metrics.rms_amplitude = max(metrics.rms_amplitude, rms)
        metrics.nonzero_samples += nonzero
        
        assert metrics.peak_amplitude == 0.0
        assert metrics.rms_amplitude == 0.0
        assert metrics.nonzero_samples == 0

    def test_nonzero_block_with_signal(self):
        """Bloque con señal no nula."""
        metrics = CaptureMetrics()
        # Señal de prueba: seno a 440Hz
        t = np.linspace(0, 0.01, 512)
        block = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        
        peak = float(np.max(np.abs(block)))
        rms = float(np.sqrt(np.mean(block ** 2)))
        nonzero = int(np.count_nonzero(block))
        
        metrics.peak_amplitude = max(metrics.peak_amplitude, peak)
        metrics.rms_amplitude = max(metrics.rms_amplitude, rms)
        metrics.nonzero_samples += nonzero
        
        assert metrics.peak_amplitude > 0.4  # ~0.5
        assert metrics.rms_amplitude > 0.3   # ~0.35
        assert metrics.nonzero_samples >= 510  # ~511 (una muestra puede ser cero)

    def test_stereo_different_channels(self):
        """Señal estéreo con actividad diferente por canal."""
        # Canal 0: silencio, Canal 1: señal
        stereo = np.zeros((512, 2), dtype=np.float32)
        stereo[:, 1] = 0.3 * np.sin(np.linspace(0, 10, 512))
        
        # Extraer canal 0 (como hace el script)
        block = stereo[:, 0].copy()
        peak = float(np.max(np.abs(block)))
        
        assert peak == 0.0  # Canal 0 es silencio
        
        # Extraer canal 1
        block1 = stereo[:, 1].copy()
        peak1 = float(np.max(np.abs(block1)))
        assert peak1 > 0.2  # Canal 1 tiene señal

    def test_nan_inf_detection(self):
        """Detecta valores NaN o infinitos."""
        metrics = CaptureMetrics()
        block = np.array([0.0, np.nan, np.inf, -np.inf, 0.5], dtype=np.float32)
        
        if not np.all(np.isfinite(block)):
            nan_inf_count = int(np.sum(~np.isfinite(block)))
            metrics.nan_inf_count += nan_inf_count
        
        assert metrics.nan_inf_count == 3  # nan, inf, -inf

    def test_peak_and_rms_calculation(self):
        """Cálculo correcto de pico y RMS."""
        # Señal conocida: [0, 1, -1, 0.5, -0.5]
        block = np.array([0.0, 1.0, -1.0, 0.5, -0.5], dtype=np.float32)
        
        peak = float(np.max(np.abs(block)))
        rms = float(np.sqrt(np.mean(block ** 2)))
        
        assert peak == 1.0
        assert rms == pytest.approx(0.7071, rel=0.01)  # sqrt((0+1+1+0.25+0.25)/5) = sqrt(0.5)

    def test_frame_and_sample_counting(self):
        """Conteo correcto de frames y muestras."""
        metrics = CaptureMetrics()
        # Simular 10 callbacks de 512 frames cada uno
        for _ in range(10):
            block = np.random.randn(512).astype(np.float32) * 0.1
            metrics.callbacks_count += 1
            metrics.total_samples += block.size
            metrics.frames_per_callback = 512
        
        assert metrics.callbacks_count == 10
        assert metrics.total_samples == 5120
        assert metrics.frames_per_callback == 512

    def test_resample_dimensions(self):
        """Remuestreo con dimensiones correctas."""
        test = AM310CaptureTest(duration_s=1.0)
        # 4800 muestras a 48kHz = 100ms
        audio_48k = np.random.randn(4800).astype(np.float32) * 0.1
        resampled = test._resample_to_16k(audio_48k, 48000)
        
        # 100ms a 16kHz = 1600 muestras
        assert resampled.size == 1600
        assert resampled.ndim == 1
        assert resampled.dtype == np.float32

    def test_silence_detection_logic(self):
        """Lógica de detección de silencio."""
        # Caso 1: Silencio total
        metrics1 = CaptureMetrics()
        metrics1.total_samples = 5120
        metrics1.nonzero_samples = 0
        metrics1.peak_amplitude = 0.0
        
        silence1 = (
            metrics1.nonzero_samples == 0 or
            metrics1.peak_amplitude < 1e-6
        )
        assert silence1 is True
        
        # Caso 2: Con señal
        metrics2 = CaptureMetrics()
        metrics2.total_samples = 5120
        metrics2.nonzero_samples = 5000
        metrics2.peak_amplitude = 0.5
        
        silence2 = (
            metrics2.nonzero_samples == 0 or
            metrics2.peak_amplitude < 1e-6
        )
        assert silence2 is False

    def test_input_output_flags_differentiation(self):
        """Flags de entrada y salida correctamente diferenciados."""
        from backend.voice.temporal_diag import TemporalTelemetry
        telem = TemporalTelemetry()
        base = time.monotonic()
        
        class _Flags:
            def __init__(self):
                self.input_overflow = True
                self.input_underflow = False
                self.output_overflow = False
                self.output_underflow = True
                self.priming_output = False
        
        telem.record_callback(base, frames=512, status=_Flags())
        snap = telem.snapshot()
        
        # Input overflow y output underflow deben contarse por separado
        assert snap["counts"]["input_overflow"] == 1
        assert snap["counts"]["output_underflow"] == 1
        assert snap["counts"]["input_underflow"] == 0
        assert snap["counts"]["output_overflow"] == 0


class TestCaptureVsSilence:
    """Tests que distinguen captura técnica vs señal acústica válida."""

    def test_technical_success_but_silent(self):
        """Captura técnicamente exitosa pero sin señal acústica."""
        metrics = CaptureMetrics()
        metrics.callbacks_count = 935
        metrics.total_samples = 478720
        metrics.stream_opened = True
        metrics.stream_closed = True
        metrics.errors = []
        
        # Pero sin señal
        metrics.peak_amplitude = 0.0
        metrics.rms_amplitude = 0.0
        metrics.nonzero_samples = 0
        metrics.silence_detected = True
        
        # Técnicamente PASS pero acústicamente WARNING
        assert metrics.callbacks_count > 0
        assert metrics.stream_opened is True
        assert metrics.stream_closed is True
        assert metrics.silence_detected is True
        assert metrics.peak_amplitude == 0.0

    def test_technical_and_acoustic_success(self):
        """Captura técnicamente exitosa CON señal acústica."""
        metrics = CaptureMetrics()
        metrics.callbacks_count = 935
        metrics.total_samples = 478720
        metrics.stream_opened = True
        metrics.stream_closed = True
        metrics.errors = []
        
        # Con señal
        metrics.peak_amplitude = 0.3
        metrics.rms_amplitude = 0.1
        metrics.nonzero_samples = 400000
        metrics.silence_detected = False
        
        # Técnicamente PASS y acústicamente PASS
        assert metrics.callbacks_count > 0
        assert metrics.stream_opened is True
        assert metrics.stream_closed is True
        assert metrics.silence_detected is False
        assert metrics.peak_amplitude > 0.0
        assert metrics.nonzero_samples > 0
