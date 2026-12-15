"""Tests del motor full-duplex MARK 7.1.

Cobertura:
- FASE 1: continuidad sample-exacta del buffer AEC3 (stub identidad).
- FASE 2: reloj de referencia far indexado por tiempo (silencios/pausas).
- FASE 3: DSP sintético de eco y doble habla (señales armónicas, NO voz real).
- FASE 4: interrupción y conservación de la primera palabra.
- FASE 5: invalidación de generaciones Fish.
- FASE 6: telemetría/config.

Las pruebas DSP usan señales SINTÉTICAS (armónicos + vibrato) y NO
demuestran calidad acústica real en una habitación.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from backend.voice.full_duplex import (
    AEC3Engine,
    AudioGeneration,
    FarEndBuffer,
    FullDuplexConfig,
    FullDuplexEngine,
    InterruptionConfig,
    InterruptionController,
    _AEC3_AVAILABLE,
)

pytestmark = pytest.mark.skipif(not _AEC3_AVAILABLE, reason="pywebrtc_audio no disponible")

SR = 16000
FRAME = 160


def _ramp(n: int, amp: float = 1e-6) -> np.ndarray:
    return (np.arange(n, dtype=np.float32) * amp)


def _voice_like(n: int, sr: int = SR, seed: int = 0, f0: float = 180.0) -> np.ndarray:
    """Señal armónica con vibrato que imita voz (SINTÉTICA, no real)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float32) / sr
    vib = 1 + 0.03 * np.sin(2 * np.pi * 5.0 * t)
    phase = 2 * np.pi * f0 * np.cumsum(vib) / sr
    sig = (
        0.5 * np.sin(phase)
        + 0.3 * np.sin(2 * phase)
        + 0.15 * np.sin(3 * phase)
        + 0.05 * rng.standard_normal(n).astype(np.float32)
    )
    return (sig * 0.2).astype(np.float32)


class _IdentityAP:
    """Stub de AudioProcessor: identidad (para probar el buffer, no AEC)."""

    speech_probability = 0.5
    gain_db = 0.0

    def process(self, near, far):
        return near

    def reset(self):
        pass


def _identity_engine() -> AEC3Engine:
    eng = AEC3Engine(SR, delay_ms=40.0)
    eng._ap = _IdentityAP()
    eng.reset()  # re-prime con el stub
    eng._ap = _IdentityAP()
    return eng


# ---------------------------------------------------------------------------
# FASE 1 — Continuidad sample-exacta
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bs", [160, 320, 480, 512, 640, 1024, 2048])
def test_aec3_continuity_identity(bs):
    """Con AEC identidad, la salida debe ser la entrada desplazada solo por
    el colchón de priming (sin pérdidas, duplicados ni ceros internos)."""
    eng = _identity_engine()
    total = bs * 7
    near = _ramp(total)
    t0 = time.monotonic()
    outs = []
    for i in range(0, total, bs):
        now = t0 + (i + bs) / SR
        outs.append(eng.process(near[i:i + bs], now=now))
    out = np.concatenate(outs)
    assert out.size == total, f"bs={bs}: out {out.size} != in {total}"
    assert eng.underflow_count == 0, f"bs={bs}: underflow={eng.underflow_count}"
    cushion = eng.PRIME_FRAMES * eng.FRAME
    # Cabecera = colchón de silencio procesado.
    assert np.allclose(out[:cushion], 0.0, atol=1e-9)
    # Tras el colchón: identidad exacta con la entrada.
    seg = out[cushion:]
    exp = near[:seg.size]
    assert seg.size == exp.size
    assert np.array_equal(seg, exp), f"bs={bs}: discontinuidad interna"


def test_aec3_continuity_512_scenario():
    """Reproduce el escenario de la auditoría: bloques de 512, frames 160."""
    eng = _identity_engine()
    bs = 512
    total = bs * 20
    near = _ramp(total, amp=1e-5)
    t0 = time.monotonic()
    outs = [eng.process(near[i:i + bs], now=t0 + (i + bs) / SR)
            for i in range(0, total, bs)]
    out = np.concatenate(outs)
    assert out.size == total
    assert eng.underflow_count == 0
    cushion = eng.PRIME_FRAMES * eng.FRAME
    assert np.array_equal(out[cushion:], near[:total - cushion])


def test_aec3_no_artificial_zeros_midstream():
    eng = _identity_engine()
    bs = 512
    near = _ramp(bs * 10, amp=1e-5)
    t0 = time.monotonic()
    out = np.concatenate([
        eng.process(near[i:i + bs], now=t0 + (i + bs) / SR)
        for i in range(0, near.size, bs)
    ])
    cushion = eng.PRIME_FRAMES * eng.FRAME
    seg = out[cushion:]
    # La rampa nunca es cero tras el primer elemento; no debe haber huecos.
    assert int((np.abs(seg[1:]) < 1e-12).sum()) == 0


# ---------------------------------------------------------------------------
# FASE 2 — Reloj de referencia far
# ---------------------------------------------------------------------------


def test_far_end_buffer_continuous_playback():
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 1000.0
    far = np.arange(SR, dtype=np.float32)
    buf.push(far, t0)
    block = buf.get_block(160, t0 + 1.0)
    assert block.shape == (160,)
    assert np.any(block != 0.0)


