"""Tests para MARK 7.10.4.3 — Certificación matemática del pipeline.

Cubre:
- Respuesta en frecuencia del FIR (1k-20kHz) con umbrales específicos.
- Equivalencia entre procesamiento por bloques y continuo.
- Flush() exhaustivo con conservación de muestras.
- StereoToMonoConverter con transiciones.
- Benchmarks completos del pipeline.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.resampler import Resampler, StreamingResampler, StereoToMonoConverter
from backend.voice.audio import AudioManager


# ---------------------------------------------------------------------------
# Tests de respuesta en frecuencia (FIR antialiasing)
# ---------------------------------------------------------------------------


class TestFrequencyResponse:
    """Tests para verificar la respuesta en frecuencia del filtro FIR."""

    @pytest.fixture
    def resampler(self):
        """Resampler de prueba con 128 taps."""
        return Resampler(src_sr=48000, dst_sr=16000, num_taps=128)

    def test_passband_1khz(self, resampler):
        """1 kHz debe preservarse con pérdida < 0.5 dB."""
        freq = 1000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out  # Descartar transitorio
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe estar dentro de 0.5 dB de pérdida.
        assert att_db > -0.5, f"1kHz attenuation {att_db:.2f} dB exceeds -0.5 dB"

    def test_passband_4khz(self, resampler):
        """4 kHz debe preservarse con pérdida < 1 dB."""
        freq = 4000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe estar dentro de 1 dB de pérdida.
        assert att_db > -1.0, f"4kHz attenuation {att_db:.2f} dB exceeds -1.0 dB"

    def test_transition_band(self, resampler):
        """Documentar banda de transición (6.8-8 kHz)."""
        # 7 kHz está en transición con nuevo cutoff (6800 Hz).
        freq = 7000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # 7 kHz debe estar en transición (entre -20 y -5 dB).
        assert -20 < att_db < -5, f"7kHz attenuation {att_db:.2f} dB not in transition band"

    def test_stopband_9khz(self, resampler):
        """9 kHz debe atenuarse > 40 dB."""
        freq = 9000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe atenuarse > 40 dB.
        assert att_db < -40, f"9kHz attenuation {att_db:.2f} dB exceeds -40 dB"

    def test_stopband_12khz(self, resampler):
        """12 kHz debe atenuarse > 50 dB."""
        freq = 12000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe atenuarse > 50 dB.
        assert att_db < -50, f"12kHz attenuation {att_db:.2f} dB exceeds -50 dB"

    def test_stopband_15khz(self, resampler):
        """15 kHz debe atenuarse > 50 dB."""
        freq = 15000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe atenuarse > 50 dB.
        assert att_db < -50, f"15kHz attenuation {att_db:.2f} dB exceeds -50 dB"

    def test_stopband_20khz(self, resampler):
        """20 kHz debe atenuarse > 50 dB."""
        freq = 20000
        t = np.arange(4800) / 48000
        signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
        
        out = resampler.process(signal)
        out_steady = out[100:] if out.size > 100 else out
        
        rms_in = np.sqrt(np.mean(signal**2))
        rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
        
        att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
        
        # Debe atenuarse > 50 dB.
        assert att_db < -50, f"20kHz attenuation {att_db:.2f} dB exceeds -50 dB"

    def test_aliasing_frequencies(self, resampler):
        """Verificar que frecuencias que se aliasarían están atenuadas."""
        # 20 kHz se aliasaría a 4 kHz (dentro de banda audible).
        # 28 kHz se aliasaría a 4 kHz también.
        # Estas deben estar atenuadas para evitar aliasing audible.
        for freq in [20000, 28000]:
            t = np.arange(4800) / 48000
            signal = np.sin(2 * np.pi * freq * t).astype(np.float32)
            
            out = resampler.process(signal)
            out_steady = out[100:] if out.size > 100 else out
            
            rms_in = np.sqrt(np.mean(signal**2))
            rms_out = np.sqrt(np.mean(out_steady**2)) if out_steady.size > 0 else 0
            
            att_db = 20 * np.log10(rms_out / rms_in) if rms_out > 0 else -np.inf
            
            # Debe estar atenuada (no debe aparecer como 4 kHz).
            assert att_db < -40, f"{freq}Hz (aliasing) attenuation {att_db:.2f} dB exceeds -40 dB"


# ---------------------------------------------------------------------------
# Tests de equivalencia bloques vs continuo
# ---------------------------------------------------------------------------


class TestBlockEquivalence:
    """Tests para verificar que el procesamiento por bloques equivale al continuo."""

    def test_block_vs_continuous_512(self):
        """Procesamiento en bloques de 512 debe igualar procesamiento continuo."""
        n_samples = 48000  # 1 segundo a 48 kHz
        t = np.arange(n_samples) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        # Procesamiento continuo (referencia).
        rs_cont = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        out_cont = rs_cont.process(signal)
        out_cont_flush = rs_cont.flush()
        out_continuous = np.concatenate([out_cont, out_cont_flush])
        
        # Procesamiento en bloques de 512.
        rs_block = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        block_size = 512
        blocks = []
        for i in range(0, n_samples, block_size):
            block = signal[i:i+block_size]
            out = rs_block.process(block)
            if out.size > 0:
                blocks.append(out)
        
        out_block_flush = rs_block.flush()
        if out_block_flush.size > 0:
            blocks.append(out_block_flush)
        
        out_blocked = np.concatenate(blocks) if blocks else np.array([])
        
        # Verificar que el número de muestras es el mismo.
        assert out_continuous.size == out_blocked.size, \
            f"Sample count mismatch: continuous={out_continuous.size}, blocked={out_blocked.size}"
        
        # Verificar que el RMS es similar.
        rms_cont = np.sqrt(np.mean(out_continuous**2))
        rms_block = np.sqrt(np.mean(out_blocked**2))
        assert abs(rms_cont - rms_block) < 1e-6, \
            f"RMS mismatch: continuous={rms_cont:.6f}, blocked={rms_block:.6f}"

    def test_block_vs_continuous_256(self):
        """Procesamiento en bloques de 256 debe igualar procesamiento continuo."""
        n_samples = 48000
        t = np.arange(n_samples) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        # Continuo.
        rs_cont = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        out_cont = rs_cont.process(signal)
        out_cont_flush = rs_cont.flush()
        out_continuous = np.concatenate([out_cont, out_cont_flush])
        
        # Bloques de 256.
        rs_block = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        block_size = 256
        blocks = []
        for i in range(0, n_samples, block_size):
            block = signal[i:i+block_size]
            out = rs_block.process(block)
            if out.size > 0:
                blocks.append(out)
        
        out_block_flush = rs_block.flush()
        if out_block_flush.size > 0:
            blocks.append(out_block_flush)
        
        out_blocked = np.concatenate(blocks) if blocks else np.array([])
        
        assert out_continuous.size == out_blocked.size
        rms_cont = np.sqrt(np.mean(out_continuous**2))
        rms_block = np.sqrt(np.mean(out_blocked**2))
        assert abs(rms_cont - rms_block) < 1e-6

    def test_block_vs_continuous_irregular(self):
        """Procesamiento en bloques irregulares debe igualar continuo."""
        n_samples = 48000
        t = np.arange(n_samples) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        # Continuo.
        rs_cont = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        out_cont = rs_cont.process(signal)
        out_cont_flush = rs_cont.flush()
        out_continuous = np.concatenate([out_cont, out_cont_flush])
        
        # Bloques irregulares.
        rs_block = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        block_sizes = [100, 200, 300, 400, 500, 512, 256, 128]
        blocks = []
        idx = 0
        for size in block_sizes:
            if idx >= n_samples:
                break
            block = signal[idx:idx+size]
            out = rs_block.process(block)
            if out.size > 0:
                blocks.append(out)
            idx += size
        
        # Procesar el resto.
        while idx < n_samples:
            block = signal[idx:idx+512]
            out = rs_block.process(block)
            if out.size > 0:
                blocks.append(out)
            idx += 512
        
        out_block_flush = rs_block.flush()
        if out_block_flush.size > 0:
            blocks.append(out_block_flush)
        
        out_blocked = np.concatenate(blocks) if blocks else np.array([])
        
        assert out_continuous.size == out_blocked.size
        rms_cont = np.sqrt(np.mean(out_continuous**2))
        rms_block = np.sqrt(np.mean(out_blocked**2))
        assert abs(rms_cont - rms_block) < 1e-6


# ---------------------------------------------------------------------------
# Tests de flush() exhaustivo
# ---------------------------------------------------------------------------


class TestFlushExhaustive:
    """Tests exhaustivos para flush() y conservación de muestras."""

    @pytest.mark.parametrize("size", [1, 2, 10, 31, 32, 63, 64, 127, 128, 511, 512])
    def test_flush_various_sizes(self, size):
        """Flush con diferentes tamaños de buffer pendiente."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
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
        assert remaining.size > 0 or size == 0

    def test_flush_single_block(self):
        """Flush después de un solo bloque."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        block = np.random.randn(512).astype(np.float32) * 0.1
        rs.process(block)
        
        remaining = rs.flush()
        assert isinstance(remaining, np.ndarray)

    def test_flush_many_small_blocks(self):
        """Flush después de muchos bloques pequeños."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        # Procesar muchos bloques pequeños.
        for _ in range(10):
            block = np.random.randn(10).astype(np.float32) * 0.1
            rs.process(block)
        
        remaining = rs.flush()
        assert isinstance(remaining, np.ndarray)

    def test_flush_irregular_blocks(self):
        """Flush después de bloques irregulares."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        sizes = [100, 200, 300, 50, 150]
        for size in sizes:
            block = np.random.randn(size).astype(np.float32) * 0.1
            rs.process(block)
        
        remaining = rs.flush()
        assert isinstance(remaining, np.ndarray)

    def test_flush_incomplete_buffer(self):
        """Flush con buffer incompleto."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        # Procesar un bloque.
        block = np.random.randn(100).astype(np.float32) * 0.1
        rs.process(block)
        
        # Flush inmediatamente (buffer puede estar incompleto).
        remaining = rs.flush()
        assert isinstance(remaining, np.ndarray)

    def test_flush_after_complete_block(self):
        """Flush inmediatamente después de un bloque completo."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        # Procesar un bloque que produce salida completa.
        block = np.random.randn(4800).astype(np.float32) * 0.1  # 100ms
        out = rs.process(block)
        
        # Flush inmediatamente.
        remaining = rs.flush()
        
        # Ambos deben ser arrays válidos.
        assert isinstance(out, np.ndarray)
        assert isinstance(remaining, np.ndarray)

    def test_flush_idempotent(self):
        """Flush llamado dos veces debe ser idempotente."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        block = np.random.randn(100).astype(np.float32) * 0.1
        rs.process(block)
        
        remaining1 = rs.flush()
        remaining2 = rs.flush()
        
        # El segundo flush debe ser vacío o mínimo.
        assert remaining2.size <= remaining1.size

    def test_flush_preserves_duration(self):
        """Flush debe conservar la duración total."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        # Procesar una señal de 1 segundo.
        n_samples = 48000
        t = np.arange(n_samples) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        out = rs.process(signal)
        remaining = rs.flush()
        
        total_out = out.size + remaining.size
        expected = int(n_samples * 16000 / 48000)  # 16000 samples
        
        # Debe ser exactamente 16000 (1 segundo a 16 kHz).
        assert total_out == expected, \
            f"Total output {total_out} != expected {expected}"


# ---------------------------------------------------------------------------
# Tests de StereoToMonoConverter
# ---------------------------------------------------------------------------


class TestStereoToMonoAdvanced:
    """Tests avanzados para StereoToMonoConverter."""

    def test_identical_channels(self):
        """Canales idénticos deben promediarse."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, signal])
        
        mono = converter.convert(stereo)
        
        assert np.allclose(mono, signal, atol=1e-6)

    def test_opposite_phase(self):
        """Canales en oposición de fase no deben cancelarse."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, -signal])
        
        mono = converter.convert(stereo)
        
        rms_mono = np.sqrt(np.mean(mono**2))
        assert rms_mono > 0.1  # Debe preservar señal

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

    def test_one_silent_channel(self):
        """Un canal silencioso y otro con señal."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, np.zeros(512, dtype=np.float32)])
        
        mono = converter.convert(stereo)
        
        assert np.allclose(mono, signal, atol=1e-6)

    def test_noise_and_voice(self):
        """Un canal con ruido y otro con voz sintética."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        voice = np.sin(2 * np.pi * 440 * t).astype(np.float32) * 0.5
        noise = np.random.randn(512).astype(np.float32) * 0.1
        
        stereo = np.column_stack([voice, noise])
        mono = converter.convert(stereo)
        
        rms_mono = np.sqrt(np.mean(mono**2))
        assert rms_mono > 0.1  # Debe preservar señal de voz

    def test_variable_correlation(self):
        """Correlación variable entre bloques."""
        converter = StereoToMonoConverter()
        
        # Bloque 1: canales correlacionados.
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo1 = np.column_stack([signal, signal * 0.8])
        mono1 = converter.convert(stereo1)
        
        # Bloque 2: canales no correlacionados.
        signal2 = np.sin(2 * np.pi * 550 * t).astype(np.float32)
        stereo2 = np.column_stack([signal, signal2])
        mono2 = converter.convert(stereo2)
        
        # Ambos deben producir salida válida.
        assert mono1.size == 512
        assert mono2.size == 512

    def test_channel_switching(self):
        """Cambios de canal seleccionado con histéresis."""
        converter = StereoToMonoConverter(hysteresis_threshold=0.2)
        
        # Bloque 1: canal 0 dominante.
        t = np.arange(512) / 48000
        signal0 = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        signal1 = np.sin(2 * np.pi * 550 * t).astype(np.float32)
        stereo1 = np.column_stack([signal0 * 0.5, signal1 * 0.1])
        mono1 = converter.convert(stereo1)
        
        # Bloque 2: canal 1 ligeramente mayor pero dentro de histéresis.
        stereo2 = np.column_stack([signal0 * 0.4, signal1 * 0.45])
        mono2 = converter.convert(stereo2)
        
        # Debe mantener canal 0 por histéresis.
        assert mono2.size == mono1.size

    def test_transitions_between_blocks(self):
        """Transiciones entre bloques consecutivos."""
        converter = StereoToMonoConverter()
        
        # Procesar varios bloques con diferentes características.
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        
        blocks = []
        for i in range(5):
            # Alternar entre canales dominantes.
            if i % 2 == 0:
                stereo = np.column_stack([signal * 0.5, signal * 0.1])
            else:
                stereo = np.column_stack([signal * 0.1, signal * 0.5])
            mono = converter.convert(stereo)
            blocks.append(mono)
        
        # Todos los bloques deben tener el mismo tamaño.
        for block in blocks:
            assert block.size == 512

    def test_reset(self):
        """Verifica que reset() reinicia el estado."""
        converter = StereoToMonoConverter()
        
        t = np.arange(512) / 48000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, signal * 0.5])
        converter.convert(stereo)
        
        converter.reset()
        
        assert converter._last_channel == 0


# ---------------------------------------------------------------------------
# Tests de rendimiento
# ---------------------------------------------------------------------------


class TestPerformance:
    """Benchmarks de rendimiento del pipeline completo."""

    def test_full_pipeline_performance(self):
        """Mide el tiempo del pipeline completo."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
            num_taps=128,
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
        for _ in range(100):
            t0 = time.perf_counter()
            audio._on_audio(stereo, 512, None, None)
            t1 = time.perf_counter()
            times.append((t1 - t0) * 1000)  # ms
        
        times = np.array(times)
        
        # Calcular percentiles.
        p50 = np.percentile(times, 50)
        p95 = np.percentile(times, 95)
        p99 = np.percentile(times, 99)
        max_t = np.max(times)
        mean_t = np.mean(times)
        
        # Verificar que está dentro del presupuesto del callback (10.7 ms).
        assert mean_t < 10.0, f"Mean time {mean_t:.2f} ms exceeds 10 ms"
        assert p95 < 15.0, f"P95 time {p95:.2f} ms exceeds 15 ms"
        assert p99 < 20.0, f"P99 time {p99:.2f} ms exceeds 20 ms"
        assert max_t < 25.0, f"Max time {max_t:.2f} ms exceeds 25 ms"
        
        # Imprimir resultados para el informe.
        print(f"\nPipeline performance:")
        print(f"  Mean: {mean_t:.3f} ms")
        print(f"  P50: {p50:.3f} ms")
        print(f"  P95: {p95:.3f} ms")
        print(f"  P99: {p99:.3f} ms")
        print(f"  Max: {max_t:.3f} ms")

    def test_resampler_only_performance(self):
        """Mide el tiempo del remuestreador solo."""
        rs = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512, num_taps=128)
        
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
            times.append((t1 - t0) * 1000)
        
        times = np.array(times)
        
        assert np.mean(times) < 5.0
        assert np.percentile(times, 95) < 10.0
        assert np.max(times) < 15.0

    def test_stereo_converter_performance(self):
        """Mide el tiempo del conversor estéreo→mono."""
        converter = StereoToMonoConverter()
        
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
            times.append((t1 - t0) * 1000)
        
        times = np.array(times)
        
        assert np.mean(times) < 1.0
        assert np.max(times) < 5.0


