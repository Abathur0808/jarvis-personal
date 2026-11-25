"""Tests E1/E4: streaming LLM→TTS, segmentador semántico e instrumentación."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from backend.brain.manager import BrainManager
from backend.brain.segmenter import semantic_fragments_sync
from backend.core.config import BrainConfig
from backend.memory.conversation import ConversationManager
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository
from backend.voice.manager import VoiceConfig, VoiceManager, VoiceState


def _run(coro):
    return asyncio.run(coro)


# ----------------------------------------------------------------------
# Segmentador semántico
# ----------------------------------------------------------------------

def test_segmenter_splits_on_sentence_end():
    toks = iter(["Hola, ", "¿cómo estás? ", "Estoy bien. ", "¿Y tú?"])
    frags = list(semantic_fragments_sync(toks, min_chars=5))
    assert frags == ["Hola, ¿cómo estás?", "Estoy bien.", "¿Y tú?"]


def test_segmenter_does_not_split_mid_number():
    toks = iter(["El año es 2024", " y sigue. ", "Listo."])
    frags = list(semantic_fragments_sync(toks, min_chars=5))
    # "2024" no debe quedar como fragmento cortado
    assert all("2024" not in f or f.endswith("2024 y sigue.") for f in frags)
    assert frags[-1] == "Listo."


def test_segmenter_tail_always_emitted():
    toks = iter(["sin puntuación final"])
    frags = list(semantic_fragments_sync(toks, min_chars=40))
    assert frags == ["sin puntuación final"]


def test_segmenter_max_chars_forces_split_at_space():
    toks = iter(["palabra " * 60])  # ~480 chars sin puntuación
    frags = list(semantic_fragments_sync(toks, min_chars=10, max_chars=100))
    assert len(frags) > 1
    assert all(len(f) <= 100 for f in frags)


def test_segmenter_empty_stream():
    assert list(semantic_fragments_sync(iter([]))) == []


# ----------------------------------------------------------------------
# BrainManager.generate_stream
# ----------------------------------------------------------------------

class _StreamProvider:
    def __init__(self, name, tokens=None, fail_before=False, fail_after=0):
        self.name = name
        self._tokens = tokens or []
        self._fail_before = fail_before
        self._fail_after = fail_after
        self.last_stats = {}

    async def generate_stream(self, messages, *, system="", max_tokens=1024):
        if self._fail_before:
            raise RuntimeError("fallo antes de emitir")
        for i, t in enumerate(self._tokens):
            if self._fail_after and i >= self._fail_after:
                raise RuntimeError("fallo a mitad")
            yield t
        self.last_stats = {"tokens_per_s": 50.0}


class _PlainProvider:
    name = "plain"

    async def generate(self, messages, *, system="", max_tokens=1024):
        return "respuesta completa"


def _brain(providers):
    cfg = BrainConfig(provider="x")
    brain = BrainManager(cfg)
    brain._providers = providers
    return brain


def test_brain_stream_yields_tokens():
    brain = _brain([_StreamProvider("s", ["Hola", " mundo", "."])])

    async def main():
        return [t async for t in brain.generate_stream([], system="")]

    assert _run(main()) == ["Hola", " mundo", "."]
    assert brain.last_provider == "s"
    assert brain.last_provider_stats.get("tokens_per_s") == 50.0


def test_brain_stream_fallback_before_first_token():
    brain = _brain([
        _StreamProvider("bad", fail_before=True),
        _StreamProvider("good", ["ok"]),
    ])

    async def main():
        return [t async for t in brain.generate_stream([], system="")]

    assert _run(main()) == ["ok"]
    assert brain.last_provider == "good"


def test_brain_stream_no_fallback_after_yield():
    brain = _brain([
        _StreamProvider("bad", ["parcial", " más"], fail_after=1),
        _StreamProvider("good", ["no debe salir"]),
    ])

    async def main():
        out = []
        with pytest.raises(Exception):
            async for t in brain.generate_stream([], system=""):
                out.append(t)
        return out

    out = _run(main())
    assert out == ["parcial"]  # no se duplicó con el segundo proveedor


def test_brain_stream_plain_provider_single_shot():
    brain = _brain([_PlainProvider()])

    async def main():
        return [t async for t in brain.generate_stream([], system="")]

    assert _run(main()) == ["respuesta completa"]


# ----------------------------------------------------------------------
# ConversationManager.chat_stream
# ----------------------------------------------------------------------

class _FakeBrainStream:
    name = "fake"
    last_provider = "fake"
    last_provider_stats = {"tokens_per_s": 42.0}

    def describe(self):
        return "fake"

    async def generate_stream(self, messages, *, system="", max_tokens=1024):
        for tok in ["Primera frase. ", "Segunda frase."]:
            yield tok


def test_chat_stream_emits_marks_fragments_done(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "c.db"))
    conv = ConversationManager(repo, _FakeBrainStream())

    async def main():
        events = [ev async for ev in conv.chat_stream("alice", "hola")]
        return events

    events = _run(main())
    types = [e["type"] for e in events]
    assert "mark" in types and "fragment" in types and "done" in types
    marks = {e["name"] for e in events if e["type"] == "mark"}
    assert {"memory_user_done", "prompt_ready", "llm_first_token", "llm_done"} <= marks
    frags = [e["text"] for e in events if e["type"] == "fragment"]
    assert frags and all(isinstance(f, str) for f in frags)
    done = [e for e in events if e["type"] == "done"][0]
    assert done["provider"] == "fake"
    assert done["reply"].strip()
    # Persistencia: usuario + asistente
    msgs = repo.list_messages("alice", limit=10)
    assert any(m["role"] == "assistant" for m in msgs)


# ----------------------------------------------------------------------
# VoiceManager: camino streaming
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"
    model_size = "fake"

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        return "hola"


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

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(len(audio))

    def stop_playback(self):
        pass


def _stream_fn(events):
    async def gen(user_id, text, thread_id=None):
        for ev in events:
            yield ev
    return gen


def test_voice_stream_path_speaks_fragments_in_order():
    audio = FakeAudio()
    tts = FakeTTS()

    async def chat_fn(user_id, text):
        return {"reply": "no usado", "provider": "x"}

    events = [
        {"type": "mark", "name": "llm_first_token", "ms": 650.0},
        {"type": "fragment", "text": "Primera frase."},
        {"type": "fragment", "text": "Segunda frase."},
        {"type": "done", "reply": "Primera frase. Segunda frase.",
         "provider": "fake", "stats": {"tokens_per_s": 55.0, "llm_total_ms": 900.0}},
    ]
    mgr = VoiceManager(
        audio=audio, stt=FakeSTT(), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1),
        chat_stream_fn=_stream_fn(events),
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._speech_end_ts = mgr._cycle_t0 = __import__("time").perf_counter()
    mgr._cycle_begin()
    mgr._run_query("hola")
    # TTS recibió los fragmentos en orden
    assert tts.texts == ["Primera frase.", "Segunda frase."]
    # Se reprodujo audio y el turno cerró bien
    # Una reproducción puede contener ambos fragmentos agrupados.
    assert sum(audio.played) == 3200
    names = [e["event"] for e in mgr._cycle_log]
    assert "mark_llm_first_token" in names
    assert "fragment_to_tts" in names
    assert "first_audio_synthesized" in names
    assert "playback_started" in names
    assert "response_done" in names
    assert mgr.metrics["llm_ttft_ms"] == 650.0
    assert mgr.metrics["llm_tokens_per_s"] == 55.0
    assert mgr.metrics["e2e_first_audio_ms"] > 0
    # Estado vuelve a escucha
    assert mgr.state.state == VoiceState.LISTENING


def test_voice_stream_error_before_fragments():
    audio = FakeAudio()
    tts = FakeTTS()

    async def chat_fn(user_id, text):
        return {"reply": "fallback", "provider": "echo"}

    events = [{"type": "error", "error": "ollama caído"}]
    mgr = VoiceManager(
        audio=audio, stt=FakeSTT(), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1),
        chat_stream_fn=_stream_fn(events),
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    # El fallo del modelo se comunica al usuario en vez de dejar silencio.
    assert any("no pudo completar" in t for t in tts.texts)
    assert mgr.state.state == VoiceState.LISTENING
    assert mgr._last_error


def test_voice_stream_cancel_stops_playback():
    audio = FakeAudio()
    tts = FakeTTS()

    async def chat_fn(user_id, text):
        return {"reply": "x", "provider": "x"}

    async def slow_stream(user_id, text, thread_id=None):
        yield {"type": "fragment", "text": "Uno."}
        mgr._speak_cancel.set()  # simula barge-in
        yield {"type": "fragment", "text": "Dos."}
        yield {"type": "done", "reply": "Uno. Dos.", "provider": "f", "stats": {}}

    mgr = VoiceManager(
        audio=audio, stt=FakeSTT(), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1),
        chat_stream_fn=slow_stream,
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    # No debe colgar ni duplicar; el turno cierra
    assert mgr.state.state == VoiceState.LISTENING


def test_voice_recovery_two_turns_reach_playback(tmp_path):
    """A slow primary cannot starve the configured local model."""
    class SlowPrimary:
        name = "gemini"
        cancelled = 0

        async def generate_stream(self, messages, **kwargs):
            try:
                yield "El "
                await asyncio.sleep(60)
            finally:
                self.cancelled += 1

    primary = SlowPrimary()
    local = _StreamProvider("ollama", ["Respuesta local completa."])
    brain = _brain([primary, local])
    repository = MemoryRepository(Database(tmp_path / "recovery.db"))
    conv = ConversationManager(repository, brain)
    tts, audio = FakeTTS(), FakeAudio()
    class FishSession:
        sample_rate = 16000
        last_session = {"clean_end": True}

        def is_ready(self):
            return True

        async def synthesize_stream(self, fragments, *, cancel):
            async for fragment in fragments:
                yield tts.synthesize(fragment)

    mgr = VoiceManager(
        audio=audio, stt=FakeSTT(), tts=tts, chat_fn=conv.chat,
        fish_ws=FishSession(),
        config=VoiceConfig(wake_mode="manual", tts_provider="fish", echo_tail_ms=1, progress_enabled=False),
        chat_stream_fn=lambda user, text, thread: conv.chat_stream(user, text, thread_id=thread),
    )
    for question in ("Explique los colores del cielo", "¿Y las nubes?"):
        mgr.state.set(VoiceState.LISTENING)
        mgr._cycle_begin()
        mgr._run_query(question)
    assert primary.cancelled == 2
    assert tts.texts == ["Respuesta local completa."] * 2
    assert len(audio.played) == 2
    assert sum(e["event"] == "fish_ws_session" for e in mgr._cycle_log) == 2
    assert sum(e["event"] == "voice_cycle_completed" for e in mgr._cycle_log) == 2


def test_failed_local_backup_keeps_primary_alive():
    class Delayed:
        name = "gemini"

        async def generate_stream(self, *args, **kwargs):
            await asyncio.sleep(0.04)
            yield "Respuesta original completa."

    brain = _brain([Delayed(), _StreamProvider("ollama", fail_before=True)])
    async def collect():
        return [f async for f in brain.voice_fragments([], hedge_delay=0.005)]
    assert _run(collect()) == ["Respuesta original completa."]


def test_fast_voice_answer_never_starts_local_backup():
    class Unused:
        name = "ollama"
        def generate_stream(self, *args, **kwargs):
            raise AssertionError("unexpected backup call")
    primary = _StreamProvider("gemini", ["Una respuesta disponible."])
    brain = _brain([primary, Unused()])
    async def collect():
        return [f async for f in brain.voice_fragments([], hedge_delay=1)]
    assert _run(collect()) == ["Una respuesta disponible."]
    assert brain.last_provider == "gemini"
    assert all(event["provider"] == "gemini" for event in brain.usage_log)