def test_far_end_buffer_pause_returns_zeros_not_stale():
    """Tras una pausa, la referencia debe ser silencio, no un bloque viejo."""
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 1000.0
    far = np.ones(1600, dtype=np.float32) * 0.5  # 100 ms de far
    buf.push(far, t0)
    during = buf.get_block(160, t0 + 0.08)
    assert np.any(during != 0.0)
    after = buf.get_block(160, t0 + 0.6)
    assert np.allclose(after, 0.0), "pausa debe dar ceros, no far obsoleto"


def test_far_end_buffer_pause_100ms_500ms_1s():
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 2000.0
    buf.push(np.ones(1600, dtype=np.float32) * 0.3, t0)  # 100 ms
    for pause_s in (0.1, 0.5, 1.0):
        end_ts = t0 + 0.1 + pause_s
        block = buf.get_block(160, end_ts)
        if pause_s >= 0.5:
            assert np.allclose(block, 0.0), f"pause={pause_s}"


def test_far_end_buffer_stop_during_playback():
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 3000.0
    buf.push(np.ones(3200, dtype=np.float32) * 0.4, t0)  # 200 ms
    block = buf.get_block(160, t0 + 0.3)
    assert np.allclose(block, 0.0)


def test_far_end_buffer_restart():
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 4000.0
    buf.push(np.ones(1600, dtype=np.float32) * 0.2, t0)
    buf.reset()
    assert buf.get_block(160, t0 + 0.05).shape == (160,)
    assert np.allclose(buf.get_block(160, t0 + 0.05), 0.0)


def test_far_end_buffer_empty_and_insufficient():
    buf = FarEndBuffer(SR, delay_ms=40.0)
    assert buf.get_block(160, 5000.0).shape == (160,)
    assert np.allclose(buf.get_block(160, 5000.0), 0.0)
    buf.push(np.ones(100, dtype=np.float32), 5000.0)
    assert np.allclose(buf.get_block(160, 5000.5), 0.0)


def test_far_end_buffer_read_after_silence():
    """Nunca entregar el mismo bloque antiguo como referencia posterior."""
    buf = FarEndBuffer(SR, delay_ms=40.0)
    t0 = 6000.0
    marker = np.full(1600, 0.7, dtype=np.float32)
    buf.push(marker, t0)
    b1 = buf.get_block(160, t0 + 0.1)
    b2 = buf.get_block(160, t0 + 1.1)
    assert np.allclose(b2, 0.0)


def test_far_end_buffer_misaligned_reference():
    buf = FarEndBuffer(SR, delay_ms=200.0)
    t0 = 7000.0
    buf.push(_ramp(1600, amp=1e-3), t0)
    block = buf.get_block(160, t0 + 0.05)
    assert block.shape == (160,)
    assert np.all(np.isfinite(block))


# ---------------------------------------------------------------------------
# FASE 3 — DSP sintético de eco y doble habla
# ---------------------------------------------------------------------------


def _drive_echo(eng: AEC3Engine, far: np.ndarray, near: np.ndarray,
                base: float, block: int = 512):
    """Alimenta far/near al motor con timestamps coherentes.

    far sample j se emite en base + j/sr; near se procesa en bloques con
    now = base + (i+block)/sr.
    """
    chunk = 1024
    for j in range(0, far.size, chunk):
        seg = far[j:j + chunk]
        ts = base + j / SR
        eng.push_far(seg, ts)
    outs = []
    n = near.size
    for i in range(0, n - block + 1, block):
        now = base + (i + block) / SR
        outs.append(eng.process(near[i:i + block], now=now))
    return np.concatenate(outs) if outs else np.zeros(0, dtype=np.float32)


def test_dsp_echo_only_attenuated():
    """Eco solamente: AEC3 debe atenuar el eco residual (SINTÉTICO)."""
    sr = SR
    echo_delay = 320  # 20 ms
    delay_ms = echo_delay * 1000.0 / sr
    eng = AEC3Engine(sr, delay_ms=delay_ms, noise_suppression=True,
                     high_pass_filter=True)
    n = int(1.0 * sr)
    far = _voice_like(n, sr, seed=1, f0=170.0)
    near = np.zeros(n, dtype=np.float32)
    near[echo_delay:] = far[:-echo_delay] * 0.5
    base = time.monotonic()
    out = _drive_echo(eng, far, near, base)
    warm = int(0.3 * sr)
    near_e = near[warm:]
    out_e = out[warm:]
    near_rms = float(np.sqrt(np.mean(near_e.astype(np.float64) ** 2)))
    out_rms = float(np.sqrt(np.mean(out_e.astype(np.float64) ** 2)))
    assert near_rms > 1e-4
    assert out_rms < near_rms * 0.7, (
        f"eco residual {out_rms:.5f} no atenuado vs near {near_rms:.5f}"
    )


def test_dsp_double_talk_preserves_user():
    """Eco + voz de usuario: la voz del usuario debe conservarse (SINTÉTICO)."""
    sr = SR
    echo_delay = 320
    delay_ms = echo_delay * 1000.0 / sr
    eng = AEC3Engine(sr, delay_ms=delay_ms, noise_suppression=True,
                     high_pass_filter=True)
    n = int(1.2 * sr)
    far = _voice_like(n, sr, seed=2, f0=170.0)
    user = _voice_like(n, sr, seed=3, f0=260.0)
    near = np.zeros(n, dtype=np.float32)
    near[echo_delay:] += far[:-echo_delay] * 0.4
    near += user * 0.8
    base = time.monotonic()
    out = _drive_echo(eng, far, near, base)
    warm = int(0.3 * sr)
    out_e = out[warm:]
    out_rms = float(np.sqrt(np.mean(out_e.astype(np.float64) ** 2)))
    assert out_rms > 1e-3, f"doble habla aniquiló la voz: rms={out_rms}"


