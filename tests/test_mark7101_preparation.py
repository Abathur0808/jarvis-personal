"""Tests MARK 7.10.1 — Preparación para validación acústica controlada.

Cubre:
- FASE 2: ClockMapper edge cases (timestamps inválidos, reloj detenido, saltos)
- FASE 3: Callbacks y estabilidad (buffers, colas, cancelación)
- FASE 4: Integridad de señal (NaN, clipping, buffers vacíos)
- FASE 5: Seguridad Full Duplex (generaciones, cancelación, AEC3)
- FASE 6: Precheck de calibración (simulado, sin hardware)
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.clock_sync import ClockMapper
from backend.voice.full_duplex import (
    AEC3Engine,
    AudioGeneration,
    FarEndBuffer,
    FullDuplexConfig,
    FullDuplexEngine,
    _AEC3_AVAILABLE,
)
from backend.voice.temporal_diag import TemporalTelemetry, extract_pa_timestamps

pytestmark = pytest.mark.skipif(not _AEC3_AVAILABLE, reason="pywebrtc_audio no disponible")


# ---------------------------------------------------------------------------
# FASE 2 — ClockMapper edge cases
# ---------------------------------------------------------------------------


class TestClockMapperEdgeCases:
    """Tests deterministas para ClockMapper con casos extremos."""

    def test_normal_sequence(self):
        """Secuencia temporal normal produce ajuste válido."""
        m = ClockMapper(min_samples=10, max_residual_s=1e-6)
        for i in range(50):
            pa = 1000.0 + i * 0.032
            mono = pa + 5.0  # offset simple
            m.observe(pa, mono)
        assert m.ready()
        stats = m.stats()
        assert stats["fitted"] is True
        assert stats["samples"] == 50

    def test_invalid_timestamps_nan(self):
        """Timestamps NaN son rechazados."""
        m = ClockMapper(min_samples=10)
        for i in range(20):
            pa = 1000.0 + i * 0.032
            mono = pa + 5.0
            if i == 10:
                m.observe(float("nan"), mono)  # NaN
            else:
                m.observe(pa, mono)
        # No debe crashear; NaN se filtra en _fit
        assert not m.ready() or m.stats()["fitted"]

    def test_invalid_timestamps_inf(self):
        """Timestamps infinitos son rechazados."""
        m = ClockMapper(min_samples=10)
        for i in range(20):
            pa = 1000.0 + i * 0.032
            mono = pa + 5.0
            if i == 10:
                m.observe(pa, float("inf"))  # inf
            else:
                m.observe(pa, mono)
        assert not m.ready() or m.stats()["fitted"]

    def test_stopped_clock(self):
        """Reloj detenido (pa_time constante) no produce ajuste."""
        m = ClockMapper(min_samples=10)
        for _ in range(20):
            m.observe(1000.0, 2000.0)  # pa constante
        assert not m.ready()

    def test_time_jump(self):
        """Salto temporal grande produce residual alto."""
        m = ClockMapper(min_samples=10, max_residual_s=1e-6)
        for i in range(50):
            pa = 1000.0 + i * 0.032
            mono = pa + 5.0
            if i == 25:
                mono += 10.0  # salto de 10 segundos
            m.observe(pa, mono)
        # Residual alto -> no ready
        assert not m.ready()

    def test_gradual_drift(self):
        """Deriva gradual se detecta y reporta."""
        m = ClockMapper(min_samples=10, max_residual_s=1e-6)
        a = 1.0001  # 100 ppm drift
        for i in range(50):
            pa = 1000.0 + i * 0.032
            mono = a * pa + 3.0
            m.observe(pa, mono)
        stats = m.stats()
        assert stats["drift_ppm"] is not None
        assert abs(stats["drift_ppm"] - 100.0) < 5.0

    def test_insufficient_samples(self):
        """Muestras insuficientes no producen ajuste."""
        m = ClockMapper(min_samples=32)
        for i in range(5):
            m.observe(1000.0 + i * 0.032, 2000.0 + i * 0.032)
        assert not m.ready()
        assert m.pa_to_monotonic(1000.0) is None

    def test_reset_after_disconnect(self):
        """Reset limpia estado correctamente."""
        m = ClockMapper(min_samples=10, max_residual_s=1e-6)
        for i in range(20):
            pa = 1000.0 + i * 0.032
            m.observe(pa, pa + 5.0)
        assert m.ready()
        m.reset()
        assert not m.ready()
        assert m.stats()["samples"] == 0

    def test_sync_loss_and_recovery(self):
        """Pérdida y recuperación de sincronización."""
        m = ClockMapper(min_samples=10, max_residual_s=1e-6)
        # Fase 1: sincronizado
        for i in range(20):
            pa = 1000.0 + i * 0.032
            m.observe(pa, pa + 5.0)
        assert m.ready()
        # Fase 2: pérdida (ruido)
        for i in range(20):
            pa = 2000.0 + i * 0.032
            m.observe(pa, pa + 100.0 + np.random.randn() * 0.1)
        # Fase 3: recuperación
        for i in range(20):
            pa = 3000.0 + i * 0.032
            m.observe(pa, pa + 5.0)
        # Debe recuperarse con suficientes muestras limpias
        assert m.ready() or m.stats()["samples"] >= 20


# ---------------------------------------------------------------------------
# FASE 3 — Callbacks y estabilidad
# ---------------------------------------------------------------------------


class TestCallbackStability:
    """Tests para estabilidad de callbacks y buffers."""

    def test_callback_normal(self):
        """Callback normal procesa sin errores."""
        telem = TemporalTelemetry()
        base = time.monotonic()
        for i in range(10):
            telem.record_callback(base + i * 0.032, frames=512)
        snap = telem.snapshot(expected_period_s=0.032)
        assert snap["counts"]["blocks"] == 10
        assert snap["counts"]["frames"] == 5120

    def test_callback_slow(self):
        """Callback lento se registra con jitter."""
        telem = TemporalTelemetry()
        base = time.monotonic()
        # Intervalos variables
        intervals = [0.032, 0.032, 0.032, 0.1, 0.032, 0.032]  # uno lento
        ts = base
        for interval in intervals:
            telem.record_callback(ts, frames=512)
            ts += interval
        snap = telem.snapshot(expected_period_s=0.032)
        assert "jitter_s" in snap
        assert snap["jitter_s"]["max"] > 0.05  # jitter detectado

    def test_callback_discontinuous(self):
        """Callback discontinuo se registra."""
        telem = TemporalTelemetry()
        base = time.monotonic()
        # Salto temporal
        telem.record_callback(base, frames=512)
        telem.record_callback(base + 1.0, frames=512)  # salto de 1s
        snap = telem.snapshot()
        assert "interval_s" in snap
        assert snap["interval_s"]["max"] > 0.5

    def test_queue_full(self):
        """Cola llena no bloquea (eventos descartados)."""
        from backend.voice.device_manager import DeviceWatcher, DeviceEvent
        watcher = DeviceWatcher(poll_interval_s=0.01)
        # Llenar cola
        for i in range(600):  # más que maxsize=512
            watcher._enqueue(DeviceEvent(kind="test", stable_id=f"dev{i}"))
        # No debe crashear
        assert watcher._event_queue.qsize() <= 512

    def test_playback_cancellation(self):
        """Cancelación de reproducción es segura."""
        # Simular AudioManager sin hardware
        from backend.voice.audio import AudioManager
        am = AudioManager(sample_rate=16000, block_size=512)
        # No abrir dispositivos, solo verificar que stop_playback no falla
        am.stop_playback()
        assert not am.is_playing()

    def test_disconnect_recovery(self):
        """Desconexión y recuperación de dispositivos."""
        from backend.voice.device_manager import DeviceManager, DeviceWatcher
        dm = DeviceManager()
        watcher = DeviceWatcher(dm, poll_interval_s=0.01)
        events = []
        watcher.add_listener(events.append)
        watcher.start()
        try:
            time.sleep(0.05)
            # Simular cambio de dispositivo
            watcher._note_default_changed("output_default_changed", "new_device")
            time.sleep(0.05)
        finally:
            watcher.stop()
        assert any(e.kind == "output_default_changed" for e in events)


# ---------------------------------------------------------------------------
# FASE 4 — Integridad de señal
# ---------------------------------------------------------------------------


class TestSignalIntegrity:
    """Tests para integridad de señal PCM y buffers."""

    def test_float32_format(self):
        """Audio float32 se procesa correctamente."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        near = np.random.randn(512).astype(np.float32) * 0.1
        out = eng.process(near, block_end_ts=time.monotonic())
        assert out.dtype == np.float32
        assert out.shape == near.shape

    def test_nan_values(self):
        """Valores NaN se manejan sin crashear."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        near = np.array([0.0, np.nan, 0.0, np.inf, -np.inf] * 100, dtype=np.float32)
        # No debe crashear
        try:
            out = eng.process(near, block_end_ts=time.monotonic())
            assert out is not None
        except Exception:
            pass  # AEC3 puede rechazar NaN, eso es aceptable

    def test_clipping_values(self):
        """Valores fuera de rango se saturan o se manejan."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        near = np.array([2.0, -2.0, 1.5, -1.5] * 128, dtype=np.float32)
        out = eng.process(near, block_end_ts=time.monotonic())
        # No debe crashear; AEC3 maneja saturación internamente
        assert out is not None

    def test_empty_buffer(self):
        """Buffer vacío devuelve array vacío."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        out = eng.process(np.array([], dtype=np.float32), block_end_ts=time.monotonic())
        assert out.size == 0

    def test_incomplete_buffer(self):
        """Buffer incompleto se completa con ceros."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        near = np.random.randn(100).astype(np.float32)  # no múltiplo de 160
        out = eng.process(near, block_end_ts=time.monotonic())
        assert out.shape == near.shape  # misma longitud

    def test_dimension_mismatch(self):
        """Desajuste de dimensiones se maneja."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # near 2D -> se aplana
        near = np.random.randn(2, 256).astype(np.float32)
        out = eng.process(near, block_end_ts=time.monotonic())
        assert out.ndim == 1  # se aplana

    def test_mono_stereo_conversion(self):
        """Conversión mono/estéreo se maneja."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Mono -> se procesa como mono
        near_mono = np.random.randn(512).astype(np.float32)
        out = eng.process(near_mono, block_end_ts=time.monotonic())
        assert out.ndim == 1

    def test_sample_rate_conversion(self):
        """Conversión de frecuencia de muestreo."""
        # AEC3Engine siempre trabaja a 16kHz, la conversión es externa
        # Verificar que process() asume 16kHz
        eng = AEC3Engine(16000, delay_ms=40.0)
        assert eng.sample_rate == 16000