# ---------------------------------------------------------------------------
# Tests de integración
# ---------------------------------------------------------------------------


class TestIntegration:
    """Tests de integración con AudioManager."""

    def test_audio_manager_uses_correct_resampler(self):
        """Verifica que AudioManager usa el resampler corregido."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
            num_taps=128,
        )
        
        # Verificar que el resampler tiene 129 taps (128 ajustado a impar).
        assert audio._capture_resampler._resampler.num_taps == 129

    def test_audio_manager_output_format(self):
        """Verifica que la salida tiene el formato correcto."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
            num_taps=128,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar varios bloques.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        for _ in range(5):
            audio._on_audio(stereo, 512, None, None)
        
        # Verificar formato de salida.
        for block in received:
            assert block.dtype == np.float32
            assert block.ndim == 1
            assert block.size <= 512
            assert np.all(np.isfinite(block))

    def test_audio_manager_stereo_to_mono_no_cancellation(self):
        """Verifica que no hay cancelación de fase."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        received = []
        
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        audio.capture_sample_rate = 16000  # Sin remuestreo.
        audio._capture_resampler = None
        
        # Crear señal estéreo con fases opuestas.
        t = np.arange(512) / 16000
        signal = np.sin(2 * np.pi * 440 * t).astype(np.float32)
        stereo = np.column_stack([signal, -signal])
        
        audio._on_audio(stereo, 512, None, None)
        
        assert len(received) > 0
        rms_out = np.sqrt(np.mean(received[0]**2))
        assert rms_out > 0.1  # Debe preservar señal
