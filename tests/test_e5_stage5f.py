"""Tests E5 Etapa 5F: conversación progresiva y respuesta anticipada."""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from backend.brain.segmenter import semantic_fragments, semantic_fragments_sync
from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState
from backend.voice.wake.ack import PROGRESS_PHRASES


# ----------------------------------------------------------------------
# Segmentador: primer fragmento más rápido, sin cortes inseguros
# ----------------------------------------------------------------------

def _sync_frags(text: str, **kw) -> list[str]:
    return list(semantic_fragments_sync(iter([text]), **kw))


def test_first_fragment_emits_at_strong_boundary_short():
    # «Hola, soy JARVIS.» = 15 chars + punto -> antes exigía 40
    text = "Hola, soy JARVIS. El resto de la respuesta llega después."
    frags = _sync_frags(text)
    assert frags[0].startswith("Hola")
    assert frags[0].rstrip().endswith(".")


def test_first_fragment_never_cuts_mid_word_or_number():
    # Termina en dígito -> no debe emitir aunque haya puntuación antes
    text = "La versión es la 3. Esto es una prueba larga de segmento."
    frags = _sync_frags(text)
    # Ningún fragmento debe terminar en dígito suelto ni palabra partida
    for f in frags:
        assert not f.rstrip()[-1].isdigit()


def test_first_fragment_clause_boundary_relaxed():
    # Cláusula con coma a los ~35 chars (antes exigía 60)
    text = "Bien, déjame explicarte cómo funciona esto por dentro, con detalle."
    frags = _sync_frags(text)
    assert len(frags) >= 1


def test_subsequent_fragments_keep_normal_thresholds():
    # Tras el primero, una cláusula corta NO debe emitir fragmento
    text = "Hola. Sí, claro que sí. Y una tercera frase aquí para probar."
    frags = _sync_frags(text)
    # «Sí, claro que sí.» tiene 17 chars: no debe ser fragmento propio
    # (umbral normal 40 para frontera fuerte... en realidad 17<40 -> se
    # agrupa con la siguiente o queda en tail)
    assert not any(f.strip() == "Sí, claro que sí." for f in frags)


def test_async_segmenter_matches_sync():
    async def _run():
        text = "Hola, soy JARVIS. Esto es una prueba de streaming progresivo."
        async def gen():
            for tok in [text[i:i+7] for i in range(0, len(text), 7)]:
                yield tok
        return [f async for f in semantic_fragments(gen())]
    frags = asyncio.run(_run())
    assert frags and frags[0].startswith("Hola")


# ----------------------------------------------------------------------
# Fakes para VoiceManager
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def transcribe(self, s, sample_rate=16000): return ""
    def is_ready(self): return True
    def status(self): return {}

class FakeTTS:
    name = "fake-tts"; sample_rate = 16000
    def __init__(self): self.calls = []
    def synthesize(self, text):
        self.calls.append(text)
        return np.zeros(1600, dtype=np.float32)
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


def _manager(tmp_path, *, progress_delay_ms=60.0, progress_enabled=True):
    audio = FakeAudio(); stt = FakeSTT(); tts = FakeTTS()
    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="jarvis", tts_enabled=True,
        conversation_mode=False, echo_tail_ms=10,
        progress_enabled=progress_enabled,
        progress_delay_ms=progress_delay_ms,
    )
    async def chat_fn(u, t): return {"reply": "x", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, tts


def _stream_events(events, delay_before_first=0.0):
    async def _gen():
        if delay_before_first:
            await asyncio.sleep(delay_before_first)
        for ev in events:
            yield ev
    return _gen()


# ----------------------------------------------------------------------
# Progreso: se reproduce solo si el LLM tarda sin primer fragmento
# ----------------------------------------------------------------------

def test_progress_plays_when_llm_slow(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=60.0)
    # Precargar progreso para no sintetizar en el test
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    events = [
        {"type": "fragment", "text": "Hola, respuesta real."},
        {"type": "done", "reply": "Hola, respuesta real.", "provider": "fake",
         "stats": {}},
    ]
    vm._chat_stream_fn = lambda u, t: _stream_events(events, delay_before_first=0.3)
    vm._run_query_stream("hola")
    # El primer audio reproducido debe ser la frase de progreso
    assert audio.played, "no se reprodujo nada"
    assert vm.metrics["progress_played"] == 1
    assert any("progress_played" == e["event"] for e in vm._cycle_log)


def test_no_progress_when_llm_fast(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=500.0)
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    events = [
        {"type": "fragment", "text": "Respuesta rápida."},
        {"type": "done", "reply": "Respuesta rápida.", "provider": "fake",
         "stats": {}},
    ]
    vm._chat_stream_fn = lambda u, t: _stream_events(events, delay_before_first=0.0)
    vm._run_query_stream("hola")
    assert vm.metrics["progress_played"] == 0
    assert audio.played  # la respuesta real sí sonó


def test_progress_fires_when_fragment_exists_but_audio_slow(tmp_path):
    """Caso real 5F: el LLM emite el fragmento rápido pero la síntesis
    TTS tarda (Fish 3-10 s) -> el progreso debe sonar igualmente."""
    import time as _t
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=50.0)
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    # TTS lento: cada síntesis tarda 0.4 s
    orig = tts.synthesize
    def slow(text):
        _t.sleep(0.4)
        return orig(text)
    tts.synthesize = slow
    events = [
        {"type": "fragment", "text": "Respuesta que tarda en sonar."},
        {"type": "done", "reply": "Respuesta que tarda en sonar.",
         "provider": "fake", "stats": {}},
    ]
    vm._chat_stream_fn = lambda u, t: _stream_events(events, delay_before_first=0.0)
    vm._run_query_stream("hola")
    assert vm.metrics["progress_played"] == 1
    assert audio.played  # progreso + respuesta real