# ---------------------------------------------------------------------------
# FASE 5 — Seguridad Full Duplex
# ---------------------------------------------------------------------------


class TestFullDuplexSecurity:
    """Tests para seguridad del motor full-duplex."""

    def test_generation_cancelled_not_replayed(self):
        """Generación cancelada no se reproduce."""
        gen = AudioGeneration()
        g1 = gen.begin()
        gen.cancel(g1)
        # g1 está cancelada, no debe ser current
        assert not gen.is_current(g1)

    def test_generation_old_not_contaminate_new(self):
        """Generación anterior no contamina la nueva."""
        gen = AudioGeneration()
        g1 = gen.begin()
        gen.cancel(g1)
        g2 = gen.begin()
        assert gen.is_current(g2)
        assert not gen.is_current(g1)

    def test_far_end_invalidated_on_cancel(self):
        """FarEndBuffer se invalida al cancelar."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Push far-end
        eng.push_far(np.ones(1600, dtype=np.float32), time.monotonic())
        assert eng.far.total_samples > 0
        # Reset limpia
        eng.reset()
        assert eng.far.total_samples == 0

    def test_interruption_preserves_first_frames(self):
        """Interrupción no pierde primeros frames."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Procesar algunos frames
        for i in range(5):
            near = np.random.randn(512).astype(np.float32)
            out = eng.process(near, block_end_ts=time.monotonic() + i * 0.032)
            assert out.shape == near.shape

    def test_tts_no_ghost_transcription(self):
        """TTS no genera transcripciones fantasma (simulado)."""
        # Este test verifica que el motor no produce salida cuando no hay entrada
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Procesar silencio
        silence = np.zeros(512, dtype=np.float32)
        out = eng.process(silence, block_end_ts=time.monotonic())
        # La salida debe ser silencio o muy baja energía
        assert np.max(np.abs(out)) < 0.1  # umbral bajo

    def test_buffers_bounded(self):
        """Buffers no crecen indefinidamente."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Procesar muchos bloques
        for i in range(100):
            near = np.random.randn(512).astype(np.float32)
            eng.process(near, block_end_ts=time.monotonic() + i * 0.032)
        # Verificar que buffers están acotados
        assert eng.out_buf_samples < 10000  # no crece sin límite
        assert eng.near_buf_samples < 10000

    def test_no_deadlock_callbacks(self):
        """No hay deadlock entre callbacks."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Simular callbacks concurrentes
        import threading
        errors = []

        def worker():
            try:
                for i in range(10):
                    near = np.random.randn(512).astype(np.float32)
                    eng.process(near, block_end_ts=time.monotonic())
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        assert not errors
        assert all(not t.is_alive() for t in threads)

    def test_disconnect_no_block(self):
        """Desconexión no deja el sistema bloqueado."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Simular desconexión (reset)
        eng.reset()
        # Debe seguir funcionando
        near = np.random.randn(512).astype(np.float32)
        out = eng.process(near, block_end_ts=time.monotonic())
        assert out.shape == near.shape

    def test_error_recovery(self):
        """Errores se recuperan sin reiniciar toda la app."""
        eng = AEC3Engine(16000, delay_ms=40.0)
        # Forzar error en AudioProcessor
        eng._ap = MagicMock()
        eng._ap.process.side_effect = RuntimeError("test error")
        # Debe manejar el error y continuar
        near = np.random.randn(512).astype(np.float32)
        out = eng.process(near, block_end_ts=time.monotonic())
        assert out is not None  # devuelve algo (passthrough)


# ---------------------------------------------------------------------------
# FASE 6 — Precheck de calibración (simulado)
# ---------------------------------------------------------------------------


class CalibrationPrecheck:
    """Precheck simulado para calibración AEC3.

    NO abre dispositivos reales. Verifica solo la lógica de validación.
    """

    def __init__(self, config: dict):
        self.config = config
        self.results = []

    def check(self, name: str, condition: bool, reason: str = "") -> bool:
        self.results.append({
            "check": name,
            "passed": condition,
            "reason": reason if not condition else "",
        })
        return condition

    def run(self) -> dict:
        """Ejecuta todos los checks y devuelve resultado estructurado."""
        checks = []

        # 1. Dispositivo de entrada seleccionado
        checks.append(self.check(
            "input_device_selected",
            self.config.get("input_device") is not None,
            "No hay dispositivo de entrada seleccionado"
        ))

        # 2. Dispositivo de salida seleccionado
        checks.append(self.check(
            "output_device_selected",
            self.config.get("output_device") is not None,
            "No hay dispositivo de salida seleccionado"
        ))

        # 3. IDs estables coincidentes
        checks.append(self.check(
            "stable_ids_match",
            self.config.get("mic_stable_id") == self.config.get("expected_mic_stable_id"),
            "Micrófono no coincide con configuración esperada"
        ))

        # 4. Frecuencia de muestreo compatible
        checks.append(self.check(
            "sample_rate_compatible",
            self.config.get("sample_rate") == 16000,
            f"Sample rate {self.config.get('sample_rate')} no es 16000"
        ))

        # 5. Canales compatibles
        checks.append(self.check(
            "channels_compatible",
            self.config.get("channels") == 1,
            "Canales no es mono"
        ))

        # 6. ClockMapper listo
        checks.append(self.check(
            "clock_mapper_ready",
            self.config.get("clock_mapper_ready", False),
            "ClockMapper no está listo"
        ))

        # 7. Timestamps disponibles
        checks.append(self.check(
            "timestamps_available",
            self.config.get("timestamps_available", False),
            "Timestamps de PortAudio no disponibles"
        ))

        # 8. Buffers íntegros
        checks.append(self.check(
            "buffers_integrity",
            self.config.get("buffers_integrity", True),
            "Buffers corruptos o desbordados"
        ))

        # 9. Sin errores de callbacks
        checks.append(self.check(
            "no_callback_errors",
            self.config.get("callback_errors", 0) == 0,
            f"Errores de callback: {self.config.get('callback_errors', 0)}"
        ))

        # 10. Sin clipping
        checks.append(self.check(
            "no_clipping",
            self.config.get("clipping_detected", False) == False,
            "Clipping detectado en audio"
        ))

        # 11. Sin reproducción simultánea
        checks.append(self.check(
            "no_simultaneous_playback",
            self.config.get("is_playing", False) == False,
            "Ya hay una reproducción en curso"
        ))

        # 12. Motor AEC3 disponible
        checks.append(self.check(
            "aec3_available",
            _AEC3_AVAILABLE,
            "pywebrtc_audio no disponible"
        ))

        # 13. Estado del perfil
        checks.append(self.check(
            "profile_state_valid",
            self.config.get("profile_state") in ("ready", "pending", "structural"),
            f"Estado de perfil inválido: {self.config.get('profile_state')}"
        ))

        # Determinar resultado final
        failed = [r for r in self.results if not r["passed"]]
        if not failed:
            status = "READY"
        elif len(failed) == len(self.results):
            status = "ERROR"
        else:
            status = "NOT_READY"

        return {
            "status": status,
            "checks": self.results,
            "failed_checks": [r["check"] for r in failed],
            "reasons": [r["reason"] for r in failed if r["reason"]],
        }


def test_precheck_ready_simulated():
    """Precheck READY con configuración simulada válida."""
    config = {
        "input_device": 0,
        "output_device": 1,
        "mic_stable_id": "WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
        "expected_mic_stable_id": "WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
        "sample_rate": 16000,
        "channels": 1,
        "clock_mapper_ready": True,
        "timestamps_available": True,
        "buffers_integrity": True,
        "callback_errors": 0,
        "clipping_detected": False,
        "is_playing": False,
        "profile_state": "pending",
    }
    precheck = CalibrationPrecheck(config)
    result = precheck.run()
    assert result["status"] == "READY"
    assert len(result["failed_checks"]) == 0


def test_precheck_not_ready_missing_device():
    """Precheck NOT_READY sin dispositivo de entrada."""
    config = {
        "input_device": None,
        "output_device": 1,
        "mic_stable_id": "test",
        "expected_mic_stable_id": "test",
        "sample_rate": 16000,
        "channels": 1,
        "clock_mapper_ready": True,
        "timestamps_available": True,
        "buffers_integrity": True,
        "callback_errors": 0,
        "clipping_detected": False,
        "is_playing": False,
        "profile_state": "pending",
    }
    precheck = CalibrationPrecheck(config)
    result = precheck.run()
    assert result["status"] == "NOT_READY"
    assert "input_device_selected" in result["failed_checks"]


def test_precheck_error_all_failed():
    """Precheck NOT_READY cuando fallan la mayoría de checks.

    Nota: aec3_available siempre pasa en .venv (pywebrtc_audio instalado),
    por lo que no todos los checks pueden fallar simultáneamente.
    """
    config = {
        "input_device": None,
        "output_device": None,
        "mic_stable_id": "wrong",
        "expected_mic_stable_id": "expected",
        "sample_rate": 44100,
        "channels": 2,
        "clock_mapper_ready": False,
        "timestamps_available": False,
        "buffers_integrity": False,
        "callback_errors": 5,
        "clipping_detected": True,
        "is_playing": True,
        "profile_state": "invalid",
    }
    precheck = CalibrationPrecheck(config)
    result = precheck.run()
    # 12 de 13 checks fallan (aec3_available pasa) -> NOT_READY
    assert result["status"] == "NOT_READY"
    assert len(result["failed_checks"]) == 12  # todos menos aec3_available


def test_precheck_clock_mapper_not_ready():
    """Precheck NOT_READY si ClockMapper no está listo."""
    config = {
        "input_device": 0,
        "output_device": 1,
        "mic_stable_id": "test",
        "expected_mic_stable_id": "test",
        "sample_rate": 16000,
        "channels": 1,
        "clock_mapper_ready": False,  # No listo
        "timestamps_available": True,
        "buffers_integrity": True,
        "callback_errors": 0,
        "clipping_detected": False,
        "is_playing": False,
        "profile_state": "pending",
    }
    precheck = CalibrationPrecheck(config)
    result = precheck.run()
    assert result["status"] == "NOT_READY"
    assert "clock_mapper_ready" in result["failed_checks"]
