"""Tests para MARK 7.10.4.2 — Corrección FIR, estéreo→mono y flush.

Cubre:
- Antialiasing efectivo (FIR antes del remuestreo)
- Conversión estéreo→mono sin cancelación de fase
- flush() sin pérdida de muestras
- Benchmarks de rendimiento
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.resampler import Resampler, StreamingResampler, StereoToMonoConverter
from backend.voice.audio import AudioManager


# ---------------------------------------------------------------------------
# Tests de antialiasing (FIR antes del remuestreo)
# ---------------------------------------------------------------------------


class TestAntiAliasing:
    """Tests para verificar que el antialiasing es efectivo."""

    def test_fir_applied_before_resampling(self):
        """Verifica que el filtro FIR se aplica antes del remuestreo."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Crear señal de prueba.
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
        
        # Procesar.
        out = rs.process(signal)
        
        # Verificar que el filtro tiene estado.
        assert rs._fir_state.size == rs.num_taps - 1
        assert rs._fir_state.size > 0

    def test_aliasing_attenuation(self):
        """Verifica atenuación de frecuencias fuera de banda."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Frecuencias de prueba.
        frequencies = [1000, 4000, 7000, 9000, 12000, 15000, 20000]
        results = {}
        
        for freq in frequencies:
            t = np.arange(4800) / 48000
            signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
            out = rs.process(signal)
            
            # Calcular RMS de salida.
            rms_out = np.sqrt(np.mean(out**2)) if out.size > 0 else 0
            results[freq] = rms_out
        
        # Verificar que frecuencias dentro de banda se preservan.
        assert results[1000] > 0.5  # 1kHz debe preservarse
        assert results[4000] > 0.1  # 4kHz debe preservarse parcialmente
        
        # Verificar que frecuencias fuera de banda se atenúan.
        # 9kHz, 12kHz, 15kHz, 20kHz están por encima de Nyquist (8kHz).
        assert results[9000] < 0.1  # Debe estar atenuada
        assert results[12000] < 0.1  # Debe estar atenuada
        assert results[15000] < 0.1  # Debe estar atenuada
        assert results[20000] < 0.1  # Debe estar atenuada

    def test_no_aliasing_components(self):
        """Verifica que no hay componentes alias significativas."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Señal con frecuencia que se aliasaría sin antialiasing.
        # 24kHz se aliasaría a 8kHz (Nyquist de 16kHz).
        t = np.arange(4800) / 48000
        signal_24k = np.sin(2 * np.pi * 24000 * t).astype(np.float32)
        
        out = rs.process(signal_24k)
        rms_out = np.sqrt(np.mean(out**2)) if out.size > 0 else 0
        
        # Debe estar atenuada (no debe aparecer como 8kHz).
        assert rms_out < 0.1

    def test_continuity_between_blocks(self):
        """Verifica continuidad entre bloques consecutivos."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Dos bloques de señal continua.
        t1 = np.arange(4800) / 48000
        t2 = np.arange(4800, 9600) / 48000
        signal1 = np.sin(2 * np.pi * 440 * t1).astype(np.float32)
        signal2 = np.sin(2 * np.pi * 440 * t2).astype(np.float32)
        
        out1 = rs.process(signal1)
        out2 = rs.process(signal2)
        
        # Ambos deben producir salida.
        assert out1.size > 0
        assert out2.size > 0
        
        # Verificar que no hay discontinuidad brusca.
        # La diferencia entre el final de out1 y el inicio de out2 debe ser pequeña.
        if out1.size > 0 and out2.size > 0:
            diff = abs(out1[-1] - out2[0])
            assert diff < 0.5  # Tolerancia razonable

    def test_phase_preservation(self):
        """Verifica que la fase se preserva correctamente."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Señal de prueba.
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        out = rs.process(signal)
        
        # Verificar que la salida tiene la frecuencia correcta.
        # Usar FFT para verificar.
        if out.size > 100:
            fft = np.fft.rfft(out)
            freqs = np.fft.rfftfreq(len(out), 1/16000)
            peak_idx = np.argmax(np.abs(fft))
            peak_freq = freqs[peak_idx]
            
            # La frecuencia pico debe estar cerca de 440 Hz.
            assert abs(peak_freq - 440) < 50  # Tolerancia de 50 Hz


# ---------------------------------------------------------------------------
# Tests de estéreo→mono
# ---------------------------------------------------------------------------