def test_dsp_far_silence_near_voice():
    """Far en silencio mientras near tiene voz: la voz debe pasar."""
    eng = AEC3Engine(SR, delay_ms=40.0)
    n = 512 * 20
    near = _voice_like(n, SR, seed=4, f0=220.0)
    base = time.monotonic()
    outs = [eng.process(near[i:i + 512], now=base + (i + 512) / SR)
            for i in range(0, n, 512)]
    out = np.concatenate(outs)
    warm = eng.PRIME_FRAMES * eng.FRAME
    out_rms = float(np.sqrt(np.mean(out[warm:].astype(np.float64) ** 2)))
    assert out_rms > 1e-3


def test_dsp_reset_new_session():
    eng = AEC3Engine(SR, delay_ms=40.0)
    n = 512 * 10
    near = _voice_like(n, SR, seed=5)
    base = time.monotonic()
    for i in range(0, n, 512):
        eng.process(near[i:i + 512], now=base + (i + 512) / SR)
    eng.reset()
    out = eng.process(_voice_like(512, SR, seed=6), now=base + 1.0)
    assert out.shape == (512,)
    assert np.all(np.isfinite(out))


# ---------------------------------------------------------------------------
# FASE 4 — Interrupción y primera palabra
# ---------------------------------------------------------------------------


def _ctrl(**kw) -> InterruptionController:
    cfg = InterruptionConfig(
        speech_prob_threshold=kw.get("prob", 0.5),
        clean_rms_threshold=kw.get("rms", 0.005),
        confirm_ms=kw.get("confirm_ms", 100),
        double_talk_ratio=kw.get("dt_ratio", 1.8),
    )
    return InterruptionController(cfg)


def test_controller_interrupt_after_confirm():
    c = _ctrl(confirm_ms=100)
    now = time.monotonic()
    fired = False
    for i in range(6):
        fired = c.process_block(
            now=now + i * 0.032, near_rms=0.05, clean_rms=0.02,
            speech_prob=0.9, far_rms=0.01, playing=True, generation=1,
        ) or fired
    assert fired


def test_controller_no_interrupt_on_echo_only():
    c = _ctrl()
    now = time.monotonic()
    fired = False
    for i in range(20):
        fired = c.process_block(
            now=now + i * 0.032, near_rms=0.02, clean_rms=0.001,
            speech_prob=0.2, far_rms=0.05, playing=True, generation=1,
        ) or fired
    assert not fired


def test_controller_double_talk_only_when_playing():
    """En huecos (playing=False) la doble habla no debe dispararse por far=0."""
    c = _ctrl()
    now = time.monotonic()
    c.process_block(
        now=now, near_rms=0.05, clean_rms=0.02, speech_prob=0.9,
        far_rms=0.0, playing=False, generation=1,
    )
    assert c._last_double_talk is False


def test_controller_resets_when_voice_stops():
    c = _ctrl(confirm_ms=200)
    now = time.monotonic()
    for i in range(3):
        c.process_block(
            now=now + i * 0.032, near_rms=0.05, clean_rms=0.02,
            speech_prob=0.9, far_rms=0.01, playing=True, generation=1,
        )
    c.process_block(
        now=now + 0.2, near_rms=0.001, clean_rms=0.0005,
        speech_prob=0.1, far_rms=0.0, playing=True, generation=1,
    )
    fired = c.process_block(
        now=now + 0.25, near_rms=0.05, clean_rms=0.02,
        speech_prob=0.9, far_rms=0.01, playing=True, generation=1,
    )
    assert not fired


def test_controller_no_max_confirm_dead_code():
    """No debe existir rama de timeout_confirmacion (código muerto)."""
    events = []
    c2 = InterruptionController(
        InterruptionConfig(speech_prob_threshold=0.5, clean_rms_threshold=0.005,
                           confirm_ms=50),
        on_event=events.append,
    )
    now = time.monotonic()
    for i in range(3):
        c2.process_block(
            now=now + i * 0.032, near_rms=0.05, clean_rms=0.02,
            speech_prob=0.9, far_rms=0.01, playing=True, generation=1,
        )
    kinds = [e.kind for e in events]
    assert "interrupt" in kinds
    assert "timeout_confirmacion" not in [e.reason for e in events]


# ---------------------------------------------------------------------------
# FASE 5 — Invalidación de generaciones
# ---------------------------------------------------------------------------


def test_generation_begin_cancel_current():
    g = AudioGeneration()
    gen = g.begin()
    assert g.is_current(gen)
    g.cancel(gen)
    assert not g.is_current(gen)
    assert g.is_cancelled(gen)


def test_generation_new_begin_invalidates_old():
    g = AudioGeneration()
    g1 = g.begin()
    g.cancel(g1)
    g2 = g.begin()
    assert g2 != g1
    assert g.is_current(g2)
    assert not g.is_current(g1)


def test_fd_engine_cancel_invalidates_generation():
    eng = FullDuplexEngine(FullDuplexConfig(sample_rate=SR))
    gen = eng.begin_speaking()
    eng.cancel()
    assert not eng.generations.is_current(gen)


def test_fd_engine_process_block_during_speaking():
    eng = FullDuplexEngine(FullDuplexConfig(sample_rate=SR))
    eng.begin_speaking()
    eng.push_far(_ramp(512, amp=1e-3), time.monotonic())
    clean, interrupt = eng.process_block(_ramp(512), playing=True)
    assert clean.shape == (512,)
    assert isinstance(interrupt, bool)


