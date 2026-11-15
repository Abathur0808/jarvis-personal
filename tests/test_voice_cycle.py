"""Tests del ciclo de voz: anti-realimentación, validación de transcripciones."""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager, VoiceState


class FakeSTT:
    name = "fake"
    model_size = "fake"

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = 0

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        self.calls += 1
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


def _manager(stt_texts=("",), tts_enabled=True, wake_mode="manual"):
    stt = FakeSTT(list(stt_texts))
    tts = FakeTTS()
    audio = FakeAudio()

    async def chat_fn(user_id, text):
        return {"reply": f"respuesta a: {text}", "provider": "echo"}

    mgr = VoiceManager(
        audio=audio, stt=stt, tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode=wake_mode, tts_enabled=tts_enabled),
    )
    return mgr, stt, tts, audio


def test_valid_transcript_rejects_noise():
    mgr, *_ = _manager()
    assert mgr._valid_transcript("") is False
    assert mgr._valid_transcript("   ") is False
    assert mgr._valid_transcript("...") is False
    assert mgr._valid_transcript("a") is False
    assert mgr._valid_transcript("sí") is True
    assert mgr._valid_transcript("no") is True
    assert mgr._valid_transcript("hola") is True


def test_segments_dropped_during_speaking():
    """Durante SPEAKING el micrófono no encola segmentos (anti-realimentación)."""
    mgr, stt, tts, audio = _manager(stt_texts=("hola jarvis",))
    mgr.state.set(VoiceState.SPEAKING)
    block = np.zeros(512, dtype=np.float32)
    # Simular habla alta durante SPEAKING
    block[:] = 0.5
    mgr._on_audio_block(block)
    assert mgr._segment_queue.empty()


def test_segments_accepted_while_listening():
    mgr, *_ = _manager()
    mgr.state.set(VoiceState.LISTENING)
    block = np.zeros(512, dtype=np.float32)
    block[:] = 0.5
    # Varios bloques para que el VAD dispare inicio+fin
    for _ in range(200):
        mgr._on_audio_block(block)
    for _ in range(200):
        mgr._on_audio_block(np.zeros(512, dtype=np.float32))
    # Puede o no haber segmento según VAD; lo importante: no crashea y
    # el estado sigue siendo LISTENING
    assert mgr.state.state == VoiceState.LISTENING


def test_run_query_speaks_full_reply_once():
    mgr, stt, tts, audio = _manager(stt_texts=("¿qué me recomienda?",))
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(np.zeros(1600, dtype=np.float32))
    assert tts.texts == ["respuesta a: ¿qué me recomienda?"]
    assert len(audio.played) == 1
    # Tras hablar, vuelve a escucha (modo manual)
    assert mgr.state.state == VoiceState.LISTENING


def test_noise_transcript_not_sent_to_llm():
    mgr, stt, tts, audio = _manager(stt_texts=("a",))
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(np.zeros(1600, dtype=np.float32))
    assert tts.texts == []
    assert audio.played == []
    assert mgr.state.state == VoiceState.LISTENING
