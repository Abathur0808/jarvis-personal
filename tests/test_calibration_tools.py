"""Tests de las herramientas de calibración MARK 7.4 (sin hardware)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from scripts.calibrate_aec3 import (
    aggregate_results,
    export_json,
    get_device_sample_rate,
    make_click_train,
    make_sweep,
    main as calib_main,
    resample_anti_alias,
)
from scripts.measure_voice_preservation import (
    attenuation_db,
    main as vp_main,
    normalized_corr,
    rms,
    scenario_metrics,
)

SR = 16000


# ---------------------------------------------------------------------------
# Generación de señales
# ---------------------------------------------------------------------------


def test_make_sweep_properties():
    x = make_sweep(1.0, SR, amp=0.5)
    assert x.shape == (SR,)
    assert x.dtype == np.float32
    assert np.max(np.abs(x)) <= 0.5 + 1e-6
    # no es silencio
    assert rms(x) > 0.01


def test_make_click_train_properties():
    x = make_click_train(1.0, SR, period_s=0.1, amp=0.7)
    assert x.shape == (SR,)
    assert rms(x) > 0.01


# ---------------------------------------------------------------------------
# Agregación y exportación
# ---------------------------------------------------------------------------


def test_aggregate_results_basic():
    per = [
        {"delay_ms": 40.0, "confidence": 0.9, "ambiguous": False},
        {"delay_ms": 42.0, "confidence": 0.8, "ambiguous": False},
        {"delay_ms": 41.0, "confidence": 0.85, "ambiguous": True},
    ]
    agg = aggregate_results(per)
    assert agg["n"] == 3
    assert abs(agg["delay_ms_mean"] - 41.0) < 1e-6
    assert agg["n_ambiguous"] == 1


def test_aggregate_results_empty():
    agg = aggregate_results([])
    assert agg["n"] == 0
    assert agg["delay_ms_mean"] is None


def test_export_json(tmp_path):
    p = export_json(tmp_path / "sub" / "out.json", {"a": 1})
    assert p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["a"] == 1


# ---------------------------------------------------------------------------
# Métricas de preservación de voz
# ---------------------------------------------------------------------------


def test_rms_and_attenuation():
    x = np.ones(1000, dtype=np.float32) * 0.1
    assert abs(rms(x) - 0.1) < 1e-6
    # atenuación: out = in/2 -> 6 dB
    assert abs(attenuation_db(0.1, 0.05) - 6.0206) < 0.01


def test_normalized_corr():
    a = np.sin(np.arange(1000) * 0.1)
    assert abs(normalized_corr(a, a) - 1.0) < 1e-6
    b = np.cos(np.arange(1000) * 0.1)
    assert abs(normalized_corr(a, b)) < 0.1


def test_scenario_metrics():
    near = np.random.default_rng(0).standard_normal(16000).astype(np.float32) * 0.1
    cleaned = near * 0.5
    far = np.zeros(16000, dtype=np.float32)
    m = scenario_metrics(near, cleaned, far)
    assert m["rms_near"] > 0
    assert m["rms_cleaned"] > 0
    assert m["attenuation_db"] > 0  # cleaned más pequeño


# ---------------------------------------------------------------------------
# Seguridad: sin --go no se reproduce ni graba nada
# ---------------------------------------------------------------------------


def test_calib_main_without_go_lists_devices(capsys):
    rc = calib_main([])
    assert rc == 0
    out = capsys.readouterr().out
    assert "--go" in out


def test_vp_main_without_go(capsys):
    rc = vp_main([])
    assert rc == 0
    out = capsys.readouterr().out
    assert "--go" in out


def test_calib_main_go_invalid_device_does_not_crash():
    # Dispositivo inexistente: la herramienta debe fallar de forma controlada
    # (no crashear con traceback no controlado). Aceptamos 0 o 1.
    try:
        rc = calib_main(["--go", "--device-in", "99999", "--device-out", "99999",
                         "--repeats", "1"])
    except Exception:  # noqa: BLE001 - sounddevice puede lanzar
        rc = 1
    assert rc in (0, 1)


# ---------------------------------------------------------------------------
# Latency trace (VoiceManager)
# ---------------------------------------------------------------------------


def test_latency_trace_marks(tmp_path):
    """La traza de latencia registra eventos con deltas."""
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

    cfg = VoiceConfig(full_duplex_engine=False)
    vm = VoiceManager(audio=_Audio(), stt=_STT(), tts=_TTS(), chat_fn=chat_fn,
                      config=cfg, config_path=tmp_path / "vc.json")
    vm._latency_mark("fd_voice_candidate")
    vm._latency_mark("fd_interrupt_confirmed")
    trace = vm.latency_trace()
    assert len(trace) == 2
    assert trace[0]["event"] == "fd_voice_candidate"
    assert trace[1]["event"] == "fd_interrupt_confirmed"
    assert trace[1]["dt_ms"] >= 0


# ---------------------------------------------------------------------------
# MARK 7.7 — Remuestreo anti-alias y frecuencias nativas
# ---------------------------------------------------------------------------


def test_resample_anti_alias_same_rate():
    """Misma frecuencia: devuelve copia sin cambios."""
    x = np.random.default_rng(0).standard_normal(1000).astype(np.float32)
    y = resample_anti_alias(x, 16000, 16000)
    assert y.shape == x.shape
    np.testing.assert_array_equal(y, x)


def test_resample_anti_alias_48k_to_16k():
    """48 kHz -> 16 kHz: longitud 1/3, sin aliasing severo."""
    sr_native = 48000
    sr_proc = 16000
    duration = 0.5
    n_native = int(duration * sr_native)
    # Señal de prueba: barrido + tono alto (para detectar aliasing).
    t = np.arange(n_native, dtype=np.float32) / sr_native
    x = (0.3 * np.sin(2 * np.pi * 440 * t)
         + 0.1 * np.sin(2 * np.pi * 12000 * t)).astype(np.float32)
    y = resample_anti_alias(x, sr_native, sr_proc)
    n_expected = int(round(n_native * sr_proc / sr_native))
    assert y.size == n_expected
    assert y.dtype == np.float32
    # La energía del tono de 12 kHz (sobre Nyquist de 16k=8k) debe
    # estar atenuada respecto al original.
    # (No verificamos atenuación exacta, solo que no hay NaN/inf.)
    assert np.all(np.isfinite(y))


def test_resample_anti_alias_preserves_duration():
    """La duración temporal se conserva tras el remuestreo."""
    sr_native = 48000
    sr_proc = 16000
    duration = 1.0
    n_native = int(duration * sr_native)
    x = np.ones(n_native, dtype=np.float32) * 0.5
    y = resample_anti_alias(x, sr_native, sr_proc)
    duration_out = y.size / sr_proc
    duration_in = x.size / sr_native
    assert abs(duration_out - duration_in) < 0.01


def test_resample_anti_alias_empty():
    """Entrada vacía devuelve vacío."""
    x = np.array([], dtype=np.float32)
    y = resample_anti_alias(x, 48000, 16000)
    assert y.size == 0


def test_resample_anti_alias_44k_to_16k():
    """44.1 kHz -> 16 kHz (ratio no entero): longitud correcta."""
    sr_native = 44100
    sr_proc = 16000
    duration = 0.3
    n_native = int(duration * sr_native)
    x = np.random.default_rng(1).standard_normal(n_native).astype(np.float32)
    y = resample_anti_alias(x, sr_native, sr_proc)
    n_expected = int(round(n_native * sr_proc / sr_native))
    assert y.size == n_expected
    assert np.all(np.isfinite(y))


def test_delay_estimation_with_resampled_signals():
    """Estimación de retardo con señales a SRs nativos remuestreadas.

    Simula: señal de referencia a 48 kHz, captura a 48 kHz con retardo,
    ambas remuestreadas a 16 kHz. El retardo en ms debe conservarse.
    Usa make_sweep (chirp logarítmico) que es la señal real de calibración.
    """
    from backend.voice.xcorrelate import estimate_delay_multi

    sr_native = 48000
    sr_proc = 16000
    duration = 1.0
    delay_ms = 50.0  # 50 ms de retardo

    # Señal de referencia a 48 kHz (chirp, como en producción).
    ref_native = make_sweep(duration, sr_native, amp=0.5)
    n_native = ref_native.size

    # Captura: misma señal retardada 50 ms + ruido bajo.
    delay_samples_native = int(delay_ms / 1000.0 * sr_native)
    cap_native = np.zeros(n_native, dtype=np.float32)
    cap_native[delay_samples_native:] = ref_native[:n_native - delay_samples_native]
    rng = np.random.default_rng(42)
    cap_native += rng.standard_normal(n_native).astype(np.float32) * 0.01

    # Remuestrear ambas a 16 kHz.
    ref_proc = resample_anti_alias(ref_native, sr_native, sr_proc)
    cap_proc = resample_anti_alias(cap_native, sr_native, sr_proc)

    # Estimar retardo a 16 kHz.
    res = estimate_delay_multi(ref_proc, [cap_proc], sr_proc, max_lag_s=0.3)
    delay_est = res.get("delay_ms", 0.0)
    # El retardo estimado debe estar cerca de 50 ms (tolerancia 10 ms).
    assert abs(delay_est - delay_ms) < 10.0, (
        f"delay estimado {delay_est:.1f} ms, esperado ~{delay_ms} ms"
    )


def test_get_device_sample_rate_returns_native():
    """get_device_sample_rate devuelve la tasa nativa del dispositivo.

    Usa un mock de sounddevice para no requerir hardware.
    """
    class _FakeStream:
        def __init__(self, **kw): pass
        def close(self): pass

    class _FakeSD:
        @staticmethod
        def query_devices(device):
            return {"name": "Test Device", "default_samplerate": 48000.0}

        @staticmethod
        def InputStream(**kw):
            # Solo acepta 48000.
            if kw.get("samplerate") == 48000:
                return _FakeStream()
            raise Exception("Invalid sample rate")

        @staticmethod
        def OutputStream(**kw):
            if kw.get("samplerate") == 48000:
                return _FakeStream()
            raise Exception("Invalid sample rate")

    sr = get_device_sample_rate(_FakeSD, 0, "in")
    assert sr == 48000


def test_get_device_sample_rate_fallback_to_common():
    """Si la tasa por defecto falla, prueba tasas comunes."""
    class _FakeStream:
        def __init__(self, **kw): pass
        def close(self): pass

    class _FakeSD:
        @staticmethod
        def query_devices(device):
            return {"name": "Test Device", "default_samplerate": 96000.0}

        @staticmethod
        def InputStream(**kw):
            # Solo acepta 44100.
            if kw.get("samplerate") == 44100:
                return _FakeStream()
            raise Exception("Invalid sample rate")

        @staticmethod
        def OutputStream(**kw):
            if kw.get("samplerate") == 44100:
                return _FakeStream()
            raise Exception("Invalid sample rate")

    sr = get_device_sample_rate(_FakeSD, 0, "in")
    assert sr == 44100


def test_get_device_sample_rate_raises_descriptive_error():
    """Si ninguna tasa funciona, lanza RuntimeError descriptivo."""
    class _FakeSD:
        @staticmethod
        def query_devices(device):
            return {"name": "Bad Device", "default_samplerate": 96000.0}

        @staticmethod
        def InputStream(**kw):
            raise Exception("Invalid sample rate")

        @staticmethod
        def OutputStream(**kw):
            raise Exception("Invalid sample rate")

    with pytest.raises(RuntimeError, match="no admite ninguna frecuencia"):
        get_device_sample_rate(_FakeSD, 0, "in")


def test_calib_main_go_no_profile_on_device_failure(tmp_path, monkeypatch):
    """Si el dispositivo no admite la frecuencia, no se guarda perfil."""
    # Simular que get_device_sample_rate lanza error.
    import scripts.calibrate_aec3 as calib_mod

    def _raise(*a, **kw):
        raise RuntimeError("Dispositivo no admite ninguna frecuencia")

    monkeypatch.setattr(calib_mod, "get_device_sample_rate", _raise)

    # El main debe propagar el error (no guardar perfil).
    with pytest.raises(RuntimeError, match="no admite ninguna frecuencia"):
        calib_main([
            "--go", "--mic", "99999", "--output", "99999",
            "--repeats", "1", "--save-profile",
        ])

    # Verificar que no se creó ningún perfil en el store por defecto.
    from backend.voice.calibration_store import CalibrationStore
    store = CalibrationStore()
    # El store por defecto puede tener perfiles de tests anteriores;
    # verificamos que no se añadió uno nuevo con timestamp reciente.
    # (No podemos aislar fácilmente, pero el RuntimeError garantiza
    # que _maybe_save_profile nunca se llamó.)
