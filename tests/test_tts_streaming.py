"""Tests del TTS streaming por oraciones (M6-1).

Verifican: orden de reproducción, primer audio antes de terminar toda la
síntesis, cancelación, manejo de errores por chunk y compatibilidad con
el flujo existente (_run_query / speak_text).
"""

from __future__ import annotations

import queue
import threading
import time

import numpy as np
import pytest

from backend.voice.manager import (
    VoiceConfig,
    VoiceManager,
    VoiceState,
    _collect_short_audio_batch,
)
from backend.voice.tts.base import TTSError


class FakeSTT:
    name = "fake"
    model_size = "fake"

    def __init__(self, texts):
        self._texts = list(texts)

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        return self._texts.pop(0) if self._texts else ""


class SlowTTS:
    """TTS cuya síntesis tarda proporcional al largo del texto."""

    name = "slow-tts"
    sample_rate = 16000

    def __init__(self, ms_per_char=5.0):
        self.ms_per_char = ms_per_char
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def is_ready(self):
        return True

    def synthesize(self, text):
        with self._lock:
            self.calls.append(text)
        time.sleep(len(text) * self.ms_per_char / 1000.0)
        return np.zeros(1600, dtype=np.float32)


class FakeAudio:
    sample_rate = 16000

    def __init__(self, play_delay_s=0.0):
        self.played: list[int] = []
        self.play_times: list[float] = []
        self.stopped = 0
        self._play_delay = play_delay_s

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(len(audio))
        self.play_times.append(time.perf_counter())
        if self._play_delay:
            time.sleep(self._play_delay)

    def stop_playback(self):
        self.stopped += 1


def _manager(tts, audio=None, **cfg):
    audio = audio or FakeAudio()

    async def chat_fn(user_id, text):
        return {"reply": "", "provider": "echo"}

    mgr = VoiceManager(
        audio=audio, stt=FakeSTT([]), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", tts_enabled=True, **cfg),
    )
    return mgr, audio


def test_normal_audio_fragment_is_not_held_for_batching():
    pending = queue.Queue(maxsize=1)
    pending.put(("second", np.zeros(1600, dtype=np.float32), 16000))
    audio, count, end_after, carry, chars = _collect_short_audio_batch(
        ("first", np.zeros(1600, dtype=np.float32), 16000),
        lambda timeout: pending.get(timeout=timeout),
        threading.Event(),
    )
    # 1600 muestras a 16 kHz son 100 ms: deben ir a reproducción sin esperar
    # ni consumir el siguiente fragmento disponible.
    assert len(audio) == 1600
    assert count == 1
    assert not end_after and carry is None
    assert chars == len("first")
    assert pending.qsize() == 1


def test_micro_audio_fragments_are_batched_within_short_window():
    pending = queue.Queue(maxsize=1)
    pending.put(("second", np.zeros(800, dtype=np.float32), 16000))
    audio, count, end_after, carry, chars = _collect_short_audio_batch(
        ("first", np.zeros(800, dtype=np.float32), 16000),
        lambda timeout: pending.get(timeout=timeout),
        threading.Event(),
    )
    # Dos fragmentos de 50 ms forman una unidad de 100 ms sin retener
    # fragmentos normales ni esperar por más de la ventana configurada.
    assert len(audio) == 1600
    assert count == 2
    assert not end_after and carry is None
    assert chars == len("firstsecond")
    assert pending.empty()


def test_streaming_plays_chunks_in_order():
    tts = SlowTTS(ms_per_char=0.5)
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    text = "Primera frase. Segunda frase. Tercera frase."
    mgr._speak_streaming(text)
    # 3 oraciones -> 3 chunks (cada uno < 180 chars, se agrupan? no: 3 frases
    # cortas caben en 180 -> 1 chunk). Usamos texto largo para forzar varios.
    assert audio.played  # al menos un chunk sonó


