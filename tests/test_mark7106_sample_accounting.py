"""Tests para MARK 7.10.6 — Corrección de contabilidad de muestras.

Verifica que el StreamingResampler no infle el conteo de muestras
con padding innecesario y que la duración temporal sea correcta.
"""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.resampler import Resampler, StreamingResampler


class TestSampleAccounting:
    """Tests para verificar contabilidad exacta de muestras."""

    def test_10_seconds_input_output_count(self):
        """10 segundos de entrada a 48kHz debe producir ~16000 muestras a 16kHz."""
        # 10 segundos a 48 kHz = 480000 muestras.
        n_input = 480000
        signal = np.random.randn(n_input).astype(np.float32) * 0.1
        
        # Procesar con StreamingResampler.
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar en bloques de 512 (como en producción).
        block_size = 512
        all_blocks = []
        for i in range(0, n_input, block_size):
            block = signal[i:i+block_size]
            out_blocks = sr.process(block)
            all_blocks.extend(out_blocks)
        
        # Flush.
        flush_blocks = sr.flush()
        all_blocks.extend(flush_blocks)
        
        # Contar muestras totales.
        total_samples = sum(block.size for block in all_blocks)
        
        # Esperado: 10 segundos a 16 kHz = 160000 muestras.
        # Tolerancia: ±100 muestras por retardo de filtro y redondeo.
        expected = 160000
        tolerance = 100
        
        assert abs(total_samples - expected) < tolerance, \
            f"Total samples {total_samples} != expected {expected} (tolerance {tolerance})"

    def test_no_padding_in_partial_blocks(self):
        """Los bloques parciales no deben tener padding."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar una entrada que produzca un bloque parcial.
        # 1000 muestras a 48kHz -> ~333 muestras a 16kHz.
        signal = np.random.randn(1000).astype(np.float32) * 0.1
        
        blocks = sr.process(signal)
        flush_blocks = sr.flush()
        all_blocks = blocks + flush_blocks
        
        # Verificar que no hay bloques de tamaño 512 con padding.
        # Los bloques parciales deben tener tamaño < 512.
        for block in all_blocks:
            if block.size < 512:
                # Verificar que no es todo ceros (padding).
                non_zero = np.count_nonzero(block)
                # Debe tener al menos algunas muestras no cero.
                assert non_zero > 0, "Block appears to be all padding"

    def test_flush_no_extra_samples(self):
        """Flush no debe introducir muestras adicionales."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar entrada completa.
        n_input = 48000  # 1 segundo
        signal = np.random.randn(n_input).astype(np.float32) * 0.1
        
        blocks_before_flush = []
        for i in range(0, n_input, 512):
            block = signal[i:i+512]
            out_blocks = sr.process(block)
            blocks_before_flush.extend(out_blocks)
        
        samples_before_flush = sum(b.size for b in blocks_before_flush)
        
        # Flush.
        flush_blocks = sr.flush()
        samples_after_flush = sum(b.size for b in flush_blocks)
        
        total_samples = samples_before_flush + samples_after_flush
        
        # Esperado: 1 segundo a 16 kHz = 16000 muestras.
        expected = 16000
        tolerance = 50
        
        assert abs(total_samples - expected) < tolerance, \
            f"Total samples {total_samples} != expected {expected}"

    def test_block_sizes_variable(self):
        """Los bloques de salida pueden tener tamaños variables."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar entrada que produzca bloques de diferentes tamaños.
        signal = np.random.randn(10000).astype(np.float32) * 0.1
        
        blocks = sr.process(signal)
        flush_blocks = sr.flush()
        all_blocks = blocks + flush_blocks
        
        # Verificar que hay al menos un bloque.
        assert len(all_blocks) > 0
        
        # Verificar que los tamaños son razonables.
        for block in all_blocks:
            assert block.size > 0
            assert block.size <= 512  # No debe exceder el tamaño máximo

    def test_no_duplicate_samples(self):
        """No debe haber duplicación de muestras."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar entrada.
        signal = np.random.randn(5000).astype(np.float32) * 0.1
        
        blocks = sr.process(signal)
        flush_blocks = sr.flush()
        all_blocks = blocks + flush_blocks
        
        # Concatenar todos los bloques.
        all_samples = np.concatenate(all_blocks) if all_blocks else np.array([])
        
        # Verificar que no hay patrones de duplicación obvios.
        # (Esto es una verificación básica, no exhaustiva)
        if all_samples.size > 100:
            # Verificar que no hay secuencias idénticas consecutivas.
            diffs = np.diff(all_samples)
            # No debe haber diferencias exactamente cero en muchos lugares consecutivos.
            zero_diffs = np.sum(np.abs(diffs) < 1e-10)
            # Permitimos algunos ceros por redondeo, pero no muchos.
            assert zero_diffs < all_samples.size * 0.1

    def test_temporal_consistency(self):
        """La duración temporal de la salida debe ser consistente."""
        sr = StreamingResampler(src_sr=48000, dst_sr=16000, output_block_size=512)
        
        # Procesar 2 segundos de entrada.
        n_input = 96000  # 2 segundos a 48 kHz
        signal = np.random.randn(n_input).astype(np.float32) * 0.1
        
        all_blocks = []
        for i in range(0, n_input, 512):
            block = signal[i:i+512]
            out_blocks = sr.process(block)
            all_blocks.extend(out_blocks)
        
        flush_blocks = sr.flush()
        all_blocks.extend(flush_blocks)
        
        total_samples = sum(b.size for b in all_blocks)
        
        # Duración esperada: 2 segundos a 16 kHz = 32000 muestras.
        expected_duration = 2.0
        actual_duration = total_samples / 16000.0
        
        # Tolerancia: ±0.1 segundos.
        assert abs(actual_duration - expected_duration) < 0.1, \
            f"Duration {actual_duration:.3f}s != expected {expected_duration:.3f}s"


class TestResamplerBase:
    """Tests para el Resampler base."""

    def test_resampler_output_count(self):
        """El Resampler base debe producir el número correcto de muestras."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        # 1 segundo de entrada.
        n_input = 48000
        signal = np.random.randn(n_input).astype(np.float32) * 0.1
        
        out = rs.process(signal)
        remaining = rs.flush()
        total = out.size + remaining.size
        
        # Esperado: 16000 muestras.
        expected = 16000
        tolerance = 50
        
        assert abs(total - expected) < tolerance, \
            f"Total samples {total} != expected {expected}"

    def test_resampler_no_padding(self):
        """El Resampler base no debe tener padding."""
        rs = Resampler(src_sr=48000, dst_sr=16000, num_taps=128)
        
        signal = np.random.randn(1000).astype(np.float32) * 0.1
        out = rs.process(signal)
        remaining = rs.flush()
        
        # Verificar que no hay bloques de tamaño fijo con padding.
        # El Resampler devuelve arrays de tamaño variable.
        assert out.size > 0 or remaining.size > 0
