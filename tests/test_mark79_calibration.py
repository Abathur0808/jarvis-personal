"""Tests MARK 7.9 — Corrección ClockMapper, separación de retardos y
validación segura de calibración AEC3.

Cobertura:
- API correcta de time_info (atributos camelCase, no dict).
- ClockMapper recibe y procesa timestamps.
- Separación de conceptos de retardo (total/alignment/stream).
- Migración de perfiles antiguos (schema_version 1 -> 2).
- Perfil histórico de 289.5 ms NO se activa automáticamente.
- Perfiles no fiables no se aplican en producción.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from backend.voice.calibration_store import (
    CalibrationProfile,
    CalibrationStore,
    PROFILE_STATE_PENDING,
    PROFILE_STATE_READY,
    PROFILE_STATE_STRUCTURAL,
    SCHEMA_VERSION,
    combination_id,
)
from backend.voice.clock_sync import ClockMapper
from backend.voice.temporal_diag import TemporalTelemetry, extract_pa_timestamps


# ---------------------------------------------------------------------------
# Mock de time_info de sounddevice (CFFI _CDataBase con atributos camelCase)
# ---------------------------------------------------------------------------


class _MockTimeInfo:
    """Mock que reproduce la estructura real de time_info de sounddevice.

    sounddevice devuelve un objeto CFFI con atributos camelCase:
    - currentTime
    - inputBufferAdcTime
    - outputBufferDacTime
    NO es un dict; no tiene método .get().
    """

    def __init__(
        self,
        current_time: float | None = None,
        input_buffer_adc: float | None = None,
        output_buffer_dac: float | None = None,
    ) -> None:
        if current_time is not None:
            self.currentTime = current_time
        if input_buffer_adc is not None:
            self.inputBufferAdcTime = input_buffer_adc
        if output_buffer_dac is not None:
            self.outputBufferDacTime = output_buffer_dac


class _MockTimeInfoEmpty:
    """Mock sin atributos (time_info=None o estructura vacía)."""

    pass


# ---------------------------------------------------------------------------
# FASE 1 — API de time_info
# ---------------------------------------------------------------------------


def test_extract_pa_timestamps_current_time():
    """currentTime se extrae correctamente."""
    ti = _MockTimeInfo(current_time=12345.678)
    pa = extract_pa_timestamps(ti)
    assert pa["current_time"] == 12345.678
    assert pa["input_buffer_adc"] is None
    assert pa["output_buffer_dac"] is None


def test_extract_pa_timestamps_input_buffer_adc():
    """inputBufferAdcTime se extrae correctamente."""
    ti = _MockTimeInfo(input_buffer_adc=12345.5)
    pa = extract_pa_timestamps(ti)
    assert pa["input_buffer_adc"] == 12345.5
    assert pa["current_time"] is None


def test_extract_pa_timestamps_output_buffer_dac():
    """outputBufferDacTime se extrae correctamente."""
    ti = _MockTimeInfo(output_buffer_dac=12345.4)
    pa = extract_pa_timestamps(ti)
    assert pa["output_buffer_dac"] == 12345.4
    assert pa["current_time"] is None


def test_extract_pa_timestamps_all_fields():
    """Todos los campos se extraen simultáneamente."""
    ti = _MockTimeInfo(
        current_time=1000.0,
        input_buffer_adc=999.9,
        output_buffer_dac=1000.1,
    )
    pa = extract_pa_timestamps(ti)
    assert pa["current_time"] == 1000.0
    assert pa["input_buffer_adc"] == 999.9
    assert pa["output_buffer_dac"] == 1000.1


def test_extract_pa_timestamps_none_input():
    """time_info=None devuelve todos None."""
    pa = extract_pa_timestamps(None)
    assert pa["current_time"] is None
    assert pa["input_buffer_adc"] is None
    assert pa["output_buffer_dac"] is None


def test_extract_pa_timestamps_empty_object():
    """Objeto sin atributos devuelve todos None."""
    pa = extract_pa_timestamps(_MockTimeInfoEmpty())
    assert pa["current_time"] is None
    assert pa["input_buffer_adc"] is None
    assert pa["output_buffer_dac"] is None


def test_extract_pa_timestamps_no_get_method():
    """Verifica que NO se usa .get() (time_info no es dict)."""
    ti = _MockTimeInfo(current_time=12345.0)
    # Si intentara .get(), fallaría porque no existe.
    assert not hasattr(ti, "get")
    pa = extract_pa_timestamps(ti)
    assert pa["current_time"] == 12345.0


def test_extract_pa_timestamps_non_finite():
    """Valores no finitos (NaN, inf) se rechazan."""
    ti = _MockTimeInfo(current_time=float("nan"))
    pa = extract_pa_timestamps(ti)
    assert pa["current_time"] is None

    ti2 = _MockTimeInfo(current_time=float("inf"))
    pa2 = extract_pa_timestamps(ti2)
    assert pa2["current_time"] is None


def test_temporal_telemetry_records_pa_timestamps():
    """TemporalTelemetry registra timestamps de PortAudio correctamente."""
    t = TemporalTelemetry()
    base = time.monotonic()
    ti = _MockTimeInfo(
        current_time=12345.6,
        input_buffer_adc=12345.5,
    )
    t.record_callback(base, frames=512, time_info=ti)
    snap = t.snapshot()
    assert snap["pa_current_time"]["first"] == 12345.6
    assert snap["pa_buffer_time"]["first"] == 12345.5


def test_temporal_telemetry_output_buffer_dac():
    """TemporalTelemetry registra outputBufferDacTime para salida."""
    t = TemporalTelemetry()
    base = time.monotonic()
    ti = _MockTimeInfo(output_buffer_dac=12345.4)
    t.record_callback(base, frames=512, time_info=ti)
    snap = t.snapshot()
    assert snap["pa_buffer_time"]["first"] == 12345.4


# ---------------------------------------------------------------------------
# FASE 2 — ClockMapper con timestamps reales
# ---------------------------------------------------------------------------


def test_clock_mapper_receives_samples_from_time_info():
    """ClockMapper recibe muestras cuando se usa extract_pa_timestamps."""
    clock = ClockMapper(min_samples=16, max_residual_s=0.005)
    # Simular callbacks con time_info realista.
    base_pa = 1000.0
    base_mono = time.monotonic()
    for i in range(50):
        pa_time = base_pa + i * 0.032
        mono_time = base_mono + i * 0.032
        ti = _MockTimeInfo(current_time=pa_time)
        pa = extract_pa_timestamps(ti)
        ct = pa.get("current_time")
        if ct is not None:
            clock.observe(ct, mono_time)
    stats = clock.stats()
    assert stats["samples"] == 50
    assert stats["fitted"] is True
    assert stats["ready"] is True


def test_clock_mapper_converts_clocks_correctly():
    """ClockMapper convierte correctamente entre relojes."""
    clock = ClockMapper(min_samples=10, max_residual_s=1e-6)
    # Relación lineal: mono = 1.000001 * pa + 5.0
    a, b = 1.000001, 5.0
    for i in range(50):
        pa = 1000.0 + i * 0.032
        mono = a * pa + b
        clock.observe(pa, mono)
    assert clock.ready()
    # Round-trip
    pa_test = 1010.0
    mono_test = clock.pa_to_monotonic(pa_test)
    assert mono_test is not None
    assert abs(mono_test - (a * pa_test + b)) < 1e-3
    pa_back = clock.monotonic_to_pa(mono_test)
    assert pa_back is not None
    assert abs(pa_back - pa_test) < 1e-3


def test_clock_mapper_rejects_invalid_samples():
    """ClockMapper rechaza muestras no finitas o degeneradas."""
    clock = ClockMapper(min_samples=10)
    # Valores no finitos
    clock.observe(float("nan"), 1000.0)
    clock.observe(1000.0, float("inf"))
    # Rango degenerado (pa constante)
    for _ in range(20):
        clock.observe(1000.0, 2000.0)
    assert not clock.ready()


# ---------------------------------------------------------------------------
# FASE 3 — Separación de conceptos de retardo
# ---------------------------------------------------------------------------


def test_calibration_profile_separation_fields():
    """CalibrationProfile tiene campos de separación de retardos."""
    p = CalibrationProfile(
        combination_id="test123",
        mic_stable_id="mic1",
        out_stable_id="out1",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=289.5,
        confidence=0.9,
        total_observed_ms=289.5,
        aec3_alignment_delay_ms=289.5,
        stream_delay_ms=None,
        separation_reliable=False,
        schema_version=2,
    )
    assert p.total_observed_ms == 289.5
    assert p.aec3_alignment_delay_ms == 289.5
    assert p.stream_delay_ms is None
    assert p.separation_reliable is False
    assert p.schema_version == 2


def test_calibration_profile_old_schema_migration():
    """Perfil antiguo (schema_version=1) se migra con campos None/False."""
    old_data = {
        "combination_id": "old123",
        "mic_stable_id": "mic1",
        "out_stable_id": "out1",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "aec3_delay_ms": 289.5,
        "confidence": 0.9,
        "valid": True,
        # Sin campos nuevos (schema_version implícito = 1)
    }
    p = CalibrationProfile.from_dict(old_data)
    assert p.schema_version == 1
    assert p.total_observed_ms is None
    assert p.aec3_alignment_delay_ms is None
    assert p.stream_delay_ms is None
    assert p.separation_reliable is False
    # profile_state debe ser 'pending' (no aplicable)
    assert p.profile_state() == PROFILE_STATE_PENDING


def test_calibration_profile_structural_state():
    """Perfil con separation_reliable=False es 'structural', no 'ready'."""
    p = CalibrationProfile(
        combination_id="test123",
        mic_stable_id="mic1",
        out_stable_id="out1",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=289.5,
        confidence=0.9,
        total_observed_ms=289.5,
        aec3_alignment_delay_ms=289.5,
        stream_delay_ms=None,
        separation_reliable=False,
        schema_version=2,
    )
    assert p.profile_state() == PROFILE_STATE_STRUCTURAL


def test_calibration_profile_ready_state():
    """Perfil con separación fiable y evidencia temporal completa es ready."""
    p = CalibrationProfile(
        combination_id="test123",
        mic_stable_id="mic1",
        out_stable_id="out1",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=289.5,
        confidence=0.9,
        total_observed_ms=289.5,
        aec3_alignment_delay_ms=289.5,
        stream_delay_ms=50,  # int, no float
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    )
    assert p.profile_state() == PROFILE_STATE_READY


def test_calibration_profile_pending_state():
    """Perfil inválido es 'pending'."""
    p = CalibrationProfile(
        combination_id="",
        mic_stable_id="mic1",
        out_stable_id="out1",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=289.5,
        confidence=0.9,
        total_observed_ms=289.5,
        aec3_alignment_delay_ms=289.5,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    )
    assert p.profile_state() == PROFILE_STATE_PENDING


def test_calibration_profile_validate_new_fields():
    """validate() verifica campos de separación si están presentes."""
    # Valor fuera de rango
    p = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        total_observed_ms=600.0,  # > MAX_DELAY_MS
        schema_version=2,
    )
    errors = p.validate()
    assert any("total_observed_ms" in e for e in errors)

    # MARK 7.9.3: stream_delay_ms debe ser int, no float.
    p2 = CalibrationProfile(
        combination_id="test",
        mic_stable_id="mic",
        out_stable_id="out",
        sample_rate=16000,
        hostapi_in="WASAPI",
        hostapi_out="WASAPI",
        aec3_delay_ms=100.0,
        stream_delay_ms=50.7,  # float, debe ser rechazado
        schema_version=2,
    )
    errors2 = p2.validate()
    assert any("stream_delay_ms" in e for e in errors2)


# ---------------------------------------------------------------------------
# FASE 5 — Protección del perfil histórico
# ---------------------------------------------------------------------------


def test_historical_profile_not_auto_activated(tmp_path):
    """El perfil histórico de 289.5 ms NO se activa automáticamente.

    Simula el perfil guardado en data/aec3_calibrations.json con
    schema_version=1 (sin campos de separación). Debe quedar en
    estado 'pending' y NO ser devuelto por find_for_devices().
    """
    # Crear store temporal con perfil antiguo.
    store_path = tmp_path / "aec3_calibrations.json"
    old_profile_data = {
        "schema_version": 1,
        "profiles": {
            "19b978c69535cc31": {
                "combination_id": "19b978c69535cc31",
                "mic_stable_id": "WASAPI|AVerMedia AM310",
                "out_stable_id": "WASAPI|Realtek Speaker",
                "sample_rate": 16000,
                "hostapi_in": "WASAPI",
                "hostapi_out": "WASAPI",
                "aec3_delay_ms": 289.5,
                "confidence": 0.897,
                "valid": True,
                "source": "calibrate_aec3",
                "notes": "repeats=3 ambiguous=0",
                # Sin campos nuevos -> schema_version implícito 1
            }
        }
    }
    store_path.write_text(json.dumps(old_profile_data), encoding="utf-8")

    store = CalibrationStore(store_path)
    # El perfil existe pero NO debe ser devuelto por get() (no es 'ready').
    profile = store.get("19b978c69535cc31")
    assert profile is None, "Perfil antiguo no debe ser aplicable"

    # get_any() sí lo devuelve para diagnóstico.
    any_profile = store.get_any("19b978c69535cc31")
    assert any_profile is not None
    assert any_profile.profile_state() == PROFILE_STATE_PENDING
    assert any_profile.aec3_delay_ms == 289.5
    assert any_profile.separation_reliable is False


def test_profile_with_unreliable_separation_not_applied(tmp_path):
    """Perfil con separation_reliable=False NO se aplica en producción."""
    store_path = tmp_path / "aec3_calibrations.json"
    profile_data = {
        "schema_version": 2,
        "profiles": {
            "test123": {
                "combination_id": "test123",
                "mic_stable_id": "mic1",
                "out_stable_id": "out1",
                "sample_rate": 16000,
                "hostapi_in": "WASAPI",
                "hostapi_out": "WASAPI",
                "aec3_delay_ms": 289.5,
                "confidence": 0.9,
                "valid": True,
                "total_observed_ms": 289.5,
                "aec3_alignment_delay_ms": 289.5,
                "stream_delay_ms": None,
                "separation_reliable": False,  # NO fiable
                "schema_version": 2,
            }
        }
    }
    store_path.write_text(json.dumps(profile_data), encoding="utf-8")

    store = CalibrationStore(store_path)
    # get() no debe devolverlo (no es 'ready').
    assert store.get("test123") is None
    # find_for_devices() tampoco.
    assert store.find_for_devices("mic1", "out1", 16000, "WASAPI", "WASAPI") is None


def test_profile_ready_is_applied(tmp_path):
    """Solo se aplica un perfil con separación y evidencia temporal completas."""
    store_path = tmp_path / "aec3_calibrations.json"
    profile_data = {
        "schema_version": 2,
        "profiles": {
            "test123": {
                "combination_id": "test123",
                "mic_stable_id": "mic1",
                "out_stable_id": "out1",
                "sample_rate": 16000,
                "hostapi_in": "WASAPI",
                "hostapi_out": "WASAPI",
                "aec3_delay_ms": 289.5,
                "confidence": 0.9,
                "valid": True,
                "total_observed_ms": 289.5,
                "aec3_alignment_delay_ms": 289.5,
                "stream_delay_ms": 50,
                "separation_reliable": True,
                "timestamp_alignment_valid": True,
                "callback_continuity_valid": True,
                "schema_version": 2,
            }
        }
    }
    store_path.write_text(json.dumps(profile_data), encoding="utf-8")

    store = CalibrationStore(store_path)
    profile = store.get("test123")
    assert profile is not None
    assert profile.profile_state() == PROFILE_STATE_READY
    assert profile.aec3_alignment_delay_ms == 289.5
    assert profile.stream_delay_ms == 50


# ---------------------------------------------------------------------------
# FASE 6 — Integración con VoiceManager
# ---------------------------------------------------------------------------


def test_voice_manager_applies_alignment_delay(tmp_path):
    """VoiceManager aplica aec3_alignment_delay_ms a FarEndBuffer."""
    from backend.voice.manager import VoiceConfig, VoiceManager

    class _Audio:
        sample_rate = 16000
        block_size = 512
        def start_capture(self, cb): pass
        def stop_capture(self): pass
        def play(self, audio, *, sample_rate=None, cancel_check=None): pass
        def stop_playback(self): pass
        def set_devices(self, **kw): pass
        def restart_capture(self): pass
        def is_playing(self): return False
        def set_reference_listener(self, l): pass

    class _STT:
        sample_rate = 16000
    class _TTS:
        sample_rate = 16000

    async def chat_fn(u, t):
        return {"reply": "ok", "provider": "fake"}

    # Crear perfil listo en store temporal.
    store_path = tmp_path / "aec3_calibrations.json"
    cid = combination_id("mic1", "out1", 16000, "WASAPI", "WASAPI")
    profile_data = {
        "schema_version": 2,
        "profiles": {
            cid: {
                "combination_id": cid,
                "mic_stable_id": "mic1",
                "out_stable_id": "out1",
                "sample_rate": 16000,
                "hostapi_in": "WASAPI",
                "hostapi_out": "WASAPI",
                "aec3_delay_ms": 289.5,
                "confidence": 0.9,
                "valid": True,
                "total_observed_ms": 289.5,
                "aec3_alignment_delay_ms": 250.0,  # diferente de total
                "stream_delay_ms": 50,
                "separation_reliable": True,
                "timestamp_alignment_valid": True,
                "callback_continuity_valid": True,
                "schema_version": 2,
            }
        }
    }
    store_path.write_text(json.dumps(profile_data), encoding="utf-8")

    cfg = VoiceConfig(
        full_duplex_engine=False,
        input_device=0,
        output_device=1,
    )
    vm = VoiceManager(
        audio=_Audio(), stt=_STT(), tts=_TTS(), chat_fn=chat_fn,
        config=cfg, config_path=tmp_path / "vc.json",
    )
    # Forzar combinación y store.
    vm._calibration_store = CalibrationStore(store_path)
    vm._current_combination_id = cid
    vm._active_combination = {
        "mic_stable_id": "mic1",
        "out_stable_id": "out1",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "combination_id": cid,
    }
    # Mock _current_combination para devolver la combinación forzada.
    vm._current_combination = lambda: vm._active_combination

    vm._apply_calibration_profile()

    # Verificar que se aplicó aec3_alignment_delay_ms (250.0), no total (289.5).
    assert vm.config.aec3_delay_ms == 250.0
    assert vm.config.stream_delay_ms == 50.0
    assert vm._calibration_status["state"] == "calibrated"
    assert vm._calibration_status["aec3_delay_ms"] == 250.0
    assert vm._calibration_status["total_observed_ms"] == 289.5
    assert vm._calibration_status["stream_delay_ms"] == 50.0
    assert vm._calibration_status["separation_reliable"] is True


def test_voice_manager_rejects_structural_profile(tmp_path):
    """VoiceManager NO aplica perfil con separation_reliable=False."""
    from backend.voice.manager import VoiceConfig, VoiceManager

    class _Audio:
        sample_rate = 16000
        block_size = 512
        def start_capture(self, cb): pass
        def stop_capture(self): pass
        def play(self, audio, *, sample_rate=None, cancel_check=None): pass
        def stop_playback(self): pass
        def set_devices(self, **kw): pass
        def restart_capture(self): pass
        def is_playing(self): return False
        def set_reference_listener(self, l): pass

    class _STT:
        sample_rate = 16000
    class _TTS:
        sample_rate = 16000

    async def chat_fn(u, t):
        return {"reply": "ok", "provider": "fake"}

    store_path = tmp_path / "aec3_calibrations.json"
    cid = combination_id("mic1", "out1", 16000, "WASAPI", "WASAPI")
    profile_data = {
        "schema_version": 2,
        "profiles": {
            cid: {
                "combination_id": cid,
                "mic_stable_id": "mic1",
                "out_stable_id": "out1",
                "sample_rate": 16000,
                "hostapi_in": "WASAPI",
                "hostapi_out": "WASAPI",
                "aec3_delay_ms": 289.5,
                "confidence": 0.9,
                "valid": True,
                "total_observed_ms": 289.5,
                "aec3_alignment_delay_ms": 289.5,
                "separation_reliable": False,  # NO fiable
                "schema_version": 2,
            }
        }
    }
    store_path.write_text(json.dumps(profile_data), encoding="utf-8")

    cfg = VoiceConfig(
        full_duplex_engine=False,
        input_device=0,
        output_device=1,
    )
    vm = VoiceManager(
        audio=_Audio(), stt=_STT(), tts=_TTS(), chat_fn=chat_fn,
        config=cfg, config_path=tmp_path / "vc.json",
    )
    vm._calibration_store = CalibrationStore(store_path)
    vm._current_combination_id = cid
    vm._active_combination = {
        "mic_stable_id": "mic1",
        "out_stable_id": "out1",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "combination_id": cid,
    }
    # Mock _current_combination para devolver la combinación forzada.
    vm._current_combination = lambda: vm._active_combination

    vm._apply_calibration_profile()

    # NO debe aplicar el perfil; debe quedar en 'structural'.
    assert vm._calibration_status["state"] == "structural"
    assert vm._calibration_status["aec3_delay_ms"] is None
    # config.aec3_delay_ms debe mantener el valor por defecto (40.0).
    assert vm.config.aec3_delay_ms == 40.0


# ---------------------------------------------------------------------------
# FASE 7 — Jitter y diagnóstico temporal
# ---------------------------------------------------------------------------


def test_jitter_analysis_callback_intervals():
    """Verifica que el jitter se calcula correctamente con intervalos reales."""
    t = TemporalTelemetry()
    base = time.monotonic()
    period = 0.032  # 32 ms esperado
    # Simular callbacks con jitter realista.
    for i in range(100):
        # Intervalo con jitter gaussiano.
        jitter = np.random.normal(0, 0.005)  # 5 ms std
        t.record_callback(base + i * period + jitter, frames=512)
    snap = t.snapshot(expected_period_s=period)
    assert "interval_s" in snap
    assert "jitter_s" in snap
    # El jitter debe ser pequeño comparado con el periodo.
    assert snap["jitter_s"]["mean"] < 0.01  # < 10 ms


def test_jitter_does_not_affect_correlation():
    """La correlación cruzada no depende de timestamps de callback.

    La estimación de retardo usa las señales de audio (muestras), no los
    timestamps de callback. El jitter afecta la telemetría temporal pero
    NO la correlación.
    """
    from backend.voice.xcorrelate import estimate_delay_multi
    from scripts.calibrate_aec3 import make_sweep, resample_anti_alias

    sr_native = 48000
    sr_proc = 16000
    duration = 1.0
    delay_ms = 50.0

    # Señal de referencia y captura con retardo conocido.
    ref_native = make_sweep(duration, sr_native, amp=0.5)
    n_native = ref_native.size
    delay_samples_native = int(delay_ms / 1000.0 * sr_native)
    cap_native = np.zeros(n_native, dtype=np.float32)
    cap_native[delay_samples_native:] = ref_native[:n_native - delay_samples_native]

    # Remuestrear a 16 kHz.
    ref_proc = resample_anti_alias(ref_native, sr_native, sr_proc)
    cap_proc = resample_anti_alias(cap_native, sr_native, sr_proc)

    # Estimar retardo (no usa timestamps de callback).
    res = estimate_delay_multi(ref_proc, [cap_proc], sr_proc, max_lag_s=0.3)
    delay_est = res.get("delay_ms", 0.0)
    assert abs(delay_est - delay_ms) < 10.0


# ---------------------------------------------------------------------------
# Tests de regresión: asegurar que no se rompe nada existente
# ---------------------------------------------------------------------------


def test_calibration_store_schema_version():
    """SCHEMA_VERSION es 2 y los perfiles antiguos se migran."""
    assert SCHEMA_VERSION == 2


def test_calibration_profile_backward_compatible():
    """CalibrationProfile.from_dict acepta datos antiguos sin campos nuevos."""
    old_data = {
        "combination_id": "test",
        "mic_stable_id": "mic",
        "out_stable_id": "out",
        "sample_rate": 16000,
        "hostapi_in": "WASAPI",
        "hostapi_out": "WASAPI",
        "aec3_delay_ms": 100.0,
        "confidence": 0.8,
    }
    p = CalibrationProfile.from_dict(old_data)
    assert p.aec3_delay_ms == 100.0
    assert p.schema_version == 1  # default para datos antiguos
    assert p.separation_reliable is False