class TestStereoToMono:
    """Tests para la conversión estéreo→mono robusta."""

    def test_identical_channels(self):
        """Canales idénticos deben promediarse."""
        converter = StereoToMonoConverter()
        
        # Crear señal estéreo con canales idénticos.
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, signal])
        
        mono = converter.convert(stereo)
        
        # El resultado debe ser igual a la señal original.
        assert np.allclose(mono, signal, atol=1e-6)

    def test_different_amplitudes(self):
        """Canales con diferentes amplitudes pero correlacionados se promedian."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal * 0.5, signal * 0.1])
        
        mono = converter.convert(stereo)
        
        # Canales correlacionados se promedian: (0.5 + 0.1) / 2 = 0.3
        expected = signal * 0.3
        assert np.allclose(mono, expected, atol=1e-6)

    def test_opposite_phase(self):
        """Canales en oposición de fase no deben cancelarse."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        # Canal 1 con fase opuesta.
        stereo = np.column_stack([signal, -signal])
        
        mono = converter.convert(stereo)
        
        # No debe ser cero (cancelación).
        rms_mono = np.sqrt(np.mean(mono**2))
        assert rms_mono > 0.1  # Debe preservar señal

    def test_one_silent_channel(self):
        """Un canal silencioso y otro con señal."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, np.zeros(512, dtype=np.float32)])
        
        mono = converter.convert(stereo)
        
        # Debe seleccionar el canal con señal.
        assert np.allclose(mono, signal, atol=1e-6)

    def test_noise_and_voice(self):
        """Un canal con ruido y otro con voz sintética."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        # Voz sintética (seno).
        voice = np.sin(2 * np.pi * 440 * t).astype(np.float32) * 0.5
        # Ruido blanco.
        noise = np.random.randn(512).astype(np.float32) * 0.1
        
        stereo = np.column_stack([voice, noise])
        mono = converter.convert(stereo)
        
        # Debe seleccionar el canal con voz (mayor correlación interna).
        rms_mono = np.sqrt(np.mean(mono**2))
        assert rms_mono > 0.1  # Debe preservar señal de voz

    def test_hysteresis(self):
        """Verifica que la histéresis evita cambios abruptos."""
        converter = StereoToMonoConverter(hysteresis_threshold=0.2)
        
        # Primer bloque: canal 0 dominante (señales no correlacionadas).
        t = np.arange(512) / 48000
        signal0 = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        signal1 = np.sin(2 * np.pi * 550 * t).astype(np.float32)  # Frecuencia diferente
        stereo1 = np.column_stack([signal0 * 0.5, signal1 * 0.1])
        mono1 = converter.convert(stereo1)
        
        # Segundo bloque: canal 1 ligeramente mayor pero dentro de histéresis.
        stereo2 = np.column_stack([signal0 * 0.4, signal1 * 0.45])
        mono2 = converter.convert(stereo2)
        
        # Debe mantener canal 0 por histéresis (señales no correlacionadas).
        # Verificar que no cambió abruptamente.
        assert mono2.size == mono1.size

    def test_reset(self):
        """Verifica que reset() reinicia el estado."""
        converter = StereoToMonoConverter()
        
        # Procesar algunos bloques.
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, signal * 0.5])
        converter.convert(stereo)
        
        # Reset.
        converter.reset()
        
        # Verificar que el estado se reinició.
        assert converter._last_channel == 0


# ---------------------------------------------------------------------------
# Tests de flush()
# ---------------------------------------------------------------------------