def test_fd_engine_telemetry_no_private():
    eng = FullDuplexEngine(FullDuplexConfig(sample_rate=SR))
    eng.begin_speaking()
    eng.push_far(_ramp(512, amp=1e-3), time.monotonic())
    eng.process_block(_ramp(512), playing=True)
    tel = eng.telemetry()
    assert "aec_underflow_count" in tel
    assert "out_buf_samples" in tel
    assert "far_total_samples" in tel
    assert "far_chunks" in tel
    assert "generation" in tel


# ---------------------------------------------------------------------------
# Integración VoiceManager
# ---------------------------------------------------------------------------


class _FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def transcribe(self, s, sample_rate=16000):
        return ""
    def is_ready(self): return True
    def status(self): return {}


class _FakeTTS:
    name = "fake-tts"; sample_rate = 16000
    def synthesize(self, text): return np.zeros(1600, dtype=np.float32)
    def synthesize_stream(self, text):
        yield np.zeros(1600, dtype=np.float32)
    def is_ready(self): return True


class _FakeAudio:
    def __init__(self):
        self.played = []
        self.stopped = 0
        self._ref = np.zeros(0, dtype=np.float32)
        self._listener = None
        self._playing = False
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self):
        self.stopped += 1
        self._playing = False
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def is_playing(self): return self._playing
    def set_reference_listener(self, cb): self._listener = cb
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))
        self._playing = True
        self._ref = np.concatenate([self._ref, audio.astype(np.float32)])
        if self._ref.size > 96000:
            self._ref = self._ref[-96000:]
        if self._listener is not None:
            self._listener(audio.astype(np.float32), time.monotonic())
    def playback_reference(self, n):
        if self._ref.size < n:
            return None
        return self._ref[-n:].copy()


def _vm_fd(tmp_path, *, full_duplex=True):
    from backend.voice.manager import VoiceConfig, VoiceManager

    audio = _FakeAudio(); stt = _FakeSTT(); tts = _FakeTTS()
    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="yarvis", tts_enabled=True,
        conversation_mode=True, echo_tail_ms=1, progress_enabled=False,
        listen_timeout_s=15, allow_barge_in=True, aec_enabled=True,
        barge_in_min_ms=0, vad_silence_ms=30, barge_in_warmup_ms=0,
        input_gain=1.0, full_duplex_engine=full_duplex,
    )
    async def chat_fn(u, t): return {"reply": "respuesta", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio


def test_vm_fd_engine_created_when_enabled(tmp_path):
    vm, _ = _vm_fd(tmp_path, full_duplex=True)
    assert vm._fd_engine is not None


def test_vm_fd_engine_none_when_disabled(tmp_path):
    vm, _ = _vm_fd(tmp_path, full_duplex=False)
    assert vm._fd_engine is None


def test_vm_fd_interruption_transitions_to_listening(tmp_path):
    from backend.voice.full_duplex import InterruptionEvent
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.SPEAKING)
    generation = vm._fd_begin_speaking()
    audio._playing = True
    ev = InterruptionEvent(
        kind="interrupt", ts=time.monotonic(), reason="voz_confirmada",
        speech_ms=200.0, speech_prob=0.9, clean_rms=0.02,
        double_talk=True, generation=generation,
    )
    vm._on_fd_interruption(ev)
    assert vm.state.state == VoiceState.LISTENING
    assert audio.stopped >= 1


def test_vm_fd_interruption_ignored_when_not_speaking(tmp_path):
    from backend.voice.full_duplex import InterruptionEvent
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.LISTENING)
    ev = InterruptionEvent(kind="interrupt", ts=time.monotonic())
    vm._on_fd_interruption(ev)
    assert vm.state.state == VoiceState.LISTENING
    assert audio.stopped == 0


def test_vm_fd_legacy_barge_in_bypassed_when_fd_active(tmp_path):
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 5.0
    block = _ramp(512, amp=0.05)
    vm._on_audio_block(block)
    assert vm._barge_candidate_ts == 0.0


def test_vm_fd_generation_invalidated_blocks_late_fragment(tmp_path):
    """Una generación cancelada no debe reproducir fragmentos tardíos."""
    from backend.voice.state import VoiceState
    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.SPEAKING)
    gen = vm._fd_begin_speaking()
    vm._fd_engine.cancel()
    assert vm._fd_is_current(gen) is False


# ---------------------------------------------------------------------------
# MARK 7.2 FASE 1 — Reloj near basado en timestamps + discontinuidades
# ---------------------------------------------------------------------------


def _identity_engine_spy():
    """Motor AEC3 con stub identidad + espía de far.get_block(end_ts)."""
    eng = _identity_engine()
    calls: list[tuple[int, float]] = []
    orig = eng.far.get_block

    def spy(n, end_ts):
        calls.append((int(n), float(end_ts)))
        return orig(n, end_ts)

    eng.far.get_block = spy  # type: ignore[method-assign]
    calls.clear()
    return eng, calls


def _frame_ts(calls, eng):
    return [ts for n, ts in calls if n == eng.FRAME]


