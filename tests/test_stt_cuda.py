"""Tests E3: VAD adaptativo + resolución de dispositivo STT."""

from __future__ import annotations

import numpy as np
import pytest

from backend.voice.stt.whisper import FasterWhisperSTT, cuda_available
from backend.voice.vad.detector import VadConfig, VoiceActivityDetector

SR = 16000
BLOCK = 512  # 32 ms


def _tone(ms, amp=0.05, sr=SR):
    n = int(sr * ms / 1000)
    t = np.arange(n) / sr
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _silence(ms, sr=SR):
    return np.zeros(int(sr * ms / 1000), dtype=np.float32)


def _silence_chunks(total_ms, chunk_ms=100, sr=SR):
    """Silencio en bloques de chunk_ms (como llega del micrófono)."""
    n = int(total_ms / chunk_ms)
    return [_silence(chunk_ms, sr) for _ in range(n)]


def _feed(vad, blocks):
    events = []
    for b in blocks:
        ev, seg = vad.process(b)
        if ev:
            events.append((ev, seg))
    return events


# ----------------------------------------------------------------------
# VAD adaptativo
# ----------------------------------------------------------------------

def test_vad_short_speech_uses_full_silence():
    """Habla corta (<3s): requiere silence_ms completo (700ms config)."""
    cfg = VadConfig(silence_ms=700, silence_ms_long=600,
                    long_speech_ms=3000, threshold_start=0.01,
                    threshold_end=0.005)
    vad = VoiceActivityDetector(cfg)
    blocks = [_tone(500)] + _silence_chunks(650) + _silence_chunks(100)
    # 650ms de silencio < 700ms -> aún no corta
    events = _feed(vad, blocks[:-1])
    assert not any(e[0] == "speech_end" for e in events)
    # +100ms más -> 750ms >= 700 -> corta
    events += _feed(vad, blocks[-1:])
    assert any(e[0] == "speech_end" for e in events)


def test_vad_long_speech_uses_shorter_silence():
    """Habla larga (>3s): corta con silence_ms_long (600ms)."""
    cfg = VadConfig(silence_ms=900, silence_ms_long=600,
                    long_speech_ms=3000, threshold_start=0.01,
                    threshold_end=0.005)
    vad = VoiceActivityDetector(cfg)
    # 3.5s de voz (por encima de long_speech_ms=3000)
    blocks = [_tone(3500)] + [_silence(650)]
    events = _feed(vad, blocks)
    ends = [e for e in events if e[0] == "speech_end"]
    assert ends, "habla larga debería cortar con 600ms de silencio"


def test_vad_pause_not_cut_short_speech():
    """Pausa natural de 500ms en habla corta NO corta el segmento."""
    cfg = VadConfig(silence_ms=700, silence_ms_long=600,
                    long_speech_ms=3000, threshold_start=0.01,
                    threshold_end=0.005)
    vad = VoiceActivityDetector(cfg)
    blocks = (
        [_tone(400)]
        + [_silence(500)]          # pausa natural 500ms < 700ms
        + [_tone(400)]
        + [_silence(800)]          # fin real
    )
    events = _feed(vad, blocks)
    ends = [e for e in events if e[0] == "speech_end"]
    assert len(ends) == 1
    # El segmento incluye ambas frases (pausa no cortó)
    assert ends[0][1].size > SR * 0.8  # >800ms de audio


def test_vad_max_segment_forces_end():
    cfg = VadConfig(silence_ms=900, max_segment_ms=1000,
                    threshold_start=0.01, threshold_end=0.005)
    vad = VoiceActivityDetector(cfg)
    # 1.5s de voz continua sin silencio -> force_end a los ~1000ms
    blocks = [_tone(250)] * 6 + _silence_chunks(50)
    events = _feed(vad, blocks)
    ends = [e for e in events if e[0] == "speech_end"]
    assert ends
    assert ends[0][1].size <= SR * 1.4  # cortó cerca del tope


def test_vad_noise_does_not_trigger():
    cfg = VadConfig(threshold_start=0.015, threshold_end=0.008)
    vad = VoiceActivityDetector(cfg)
    events = _feed(vad, _silence_chunks(2000) + [_tone(100, amp=0.002)] * 10)
    assert not any(e[0] == "speech_start" for e in events)


# ----------------------------------------------------------------------
# STT device resolution
# ----------------------------------------------------------------------

def test_stt_auto_resolves(monkeypatch):
    stt = FasterWhisperSTT(model_size="tiny", device="auto")
    # Sin cargar modelo: _resolve_device decide
    dev, ct = stt._resolve_device()
    if cuda_available():
        assert dev == "cuda"
        assert ct == "float16"
    else:
        assert dev == "cpu"
        assert ct == "int8"


def test_stt_explicit_cpu_respected():
    stt = FasterWhisperSTT(model_size="tiny", device="cpu")
    assert stt._resolve_device() == ("cpu", "int8")


def test_stt_explicit_cuda_float16():
    stt = FasterWhisperSTT(model_size="tiny", device="cuda",
                           compute_type="float16")
    assert stt._resolve_device() == ("cuda", "float16")


def test_stt_status_reports_resolved():
    stt = FasterWhisperSTT(model_size="tiny", device="cpu")
    st = stt.status()
    assert st["device"] == "cpu"
    assert "compute_type" in st
