"""Pruebas de regresión para latencia, continuidad e interrupción de voz."""

from __future__ import annotations

import asyncio
import json
import time

import numpy as np

from backend.brain.segmenter import semantic_fragments, semantic_fragments_sync
from backend.voice.full_duplex import InterruptionConfig, InterruptionController
from backend.voice.manager import VoiceConfig, VoiceManager, _concat_audio_parts
from backend.voice.phrase_cache import PhraseCache
from backend.voice.stt.vocabulary import build_command_prompt


def test_default_full_duplex_interrupts_low_gain_human_voice():
    """El umbral raw debe admitir la voz normal de un mic de bajo nivel."""
    cfg = InterruptionConfig()
    assert cfg.clean_rms_threshold <= 0.003

    controller = InterruptionController(cfg)
    start = 100.0
    fired = False
    for index in range(10):
        fired = controller.process_block(
            now=start + index * 0.032,
            near_rms=0.012,
            clean_rms=0.003,
            speech_prob=0.9,
            far_rms=0.004,
            playing=True,
            generation=7,
            block_ms=32.0,
        ) or fired
        if fired:
            break

    assert fired, "la voz humana sostenida debe interrumpir SPEAKING"
    assert controller.stats["interrupts"] == 1


async def _token_source(text: str):
    # Simula deltas pequeños del proveedor, no una frase completa de golpe.
    for index in range(0, len(text), 5):
        yield text[index:index + 5]


def test_semantic_segmenter_emits_first_chunk_before_long_sentence_finishes():
    text = " ".join(["palabra"] * 40)

    async def run():
        return [
            part async for part in semantic_fragments(_token_source(text))
        ]

    parts = asyncio.run(run())
    assert len(parts) > 1
    assert len(parts[0]) <= 72
    assert " ".join(parts) == text


def test_sync_segmenter_uses_same_early_first_chunk_limit():
    text = " ".join(["palabra"] * 40)
    parts = list(semantic_fragments_sync([text]))
    assert len(parts) > 1
    assert len(parts[0]) <= 72
    assert " ".join(parts) == text


def test_tts_batch_concatenation_never_drops_short_chunks():
    parts = [
        np.array([0.1, 0.2], dtype=np.float32),
        np.array([0.3], dtype=np.float32),
        np.array([0.4, 0.5], dtype=np.float32),
    ]
    result = _concat_audio_parts(parts)
    np.testing.assert_array_equal(
        result,
        np.array([0.1, 0.2, 0.3, 0.4, 0.5], dtype=np.float32),
    )


def test_phrase_cache_restores_actual_sample_rate(tmp_path):
    phrase = "Aquí estoy, señor."
    audio = np.linspace(-0.5, 0.5, 240, dtype=np.float32)

    first = PhraseCache(cache_dir=tmp_path)
    first.cache_phrase(phrase, audio, 24000)

    reloaded = PhraseCache(cache_dir=tmp_path)
    cached = reloaded.get_cached_audio(phrase)

    assert cached is not None
    restored_audio, sample_rate = cached
    assert sample_rate == 24000
    np.testing.assert_array_equal(restored_audio, audio)


class _FakeAudio:
    block_size = 512

    def __init__(self):
        self.reference_listener = None

    def set_reference_listener(self, listener):
        self.reference_listener = listener


class _FakeSTT:
    name = "fake-stt"


class _FakeTTS:
    sample_rate = 16000
    name = "fake-tts"


class _FakeFullDuplexEngine:
    def __init__(self, config, *, on_interruption=None, on_block=None):
        self.config = config
        self.on_interruption = on_interruption
        self.on_block = on_block

    def push_far(self, samples, timestamp):
        return None


def test_persisted_full_duplex_setting_rebuilds_engine_before_capture(
    tmp_path, monkeypatch
):
    import backend.voice.manager as voice_manager_module

    monkeypatch.setattr(
        voice_manager_module, "FullDuplexEngine", _FakeFullDuplexEngine
    )
    audio = _FakeAudio()

    async def chat_fn(user_id, text):
        return {"reply": "ok", "provider": "fake"}

    config_path = tmp_path / "voice_config.json"
    manager = VoiceManager(
        audio=audio,
        stt=_FakeSTT(),
        tts=_FakeTTS(),
        chat_fn=chat_fn,
        config=VoiceConfig(full_duplex_engine=False),
        config_path=config_path,
    )
    assert manager._fd_engine is None

    config_path.write_text(
        json.dumps({
            "full_duplex_engine": True,
            "progress_delay_ms": 8000,
        }),
        encoding="utf-8",
    )
    manager.load_persisted_config()

    assert manager.config.full_duplex_engine is True
    assert manager.config.progress_delay_ms == 1200.0
    assert isinstance(manager._fd_engine, _FakeFullDuplexEngine)
    assert audio.reference_listener == manager._fd_engine.push_far
    assert manager._aec is None