def test_progress_disabled(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_enabled=False)
    events = [
        {"type": "fragment", "text": "Tarda pero llega."},
        {"type": "done", "reply": "Tarda pero llega.", "provider": "fake",
         "stats": {}},
    ]
    vm._chat_stream_fn = lambda u, t: _stream_events(events, delay_before_first=0.3)
    vm._run_query_stream("hola")
    assert vm.metrics["progress_played"] == 0


def test_progress_rotates_phrases(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    idxs = []
    for _ in range(3):
        vm._play_progress()
        idxs.append(vm._progress_last)
    assert len(set(idxs)) == 3
    assert vm.metrics["progress_played"] == 3


def test_progress_sets_echo_window(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    vm._progress_cache[0] = (np.zeros(16000, dtype=np.float32), 16000)  # 1 s
    vm._progress_idx = 0
    vm._progress_last = -1
    before = time.monotonic()
    vm._play_progress()
    assert vm._echo_until > before


def test_progress_cold_cache_synthesizes(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    vm._play_progress()
    assert len(tts.calls) == 1
    assert vm.metrics["progress_played"] == 1


# ----------------------------------------------------------------------
# E5 5F.1: personalidad y selección contextual
# ----------------------------------------------------------------------

def test_classify_progress_categories():
    from backend.voice.wake.ack import classify_progress_category
    assert classify_progress_category("¿Qué error da este código python?") == "technical"
    assert classify_progress_category("Analiza las ventajas y desventajas") == "complex"
    assert classify_progress_category("Recuérdame que tengo una reunión") == "task"
    assert classify_progress_category("Hola, ¿cómo estás?") == "casual"
    assert classify_progress_category("¿Qué hora es?") == "general"


def test_progress_selection_respects_category(tmp_path):
    from backend.voice.wake.ack import PROGRESS_CATEGORIES, PROGRESS_PHRASES
    vm, audio, tts = _manager(tmp_path)
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    vm._play_progress("technical")
    assert vm._progress_last in PROGRESS_CATEGORIES["technical"]


def test_progress_no_repeat_consecutive(tmp_path):
    from backend.voice.wake.ack import PROGRESS_PHRASES
    vm, audio, tts = _manager(tmp_path)
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(1600, dtype=np.float32), 16000)
    idxs = []
    for _ in range(4):
        vm._play_progress("general")
        idxs.append(vm._progress_last)
    assert len(set(idxs)) == 4  # nunca repite la anterior


def test_progress_cache_invalidates_on_phrase_change(tmp_path):
    """Descarta textos antiguos y precalienta solo el bloque inicial configurado."""
    from backend.voice.wake.ack import (
        PROGRESS_PHRASES,
        PROGRESS_WARMUP_COUNT,
        save_ack_cache,
    )
    cache_dir = tmp_path / "wake_progress"
    vm, audio, tts = _manager(tmp_path)
    # Mismo proveedor/voz: la invalidación debe depender del texto de la frase,
    # no de una diferencia artificial en la clave de voz.
    old_phrases = ("Un momento, por favor.", "Dame un segundo.")
    save_ack_cache(
        cache_dir,
        {i: (np.zeros(100, dtype=np.float32), 44100) for i in range(len(old_phrases))},
        voice_key=vm._compute_ack_voice_key(),
        phrases=old_phrases,
    )
    vm._progress_cache_dir = cache_dir
    vm._warmup_progress()

    expected = min(len(PROGRESS_PHRASES), PROGRESS_WARMUP_COUNT)
    assert len(vm._progress_cache) == expected
    assert set(vm._progress_cache) == set(range(expected))
    assert len(tts.calls) == expected
    assert all(phrase not in tts.calls for phrase in old_phrases)


# ----------------------------------------------------------------------
# Regresión: orden FIFO y gap_ms en eventos
# ----------------------------------------------------------------------

def test_fifo_order_preserved(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=0.0)
    events = [
        {"type": "fragment", "text": "Primero."},
        {"type": "fragment", "text": "Segundo."},
        {"type": "fragment", "text": "Tercero."},
        {"type": "done", "reply": "Primero. Segundo. Tercero.",
         "provider": "fake", "stats": {}},
    ]
    vm._chat_stream_fn = lambda u, t: _stream_events(events)
    vm._run_query_stream("hola")
    # FakeTTS devuelve audio idéntico; verificar que se reprodujeron
    # 3 chunks en orden (el orden lo garantiza synth_q FIFO)
    assert len(audio.played) >= 3
    played_events = [e for e in vm._cycle_log if e["event"] == "tts_chunk_played"]
    assert [e["idx"] for e in played_events] == [1, 2, 3]
    assert all("gap_ms" in e for e in played_events)
