"""Tests E5 Etapa 5E: respuesta inmediata a la palabra de activación."""

from __future__ import annotations

import time

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.state import VoiceState
from backend.voice.wake.ack import (
    ACK_PHRASES,
    load_ack_cache,
    save_ack_cache,
    voice_key_for,
)


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake-stt"
    model_size = "fake"
    last_transcribe_ms = 1.0

    def __init__(self, transcripts: list[str] | None = None):
        self._queue = list(transcripts or [])
        self.calls = 0

    def transcribe(self, segment, sample_rate: int = 16000) -> str:
        self.calls += 1
        if self._queue:
            return self._queue.pop(0)
        return ""

    def is_ready(self) -> bool:
        return True

    def status(self) -> dict:
        return {"engine": self.name, "model": self.model_size, "ready": True}


class FakeTTS:
    name = "fake-tts"
    sample_rate = 16000

    def __init__(self):
        self.calls: list[str] = []

    def synthesize(self, text: str) -> np.ndarray:
        self.calls.append(text)
        return np.zeros(1600, dtype=np.float32)  # 0.1 s

    def is_ready(self) -> bool:
        return True


class FakeAudio:
    def __init__(self):
        self.played: list[tuple[np.ndarray, int]] = []
        self.callback = None

    def start_capture(self, callback) -> None:
        self.callback = callback

    def stop_capture(self) -> None:
        self.callback = None

    def stop_playback(self) -> None:
        pass

    def set_devices(self, **kw) -> None:
        pass

    def restart_capture(self) -> None:
        pass

    def play(self, audio: np.ndarray, *, sample_rate: int | None = None, cancel_check=None) -> None:
        self.played.append((audio, sample_rate or 16000))


def _manager(tmp_path, transcripts=None, *, tts_enabled=False):
    audio = FakeAudio()
    stt = FakeSTT(transcripts)
    tts = FakeTTS()
    cfg = VoiceConfig(wake_mode="whisper", wake_word="jarvis",
                      tts_enabled=tts_enabled, conversation_mode=False)
    chats: list[tuple[str, str]] = []

    async def chat_fn(user_id: str, text: str):
        chats.append((user_id, text))
        return {"reply": "respuesta", "provider": "fake"}

    vm = VoiceManager(
        audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg,
    )
    vm._ack_cache_dir = tmp_path / "wake_ack"
    return vm, audio, stt, tts, chats


def _segment() -> np.ndarray:
    # 1 s @16 kHz: la guardia anti-activación espontánea de STANDBY
    # exige >=500 ms (un "JARVIS" humano dura ~0.5-1 s).
    return np.zeros(16000, dtype=np.float32)


# ----------------------------------------------------------------------
# Detección y comportamiento
# ----------------------------------------------------------------------

def test_bare_wake_word_plays_ack_and_listens(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path, ["Jarvis"])
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_segment())
    assert audio.played, "el ack debe reproducirse"
    assert vm.state.state == VoiceState.LISTENING
    assert chats == []  # no se inició turno conversacional
    assert vm.metrics["wake_ack_played"] == 1
    assert vm.metrics["wake_detections"] == 1


def test_wake_with_query_runs_query_no_ack(tmp_path):
    vm, audio, stt, tts, chats = _manager(
        tmp_path, ["Jarvis, qué hora es"], tts_enabled=False
    )
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_segment())
    assert chats == [("default", "qué hora es")]
    assert audio.played == []  # sin ack: la consulta va directo al cerebro


