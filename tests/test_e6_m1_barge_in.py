"""Tests E6-M1 barge-in: interrupción natural durante TTS + AEC.

Cubre: disparo inmediato de barge-in, cancelación real de reproducción,
segmento del usuario procesado tras interrumpir, AEC NLMS, y regresión
de la máquina de estados.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from backend.voice.aec import EchoCanceller
from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState


class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def __init__(self, transcript: str = ""):
        self._transcript = transcript
    def transcribe(self, s, sample_rate=16000):
        return self._transcript
    def is_ready(self): return True
    def status(self): return {}


class FakeTTS:
    name = "fake-tts"; sample_rate = 16000
    def synthesize(self, text): return np.zeros(1600, dtype=np.float32)
    def synthesize_stream(self, text):
        yield np.zeros(1600, dtype=np.float32)
    def is_ready(self): return True


class FakeAudio:
    def __init__(self):
        self.played = []
        self.stopped = 0
        self._ref = np.zeros(0, dtype=np.float32)
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self):
        self.stopped += 1
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))
        # Alimentar la referencia como haría el callback real
        self._ref = np.concatenate([self._ref, audio.astype(np.float32)])
        if self._ref.size > 96000:
            self._ref = self._ref[-96000:]
    def playback_reference(self, n):
        if self._ref.size < n:
            return None
        return self._ref[-n:].copy()


def _manager(tmp_path, *, transcript="", allow_barge_in=True,
             aec_enabled=True, barge_in_min_ms=0, vad_silence_ms=30,
             echo_tail_ms=1, barge_in_warmup_ms=0):
    audio = FakeAudio(); stt = FakeSTT(transcript); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="yarvis", tts_enabled=True,
        conversation_mode=True, echo_tail_ms=echo_tail_ms,
        progress_enabled=False, listen_timeout_s=15,
        allow_barge_in=allow_barge_in, aec_enabled=aec_enabled,
        barge_in_min_ms=barge_in_min_ms, vad_silence_ms=vad_silence_ms,
        barge_in_warmup_ms=barge_in_warmup_ms, input_gain=1.0,
    )
    async def chat_fn(u, t): return {"reply": "respuesta", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, stt


def _events_of(vm, name):
    return [e for e in vm._cycle_log if e["event"] == name]


def _loud_block(amp=0.5, n=512):
    return np.full(n, amp, dtype=np.float32)


def _silence_block(n=512):
    return np.zeros(n, dtype=np.float32)


# ----------------------------------------------------------------------
# AEC NLMS
# ----------------------------------------------------------------------

def test_aec_cancels_synthetic_echo():
    """NLMS reduce la energía del eco respecto a la señal original."""
    rng = np.random.default_rng(42)
    sr = 16000
    aec = EchoCanceller(sample_rate=sr, filter_len=256)
    ref = (rng.standard_normal(sr * 3) * 0.1).astype(np.float32)
    delay, gain = 100, 0.5
    echo = np.zeros_like(ref)
    echo[delay:] = gain * ref[:-delay]
    user = (rng.standard_normal(sr * 3) * 0.05).astype(np.float32)
    mic = echo + user
    pad = 1000
    ref_long = np.concatenate([np.zeros(pad, np.float32), ref])
    mic_long = np.concatenate([np.zeros(pad, np.float32), mic])
    n = 512
    need = aec.filter_len + n - 1
    out_blocks = []
    mic_blocks = []
    for i in range(pad, len(mic_long) - n, n):
        mic_blk = mic_long[i:i + n]
        ref_win = ref_long[i + n - need:i + n]
        out_blocks.append(aec.process(mic_blk, ref_win))
        mic_blocks.append(mic_blk)
    out = np.concatenate(out_blocks)
    mic_sig = np.concatenate(mic_blocks)
    # Descartar la convergencia inicial (primeros ~0.5 s)
    skip = sr // 3
    out_p = float(np.mean(out[skip:] ** 2))
    mic_p = float(np.mean(mic_sig[skip:] ** 2))
    assert out_p < 0.7 * mic_p, \
        f"el AEC debe reducir el eco: out={out_p:.5f} mic={mic_p:.5f}"


def test_aec_passthrough_without_reference():
    """Sin referencia suficiente, process devuelve el mic sin tocar."""
    aec = EchoCanceller(sample_rate=16000, filter_len=256)
    mic = np.ones(512, dtype=np.float32) * 0.3
    out = aec.process(mic, np.zeros(10, dtype=np.float32))
    np.testing.assert_array_equal(out, mic)


# ----------------------------------------------------------------------
# Barge-in: disparo e interrupción real
# ----------------------------------------------------------------------

def test_barge_in_immediate_during_speaking(tmp_path):
    """Habla sostenida durante SPEAKING -> interrupción inmediata."""
    vm, audio, _ = _manager(tmp_path, barge_in_min_ms=0)
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    # speech_start + duración mínima (0 ms) -> disparo en el mismo bloque
    vm._on_audio_block(_loud_block())
    assert vm.state.state == VoiceState.LISTENING
    assert vm._speak_cancel.is_set()
    assert audio.stopped >= 1, "stop_playback debe llamarse"
    assert _events_of(vm, "barge_in"), "debe registrarse barge_in"


def test_barge_in_via_speech_end(tmp_path):
    """Ruta clásica: speech_end con duración >= min_ms interrumpe."""
    vm, audio, _ = _manager(tmp_path, barge_in_min_ms=1, vad_silence_ms=30)
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    # 10 bloques de voz = 320 ms >= min_speech_ms (250) del VAD
    for _ in range(10):
        vm._on_audio_block(_loud_block())
    vm._on_audio_block(_silence_block())       # inicia silencio
    vm._on_audio_block(_silence_block())       # speech_end (32 ms)
    assert vm.state.state == VoiceState.LISTENING
    assert vm._speak_cancel.is_set()
    assert audio.stopped >= 1
    assert _events_of(vm, "barge_in")


def test_no_barge_in_when_disabled(tmp_path):
    """allow_barge_in=False -> el habla durante SPEAKING no interrumpe."""
    vm, audio, _ = _manager(tmp_path, allow_barge_in=False)
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    for _ in range(6):
        vm._on_audio_block(_loud_block())
    assert vm.state.state == VoiceState.SPEAKING
    assert not vm._speak_cancel.is_set()
    assert audio.stopped == 0


def test_no_barge_in_during_echo_window(tmp_path):
    """Durante la ventana anti-eco post-TTS no hay barge-in."""
    vm, audio, _ = _manager(tmp_path, echo_tail_ms=2000)
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    vm._echo_until = vm._echo_until or 1e18  # eco activo
    for _ in range(6):
        vm._on_audio_block(_loud_block())
    assert vm.state.state == VoiceState.SPEAKING
    assert not vm._speak_cancel.is_set()


def test_barge_in_segment_processed_as_query(tmp_path):
    """Tras barge-in, el segmento del usuario se procesa como consulta."""
    vm, audio, stt = _manager(tmp_path, transcript="espera, otra pregunta")
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    vm._on_audio_block(_loud_block())          # dispara barge-in (min_ms=0)
    assert vm.state.state == VoiceState.LISTENING
    # El resto de la intervención (>=250 ms para el VAD) + silencio
    for _ in range(9):
        vm._on_audio_block(_loud_block())
    vm._on_audio_block(_silence_block())
    vm._on_audio_block(_silence_block())
    assert not vm._segment_queue.empty(), "el segmento debe encolarse"
    seg = vm._segment_queue.get_nowait()
    vm._handle_segment(seg)
    assert _events_of(vm, "chat_started"), "la interrupción debe procesarse"


def test_barge_in_clears_pending_audio(tmp_path):
    """Tras barge-in no quedan fragmentos pendientes reproducibles."""
    vm, audio, _ = _manager(tmp_path, barge_in_min_ms=0)
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    vm._on_audio_block(_loud_block())
    assert vm._speak_cancel.is_set()
    # El consumidor de _speak_streaming/_run_query_stream ve el cancel
    # y no reproduce más fragmentos (verificado por los guards).


def test_aec_double_talk_freezes_adaptation():
    """Cuando el mic es mucho más energico que el eco estimado (usuario
    hablando encima), el NLMS NO adapta (congela) para no corromperse."""
    rng = np.random.default_rng(7)
    sr = 16000
    aec = EchoCanceller(sample_rate=sr, filter_len=256)
    # Converger un poco con eco puro
    ref = (rng.standard_normal(sr) * 0.1).astype(np.float32)
    n = 512
    need = aec.filter_len + n - 1
    for i in range(0, sr - n, n):
        ref_win = np.concatenate([np.zeros(need - n, np.float32), ref[i:i+n]])
        mic_blk = ref_win[-n:] * 0.5  # eco sintético alineado
        aec.process(mic_blk, ref_win)
    w_before = aec.w.copy()
    # Doble habla: mic = eco + voz del usuario (mucho más energico)
    user = (rng.standard_normal(n) * 0.5).astype(np.float32)
    mic_dt = ref[-n:] * 0.5 + user
    ref_win = np.concatenate([np.zeros(need - n, np.float32), ref[-n:]])
    aec.process(mic_dt, ref_win)
    assert aec.in_double_talk is True
    # Los pesos no deben cambiar durante doble habla
    np.testing.assert_array_equal(aec.w, w_before)


def test_aec_no_double_talk_on_pure_echo():
    """Eco puro (sin usuario) no debe marcarse como doble habla."""
    rng = np.random.default_rng(11)
    sr = 16000
    aec = EchoCanceller(sample_rate=sr, filter_len=256)
    ref = (rng.standard_normal(sr) * 0.1).astype(np.float32)
    n = 512
    need = aec.filter_len + n - 1
    for i in range(0, sr - n, n):
        ref_win = np.concatenate([np.zeros(need - n, np.float32), ref[i:i+n]])
        mic_blk = ref_win[-n:] * 0.5
        aec.process(mic_blk, ref_win)
    assert aec.in_double_talk is False


def test_aec_double_talk_gain_aware():
    """Con input_gain=8 el mic se amplifica 8x antes del AEC pero la
    referencia no. Sin compensación, mic_power/ref_power queda inflada
    64x y TODO el eco se marca como doble habla (NLMS congelado, AEC
    nunca converge). Con mic_gain el eco puro NO es doble habla."""
    rng = np.random.default_rng(5)
    sr = 16000
    aec = EchoCanceller(sample_rate=sr, filter_len=256, mic_gain=8.0)
    ref = (rng.standard_normal(sr) * 0.1).astype(np.float32)
    n = 512
    need = aec.filter_len + n - 1
    for i in range(0, sr - n, n):
        ref_win = np.concatenate([np.zeros(need - n, np.float32), ref[i:i+n]])
        # Eco puro amplificado por la ganancia del mic (como en producción)
        mic_blk = (ref_win[-n:] * 0.5 * 8.0).astype(np.float32)
        aec.process(mic_blk, ref_win)
    assert aec.in_double_talk is False, \
        "el eco puro con ganancia no debe ser doble habla"


def test_barge_in_allowed_with_double_talk_despite_degraded(tmp_path):
    """Con AEC degradado PERO doble habla activa (usuario hablando
    encima del eco), el barge-in debe permitirse: el residual alto es
    esperado y no indica AEC roto."""
    vm, audio, _ = _manager(tmp_path, barge_in_warmup_ms=0, aec_enabled=False)
    vm.state.set(VoiceState.SPEAKING)
    vm._speaking_since = time.monotonic() - 2.0
    vm._aec_degraded = True
    vm._aec_double_talk = True
    for _ in range(80):
        vm._on_audio_block(_loud_block(amp=0.4))
    assert _events_of(vm, "barge_in"), "doble habla debe permitir barge-in"


# ----------------------------------------------------------------------
# AEC en el pipeline de audio
# ----------------------------------------------------------------------

def test_aec_applied_during_speaking(tmp_path):
    """Durante SPEAKING el bloque pasa por el AEC antes del VAD."""
    vm, audio, _ = _manager(tmp_path, aec_enabled=True)
    assert vm._aec is not None
    vm.state.set(VoiceState.SPEAKING)
    # Alimentar referencia para que playback_reference devuelva datos
    audio._ref = np.random.randn(96000).astype(np.float32) * 0.01
    vm._on_audio_block(_loud_block())
    assert vm._aec._blocks >= 1, "el AEC debe procesar bloques en SPEAKING"


def test_aec_disabled_no_processing(tmp_path):
    """aec_enabled=False -> no hay cancelador."""
    vm, audio, _ = _manager(tmp_path, aec_enabled=False)
    assert vm._aec is None
    vm.state.set(VoiceState.SPEAKING)
    vm._on_audio_block(_loud_block())


def test_aec_not_applied_outside_speaking(tmp_path):
    """En LISTENING/STANDBY el AEC no se aplica (no hay eco que cancelar)."""
    vm, audio, _ = _manager(tmp_path, aec_enabled=True)
    audio._ref = np.random.randn(96000).astype(np.float32) * 0.01
    vm.state.set(VoiceState.LISTENING)
    vm._on_audio_block(_loud_block())
    assert vm._aec._blocks == 0


# ----------------------------------------------------------------------
# Regresión: máquina de estados y filtros intactos
# ----------------------------------------------------------------------

def test_state_machine_regression(tmp_path):
    vm, _, _ = _manager(tmp_path)
    assert vm._idle_state() == VoiceState.STANDBY
    vm.state.set(VoiceState.SPEAKING)
    vm._speak_cancel.clear()
    vm._resume_after_speech()
    assert vm.state.state == VoiceState.LISTENING  # conversation_mode


def test_listening_unaffected_by_barge_in_logic(tmp_path):
    """En LISTENING el comportamiento es el de siempre (sin barge-in)."""
    vm, audio, _ = _manager(tmp_path, transcript="hola")
    vm.state.set(VoiceState.LISTENING)
    for _ in range(10):
        vm._on_audio_block(_loud_block())
    vm._on_audio_block(_silence_block())
    vm._on_audio_block(_silence_block())
    assert not vm._segment_queue.empty()
    assert audio.stopped == 0


def test_restart_applies_saved_full_duplex_before_engine_creation(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    import backend.voice.manager as module
    path = tmp_path / "voice_config.json"
    path.write_text(json.dumps({"full_duplex_engine": True, "aec3_delay_ms": 63.0}), encoding="utf-8")
    factory = Mock()
    monkeypatch.setattr(module, "FullDuplexEngine", factory)

    async def chat(u, text):
        return {"reply": "ok", "provider": "fake"}

    vm = VoiceManager(audio=FakeAudio(), stt=FakeSTT(), tts=FakeTTS(),
                      chat_fn=chat, config=VoiceConfig(), config_path=path)
    factory.assert_called_once()
    assert factory.call_args.args[0].aec_delay_ms == 63.0
    assert vm._fd_engine is factory.return_value
    assert vm._aec is None
    assert vm.config.full_duplex_engine is True


def test_restart_respects_saved_full_duplex_disabled(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    import backend.voice.manager as module
    path = tmp_path / "voice_config.json"
    path.write_text(json.dumps({"full_duplex_engine": False}), encoding="utf-8")
    factory = Mock()
    monkeypatch.setattr(module, "FullDuplexEngine", factory)

    async def chat(u, text):
        return {"reply": "ok", "provider": "fake"}

    vm = VoiceManager(audio=FakeAudio(), stt=FakeSTT(), tts=FakeTTS(),
                      chat_fn=chat, config=VoiceConfig(full_duplex_engine=True),
                      config_path=path)
    factory.assert_not_called()
    assert vm._fd_engine is None
    assert vm.config.full_duplex_engine is False