def test_barge_in_callback_can_cancel_full_duplex_without_deadlock(monkeypatch):
    """La cancelación se invoca desde el callback ejecutado bajo el lock del motor."""
    import threading
    import backend.voice.full_duplex as full_duplex_module

    class _FakeFar:
        def get_block(self, size, end_ts):
            return np.zeros(size, dtype=np.float32)

    class _FakeAEC3:
        def __init__(self, **kwargs):
            self.far = _FakeFar()
            self.speech_probability = 0.9
            self.error_count = 0

        def push_far(self, samples, timestamp):
            return None

        def process(self, near, **kwargs):
            return np.asarray(near, dtype=np.float32)

        def reset(self):
            return None

    monkeypatch.setattr(full_duplex_module, "AEC3Engine", _FakeAEC3)

    engine_holder = []
    interruptions = []

    def on_interruption(event):
        if event.kind == "interrupt":
            interruptions.append(event)
            # Reproduce la misma llamada que hace VoiceManager.
            engine_holder[0].cancel()

    engine = full_duplex_module.FullDuplexEngine(
        full_duplex_module.FullDuplexConfig(sample_rate=16000),
        on_interruption=on_interruption,
    )
    engine_holder.append(engine)
    generation = engine.begin_speaking()

    def process_speech():
        block = np.full(512, 0.01, dtype=np.float32)
        for index in range(10):
            engine.process_block(
                block,
                now=100.0 + index * 0.032,
                block_end_ts=100.0 + (index + 1) * 0.032,
                playing=True,
            )
            if not engine._speaking:
                return

    worker = threading.Thread(target=process_speech, daemon=True)
    worker.start()
    worker.join(timeout=2.0)

    assert not worker.is_alive(), "el callback de interrupción quedó bloqueado"
    assert interruptions, "el controlador no confirmó la voz humana"
    assert engine._speaking is False
    assert not engine.generations.is_current(generation)


def test_command_vocabulary_prompt_is_scoped_and_deduplicated():
    prompt = build_command_prompt(
        "Transcripción en español.",
        extra_terms=("JARVIS", "Mi Proyecto"),
    )
    assert prompt.startswith("Transcripción en español.")
    assert "Fish Audio" in prompt
    assert "WebRTC" in prompt
    assert "Mi Proyecto" in prompt
    assert prompt.count("JARVIS") == 1


def test_command_vocabulary_does_not_replace_wake_word_prompt():
    from backend.voice.stt.whisper import FasterWhisperSTT

    stt = FasterWhisperSTT(model_size="small")
    assert stt.initial_prompt == (
        "Transcripción en español. El asistente se llama JARVIS."
    )


def test_audio_play_polls_cancel_check_while_stream_is_active(monkeypatch):
    import threading
    from types import SimpleNamespace
    import backend.voice.audio as audio_module

    created = []

    class _FakeOutputStream:
        def __init__(self, **kwargs):
            self.active = False
            self.stopped = False
            self.closed = False
            created.append(self)

        def start(self):
            self.active = True

        def stop(self):
            self.stopped = True
            self.active = False

        def close(self):
            self.closed = True
            self.active = False

    monkeypatch.setattr(
        audio_module, "sd", SimpleNamespace(OutputStream=_FakeOutputStream)
    )
    audio = audio_module.AudioManager.__new__(audio_module.AudioManager)
    audio.sample_rate = 16000
    audio.output_device = None
    audio._play_lock = threading.Lock()
    audio._device_lock = threading.Lock()
    audio._play_abort = threading.Event()
    audio._play_stream = None
    audio._device_samplerate = lambda device: 16000

    cancel_calls = []

    def cancel_check():
        cancel_calls.append(True)
        # Primera llamada: preflight antes de abrir el stream.
        # Segunda llamada: interrupción durante la reproducción.
        return len(cancel_calls) >= 2

    audio.play(
        np.ones(16000, dtype=np.float32),
        sample_rate=16000,
        cancel_check=cancel_check,
    )

    assert cancel_calls, "cancel_check debe consultarse durante playback"
    assert created and created[0].stopped and created[0].closed


def test_lower_rms_threshold_still_rejects_low_speech_probability_echo():
    controller = InterruptionController()
    start = 200.0
    fired = False
    for index in range(20):
        fired = controller.process_block(
            now=start + index * 0.032,
            near_rms=0.02,
            clean_rms=0.01,
            speech_prob=0.2,
            far_rms=0.05,
            playing=True,
            generation=8,
            block_ms=32.0,
        ) or fired
    assert not fired
    assert controller.stats["interrupts"] == 0