def test_near_clock_continuous_capture():
    """Captura continua: los end_ts de los frames near son contiguos a
    160/sr y coinciden con la línea de tiempo de los bloques."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 1000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    for k in range(4):
        end_ts = base + (k + 1) * bs / sr
        eng.process(near, block_end_ts=end_ts)
    ts = _frame_ts(calls, eng)
    assert len(ts) >= 6
    # Frames contiguos: espaciado 160/sr (10 ms).
    diffs = np.diff(np.array(ts))
    expected = eng.FRAME / sr
    assert np.allclose(diffs, expected, atol=1e-6), (
        f"frames no contiguos: diffs={diffs[:6]}"
    )
    # El primer frame termina 160 samples después del inicio del bloque 0.
    # block0 start = base + 1/sr; frame1 end = base + 160/sr.
    assert abs(ts[0] - (base + eng.FRAME / sr)) < 1e-6


def test_near_clock_single_lost_block():
    """Un bloque perdido (hueco temporal) realinea el reloj near/far sin
    reiniciar AEC3 y sin inventar muestras."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 2000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    # Bloque 0 y bloque 1 contiguos.
    eng.process(near, block_end_ts=base + bs / sr)
    eng.process(near, block_end_ts=base + 2 * bs / sr)
    ts_before = _frame_ts(calls, eng)
    calls.clear()
    # Bloque 2 llega 100 ms tarde (se perdieron ~3 bloques).
    late_end = base + 2 * bs / sr + 0.1
    eng.process(near, block_end_ts=late_end)
    assert eng.gap_count == 1
    assert eng.discontinuity_count == 1
    ts_after = _frame_ts(calls, eng)
    assert ts_after, "debe haber frames tras el hueco"
    # Los frames post-hueco deben estar en la línea de tiempo tardía,
    # no repetir timestamps del hueco.
    gap_start = base + 2 * bs / sr
    assert all(t > gap_start + 0.05 for t in ts_after), (
        f"frames post-hueco mal alineados: {ts_after[:3]}"
    )
    # La salida sigue siendo sample-exacta (mismo tamaño que la entrada).
    out = eng.process(near, block_end_ts=late_end + bs / sr)
    assert out.shape == (bs,)


def test_near_clock_multiple_lost_blocks():
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 3000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    eng.process(near, block_end_ts=base + bs / sr)
    # Saltar 5 bloques (160 ms).
    eng.process(near, block_end_ts=base + bs / sr + 0.16)
    assert eng.gap_count == 1
    ts = _frame_ts(calls, eng)
    # Solo frames del bloque tardío (los del bloque 0 ya se consumieron).
    late = [t for t in ts if t > base + 0.1]
    assert late


def test_near_clock_overflow_discontinuity():
    """Overflow informado por sounddevice (discontinuity=True) fuerza
    realineación aunque los timestamps parezcan contiguos."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 4000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    eng.process(near, block_end_ts=base + bs / sr)
    eng.process(near, block_end_ts=base + 2 * bs / sr)
    # Mismo timestamp contiguo pero con flag de overflow.
    eng.process(near, block_end_ts=base + 3 * bs / sr, discontinuity=True)
    assert eng.discontinuity_count == 1


def test_near_clock_capture_pause():
    """Pausa de captura larga (1 s) -> hueco detectado y recuperación."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 5000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    eng.process(near, block_end_ts=base + bs / sr)
    # Pausa de 1 s.
    resume_end = base + bs / sr + 1.0
    eng.process(near, block_end_ts=resume_end)
    assert eng.gap_count == 1
    # Recuperación: bloques contiguos tras la pausa.
    for k in range(1, 4):
        eng.process(near, block_end_ts=resume_end + k * bs / sr)
    ts = _frame_ts(calls, eng)
    late = [t for t in ts if t > resume_end]
    assert late
    diffs = np.diff(np.array(late[-6:]))
    assert np.allclose(diffs, eng.FRAME / sr, atol=1e-6)


def test_near_clock_recovery_after_discontinuity():
    """Tras una discontinuidad, los frames vuelven a ser contiguos."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 6000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    eng.process(near, block_end_ts=base + bs / sr)
    eng.process(near, block_end_ts=base + bs / sr + 0.05, discontinuity=True)
    calls.clear()
    # 4 bloques contiguos tras la discontinuidad.
    start = base + bs / sr + 0.05
    for k in range(1, 5):
        eng.process(near, block_end_ts=start + k * bs / sr)
    ts = _frame_ts(calls, eng)
    assert len(ts) >= 6
    diffs = np.diff(np.array(ts))
    assert np.allclose(diffs, eng.FRAME / sr, atol=1e-6)


def test_near_clock_far_correspondence_across_gap():
    """La referencia far leída para cada frame near usa el end_ts correcto
    antes y después del hueco (no asocia far de otro instante)."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 7000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    # Antes del hueco.
    eng.process(near, block_end_ts=base + bs / sr)
    eng.process(near, block_end_ts=base + 2 * bs / sr)
    pre = [t for _, t in calls if _ == eng.FRAME]
    calls.clear()
    # Hueco + bloque tardío.
    late_end = base + 2 * bs / sr + 0.08
    eng.process(near, block_end_ts=late_end)
    post = [t for _, t in calls if _ == eng.FRAME]
    # Ningún frame post-hueco debe tener end_ts dentro del hueco.
    assert all(t > base + 2 * bs / sr + 0.04 for t in post)
    # Y los pre-hueco son anteriores.
    assert all(t < base + 2 * bs / sr + 0.01 for t in pre)