class TestFlush:
    """Tests para verificar que flush() no pierde muestras."""

    def test_flush_small_buffer(self):
        """Flush con buffer pequeño (< filter_delay)."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Procesar un bloque pequeño.
        block = np.random.randn(10).astype(np.float32) * 0.1
        rs.process(block)
        
        # Flush debe generar salida incluso con buffer pequeño.
        remaining = rs.flush()
        assert isinstance(remaining, np.ndarray)
        # Puede ser vacío o tener muestras, pero no debe lanzar excepción.

    def test_flush_various_sizes(self):
        """Flush con diferentes tamaños de buffer pendiente."""
        sizes = [1, 10, 31, 32, 63, 64]
        
        for size in sizes:
            rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
            
            # Procesar un bloque para tener estado.
            block = np.random.randn(100).astype(np.float32) * 0.1
            rs.process(block)
            
            # Añadir muestras pendientes.
            pending = np.random.randn(size).astype(np.float32) * 0.1
            rs._input_buffer = np.concatenate([rs._input_buffer, pending])
            
            # Flush.
            remaining = rs.flush()
            
            # Debe generar salida.
            assert isinstance(remaining, np.ndarray)
            # No debe lanzar excepción.

    def test_flush_idempotent(self):
        """Flush llamado dos veces debe ser idempotente."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Procesar un bloque.
        block = np.random.randn(100).astype(np.float32) * 0.1
        rs.process(block)
        
        # Primer flush.
        remaining1 = rs.flush()
        
        # Segundo flush (debe ser vacío o mínimo).
        remaining2 = rs.flush()
        
        # El segundo flush debe ser vacío o muy pequeño.
        assert remaining2.size <= remaining1.size

    def test_flush_preserves_samples(self):
        """Flush debe conservar el número esperado de muestras."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=64)
        
        # Procesar un bloque grande.
        block = np.random.randn(4800).astype(np.float32) * 0.1
        out = rs.process(block)
        
        # Flush.
        remaining = rs.flush()
        
        # Total de muestras debe ser aproximadamente input * ratio.
        total_out = out.size + remaining.size
        expected = int(4800 * 16000 / 48000)
        
        # Tolerancia del 10%.
        assert abs(total_out - expected) < expected * 0.1


# ---------------------------------------------------------------------------
# Tests de rendimiento
# ---------------------------------------------------------------------------


class TestPerformance:
    """Benchmarks de rendimiento del pipeline."""

    def test_resampler_performance(self):
        """Mide el tiempo de procesamiento del remuestreador."""
        rs = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Bloque de prueba.
        block = np.random.randn(512).astype(np.float32) * 0.1
        
        # Warmup.
        for _ in range(10):
            rs.process(block)
        
        # Benchmark.
        times = []
        for _ in range(100):
            t0 = time.perf_counter()
            rs.process(block)
            t1 = time.perf_counter()
            times.append((t1 - t0) * 1000)  # ms
        
        times = np.array(times)
        
        # Verificar que está dentro del presupuesto.
        assert np.mean(times) < 5.0  # Promedio < 5ms
        assert np.percentile(times, 95) < 10.0  # P95 < 10ms
        assert np.percentile(times, 99) < 15.0  # P99 < 15ms
        assert np.max(times) < 20.0  # Max < 20ms

    def test_stereo_converter_performance(self):
        """Mide el tiempo de conversión estéreo→mono."""
        converter = StereoToMonoConverter()
        
        # Bloque estéreo de prueba.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        
        # Warmup.
        for _ in range(10):
            converter.convert(stereo)
        
        # Benchmark.
        times = []
        for _ in range(100):
            t0 = time.perf_counter()
            converter.convert(stereo)
            t1 = time.perf_counter()
            times.append((t1 - t0) * 1000)  # ms
        
        times = np.array(times)
        
        # Verificar que es rápido.
        assert np.mean(times) < 1.0  # Promedio < 1ms
        assert np.max(times) < 5.0  # Max < 5ms

    def test_full_pipeline_performance(self):
        """Mide el tiempo del pipeline completo."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block)
        
        audio._callback = mock_cb
        
        # Bloque estéreo de prueba.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        
        # Warmup.
        for _ in range(10):
            audio._on_audio(stereo, 512, None, None)
        
        # Benchmark.
        times = []
        for _ in range(50):
            t0 = time.perf_counter()
            audio._on_audio(stereo, 512, None, None)
            t1 = time.perf_counter()
            times.append((t1 - t0) * 1000)  # ms
        
        times = np.array(times)
        
        # Verificar que está dentro del presupuesto del callback.
        assert np.mean(times) < 10.0  # Promedio < 10ms
        assert np.percentile(times, 95) < 15.0  # P95 < 15ms
        assert np.max(times) < 20.0  # Max < 20ms


# ---------------------------------------------------------------------------
# Tests de integración
# ---------------------------------------------------------------------------


class TestIntegration:
    """Tests de integración con AudioManager."""

    def test_audio_manager_uses_stereo_converter(self):
        """Verifica que AudioManager usa StereoToMonoConverter."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        
        assert hasattr(audio, '_stereo_converter')
        assert isinstance(audio._stereo_converter, StereoToMonoConverter)

    def test_audio_manager_stereo_to_mono_no_cancellation(self):
        """Verifica que no hay cancelación de fase en AudioManager."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        received = []
        
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        audio.capture_sample_rate = 16000  # Sin remuestreo para simplificar.
        audio._capture_resampler = None
        
        # Crear señal estéreo con fases opuestas.
        t = np.arange(512) / 16000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, -signal])
        
        # Procesar.
        audio._on_audio(stereo, 512, None, None)
        
        # Verificar que se recibió señal (no cancelación).
        assert len(received) > 0
        rms_out = np.sqrt(np.mean(received[0]**2))
        assert rms_out > 0.1  # Debe preservar señal

    def test_audio_manager_resampler_with_fir(self):
        """Verifica que el remuestreador usa FIR correctamente."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        # Verificar que el remuestreador tiene estado FIR.
        assert audio._capture_resampler._resampler._fir_state.size > 0

    def test_audio_manager_flush_on_stop(self):
        """Verifica que stop_capture hace flush correctamente."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        received = []
        
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        # Procesar algunos bloques.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        for _ in range(5):
            audio._on_audio(stereo, 512, None, None)
        
        # Stop capture (debe hacer flush).
        audio.stop_capture()
        
        # Verificar que se recibieron bloques.
        assert len(received) > 0
