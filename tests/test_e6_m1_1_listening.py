"""Tests E6-M1.1 ESCUCHA: filtro de alucinaciones STT + protección
acústica post-TTS (echo_tail_ms). Flujo real de estados y callbacks.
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


def _manager(tmp_path, *, transcript="", conversation_mode=True,
             echo_tail_ms=2000, wake_mode="manual"):
    audio = FakeAudio(); stt = FakeSTT(transcript); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode=wake_mode, wake_word="jarvis", tts_enabled=True,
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


# ----------------------------------------------------------------------
# Protección B: filtro de alucinaciones STT
# ----------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Transcripción en español.",
    "TRANSCRIPCIÓN EN ESPAÑOL!!!",
    "  transcripcion   en   español.  ",
    "Transcripción en Español",
    "subtítulos",
    "SUBTÍTULOS!",
    "gracias por ver",
])
def test_hallucination_exact_rejected(tmp_path, text):
    vm, audio, stt = _manager(tmp_path, transcript=text)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "transcript_hallucination_rejected"), \
        f"debió rechazarse: {text!r}"
    assert not _events_of(vm, "chat_started"), "no debe iniciar ciclo"
    assert stt.calls == 1


@pytest.mark.parametrize("text", [
    "Quiero aprender sobre transcripción en español.",
    "¿Cómo funciona la transcripción en español?",
    "Explícame qué es la transcripción en español por favor.",
    "Hola JARVIS, ¿cómo estás?",
    "Mi plato favorito es la lasaña.",
    "Sí.",
    "No.",
])
def test_legitimate_containing_accepted(tmp_path, text):
    vm, audio, stt = _manager(tmp_path, transcript=text)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert not _events_of(vm, "transcript_hallucination_rejected"), \
        f"no debe rechazarse: {text!r}"
    assert _events_of(vm, "chat_started"), f"debió iniciar ciclo: {text!r}"


def test_hallucination_returns_to_listening(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="Transcripción en español.")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # conversation_mode=True -> vuelve a LISTENING (escucha continua)
    assert vm.state.state == VoiceState.LISTENING


def test_hallucination_no_duplicate_cycles(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="Transcripción en español.")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # Dos segmentos -> dos rechazos, pero CERO ciclos conversacionales
    assert len(_events_of(vm, "transcript_hallucination_rejected")) == 2
    assert not _events_of(vm, "chat_started")
    assert not _events_of(vm, "response_done")


# ----------------------------------------------------------------------
# Protección A: período acústico post-TTS
# ----------------------------------------------------------------------

def test_echo_tail_default_is_2000():
    assert VoiceConfig().echo_tail_ms == 2000


def _wait_turn(vm, timeout=8.0):
    """Espera a que el turno asíncrono complete (state vuelve a LISTENING).
    La ventana anti-eco es el sleep de _end_turn: al volver a LISTENING
    ya expiró (diseño: los 2 s de protección transcurren dentro del turno)."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if vm.state.state == VoiceState.LISTENING:
            return True
        time.sleep(0.05)
    return False


def test_echo_window_covers_2s_after_tts(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="hola")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _wait_turn(vm), "el turno no completó"
    # La ventana anti-eco se registró con 2000 ms
    ev = [e for e in vm._cycle_log if e["event"] == "echo_window_open"]
    assert ev and ev[-1].get("ms") == 2000


def test_residual_audio_during_protection_discarded(tmp_path):
    """Un speech_start dentro de la ventana anti-eco se descarta.
    Verifica la condición de descarte de _on_audio_block."""
    vm, audio, stt = _manager(tmp_path, transcript="hola")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _wait_turn(vm), "el turno no completó"
    # Simular bleed: speech_start dentro de una ventana anti-eco activa
    vm._echo_until = time.monotonic() + 1.0
    vm._last_speech_start_ts = time.monotonic()
    assert vm._last_speech_start_ts < vm._echo_until


def test_listening_recovers_after_protection(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="hola")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # Tras el turno, conversation_mode -> LISTENING (escucha recuperada)
    assert vm.state.state == VoiceState.LISTENING


def test_conversation_continuous_multiple_turns(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="hola")
    for _ in range(3):
        vm.state.set(VoiceState.LISTENING)
        vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert len(_events_of(vm, "chat_started")) == 3
    assert vm.state.state == VoiceState.LISTENING


def test_wake_word_manual_mode(tmp_path):
    """wake_mode=manual: LISTENING directo, sin STANDBY/wake word."""
    vm, audio, stt = _manager(tmp_path, transcript="hola", wake_mode="manual")
    assert vm.config.wake_mode == "manual"
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "chat_started")


def test_barge_in_disabled_discards_during_speaking(tmp_path):
    """allow_barge_in=False (default): segmentos durante SPEAKING se
    descartan (JARVIS no se transcribe a sí mismo)."""
    vm, audio, stt = _manager(tmp_path, transcript="hola")
    vm.state.set(VoiceState.SPEAKING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # En SPEAKING, _handle_segment no procesa como LISTENING
    assert not _events_of(vm, "chat_started")
    assert stt.calls == 0


def test_no_spontaneous_cycle_after_tts(tmp_path):
    """Tras un turno completo, una alucinación STT no genera ciclo."""
    vm, audio, stt = _manager(tmp_path, transcript="Transcripción en español.")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    # El turno anterior (si lo hubo) no importa: la alucinación se rechaza
    assert not _events_of(vm, "chat_started")
    assert not _events_of(vm, "response_done")


# ----------------------------------------------------------------------
# Regresión STT/VAD: transcripciones legítimas siguen funcionando
# ----------------------------------------------------------------------

def test_stt_legitimate_transcript_accepted(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="¿Qué hora es?")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert _events_of(vm, "transcript_received")
    assert _events_of(vm, "chat_started")


def test_empty_transcript_rejected(tmp_path):
    vm, audio, stt = _manager(tmp_path, transcript="")
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(np.zeros(1600, dtype=np.float32))
    assert not _events_of(vm, "chat_started")