def test_near_clock_does_not_advance_on_lost_samples():
    """El reloj near no avanza como si se hubieran recibido muestras
    perdidas: tras un hueco, el primer frame usa el timestamp real del
    bloque tardío, no una extrapolación."""
    eng, calls = _identity_engine_spy()
    sr = SR
    base = 8000.0
    bs = 512
    near = np.full(bs, 0.01, dtype=np.float32)
    eng.process(near, block_end_ts=base + bs / sr)
    calls.clear()
    # Bloque tardío 250 ms después.
    late_end = base + bs / sr + 0.25
    eng.process(near, block_end_ts=late_end)
    ts = _frame_ts(calls, eng)
    # El primer frame post-hueco debe estar cerca de late_end - (bs-160)/sr,
    # no 250 ms antes.
    assert ts
    first = ts[0]
    # late_end es el fin del bloque; el primer frame termina ~160 samples
    # después del inicio del bloque.
    block_start = late_end - (bs - 1) / sr
    expected_first = block_start + (eng.FRAME - 1) / sr
    assert abs(first - expected_first) < 2 * eng.FRAME / sr, (
        f"primer frame post-hueco en {first}, esperado ~{expected_first}"
    )


# ---------------------------------------------------------------------------
# MARK 7.2 FASE 2 — Pruebas DSP cuantitativas (SINTÉTICAS)
#
# Todas las señales son armónicos + vibrato + ruido blanco generados de
# forma determinista. NO representan acústica real de una habitación ni
# voz humana. Los umbrales se fijan con margen sobre los valores medidos
# y se documentan sus limitaciones.
# ---------------------------------------------------------------------------


def _rms(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=np.float64).ravel()
    return float(np.sqrt(np.mean(x ** 2))) if x.size else 0.0


def _erle_db(near: np.ndarray, out: np.ndarray, warm_s: float = 0.5) -> float:
    """ERLE = 20*log10(rms(near)/rms(out)) tras el warmup."""
    w = int(warm_s * SR)
    nr = _rms(near[w:])
    orr = _rms(out[w:])
    if orr <= 1e-12 or nr <= 1e-12:
        return 0.0
    return 20.0 * float(np.log10(nr / orr))


def _drive(eng, far, near, base, block=512):
    """Alimenta far/near con timestamps coherentes (ver tests anteriores)."""
    chunk = 1024
    for j in range(0, far.size, chunk):
        eng.push_far(far[j:j + chunk], base + j / SR)
    outs = []
    for i in range(0, near.size - block + 1, block):
        now = base + (i + block) / SR
        outs.append(eng.process(near[i:i + block], now=now))
    return np.concatenate(outs) if outs else np.zeros(0, dtype=np.float32)


def _xcorr_best(a: np.ndarray, b: np.ndarray, max_lag: int = 3000):
    """Mejor correlación normalizada y lag (b respecto a a)."""
    a = a.astype(np.float64).ravel()
    b = b.astype(np.float64).ravel()
    a = a - a.mean()
    b = b - b.mean()
    n = a.size
    best_c, best_lag = 0.0, 0
    for lag in range(-max_lag, max_lag + 1, 4):
        if lag >= 0:
            x, y = a[lag:], b[:n - lag]
        else:
            x, y = a[:n + lag], b[-lag:]
        m = min(x.size, y.size)
        if m < 100:
            continue
        x, y = x[:m], y[:m]
        d = float(np.sqrt(np.sum(x * x) * np.sum(y * y)))
        if d <= 0:
            continue
        c = float(np.sum(x * y) / d)
        if c > best_c:
            best_c, best_lag = c, lag
    return best_c, best_lag


@pytest.mark.parametrize("delay_samples,level", [(160, 0.5), (320, 0.5), (480, 0.3)])
def test_dsp_echo_only_erle(delay_samples, level):
    """A. Eco solamente: ERLE alto con retardos y niveles variados.

    Umbral > 20 dB (medido ~38 dB con NS). Limitación: eco sintético
    puramente retardado/atenuado, no reverberante ni con doble camino.
    """
    delay_ms = delay_samples * 1000.0 / SR
    eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=True,
                     high_pass_filter=True)
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=11, f0=170.0)
    near = np.zeros(n, dtype=np.float32)
    near[delay_samples:] = far[:-delay_samples] * level
    base = time.monotonic()
    out = _drive(eng, far, near, base)
    erle = _erle_db(near, out)
    assert erle > 20.0, f"ERLE={erle:.1f} dB (delay={delay_samples}, level={level})"


def test_dsp_echo_only_no_far_reference_baseline():
    """Sin referencia far, el AEC3 no puede cancelar el eco: ERLE bajo.

    Establece la línea base (solo NS/HPF). Medido ~12 dB.
    """
    eng = AEC3Engine(SR, delay_ms=20.0, noise_suppression=True,
                     high_pass_filter=True)
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=12, f0=170.0)
    near = np.zeros(n, dtype=np.float32)
    near[320:] = far[:-320] * 0.5
    base = time.monotonic()
    # No se empuja far.
    outs = []
    for i in range(0, near.size - 512 + 1, 512):
        now = base + (i + 512) / SR
        outs.append(eng.process(near[i:i + 512], now=now))
    out = np.concatenate(outs)
    erle = _erle_db(near, out)
    assert erle < 20.0, f"sin referencia far ERLE={erle:.1f} dB (inesperado)"


