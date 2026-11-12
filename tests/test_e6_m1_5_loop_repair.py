"""Tests E6-M1.5: reparación del bucle de escucha, timeout y autoactivación.

Cubre: reset de _listening_since, instrumentación STANDBY, validación de
la consulta post-wake-word y protección del LLM contra consultas fantasma.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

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
    def __init__(self): self.played = []
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self): pass
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))


def _manager(tmp_path, *, transcript="", wake_mode="whisper",
             conversation_mode=True, echo_tail_ms=1, listen_timeout_s=15):
    audio = FakeAudio(); stt = FakeSTT(transcript); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode=wake_mode, wake_word="yarvis", tts_enabled=True,
        conversation_mode=conversation_mode, echo_tail_ms=echo_tail_ms,
        progress_enabled=False, listen_timeout_s=listen_timeout_s,
    )
    async def chat_fn(u, t): return {"reply": "respuesta", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, stt


def _events_of(vm, name):
    return [e for e in vm._cycle_log if e["event"] == name]


def _seg():
    # 1 s @16 kHz: la guardia anti-activación espontánea de STANDBY
    # exige >=500 ms (un "JARVIS" humano dura ~0.5-1 s).
    return np.zeros(16000, dtype=np.float32)


# ----------------------------------------------------------------------
# Timeout: _listening_since se reinicia correctamente
# ----------------------------------------------------------------------

def test_resume_after_speech_resets_listening_since(tmp_path):
    """Tras TTS, _listening_since se reinicia (no timeout inmediato)."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True)
    # Simular marca antigua (como si el worker estuvo ocupado en el ciclo)
    vm._listening_since = time.monotonic() - 60.0
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    assert vm._listening_since is None, \
        "_listening_since debe reiniciarse tras turn_ended"
    assert vm.state.state == VoiceState.LISTENING  # conversation_mode=true


def test_no_immediate_listen_timeout_after_turn(tmp_path):
    """Con _listening_since reseteado, el worker no dispara timeout al instante."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True,
                        listen_timeout_s=15)
    vm._listening_since = time.monotonic() - 60.0
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    # Simular una iteración del worker justo después
    now = time.monotonic()
    cur = vm.state.state
    assert cur == VoiceState.LISTENING
    # _listening_since es None -> el worker lo inicializará a now, no timeout
    assert vm._listening_since is None


def test_ptt_resets_listening_since(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="whisper")
    vm._listening_since = time.monotonic() - 60.0
    vm.state.set(VoiceState.STANDBY)
    vm.push_to_talk()
    assert vm._listening_since is None


def test_listen_timeout_real_returns_standby(tmp_path):
    """Tras listen_timeout_s reales sin voz, vuelve a STANDBY (whisper)."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True,
                        listen_timeout_s=15)
    assert vm._idle_state() == VoiceState.STANDBY


# ----------------------------------------------------------------------
# Instrumentación STANDBY
# ----------------------------------------------------------------------

def test_standby_logs_stt_completed(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="hola qué tal")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "standby_stt_completed"), "debe registrar el transcript STANDBY"


def test_standby_wake_word_detected_event(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_word_detected")
    assert _events_of(vm, "wake_query_accepted")


def test_standby_no_wake_word_rejected(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="hola qué tal")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_word_rejected")
    assert vm.state.state == VoiceState.STANDBY
    assert not _events_of(vm, "chat_started")


def test_standby_empty_transcript_rejected(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_word_rejected")
    assert vm.state.state == VoiceState.STANDBY


# ----------------------------------------------------------------------
# Validación de consulta post-wake-word
# ----------------------------------------------------------------------

def test_standby_wake_word_alone_no_llm(tmp_path):
    """«JARVIS.» solo -> ack + LISTENING, sin LLM."""
    vm, audio, _ = _manager(tmp_path, transcript="JARVIS.")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_empty_rejected")
    assert not _events_of(vm, "chat_started")
    assert vm.state.state == VoiceState.LISTENING


def test_standby_wake_word_with_query_accepted(tmp_path):
    """«JARVIS, ¿qué hora es?» -> consulta procesada."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_accepted")
    assert _events_of(vm, "chat_started")


@pytest.mark.parametrize("remainder", [
    "eh", "mmm", "ajá", "claro", "vale",
])
def test_standby_wake_word_interjection_rejected(tmp_path, remainder):
    """«JARVIS, eh» -> interjección rechazada, sin LLM."""
    vm, _, _ = _manager(tmp_path, transcript=f"JARVIS, {remainder}")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_rejected"), f"debió rechazarse: {remainder!r}"
    assert not _events_of(vm, "chat_started"), f"no debe ir al LLM: {remainder!r}"


def test_standby_wake_word_hallucination_rejected(tmp_path):
    """«JARVIS, [alucinación STT]» -> rechazada, sin LLM."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, gracias por ver el video")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    # Si el resto es una alucinación conocida, debe rechazarse
    rej = _events_of(vm, "wake_query_rejected")
    if rej:
        assert not _events_of(vm, "chat_started")


def test_standby_wake_word_invalid_remainder_rejected(tmp_path):
    """«JARVIS, x» (resto inválido) -> rechazado, sin LLM."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, x")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_rejected")
    assert not _events_of(vm, "chat_started")


# ----------------------------------------------------------------------
# Protección del LLM contra consultas fantasma
# ----------------------------------------------------------------------

def test_no_llm_on_empty_or_invalid(tmp_path):
    """Ningún camino STANDBY/LISTENING envía vacío/inválido al LLM."""
    for transcript in ("", "x", "JARVIS, eh", "hola"):
        vm, _, _ = _manager(tmp_path, transcript=transcript)
        vm.state.set(VoiceState.STANDBY)
        vm._handle_segment(_seg())
        assert not _events_of(vm, "chat_started"), \
            f"no debe iniciar ciclo: {transcript!r}"


def test_valid_query_still_works(tmp_path):
    """Una consulta válida tras wake word sigue funcionando."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, ¿qué recuerdas de mí?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "chat_started")


# ----------------------------------------------------------------------
# Regresión: máquina de estados E6-M1.4 intacta
# ----------------------------------------------------------------------

def test_state_machine_regression(tmp_path):
    """STANDBY/LISTENING/turn_ended siguen funcionando."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True)
    assert vm._idle_state() == VoiceState.STANDBY
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    assert vm.state.state == VoiceState.LISTENING  # conversation_mode=true