def test_ack_rotates_phrases(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    # Precargar caché para no sintetizar en cada llamada
    for i in range(len(ACK_PHRASES)):
        vm._ack_cache[i] = (np.zeros(160, dtype=np.float32), 16000)
    played_idx = []
    for _ in range(4):
        vm._play_wake_ack()
        played_idx.append(vm._ack_last)
    assert len(set(played_idx)) == 4  # sin repetir consecutivas
    assert vm.metrics["wake_ack_played"] == 4


def test_ack_uses_cache_no_resynthesis(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    for i in range(len(ACK_PHRASES)):
        vm._ack_cache[i] = (np.zeros(160, dtype=np.float32), 16000)
    vm._play_wake_ack()
    vm._play_wake_ack()
    assert tts.calls == []  # caché caliente: cero síntesis


def test_ack_cold_cache_synthesizes_once_per_phrase(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    vm._play_wake_ack()
    assert len(tts.calls) == 1
    assert len(vm._ack_cache) == 1
    vm._play_wake_ack()  # otra frase (rotación): sintetiza la suya
    assert len(tts.calls) == 2
    assert len(vm._ack_cache) == 2


def test_ack_sets_echo_window(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    for i in range(len(ACK_PHRASES)):
        vm._ack_cache[i] = (np.zeros(16000, dtype=np.float32), 16000)  # 1 s
    vm._play_wake_ack()
    assert vm._echo_until > time.monotonic() - 1  # ventana anti-eco activa


def test_ack_latency_measured(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    for i in range(len(ACK_PHRASES)):
        vm._ack_cache[i] = (np.zeros(160, dtype=np.float32), 16000)
    vm._play_wake_ack()
    assert "ack_detect_to_play" in vm.last_stage_ms
    assert "ack_play" in vm.last_stage_ms
    assert vm.last_stage_ms["ack_detect_to_play"] < 300  # objetivo <300 ms


def test_no_duplicate_turn_on_bare_wake(tmp_path):
    """La activación sola no genera consulta ni turno extra."""
    vm, audio, stt, tts, chats = _manager(tmp_path, ["Jarvis"])
    vm.state.set(VoiceState.STANDBY)
    vm._handle_segment(_segment())
    assert len(chats) == 0
    assert vm._segment_queue.empty()


# ----------------------------------------------------------------------
# Caché en disco (offline)
# ----------------------------------------------------------------------

def test_ack_cache_disk_roundtrip(tmp_path):
    cache_dir = tmp_path / "wake_ack"
    entries = {0: (np.ones(100, dtype=np.float32), 16000)}
    save_ack_cache(cache_dir, entries, voice_key="fish|voice|engine")
    loaded, meta = load_ack_cache(cache_dir)
    assert meta["voice_key"] == "fish|voice|engine"
    assert 0 in loaded
    assert loaded[0][1] == 16000


def test_warmup_loads_disk_cache_without_synth(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    cache_dir = tmp_path / "wake_ack"
    key = vm._compute_ack_voice_key()
    entries = {i: (np.zeros(160, dtype=np.float32), 16000)
               for i in range(len(ACK_PHRASES))}
    save_ack_cache(cache_dir, entries, voice_key=key)
    vm._warmup_ack()
    assert len(vm._ack_cache) == len(ACK_PHRASES)
    assert tts.calls == []  # todo vino de disco (offline OK)


def test_warmup_regenerates_on_voice_change(tmp_path):
    vm, audio, stt, tts, chats = _manager(tmp_path)
    cache_dir = tmp_path / "wake_ack"
    save_ack_cache(
        cache_dir, {0: (np.zeros(160, dtype=np.float32), 16000)},
        voice_key="otra-voz|x|y",
    )
    vm._warmup_ack()
    assert len(tts.calls) == len(ACK_PHRASES)  # voz distinta -> regenerar


def test_voice_key_changes_with_provider():
    a = voice_key_for("fish", "v1", "fish-audio")
    b = voice_key_for("edge", "v1", "edge-tts")
    assert a != b


def test_wake_ack_separates_vad_at_actual_playback_end(tmp_path):
    from unittest.mock import Mock

    vm, audio, *_ = _manager(tmp_path)
    vm.state.set(VoiceState.PROCESSING)
    vm._vad = Mock()
    vm._vad.process.return_value = (None, None)
    block = np.zeros(512, dtype=np.float32)
    audio.play = lambda *args, **kwargs: vm._on_audio_block(block)
    vm._play_wake_ack()
    vm._vad.process.assert_not_called()
    assert vm._echo_until <= time.monotonic()
    vm.state.set(VoiceState.LISTENING)
    vm._on_audio_block(block)
    vm._on_audio_block(block)
    vm._vad.reset.assert_called_once()
    assert vm._vad.process.call_count == 2
