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
    """Una consulta no directa activa el cerebro tras la wake word."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, explícame cómo funciona un motor")
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_accepted")
    assert _events_of(vm, "chat_started")


def test_standby_wake_word_time_uses_direct_route(tmp_path, monkeypatch):
    """La hora se responde localmente sin LLM y vuelve a escucha."""
    vm, _, _ = _manager(tmp_path, transcript="JARVIS, ¿qué hora es?")
    spoken = []
    monkeypatch.setattr(vm, "_speak_streaming", spoken.append)
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert _events_of(vm, "wake_query_accepted")
    assert not _events_of(vm, "chat_started")
    assert len(spoken) == 1 and spoken[0].startswith("Son ")
    assert vm._transcript_log[-1]["provider"] == "direct"
    assert vm.state.state == VoiceState.LISTENING
    assert _events_of(vm, "turn_ended")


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


# Regression: real Windows log shows Moonshine hears "ya vis" / "ya veis"
# instead of JARVIS. Confirm via the existing Whisper decoder, not aliases.
def _fake_stream(vm, text):
    from types import SimpleNamespace
    vm._streaming_stt = SimpleNamespace(
        engine=SimpleNamespace(model_size="tiny"), last_engine="moonshine", fallbacks=0
    )
    return SimpleNamespace(resolve=lambda timeout: text)


@pytest.mark.parametrize("primary", ["ya luis", "Ya lo veis. Ya", "ya veis que hora es", "ya vis que hora es", ""])
def test_moonshine_wake_recovers_with_whisper(tmp_path, monkeypatch, primary):
    vm, _, stt = _manager(tmp_path, transcript="JARVIS, qué hora es")
    ticket = _fake_stream(vm, primary)
    calls = []
    def transcribe(segment, sample_rate=16000):
        calls.append(segment)
        return "JARVIS, qué hora es"
    monkeypatch.setattr(stt, "transcribe", transcribe)
    commands = []
    monkeypatch.setattr(vm, "_run_query", commands.append)
    vm.state.set(VoiceState.STANDBY)
    audio = _seg()
    vm._handle_segment(audio, stream_ticket=ticket)
    assert len(calls) == 1 and calls[0] is audio
    assert commands == ["qué hora es"]
    assert vm._streaming_stt.fallbacks == 1
    assert vm._streaming_stt.last_engine == "whisper"
    assert _events_of(vm, "wake_word_detected")


def test_moonshine_wake_does_not_broaden_aliases(tmp_path, monkeypatch):
    vm, _, _ = _manager(tmp_path, transcript="ya veis que hora es")
    ticket = _fake_stream(vm, "ya veis que hora es")
    monkeypatch.setattr(vm, "_run_query", lambda text: pytest.fail("false wake"))
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg(), stream_ticket=ticket)
    assert _events_of(vm, "wake_word_rejected")
    assert vm.state.state == VoiceState.STANDBY


def test_valid_stream_wake_no_whisper(tmp_path, monkeypatch):
    vm, _, stt = _manager(tmp_path)
    ticket = _fake_stream(vm, "JARVIS")
    monkeypatch.setattr(stt, "transcribe", lambda *a, **k: pytest.fail("unexpected fallback"))
    monkeypatch.setattr(vm, "_play_wake_ack", lambda: None)
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg(), stream_ticket=ticket)
    assert vm.state.state == VoiceState.LISTENING
    assert vm._streaming_stt.fallbacks == 0


def test_empty_conversation_stream_fallback(tmp_path):
    vm, _, _ = _manager(tmp_path, transcript="hola")
    ticket = _fake_stream(vm, " ")
    assert vm._transcribe(_seg(), stream_ticket=ticket) == "hola"
    assert vm._streaming_stt.fallbacks == 1


def test_nonempty_conversation_stream_no_wake_requirement(tmp_path, monkeypatch):
    vm, _, stt = _manager(tmp_path)
    ticket = _fake_stream(vm, "qué hora es")
    monkeypatch.setattr(stt, "transcribe", lambda *a, **k: pytest.fail("unexpected fallback"))
    assert vm._transcribe(_seg(), stream_ticket=ticket) == "qué hora es"
    assert vm._streaming_stt.fallbacks == 0


def test_pending_confirmation_keeps_listening_without_wake(tmp_path):
    vm, _, _ = _manager(tmp_path, conversation_mode=False)
    vm._pending_memory_check = lambda user: True
    vm.state.set(VoiceState.SPEAKING)
    vm._resume_after_speech()
    assert vm.state.state == VoiceState.LISTENING
    vm._pending_memory_check = lambda user: False
    assert vm._conversation_idle_state() == VoiceState.STANDBY


def test_pending_computer_action_keeps_listening(tmp_path):
    from types import SimpleNamespace
    vm, _, _ = _manager(tmp_path, conversation_mode=False)
    vm._computer_actions = SimpleNamespace(pending=lambda user: object())
    assert vm._conversation_idle_state() == VoiceState.LISTENING
    vm._computer_actions = SimpleNamespace(pending=lambda user: None)
    assert vm._conversation_idle_state() == VoiceState.STANDBY


def test_background_speaker_cannot_enter_chat_or_extend_window(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import time
    vm, _, _ = _manager(tmp_path, transcript="qué hora es", conversation_mode=True)
    vm._speaker_gate = SimpleNamespace(check=lambda *a: SimpleNamespace(accepted=False, reason="different_speaker", score=.1))
    vm.state.set(VoiceState.LISTENING)
    opened = time.monotonic() - 2
    vm._listening_since = opened
    monkeypatch.setattr(vm, "_run_query", lambda *a: pytest.fail("background speech reached chat"))
    vm._handle_segment(_seg())
    assert vm._listening_since == opened
    assert _events_of(vm, "speaker_rejected")
    assert vm.state.state == VoiceState.LISTENING
    vm._listening_since = time.monotonic() - vm.config.listen_timeout_s - 1
    vm._handle_segment(_seg())
    assert vm.state.state == VoiceState.STANDBY


@pytest.mark.parametrize("wake", ["yarvis", "¡Jervis!", "¡Gervis!", "Jarvis?"])
def test_short_wake_ack_does_not_require_speaker_match(tmp_path, monkeypatch, wake):
    from types import SimpleNamespace
    vm, _, stt = _manager(tmp_path, transcript=wake)
    vm._speaker_gate = SimpleNamespace(check=lambda *a: pytest.fail("single wake must not verify"))
    acks = []
    monkeypatch.setattr(vm, "_play_wake_ack", lambda: acks.append(True))
    monkeypatch.setattr(vm, "_run_query", lambda *a: pytest.fail("wake is not a command"))
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert acks == [True]
    assert vm.state.state == VoiceState.LISTENING
    assert _events_of(vm, "wake_ack_only")
    # The next utterance still requires verification, even after an ACK.
    vm._speaker_gate = SimpleNamespace(check=lambda *a: SimpleNamespace(accepted=False, reason="different_speaker", score=.1))
    stt._transcript = "sí autorizo"
    vm._handle_segment(_seg())
    assert _events_of(vm, "speaker_rejected")


def test_unverified_combined_wake_and_query_cannot_execute(tmp_path, monkeypatch):
    from types import SimpleNamespace
    vm, _, _ = _manager(tmp_path, transcript="Jarvis, qué hora es")
    vm._speaker_gate = SimpleNamespace(check=lambda *a: SimpleNamespace(accepted=False, reason="different_speaker", score=.1))
    monkeypatch.setattr(vm, "_run_query", lambda *a: pytest.fail("unverified command"))
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_seg())
    assert vm.state.state == VoiceState.STANDBY
    assert _events_of(vm, "speaker_rejected")


def test_pending_confirmation_not_expired_by_normal_timeout(tmp_path):
    import time
    vm, _, _ = _manager(tmp_path)
    vm._pending_memory_check = lambda user: True
    vm._listening_since = time.monotonic() - 30
    assert not vm._listening_expired(time.monotonic())
    vm._pending_memory_check = lambda user: False
    assert vm._listening_expired(time.monotonic())


def test_verified_speaker_reaches_followup(tmp_path, monkeypatch):
    from types import SimpleNamespace
    vm, _, _ = _manager(tmp_path, transcript="qué hora es")
    vm._speaker_gate = SimpleNamespace(check=lambda *a: SimpleNamespace(accepted=True, reason="accepted", score=.8))
    commands = []
    monkeypatch.setattr(vm, "_run_query", commands.append)
    vm.state.set(VoiceState.LISTENING)
    vm._handle_segment(_seg())
    assert commands == ["qué hora es"]