def test_dsp_user_voice_only_not_attenuated():
    """B. Voz del usuario sin far: AEC3 (sin NS) no debe atenuarla.

    Se desactiva NS/HPF para aislar el cancelador de eco del supresor de
    ruido (la señal sintética es clasificada como ruido por NS, ver
    limitaciones). Medido ratio ~0.99.
    """
    eng = AEC3Engine(SR, delay_ms=40.0, noise_suppression=False,
                     high_pass_filter=False)
    n = int(1.5 * SR)
    user = _voice_like(n, SR, seed=13, f0=260.0)
    base = time.monotonic()
    out = _drive(eng, np.zeros(n, dtype=np.float32), user, base)
    w = int(0.5 * SR)
    ratio = _rms(out[w:]) / max(_rms(user[w:]), 1e-12)
    assert ratio > 0.8, f"voz de usuario atenuada: ratio={ratio:.3f}"


def test_dsp_double_talk_user_preserved():
    """C. Doble habla: far voz + near eco + voz de usuario independiente.

    Métricas (señal sintética, NS desactivado para aislar el AEC):
    - Conservación de energía de la voz del usuario (DT vs user-only).
    - Correlación con la voz del usuario (con compensación de lag).

    Limitación: AEC3 atenúa la señal near durante doble habla (supresor
    de eco); los umbrales son conservadores y NO garantizan calidad
    acústica real.
    """
    delay_samples = 320
    delay_ms = delay_samples * 1000.0 / SR
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=14, f0=170.0)
    user = _voice_like(n, SR, seed=15, f0=260.0)
    # user-only de referencia (mismo motor, sin far).
    eng_u = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=False,
                       high_pass_filter=False)
    base = time.monotonic()
    out_u = _drive(eng_u, np.zeros(n, dtype=np.float32), user, base)
    # Doble habla.
    eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=False,
                     high_pass_filter=False)
    near = np.zeros(n, dtype=np.float32)
    near[delay_samples:] += far[:-delay_samples] * 0.4
    near += user * 0.8
    base = time.monotonic()
    out = _drive(eng, far, near, base)
    w = int(0.5 * SR)
    # Conservación de energía: DT out vs user-only out.
    energy_ratio = _rms(out[w:]) / max(_rms(out_u[w:]), 1e-12)
    assert energy_ratio > 0.15, (
        f"voz de usuario suprimida en doble habla: ratio={energy_ratio:.3f}"
    )
    # Correlación con la voz del usuario (compensando lag del AEC).
    o = out[w:]
    u = user[w:]
    m = min(o.size, u.size)
    corr, _lag = _xcorr_best(o[:m], u[:m], max_lag=3000)
    assert corr > 0.4, f"baja correlación con voz de usuario: {corr:.3f}"


def test_dsp_desync_far_shift_degrades():
    """D. Desincronización: desplazar los timestamps far degrada el ERLE.

    Se compara ERLE correcto vs far desplazado +0.5 s (referencia de otro
    instante). Medido: 38.8 dB -> 21.6 dB.
    """
    delay_samples = 320
    delay_ms = delay_samples * 1000.0 / SR
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=16, f0=170.0)
    near = np.zeros(n, dtype=np.float32)
    near[delay_samples:] = far[:-delay_samples] * 0.5

    def run(shift):
        eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=True,
                         high_pass_filter=True)
        chunk = 1024
        base = time.monotonic()
        for j in range(0, far.size, chunk):
            eng.push_far(far[j:j + chunk], base + j / SR + shift)
        outs = []
        for i in range(0, near.size - 512 + 1, 512):
            now = base + (i + 512) / SR
            outs.append(eng.process(near[i:i + 512], now=now))
        return _erle_db(near, np.concatenate(outs))

    erle_ok = run(0.0)
    erle_shift = run(0.5)
    assert erle_ok > 20.0, f"ERLE correcto={erle_ok:.1f} dB"
    assert erle_shift < erle_ok - 5.0, (
        f"desync no degradó: ok={erle_ok:.1f} shift={erle_shift:.1f}"
    )


def test_dsp_condition_far_pause_and_reset():
    """E. Cambios de condiciones: pausa de far, reinicio y recuperación.

    - Pausa de far: la voz del usuario (near) debe seguir pasando.
    - Reset: el motor se recupera y vuelve a cancelar el eco.
    """
    delay_samples = 320
    delay_ms = delay_samples * 1000.0 / SR
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=17, f0=170.0)
    user = _voice_like(n, SR, seed=18, f0=260.0)
    eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=False,
                     high_pass_filter=False)
    # Fase 1: eco + usuario.
    near1 = np.zeros(n, dtype=np.float32)
    near1[delay_samples:] += far[:-delay_samples] * 0.4
    near1 += user * 0.8
    base = time.monotonic()
    out1 = _drive(eng, far, near1, base)
    assert _rms(out1[int(0.5 * SR):]) > 1e-3
    # Reset (nuevo turno).
    eng.reset()
    # Fase 2: far en silencio, near con voz de usuario.
    near2 = user.copy()
    base2 = time.monotonic()
    out2 = _drive(eng, np.zeros(n, dtype=np.float32), near2, base2)
    w = int(0.5 * SR)
    assert _rms(out2[w:]) > 1e-3, "tras reset+pausa far la voz no pasa"


def test_dsp_level_variation():
    """E. Variación de nivel: el eco a distinto nivel sigue cancelándose."""
    delay_samples = 320
    delay_ms = delay_samples * 1000.0 / SR
    n = int(1.5 * SR)
    far = _voice_like(n, SR, seed=19, f0=170.0)
    # Eco retardado con nivel 0.3 en la primera mitad y 0.6 en la segunda.
    near = np.zeros(n, dtype=np.float32)
    half = n // 2
    near[delay_samples:half] = far[:half - delay_samples] * 0.3
    near[half + delay_samples:] = far[half:n - delay_samples] * 0.6
    eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=True,
                     high_pass_filter=True)
    base = time.monotonic()
    out = _drive(eng, far, near, base)
    # Medir ERLE en la segunda mitad (nivel distinto, tras warmup).
    erle = _erle_db(near, out, warm_s=0.9)
    assert erle > 15.0, f"ERLE con variación de nivel={erle:.1f} dB"


