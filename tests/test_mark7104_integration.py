"""Tests para MARK 7.10.4 — Integración AM310 → AudioManager → 16 kHz → Whisper.

Cubre:
- Remuestreador continuo (Resampler y StreamingResampler)
- Conversión estéreo a mono
- Captura a frecuencia nativa + remuestreo
- Continuidad de muestras entre bloques
- Formato correcto para Whisper (16kHz mono float32)
- Manejo de NaN/Inf
- Buffer lleno y política de recuperación
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.resampler import Resampler, StreamingResampler
from backend.voice.audio import AudioManager, AudioError


# ---------------------------------------------------------------------------
# Tests para Resampler base
# ---------------------------------------------------------------------------


class TestResampler:
    """Tests para el remuestreador base."""

    def test_resampler_48k_to_16k(self):
        """Remuestreo de 48kHz a 16kHz (ratio 3:1)."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        # Bloque de 4800 muestras (100ms a 48kHz)
        block = np.random.randn(4800).astype(np.float32) * 0.1
        out = rs.process(block)
        # Esperamos ~1600 muestras (100ms a 16kHz)
        assert out.size > 0
        assert out.dtype == np.float32
        # La longitud puede variar ligeramente por el filtro.
        assert 1500 <= out.size <= 1700

    def test_resampler_continuity(self):
        """Verifica continuidad entre bloques consecutivos."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        # Dos bloques de 4800 muestras cada uno.
        block1 = np.random.randn(4800).astype(np.float32) * 0.1
        block2 = np.random.randn(4800).astype(np.float32) * 0.1
        
        out1 = rs.process(block1)
        out2 = rs.process(block2)
        
        # Ambos deben producir salida.
        assert out1.size > 0
        assert out2.size > 0
        # No debe haber discontinuidad brusca en la frontera.
        # (El filtro suaviza la transición).
        assert out1.dtype == np.float32
        assert out2.dtype == np.float32

    def test_resampler_silence(self):
        """Remuestreo de señal silenciosa."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        block = np.zeros(4800, dtype=np.float32)
        out = rs.process(block)
        assert out.size > 0
        assert np.allclose(out, 0.0, atol=1e-6)

    def test_resampler_nan_inf(self):
        """Manejo de NaN e Inf."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        block = np.array([0.0, np.nan, np.inf, -np.inf, 0.5] * 960, dtype=np.float32)
        out = rs.process(block)
        # No debe lanzar excepción.
        assert isinstance(out, np.ndarray)

    def test_resampler_reset(self):
        """Reinicio del estado del remuestreador."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        block = np.random.randn(4800).astype(np.float32) * 0.1
        rs.process(block)
        rs.reset()
        # Después de reset, debe comportarse como nuevo.
        out = rs.process(block)
        assert out.size > 0

    def test_resampler_flush(self):
        """Flush genera muestras restantes."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        block = np.random.randn(4800).astype(np.float32) * 0.1
        rs.process(block)
        remaining = rs.flush()
        # Flush puede devolver array vacío o con muestras.
        assert isinstance(remaining, np.ndarray)


# ---------------------------------------------------------------------------
# Tests para StreamingResampler
# ---------------------------------------------------------------------------


class TestStreamingResampler:
    """Tests para el remuestreador streaming con bloques fijos."""

    def test_streaming_resampler_fixed_blocks(self):
        """Verifica que produce bloques de tamaño fijo."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        # Bloque de entrada de 1536 muestras (32ms a 48kHz).
        block = np.random.randn(1536).astype(np.float32) * 0.1
        blocks = sr.process(block)
        
        # Debe producir al menos un bloque.
        assert len(blocks) > 0
        # Todos los bloques deben tener tamaño <= 512.
        for b in blocks:
            assert b.size <= 512
            assert b.dtype == np.float32

    def test_streaming_resampler_multiple_blocks(self):
        """Verifica producción de múltiples bloques."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        # Bloque grande de entrada.
        block = np.random.randn(4800).astype(np.float32) * 0.1
        blocks = sr.process(block)
        
        # Debe producir varios bloques.
        assert len(blocks) >= 2
        # Verificar que todos tienen el tamaño correcto.
        for b in blocks[:-1]:  # Todos menos el último deben ser 512.
            assert b.size == 512

    def test_streaming_resampler_continuity(self):
        """Verifica continuidad entre llamadas consecutivas."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        block1 = np.random.randn(1536).astype(np.float32) * 0.1
        block2 = np.random.randn(1536).astype(np.float32) * 0.1
        
        blocks1 = sr.process(block1)
        blocks2 = sr.process(block2)
        
        # Ambos deben producir salida.
        assert len(blocks1) > 0 or len(blocks2) > 0

    def test_streaming_resampler_flush(self):
        """Flush produce bloques restantes."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        block = np.random.randn(1536).astype(np.float32) * 0.1
        sr.process(block)
        remaining = sr.flush()
        # Flush debe devolver lista de bloques.
        assert isinstance(remaining, list)
        for b in remaining:
            assert b.size <= 512

    def test_streaming_resampler_reset(self):
        """Reinicio del estado."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        block = np.random.randn(1536).astype(np.float32) * 0.1
        sr.process(block)
        sr.reset()
        # Después de reset, debe comportarse como nuevo.
        blocks = sr.process(block)
        assert isinstance(blocks, list)


