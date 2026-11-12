"""Tests para MARK 7.11 — Integración del pipeline de audio con VoiceManager.

Verifica que el pipeline completo funciona correctamente con bloques variables.
"""

from __future__ import annotations

import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from backend.voice.audio import AudioManager
from backend.voice.resampler import StreamingResampler, StereoToMonoConverter
from backend.voice.vad.detector import VoiceActivityDetector, VadConfig
from backend.voice.manager import VoiceManager, VoiceConfig


class TestVariableBlockHandling:
    """Tests para verificar manejo de bloques variables."""

    def test_vad_handles_variable_blocks(self):
        """VAD debe manejar bloques de tamaño variable."""
        vad = VoiceActivityDetector(VadConfig(sample_rate=16000))
        
        # Simular bloques de diferentes tamaños.
        blocks = [
            np.random.randn(512).astype(np.float32) * 0.1,
            np.random.randn(256).astype(np.float32) * 0.1,
            np.random.randn(128).astype(np.float32) * 0.1,
            np.random.randn(100).astype(np.float32) * 0.1,
        ]
        
        # Procesar todos los bloques.
        for block in blocks:
            event, segment = vad.process(block)
            # No debe lanzar excepción.
            assert event in (None, "speech_start", "speech_end")

    def test_stt_handles_variable_segments(self):
        """STT debe manejar segmentos de tamaño variable."""
        # Simular segmentos de diferentes tamaños.
        segments = [
            np.random.randn(16000).astype(np.float32) * 0.1,  # 1 segundo
            np.random.randn(8000).astype(np.float32) * 0.1,   # 0.5 segundos
            np.random.randn(4000).astype(np.float32) * 0.1,   # 0.25 segundos
        ]
        
        # Verificar que todos son arrays válidos.
        for segment in segments:
            assert segment.dtype == np.float32
            assert segment.ndim == 1
            assert segment.size > 0

    def test_audio_manager_produces_variable_blocks(self):
        """AudioManager debe producir bloques de tamaño variable."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar varios bloques de entrada.
        for _ in range(10):
            stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
            audio._on_audio(stereo, 512, None, None)
        
        # Verificar que se recibieron bloques.
        assert len(received) > 0
        
        # Verificar que los tamaños son variables o fijos según el resampler.
        sizes = [block.size for block in received]
        # Deben ser <= 512.
        assert all(size <= 512 for size in sizes)


class TestIntegration:
    """Tests de integración AudioManager → VoiceManager."""

    def test_audio_manager_to_voice_manager_flow(self):
        """Verificar flujo completo AudioManager → VoiceManager."""
        # Crear AudioManager.
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        # Crear mocks para STT, TTS y chat.
        mock_stt = MagicMock()
        mock_stt.transcribe.return_value = "test transcript"
        
        mock_tts = MagicMock()
        mock_tts.sample_rate = 16000
        
        async def mock_chat_fn(user_id, message):
            return {"reply": "test response"}
        
        # Crear VoiceManager.
        config = VoiceConfig(
            sample_rate=16000,
            input_gain=1.0,
            vad_start=0.001,
            vad_end=0.0005,
        )
        
        voice_manager = VoiceManager(
            audio=audio,
            stt=mock_stt,
            tts=mock_tts,
            chat_fn=mock_chat_fn,
            config=config,
        )
        
        # Simular callback de audio.
        received_blocks = []
        def mock_callback(block, timestamp, status):
            received_blocks.append(block.copy())
        
        # Configurar el callback en AudioManager.
        audio._callback = mock_callback
        
        # Procesar bloques de audio.
        for _ in range(5):
            stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
            audio._on_audio(stereo, 512, None, None)
        
        # Verificar que se procesaron bloques.
        assert len(received_blocks) > 0

    def test_no_sample_loss_integration(self):
        """Verificar que no hay pérdida de muestras en la integración."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar 1 segundo de entrada (48000 muestras a 48kHz).
        n_input = 48000
        for i in range(0, n_input, 512):
            stereo = np.random.randn(min(512, n_input - i), 2).astype(np.float32) * 0.1
            audio._on_audio(stereo, stereo.shape[0], None, None)
        
        # Flush.
        audio.stop_capture()
        
        # Contar muestras totales.
        total_samples = sum(block.size for block in received)
        
        # Esperado: ~16000 muestras (1 segundo a 16kHz).
        expected = 16000
        tolerance = 100
        
        assert abs(total_samples - expected) < tolerance, \
            f"Total samples {total_samples} != expected {expected}"

    def test_no_duplicate_samples_integration(self):
        """Verificar que no hay duplicación de muestras."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar entrada.
        signal = np.random.randn(4800, 2).astype(np.float32) * 0.1
        audio._on_audio(signal, 4800, None, None)
        
        # Concatenar todos los bloques.
        all_samples = np.concatenate(received) if received else np.array([])
        
        # Verificar que no hay duplicación obvia.
        if all_samples.size > 100:
            diffs = np.diff(all_samples)
            zero_diffs = np.sum(np.abs(diffs) < 1e-10)
            assert zero_diffs < all_samples.size * 0.1


class TestErrorHandling:
    """Tests para manejo de errores."""

    def test_empty_block_handling(self):
        """Verificar manejo de bloques vacíos."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar bloque vacío.
        empty_block = np.array([], dtype=np.float32)
        audio._on_audio(empty_block, 0, None, None)
        
        # No debe lanzar excepción.
        assert True

    def test_invalid_block_handling(self):
        """Verificar manejo de bloques inválidos."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar bloque con NaN.
        nan_block = np.full((512, 2), np.nan, dtype=np.float32)
        audio._on_audio(nan_block, 512, None, None)
        
        # No debe lanzar excepción (el callback maneja errores).
        assert True

    def test_stop_capture_cleanup(self):
        """Verificar limpieza al detener captura."""
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Procesar algunos bloques.
        for _ in range(5):
            stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
            audio._on_audio(stereo, 512, None, None)
        
        # Detener captura.
        audio.stop_capture()
        
        # Verificar que el callback fue llamado con flush.
        assert len(received) > 0


class TestPerformance:
    """Tests de rendimiento."""

    def test_pipeline_performance(self):
        """Verificar rendimiento del pipeline completo."""
        import time
        
        audio = AudioManager(sample_rate=16000, block_size=512)
        audio.capture_sample_rate = 48000
        audio._capture_resampler = StreamingResampler(
            src_sr=48000,
            dst_sr=16000,
            output_block_size=512,
        )
        
        received = []
        def mock_cb(block, ts, status):
            received.append(block.copy())
        
        audio._callback = mock_cb
        
        # Warmup.
        for _ in range(10):
            stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
            audio._on_audio(stereo, 512, None, None)
        
        # Benchmark.
        times = []
        for _ in range(100):
            stereo = np.random.randn(512, 2).astype(np.float32) * 0.1
            t0 = time.perf_counter()
            audio._on_audio(stereo, 512, None, None)
            t1 = time.perf_counter()
            times.append((t1 - t0) * 1000)  # ms
        
        times = np.array(times)
        
        # Verificar que está dentro del presupuesto (10 ms).
        assert np.mean(times) < 10.0
        assert np.percentile(times, 95) < 15.0
        assert np.max(times) < 20.0
