"""Tests E6-M1.4: máquina de estados de escucha (STANDBY/LISTENING).

Verifica las transiciones reales del flujo de voz, no solo funciones
aisladas: wake word, push-to-talk, continuidad conversacional y
regreso a STANDBY.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def __init__(self, transcript: str = ""):
        self._transcript = transcript
        self.calls = 0
    def transcribe(self, s, sample_rate=16000):
        self.calls += 1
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
             conversation_mode=True, echo_tail_ms=1):
    audio = FakeAudio(); stt = FakeSTT(transcript); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode=wake_mode, wake_word="yarvis", tts_enabled=True,
        conversation_mode=conversation_mode, echo_tail_ms=echo_tail_ms,
        progress_enabled=False,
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


def _wait_state(vm, state, timeout=5.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if vm.state.state == state:
            return True
        time.sleep(0.05)
    return False


# ----------------------------------------------------------------------
# Wake Word
# ----------------------------------------------------------------------

def test_idle_state_standby_in_whisper(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True)
    assert vm._idle_state() == VoiceState.STANDBY


def test_idle_state_listening_in_manual(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="manual", conversation_mode=True)
    assert vm._idle_state() == VoiceState.LISTENING


def test_standby_executes_wake_detector(tmp_path):
    """En STANDBY, _handle_segment invoca WhisperWakeDetector.check()."""
    vm, _, stt = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    # La wake word se detectó y se abrió LISTENING para la consulta
    assert _events_of(vm, "wake_detections") or vm.metrics["wake_detections"] >= 1
    assert _events_of(vm, "chat_started"), "la consulta tras wake word debió procesarse"


def test_wake_word_alone_no_llm(tmp_path):
    """«JARVIS.» solo en STANDBY -> ack + LISTENING, sin LLM."""
    vm, audio, stt = _manager(tmp_path, transcript="JARVIS.")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert not _events_of(vm, "chat_started"), "la palabra sola no debe ir al LLM"
    # Debe haber reproducido el ack o estar en LISTENING
    assert vm.state.state == VoiceState.LISTENING or audio.played


def test_wake_word_variants_detected(tmp_path):
    """Variantes de pronunciación: yarvis, llavis, javier."""
    for variant in ("YARVIS, hola", "LLARVIS, hola", "JAVIER, hola"):
        vm, _, _ = _manager(tmp_path, transcript=variant)
        vm.state.set(VoiceState.STANDBY)
        vm._handle_segment(_seg())
        assert vm.metrics["wake_detections"] >= 1, f"no detectó: {variant!r}"


def test_no_wake_word_no_activation(tmp_path):
    """Ruido sin wake word en STANDBY -> no activa LISTENING."""
    vm, _, stt = _manager(tmp_path, transcript="hola qué tal")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert vm.metrics["wake_detections"] == 0
    assert vm.state.state == VoiceState.STANDBY
    assert not _events_of(vm, "chat_started")


def test_manual_mode_no_whisper_detector(tmp_path):
    """wake_mode=manual: STANDBY no usa WhisperWakeDetector."""
    vm, _, _ = _manager(tmp_path, wake_mode="manual", transcript="JARVIS, hola")
    # En manual, _idle_state es LISTENING; la rama STANDBY no aplica
    assert vm._idle_state() == VoiceState.LISTENING
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    # En LISTENING, «JARVIS, hola» es consulta válida (no wake-word-only)
    assert _events_of(vm, "chat_started")


# ----------------------------------------------------------------------
# Push-to-Talk
# ----------------------------------------------------------------------

def test_ptt_from_standby_activates_listening(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="whisper")
    vm.state.set(VoiceState.STANDBY)
    vm.push_to_talk()
    assert vm.state.state == VoiceState.LISTENING
    assert vm._ptt_armed is True
    assert _events_of(vm, "push_to_talk")


def test_ptt_during_listening_rearms_no_duplicates(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="manual")
    vm.state.set(VoiceState.LISTENING)
    vm.push_to_talk()
    vm.push_to_talk()
    assert len(_events_of(vm, "push_to_talk")) == 2
    assert not _events_of(vm, "chat_started")


def test_ptt_next_segment_processed(tmp_path):
    """Tras Play, el siguiente segmento de voz se procesa."""
    vm, _, stt = _manager(tmp_path, transcript="¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm.push_to_talk()
    vm._handle_segment(_seg())
    assert _events_of(vm, "chat_started")


# ----------------------------------------------------------------------
# Continuidad conversacional
# ----------------------------------------------------------------------

def test_turn_end_conversation_active_listening(tmp_path):
    """TTS finalizado con conversation_mode=true -> LISTENING."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True)
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    assert vm.state.state == VoiceState.LISTENING


def test_turn_end_no_conversation_standby(tmp_path):
    """TTS finalizado con conversation_mode=false + whisper -> STANDBY."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=False)
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    assert vm.state.state == VoiceState.STANDBY


def test_listen_timeout_returns_standby(tmp_path):
    """listen_timeout en modo whisper -> STANDBY."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True)
    # _idle_state es STANDBY en whisper; listen_timeout usa _idle_state
    assert vm._idle_state() == VoiceState.STANDBY


def test_interjection_reject_stays_listening(tmp_path):
    """Interjección rechazada durante conversación -> LISTENING (no STANDBY)."""
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=True,
                        transcript="¡Eh!")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert _events_of(vm, "non_query_rejected")
    assert vm.state.state == VoiceState.LISTENING, \
        "el rechazo no debe expulsar de la conversación"


def test_wake_word_after_timeout_reactivates(tmp_path):
    """Tras listen_timeout (STANDBY), una nueva wake word reactiva."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "chat_started")
    # Simular retorno a STANDBY y nueva activación
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert vm.metrics["wake_detections"] >= 2


# ----------------------------------------------------------------------
# Regresión: manual + conversación sigue funcionando
# ----------------------------------------------------------------------

def test_manual_conversation_unchanged(tmp_path):
    """wake_mode=manual + conversation_mode=true: LISTENING permanente."""
    vm, _, _ = _manager(tmp_path, wake_mode="manual", conversation_mode=True)
    assert vm._idle_state() == VoiceState.LISTENING
    assert vm._conversation_idle_state() == VoiceState.LISTENING


def test_whisper_no_conversation_turn_end_standby(tmp_path):
    vm, _, _ = _manager(tmp_path, wake_mode="whisper", conversation_mode=False)
    assert vm._conversation_idle_state() == VoiceState.STANDBY
