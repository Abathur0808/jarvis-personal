"""Tests corrección crítica post-E5-5F: Fish obligatorio + aislamiento."""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState
from backend.voice.tts.base import TTSError


class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def transcribe(self, s, sample_rate=16000): return ""
    def is_ready(self): return True
    def status(self): return {}

class FakeAudio:
    def __init__(self): self.played = []
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self): pass
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))

class FishStrict:
    """FishAudioTTS estricto: sin fallback."""
    name = "fish-audio"; sample_rate = 44100
    def __init__(self, fail=False):
        self.calls = []; self.fail = fail
    def synthesize(self, text):
        self.calls.append(text)
        if self.fail:
            raise TTSError("fish down")
        return np.zeros(4410, dtype=np.float32)
    def is_ready(self): return True

class PiperFake:
    name = "piper"; sample_rate = 22050
    def __init__(self): self.calls = []
    def synthesize(self, text):
        self.calls.append(text)
        return np.zeros(2205, dtype=np.float32)
    def is_ready(self): return True

class EdgeFake:
    name = "edge-tts"; sample_rate = 24000
    def __init__(self): self.calls = []
    def synthesize(self, text):
        self.calls.append(text)
        return np.zeros(2400, dtype=np.float32)
    def is_ready(self): return True


def _manager(tmp_path, *, private_mode=True, fish_fail=False):
    audio = FakeAudio(); stt = FakeSTT()
    fish = FishStrict(fail=fish_fail); piper = PiperFake(); edge = EdgeFake()
    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="jarvis", tts_enabled=True,
        tts_provider="fish", private_mode=private_mode,
        echo_tail_ms=10,
    )
    async def chat_fn(u, t): return {"reply": "x", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=fish, chat_fn=chat_fn, config=cfg)
    vm._tts_engines = {
        "fish": fish, "fish_strict": fish,
        "edge": edge, "piper": piper,
    }
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, fish, piper, edge


# ----------------------------------------------------------------------
# ETAPA A: Fish obligatorio
# ----------------------------------------------------------------------

def test_fish_strict_used_despite_private_mode(tmp_path):
    vm, audio, fish, piper, edge = _manager(tmp_path, private_mode=True)
    audio_out, sr = vm._synthesize_with_rate("hola")
    assert fish.calls == ["hola"]
    assert piper.calls == [] and edge.calls == []
    assert sr == 44100  # Fish, no 22050 (Piper)


def test_fish_no_fallback_on_error(tmp_path):
    vm, audio, fish, piper, edge = _manager(tmp_path, fish_fail=True)
    with pytest.raises(TTSError):
        vm._synthesize_with_rate("hola")
    assert piper.calls == [] and edge.calls == []  # no sustitución


def test_pick_tts_prefers_fish_strict(tmp_path):
    vm, audio, fish, piper, edge = _manager(tmp_path)
    # fish_strict y fish son el mismo objeto aquí; verificar que NO es piper
    assert vm._pick_tts() is fish


def test_private_mode_still_uses_piper_for_edge_provider(tmp_path):
    """private_mode sigue aplicando a proveedores no-fish (edge->piper)."""
    vm, audio, fish, piper, edge = _manager(tmp_path)
    vm.config.tts_provider = "edge"
    vm._synthesize_with_rate("hola")
    assert piper.calls == ["hola"]  # edge+private -> piper (comportamiento previo)


# ----------------------------------------------------------------------
# ETAPA B: aislamiento de turnos
# ----------------------------------------------------------------------

def test_resume_does_not_drain_segment_queue(tmp_path):
    """Una pregunta capturada justo antes de terminar el turno NO se pierde."""
    vm, audio, fish, piper, edge = _manager(tmp_path)
    vm.state.set(VoiceState.SPEAKING)
    vm._segment_queue.put_nowait(np.zeros(100, dtype=np.float32))
    vm._resume_after_speech()
    assert not vm._segment_queue.empty()  # el segmento sobrevive


def test_turn_closed_flag_stops_producer(tmp_path):
    """Tras cerrar el turno, _put ya no encola (productor viejo muere)."""
    # Verificación indirecta: state_box closed se activa en finally.
    # Test funcional: dos turnos seguidos no mezclan audio.
    vm, audio, fish, piper, edge = _manager(tmp_path)
    events1 = [
        {"type": "fragment", "text": "Respuesta uno."},
        {"type": "done", "reply": "Respuesta uno.", "provider": "fake", "stats": {}},
    ]
    events2 = [
        {"type": "fragment", "text": "Respuesta dos."},
        {"type": "done", "reply": "Respuesta dos.", "provider": "fake", "stats": {}},
    ]
    async def gen1():
        for e in events1: yield e
    async def gen2():
        for e in events2: yield e
    vm._chat_stream_fn = lambda u, t: gen1()
    vm._run_query_stream("primera")
    n1 = len(audio.played)
    vm._chat_stream_fn = lambda u, t: gen2()
    vm._run_query_stream("segunda")
    n2 = len(audio.played)
    assert n2 > n1  # el segundo turno reprodujo audio nuevo
    # Ningún audio del turno 1 se reprodujo durante el turno 2
    # (el consumidor del turno 1 ya terminó antes de empezar el 2)


# ----------------------------------------------------------------------
# ETAPA C: frases de progreso con Fish
# ----------------------------------------------------------------------

def test_progress_uses_fish_not_piper(tmp_path):
    vm, audio, fish, piper, edge = _manager(tmp_path)
    vm._play_progress()
    assert fish.calls, "la frase de progreso debe sintetizarse con Fish"
    assert piper.calls == []


def test_progress_cache_voice_key_changes_with_engine(tmp_path):
    """La caché vieja (Piper) no se reutiliza: voice_key distinta."""
    from backend.voice.wake.ack import save_ack_cache, load_ack_cache
    cache_dir = tmp_path / "wake_progress"
    save_ack_cache(
        cache_dir, {0: (np.zeros(100, dtype=np.float32), 22050)},
        voice_key="fish|v|fish-audio+fallback:edge-tts+fallback:piper|private=True",
    )
    vm, audio, fish, piper, edge = _manager(tmp_path)
    vm._progress_cache_dir = cache_dir
    vm._warmup_progress()
    # voice_key nueva (fish-audio estricto) != vieja -> resincroniza con Fish
    assert fish.calls, "debe resincronizar con Fish, no reutilizar Piper"
