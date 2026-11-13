"""Tests M6-2: gestión de turnos, eco y barge-in confirmado."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager, VoiceState


class FakeSTT:
    name = "fake"
    model_size = "fake"

    def __init__(self, texts=None):
        self._texts = list(texts or [])

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        return self._texts.pop(0) if self._texts else ""


class FakeTTS:
    name = "fake-tts"
    sample_rate = 16000

    def __init__(self):
        self.texts = []

    def is_ready(self):
        return True

    def synthesize(self, text):
        self.texts.append(text)
        return np.zeros(1600, dtype=np.float32)


class FakeAudio:
    sample_rate = 16000

    def __init__(self):
        self.played = []
        self.stopped = 0

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(len(audio))

    def stop_playback(self):
        self.stopped += 1


class ScriptedVAD:
    """VAD falso: devuelve eventos enlatados por llamada a process()."""

    def __init__(self, script):
        # script: lista de (event, segment)
        self._script = list(script)
        self.calls = 0

    def process(self, block):
        self.calls += 1
        if self._script:
            return self._script.pop(0)
        return None, None

    def reset(self):
        pass


def _manager(vad=None, **cfg):
    audio = FakeAudio()
    tts = FakeTTS()

    async def chat_fn(user_id, text):
        return {"reply": "respuesta", "provider": "echo"}

    cfg.setdefault("wake_mode", "manual")
    cfg.setdefault("barge_in_warmup_ms", 0)  # warmup se prueba en test_voice_loop_guard
    mgr = VoiceManager(
        audio=audio, stt=FakeSTT([]), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(**cfg),
    )
    if vad is not None:
        mgr._vad = vad
    return mgr, audio, tts


def _block():
    return np.zeros(1600, dtype=np.float32)


def _segment(seconds=0.5, sr=16000):
    return np.zeros(int(sr * seconds), dtype=np.float32)


# ----------------------------------------------------------------------
# Eco
# ----------------------------------------------------------------------

def test_echo_segment_discarded_in_window():
    """Un segmento cuyo speech_start cae dentro de la ventana de eco se descarta."""
    seg = _segment(0.5)
    vad = ScriptedVAD([("speech_start", None), ("speech_end", seg)])
    mgr, _audio, _tts = _manager(vad)
    mgr.state.set(VoiceState.LISTENING)
    mgr._echo_until = time.monotonic() + 0.5  # ventana de eco activa
    mgr._on_audio_block(_block())  # speech_start
    mgr._on_audio_block(_block())  # speech_end -> debe descartarse
    assert mgr._segment_queue.empty()
    events = [e["event"] for e in mgr._cycle_log]
    assert "echo_segment_discarded" in events


def test_segment_after_echo_window_accepted():
    """Pasada la ventana de eco, el segmento se encola con normalidad."""
    seg = _segment(0.5)
    vad = ScriptedVAD([("speech_start", None), ("speech_end", seg)])
    mgr, _audio, _tts = _manager(vad)
    mgr.state.set(VoiceState.LISTENING)
    mgr._echo_until = 0.0  # sin eco
    mgr._on_audio_block(_block())
    mgr._on_audio_block(_block())
    assert not mgr._segment_queue.empty()


def test_resume_after_speech_opens_echo_window():
    """_resume_after_speech abre la ventana de eco y emite turn_ended."""
    mgr, _audio, _tts = _manager(echo_tail_ms=50)
    mgr.state.set(VoiceState.LISTENING)
    mgr._resume_after_speech()
    assert mgr._echo_until > time.monotonic() - 1
    events = [e["event"] for e in mgr._cycle_log]
    assert "echo_window_open" in events
    assert "turn_ended" in events


# ----------------------------------------------------------------------
# Barge-in
# ----------------------------------------------------------------------

def test_barge_in_off_by_default():
    """Con allow_barge_in=False explícito, hablar durante SPEAKING no
    interrumpe. (E6-M1 barge-in: el default ahora es True con AEC.)"""
    seg = _segment(1.0)
    vad = ScriptedVAD([("speech_start", None), ("speech_end", seg)])
    mgr, audio, _tts = _manager(vad, allow_barge_in=False)
    mgr.state.set(VoiceState.SPEAKING)
    mgr._on_audio_block(_block())
    mgr._on_audio_block(_block())
    assert mgr.state.state == VoiceState.SPEAKING
    assert not mgr._speak_cancel.is_set()
    assert mgr._segment_queue.empty()


def test_barge_in_on_by_default():
    """E6-M1 barge-in: allow_barge_in=True por defecto (con AEC)."""
    from backend.voice.manager import VoiceConfig as _VC
    assert _VC().allow_barge_in is True
    assert _VC().aec_enabled is True


def test_barge_in_confirmed_with_sustained_speech():
    """Con allow_barge_in=True y habla >= barge_in_min_ms, se interrumpe."""
    seg = _segment(0.6)  # 600 ms >= 300 ms
    vad = ScriptedVAD([("speech_start", None), ("speech_end", seg)])
    mgr, audio, _tts = _manager(vad, allow_barge_in=True, barge_in_min_ms=300)
    mgr.state.set(VoiceState.SPEAKING)
    mgr._on_audio_block(_block())  # speech_start -> candidato
    assert not mgr._speak_cancel.is_set()  # aún no interrumpe
    mgr._on_audio_block(_block())  # speech_end -> confirma
    assert mgr._speak_cancel.is_set()
    assert mgr.state.state == VoiceState.LISTENING
    assert audio.stopped == 1
    assert not mgr._segment_queue.empty()  # el segmento se procesa
    events = [e["event"] for e in mgr._cycle_log]
    assert "barge_in" in events


def test_barge_in_rejected_short_speech():
    """Habla más corta que barge_in_min_ms no interrumpe (ruido/eco)."""
    seg = _segment(0.1)  # 100 ms < 300 ms
    vad = ScriptedVAD([("speech_start", None), ("speech_end", seg)])
    mgr, audio, _tts = _manager(vad, allow_barge_in=True, barge_in_min_ms=300)
    mgr.state.set(VoiceState.SPEAKING)
    mgr._on_audio_block(_block())
    mgr._on_audio_block(_block())
    assert mgr.state.state == VoiceState.SPEAKING
    assert not mgr._speak_cancel.is_set()
    assert mgr._segment_queue.empty()


def test_barge_in_speech_end_without_start_does_nothing():
    """speech_end sin speech_start previo no dispara barge-in."""
    seg = _segment(1.0)
    vad = ScriptedVAD([("speech_end", seg)])
    mgr, _audio, _tts = _manager(vad, allow_barge_in=True)
    mgr.state.set(VoiceState.SPEAKING)
    mgr._on_audio_block(_block())
    assert mgr.state.state == VoiceState.SPEAKING
    assert mgr._segment_queue.empty()


# ----------------------------------------------------------------------
# Timeout de escucha
# ----------------------------------------------------------------------

def test_listen_timeout_returns_to_standby():
    """LISTENING > listen_timeout_s sin voz -> STANDBY (modo whisper)."""
    mgr, _audio, _tts = _manager(wake_mode="whisper", listen_timeout_s=0.3)
    mgr._stop_event.clear()
    worker = threading.Thread(target=mgr._worker_loop, daemon=True)
    worker.start()
    try:
        mgr.state.set(VoiceState.LISTENING)
        deadline = time.time() + 3
        while time.time() < deadline:
            if mgr.state.state == VoiceState.STANDBY:
                break
            time.sleep(0.1)
        assert mgr.state.state == VoiceState.STANDBY
        events = [e["event"] for e in mgr._cycle_log]
        assert "listen_timeout" in events
    finally:
        mgr._stop_event.set()
        worker.join(timeout=2)


def test_listen_timeout_conversation_mode_stays_listening():
    """En conversation_mode el timeout no cierra la conversación."""
    mgr, _audio, _tts = _manager(
        wake_mode="manual", conversation_mode=True, listen_timeout_s=0.3
    )
    mgr._stop_event.clear()
    worker = threading.Thread(target=mgr._worker_loop, daemon=True)
    worker.start()
    try:
        mgr.state.set(VoiceState.LISTENING)
        deadline = time.time() + 3
        while time.time() < deadline:
            events = [e["event"] for e in mgr._cycle_log]
            if "listen_timeout" in events:
                break
            time.sleep(0.1)
        # conversation_mode -> idle es LISTENING; el turno se rearma
        assert mgr.state.state == VoiceState.LISTENING
        events = [e["event"] for e in mgr._cycle_log]
        assert "listen_timeout" in events
    finally:
        mgr._stop_event.set()
        worker.join(timeout=2)


# ----------------------------------------------------------------------
# Turnos
# ----------------------------------------------------------------------

def test_turn_events_emitted():
    """El ciclo de voz emite turn_started (cycle_started con turn) y turn_ended."""
    stt = FakeSTT(["hola"])
    audio = FakeAudio()
    tts = FakeTTS()

    async def chat_fn(user_id, text):
        return {"reply": "respuesta corta", "provider": "echo"}

    mgr = VoiceManager(
        audio=audio, stt=stt, tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=10),
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(np.zeros(1600, dtype=np.float32))
    events = [e["event"] for e in mgr._cycle_log]
    started = [e for e in mgr._cycle_log if e["event"] == "cycle_started"]
    assert started and started[0].get("turn", "").startswith("turn")
    assert "turn_ended" in events

def test_voice_thread_id_is_stable_across_turns():
    """Los turnos de voz de una misma sesión comparten historial."""
    mgr, _audio, _tts = _manager()
    first = mgr._get_voice_thread_id()
    second = mgr._get_voice_thread_id()
    assert first == second
    assert first.startswith("voice_")


def test_chat_fn_receives_stable_thread_id_across_turns():
    """Un callback moderno recibe el mismo ID de sesión en cada turno."""
    audio = FakeAudio()
    tts = FakeTTS()
    received_thread_ids = []

    async def chat_fn(user_id, text, thread_id):
        received_thread_ids.append(thread_id)
        return {"reply": "", "provider": "echo"}

    mgr = VoiceManager(
        audio=audio,
        stt=FakeSTT([]),
        tts=tts,
        chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", tts_enabled=False),
    )
    mgr._run_query_blocking("hola")
    mgr._run_query_blocking("seguimos")

    assert len(received_thread_ids) == 2
    assert received_thread_ids[0].startswith("voice_")
    assert received_thread_ids[0] == received_thread_ids[1]


def test_wake_word_only_in_conversation_mode_is_acknowledged():
    """Decir solo «JARVIS» dentro del modo conversación recibe un ack."""
    mgr, _audio, _tts = _manager(
        wake_mode="manual", conversation_mode=True
    )
    acknowledgements = []
    mgr._play_wake_ack = lambda: acknowledgements.append(True)
    mgr._stt = FakeSTT(["JARVIS"])
    mgr.state.set(VoiceState.LISTENING)

    mgr._handle_segment(_segment(0.7))

    assert acknowledgements == [True]
    assert mgr.state.state == VoiceState.LISTENING
    events = [e["event"] for e in mgr._cycle_log]
    assert "wake_word_only_acknowledged" in events
    assert "chat_started" not in events



def test_voice_thread_id_resets_after_stop():
    """Una nueva sesión de escucha no hereda el hilo de voz anterior."""
    mgr, _audio, _tts = _manager()
    first = mgr._get_voice_thread_id()
    mgr.stop()
    second = mgr._get_voice_thread_id()
    assert first != second