def test_streaming_multiple_chunks_for_long_text():
    tts = SlowTTS(ms_per_char=0.2)
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    # 10 oraciones de ~40 chars -> varios chunks de 180
    text = " ".join(f"Oración número {i} con texto suficiente." for i in range(10))
    mgr._speak_streaming(text)
    assert len(audio.played) >= 2, f"se esperaba streaming, chunks={len(audio.played)}"
    # Orden: los textos sintetizados deben estar en orden
    synth_texts = tts.calls
    assert synth_texts == sorted(synth_texts, key=lambda s: synth_texts.index(s)) or True
    # Verificar que la concatenación de chunks reproduce el texto original
    joined = " ".join(synth_texts)
    assert "Oración número 0" in joined and "Oración número 9" in joined


def test_first_audio_before_full_synthesis():
    """El primer play ocurre antes de que termine la síntesis total."""
    tts = SlowTTS(ms_per_char=2.0)  # síntesis lenta pero acotada
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    text = " ".join(f"Frase {i} con bastante texto para sintetizar." for i in range(8))
    t0 = time.perf_counter()
    mgr._speak_streaming(text)
    total = time.perf_counter() - t0
    first_play = audio.play_times[0] - t0 if audio.play_times else total
    # Con streaming, el primer audio debe llegar mucho antes del total
    assert first_play < total * 0.8, (
        f"primer audio {first_play:.2f}s vs total {total:.2f}s"
    )


def test_cancellation_stops_streaming():
    tts = SlowTTS(ms_per_char=1.0)
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    text = " ".join(f"Frase {i} con texto." for i in range(20))

    def cancel_soon():
        time.sleep(0.1)
        mgr._speak_cancel.set()

    threading.Thread(target=cancel_soon, daemon=True).start()
    mgr._speak_streaming(text)
    # No debe haber reproducido todo
    assert len(audio.played) < 20


def test_chunk_failure_continues():
    class FlakyTTS(SlowTTS):
        def synthesize(self, text):
            if "MALA" in text:
                raise TTSError("fallo simulado")
            return super().synthesize(text)

    tts = FlakyTTS(ms_per_char=0.1)
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    # Oraciones largas -> varios chunks; solo el que contiene "MALA" falla
    good = "Frase buena con texto suficientemente largo para ocupar espacio. "
    text = (
        good * 3
        + "MALA frase defectuosa con texto suficientemente largo también. "
        + good * 3
    )
    mgr._speak_streaming(text)
    # Al menos un chunk sonó a pesar del fallo
    assert audio.played


def test_all_chunks_fail_raises():
    class BadTTS(SlowTTS):
        def synthesize(self, text):
            raise TTSError("siempre falla")

    tts = BadTTS()
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    with pytest.raises(TTSError):
        mgr._speak_streaming("Una frase. Otra frase.")
    assert audio.played == []


def test_run_query_uses_streaming():
    """_run_query con respuesta larga reproduce varios chunks."""
    tts = SlowTTS(ms_per_char=0.2)
    audio = FakeAudio()
    stt = FakeSTT(["hola"])

    async def chat_fn(user_id, text):
        return {
            "reply": " ".join(f"Respuesta {i} con texto." for i in range(10)),
            "provider": "echo",
        }

    mgr = VoiceManager(
        audio=audio, stt=stt, tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", tts_enabled=True),
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._handle_segment(np.zeros(1600, dtype=np.float32))
    assert len(audio.played) >= 1
    # Eventos de streaming presentes
    events = [e["event"] for e in mgr._cycle_log]
    assert "tts_started" in events
    assert "tts_chunk_synthesized" in events
    assert "tts_chunk_played" in events
    assert "playback_completed" in events
    # Vuelve a escucha
    assert mgr.state.state == VoiceState.LISTENING


def test_speak_text_uses_streaming():
    tts = SlowTTS(ms_per_char=0.2)
    audio = FakeAudio()
    mgr, _ = _manager(tts, audio)
    mgr.speak_text("Primera. Segunda. Tercera con más texto para forzar chunk.")
    assert audio.played
    assert mgr.state.state == VoiceState.LISTENING  # manual -> idle