# ---------------------------------------------------------------------------
# MARK 7.7 Fase C — AudioGeneration: _cancelled acotado
# ---------------------------------------------------------------------------


def test_generation_cancelled_set_bounded_after_many_cycles():
    """Tras muchos ciclos begin/cancel, _cancelled no crece indefinidamente."""
    gen = AudioGeneration()
    for _ in range(5000):
        g = gen.begin()
        gen.cancel(g)
    # Nueva generación vigente tras los ciclos.
    gen.begin()
    # El conjunto de canceladas está acotado (a lo sumo la actual).
    assert len(gen._cancelled) <= 1
    assert gen.is_current(gen.current) is True


def test_generation_old_cancelled_not_current_again():
    """Una generación antigua cancelada nunca vuelve a ser vigente."""
    gen = AudioGeneration()
    g1 = gen.begin()
    gen.cancel(g1)
    assert gen.is_current(g1) is False
    g2 = gen.begin()
    assert g2 != g1
    assert gen.is_current(g2) is True
    # g1 sigue sin ser actual aunque se consulte de nuevo.
    assert gen.is_current(g1) is False


def test_generation_current_cancelled_blocks_until_new_begin():
    """Cancelar la actual la invalida; un nuevo begin la rehabilita."""
    gen = AudioGeneration()
    g = gen.begin()
    assert gen.is_current(g) is True
    gen.cancel()  # cancela la actual por defecto
    assert gen.is_current(g) is False
    g2 = gen.begin()
    assert gen.is_current(g2) is True


def test_generation_cancel_specific_old_id():
    """cancel(generation=...) con un ID antiguo no afecta a la actual."""
    gen = AudioGeneration()
    g1 = gen.begin()
    g2 = gen.begin()
    # Cancelar explícitamente la generación 1 (antigua).
    gen.cancel(g1)
    assert gen.is_current(g2) is True
    assert gen.is_current(g1) is False


def test_generation_concurrent_begin_cancel():
    """begin/cancel concurrentes no corrompen el estado ni el tamaño."""
    import threading

    gen = AudioGeneration()
    errors = []

    def _worker(n):
        try:
            for _ in range(n):
                g = gen.begin()
                if g % 2 == 0:
                    gen.cancel(g)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(200,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    # El conjunto de canceladas permanece acotado tras la actividad.
    assert len(gen._cancelled) <= 1
    # La generación actual es vigente (salvo que el último ciclo la cancelara,
    # en cuyo caso igualmente es_current es coherente con _cancelled).
    cur = gen.current
    assert gen.is_current(cur) == (cur not in gen._cancelled)


def test_fd_real_callback_can_cancel_without_reentrant_deadlock(tmp_path):
    import threading
    from types import SimpleNamespace
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    engine = vm._fd_engine
    vm.state.set(VoiceState.SPEAKING)
    generation = vm._fd_begin_speaking()
    # Deterministic DSP output; exercise the real controller and callback,
    # not a direct call to the manager as in the older regression test.
    engine.aec = SimpleNamespace(
        process=lambda near, **kw: near,
        far=SimpleNamespace(get_block=lambda n, now: np.zeros(n, dtype=np.float32)),
        speech_probability=0.99, error_count=0,
    )
    voice = np.full(512, 0.05, dtype=np.float32)
    for i in range(20):
        _, interrupted = engine.process_block(voice, now=1.0 + i * 0.032, playing=False)
        assert not interrupted
    assert vm.state.state == VoiceState.SPEAKING
    assert engine.generations.is_current(generation)
    audio._playing = True
    def exercise():
        for i in range(20):
            engine.process_block(voice, now=2.0 + i * 0.032, playing=True)
    worker = threading.Thread(target=exercise, daemon=True)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive(), "callback must not wait on its own engine lock"
    assert vm.state.state == VoiceState.LISTENING
    assert not engine.generations.is_current(generation)
    assert audio.stopped == 1


def test_fd_uses_echo_guard_during_progress_notice(tmp_path, monkeypatch):
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.SPEAKING)
    voice = np.full(512, 0.05, dtype=np.float32)
    interruption_enabled = []

    def process(block, *, playing, **kwargs):
        interruption_enabled.append(playing)
        return block, False

    monkeypatch.setattr(vm._fd_engine, "process_block", process)
    audio._playing = True
    vm._echo_until = time.monotonic() + 2
    vm._on_audio_block(voice)
    vm._echo_until = 0
    vm._on_audio_block(voice)
    assert interruption_enabled == [False, True]


def test_fd_stale_interrupt_does_not_cancel_new_generation(tmp_path):
    from backend.voice.full_duplex import InterruptionEvent
    from backend.voice.state import VoiceState

    vm, audio = _vm_fd(tmp_path, full_duplex=True)
    vm.state.set(VoiceState.SPEAKING)
    old = vm._fd_begin_speaking()
    new = vm._fd_begin_speaking()
    vm._on_fd_interruption(InterruptionEvent(kind="interrupt", ts=time.monotonic(), generation=old))
    assert vm._fd_is_current(new)
    assert vm.state.state == VoiceState.SPEAKING
    assert audio.stopped == 0
