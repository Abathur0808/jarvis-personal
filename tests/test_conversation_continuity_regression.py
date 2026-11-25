"""Regresiones de continuidad de chat y configuración del proveedor Gemini.

Pruebas sin red, sin audio físico y sin claves de API.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np

from backend.brain.providers.gemini import GeminiProvider
from backend.voice.manager import VoiceConfig, VoiceManager, VoiceState


class _FakeSTT:
    name = "fake"
    model_size = "fake"

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        return ""


class _FakeTTS:
    name = "fake"
    sample_rate = 16000

    def __init__(self):
        self.texts = []

    def is_ready(self):
        return True

    def synthesize(self, text):
        self.texts.append(text)
        return np.zeros(1600, dtype=np.float32)


class _FakeAudio:
    sample_rate = 16000

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        pass

    def stop_playback(self):
        pass


def test_voice_reuses_thread_for_followup_without_clearing_history():
    seen = []

    async def chat(user_id, text, thread_id=None):
        return {"reply": "Entendido, señor.", "provider": "fake"}

    async def stream(user_id, text, thread_id=None):
        seen.append((user_id, text, thread_id))
        yield {"type": "fragment", "text": "Entendido, señor."}
        yield {
            "type": "done",
            "reply": "Entendido, señor.",
            "provider": "fake",
            "stats": {},
        }

    class _HistoryGuard:
        cleared = 0

        def clear_conversation_history(self, *args, **kwargs):
            self.cleared += 1

    guard = _HistoryGuard()
    manager = VoiceManager(
        audio=_FakeAudio(),
        stt=_FakeSTT(),
        tts=_FakeTTS(),
        chat_fn=chat,
        chat_stream_fn=stream,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1),
    )
    manager._conversation_manager = guard
    manager.state.set(VoiceState.LISTENING)

    manager._cycle_begin()
    manager._run_query("Explíqueme qué es una estrella.")
    manager._cycle_begin()
    manager._run_query("¿Y por qué brilla?")

    assert len(seen) == 2
    assert seen[0][2] is not None
    assert seen[0][2] == seen[1][2]
    assert guard.cleared == 0


def test_voice_partial_stream_error_is_explained_and_not_marked_successful():
    spoken = _FakeTTS()

    async def chat(user_id, text, thread_id=None):
        return {"reply": "no usado", "provider": "fake"}

    async def stream(user_id, text, thread_id=None):
        yield {"type": "fragment", "text": "Estoy revisando."}
        yield {"type": "error", "error": "Gemini interrumpió la conexión"}

    manager = VoiceManager(
        audio=_FakeAudio(), stt=_FakeSTT(), tts=spoken, chat_fn=chat,
        chat_stream_fn=stream,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1),
    )
    manager.state.set(VoiceState.LISTENING)
    manager._cycle_begin()
    manager._run_query("Una consulta de prueba")

    assert any("se interrumpió" in t for t in spoken.texts)
    assert manager._last_error and "Gemini" in manager._last_error
    assert any(
        e["event"] == "brain_failed" for e in manager._cycle_log
    )
    assert manager.state.state == VoiceState.LISTENING


def test_voice_thread_isolated_on_user_change():
    manager = VoiceManager.__new__(VoiceManager)
    manager.config = SimpleNamespace(user_id="alice")
    manager._current_voice_thread_id = None
    manager._voice_thread_user_id = None

    first = manager._get_voice_thread_id()
    assert manager._get_voice_thread_id() == first
    manager.config.user_id = "bob"
    second = manager._get_voice_thread_id()
    assert second != first
    assert manager._get_voice_thread_id() == second


class _FakeGeminiModels:
    def __init__(self):
        self.calls = []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text="Correcto, señor.", usage_metadata=None)

    async def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)

        async def chunks():
            yield SimpleNamespace(text="Correcto, ", usage_metadata=None)
            yield SimpleNamespace(text="señor.", usage_metadata=None)

        return chunks()


def test_gemini_system_instructions_are_not_a_user_message():
    models = _FakeGeminiModels()
    provider = GeminiProvider(model="gemini-test")
    provider._client = SimpleNamespace(aio=SimpleNamespace(models=models))
    history = [
        {"role": "user", "content": "Hola"},
        {"role": "assistant", "content": "Buenas tardes, señor."},
        {"role": "user", "content": "¿Y por qué?"},
    ]

    async def run():
        full = await provider.generate(history, system="Usted es JARVIS.")
        tokens = [
            part
            async for part in provider.generate_stream(
                history, system="Usted es JARVIS."
            )
        ]
        return full, tokens

    full, tokens = asyncio.run(run())
    assert full == "Correcto, señor."
    assert "".join(tokens) == "Correcto, señor."

    assert len(models.calls) == 2
    for call in models.calls:
        assert call["config"].system_instruction == "Usted es JARVIS."
        assert [m.role for m in call["contents"]] == ["user", "model", "user"]
        assert [m.parts[0].text for m in call["contents"]] == [
            "Hola",
            "Buenas tardes, señor.",
            "¿Y por qué?",
        ]