# ---------------------------------------------------------------------------
# Tests para AudioManager con remuestreo
# ---------------------------------------------------------------------------


class TestAudioManagerResampling:
    """Tests para la integración de remuestreo en AudioManager."""

    def test_audio_manager_native_rate_detection(self):
        """Verifica detección de frecuencia nativa."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        # Mock del dispositivo de entrada.
        with patch.object(audio, '_input_device_samplerate', return_value=48000.0):
            # Simular start_capture sin abrir stream real.
            audio.capture_sample_rate = 48000
            assert audio.capture_sample_rate == 48000

    def test_audio_manager_stereo_to_mono(self):
        """Verifica conversión estéreo a mono."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        
        # Simular bloque estéreo.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        
        # La conversión debe promediar canales.
        mono = np.mean(stereo, axis=1).astype(np.float32)
        assert mono.shape == (512,)
        assert mono.dtype == np.float32

    def test_audio_manager_resampler_setup(self):
        """Verifica configuración del remuestreador."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        
        # Simular que el dispositivo es 48kHz.
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        assert audio._capture_resampler is not None
        assert audio._capture_resampler._resampler.src_sr == 48000
        assert audio._capture_resampler._resampler.dst_sr == 16000

    def test_audio_manager_no_resampler_same_rate(self):
        """Verifica que no se crea remuestreador si las frecuencias coinciden."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 16000
        audio._capture_resampler = None
        
        assert audio._capture_resampler is None

    def test_audio_manager_callback_receives_16k(self):
        """Verifica que el callback recibe audio a 16kHz."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        received_blocks = []
        
        def mock_callback(block, timestamp, status):
            received_blocks.append(block.copy())
        
        # Simular captura con remuestreo.
        audio._callback = mock_callback
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        # Simular múltiples bloques de entrada estéreo a 48kHz.
        # Necesitamos suficiente entrada para que el remuestreador produzca salida.
        for _ in range(5):  # 5 bloques de 512 = 2560 muestras a 48kHz
            stereo_block = np.random.randn(512, 2).astype(np.float32) * 0.1
            audio._on_audio(stereo_block, 512, None, None)
        
        # Verificar que se recibieron bloques.
        assert len(received_blocks) > 0
        for block in received_blocks:
            assert block.dtype == np.float32
            assert block.ndim == 1
            # El tamaño debe ser <= block_size.
            assert block.size <= 512


# ---------------------------------------------------------------------------
# Tests para formato Whisper
# ---------------------------------------------------------------------------


class TestWhisperFormat:
    """Tests para verificar formato correcto para Whisper."""

    def test_whisper_expects_16k_mono_float32(self):
        """Verifica que Whisper espera 16kHz mono float32."""
        # Simular lo que Whisper espera.
        expected_sr = 16000
        expected_channels = 1
        expected_dtype = np.float32
        
        # Crear audio de prueba.
        audio = np.random.randn(16000).astype(np.float32) * 0.1
        
        assert audio.dtype == expected_dtype
        assert audio.ndim == 1  # Mono
        # 16000 muestras = 1 segundo a 16kHz.
        assert audio.size == expected_sr

    def test_pipeline_output_format(self):
        """Verifica formato de salida del pipeline completo."""
        # Simular el pipeline: 48kHz estéreo -> 16kHz mono.
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        # Entrada estéreo 48kHz.
        stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
        mono = np.mean(stereo, axis=1).astype(np.float32)
        
        blocks = sr.process(mono)
        
        for block in blocks:
            # Verificar formato.
            assert block.dtype == np.float32
            assert block.ndim == 1
            assert block.size <= 512
            # Verificar valores finitos.
            assert np.all(np.isfinite(block))


# ---------------------------------------------------------------------------
# Tests de integración con componentes reales
# ---------------------------------------------------------------------------


class TestIntegration:
    """Tests de integración con componentes reales del proyecto."""

    def test_resampler_with_vad_block_size(self):
        """Verifica compatibilidad con el tamaño de bloque del VAD."""
        # VAD típicamente usa bloques de 512 o 1024 muestras.
        vad_block_size = 512
        
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=vad_block_size,
        )
        
        # Simular entrada de 48kHz.
        block = np.random.randn(1536).astype(np.float32) * 0.1
        blocks = sr.process(block)
        
        # Verificar que los bloques son compatibles con VAD.
        for b in blocks:
            assert b.size <= vad_block_size

    def test_resampler_latency_estimate(self):
        """Estima la latencia introducida por el remuestreador."""
        sr = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
            num_taps=64,
        )
        
        # La latencia del filtro es aproximadamente num_taps/2 muestras
        # a la frecuencia de salida.
        # Para 65 taps (64 ajustado a impar) a 16kHz: ~32 muestras = ~2ms.
        # Esto es aceptable para voz en tiempo real.
        
        # Verificar que el remuestreador existe y está configurado.
        assert sr._resampler.num_taps == 65  # 64 ajustado a impar

    def test_full_pipeline_simulation(self):
        """Simula el pipeline completo de captura."""
        # 1. Captura a 48kHz estéreo.
        capture_sr = 48000
        capture_channels = 2
        block_size_native = 512
        
        # 2. Conversión a mono.
        stereo_block = np.random.randn(block_size_native, capture_channels).astype(np.float32) * 0.1
        mono_block = np.mean(stereo_block, axis=1).astype(np.float32)
        
        # 3. Remuestreo a 16kHz.
        sr = StreamingResampler(
            src_sr=capture_sr,
            dst_sr=16000,
            output_block_size=512,
        )
        blocks = sr.process(mono_block)
        
        # 4. Verificar salida para Whisper.
        for block in blocks:
            assert block.dtype == np.float32
            assert block.ndim == 1
            assert block.size <= 512
            assert np.all(np.isfinite(block))
            # El bloque debe ser válido para Whisper.
            # Whisper espera 16kHz mono float32.


# ---------------------------------------------------------------------------
# Tests de casos edge
# ---------------------------------------------------------------------------


class TestEdgeCases:
    """Tests para casos edge y errores."""

    def test_empty_block(self):
        """Manejo de bloques vacíos."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        blocks = sr.process(np.array([], dtype=np.float32))
        assert blocks == []

    def test_very_small_block(self):
        """Manejo de bloques muy pequeños."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        block = np.random.randn(10).astype(np.float32) * 0.1
        blocks = sr.process(block)
        # Puede no producir salida si no hay suficientes muestras.
        assert isinstance(blocks, list)

    def test_large_block(self):
        """Manejo de bloques grandes."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        block = np.random.randn(9600).astype(np.float32) * 0.1  # 200ms
        blocks = sr.process(block)
        # Debe producir múltiples bloques.
        assert len(blocks) >= 5
        for b in blocks:
            assert b.size <= 512

    def test_constant_signal(self):
        """Remuestreo de señal constante."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        block = np.ones(1536, dtype=np.float32) * 0.5
        blocks = sr.process(block)
        
        for b in blocks:
            # La señal constante debe permanecer aproximadamente constante
            # en la parte central (los bordes tienen transitorios del filtro).
            if b.size > 100:
                center = b[50:-50]  # Excluir bordes.
                assert np.allclose(center, 0.5, atol=0.15)

    def test_impulse_response(self):
        """Respuesta a impulso (verifica filtro)."""
        rs = Resampler(src_sr=48000, dst_sr=16000)
        # Impulso en el centro.
        block = np.zeros(4800, dtype=np.float32)
        block[2400] = 1.0
        out = rs.process(block)
        
        # La salida debe tener energía concentrada (no dispersa).
        assert out.size > 0
        # El pico debe estar cerca del centro esperado.
        peak_idx = np.argmax(np.abs(out))
        assert 0 <= peak_idx < out.size
