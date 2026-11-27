import json

import numpy as np
import soundfile as sf

from backend.voice.tts.quality_observer import compare, edit_distance, observe, trace_complete
from backend.voice.tts import live_trace


def test_word_distance_and_normalization():
    assert edit_distance(["a", "b"], ["a", "c", "d"]) == 2
    assert compare("¡Señor, también!", "senor tambien")["wer"] == 0


def test_review_signal_not_language_claim():
    expected = " ".join(["palabra"] * 25)
    assert compare(expected, expected)["status"] == "no_large_mismatch"
    assert compare(expected, " ".join(["distinta"] * 25))["status"] == "review_mismatch"
    assert compare(expected, "")["status"] == "review_empty_transcript"
    assert compare("hola", "adios")["status"] == "inconclusive_short"


def test_incomplete_session_skips_model(tmp_path):
    (tmp_path / "trace.json").write_text(json.dumps({"cancelled": True}))
    def forbidden():
        raise AssertionError("Incomplete trace must not load STT")
    assert observe(tmp_path, forbidden)["status"] == "inconclusive"


def test_good_live_trace(tmp_path):
    expected = " ".join(["palabra"] * 25)
    meta = {"cancelled": False, "truncated": False, "fragments": [{"text": expected}],
            "fish_session": {"clean_end": True, "errors": 0, "fragments_sent": 1}}
    (tmp_path / "trace.json").write_text(json.dumps(meta))
    for name in ("fish_received.wav", "player_input.wav"):
        sf.write(tmp_path / name, np.zeros(4410, dtype=np.float32), 44100)
    class Fake:
        def load(self): pass
        def close(self): pass
        def transcribe(self, audio, *, sample_rate):
            assert sample_rate == 16000
            assert audio.size == 1600
            return expected
    report = observe(tmp_path, Fake)
    assert trace_complete(meta)
    result = report["results"]["fish_received.wav"]
    assert result["wer"] == 0
    assert result["player_input_matches"] is True


def test_quality_opt_in_enables_trace_but_not_private(monkeypatch):
    monkeypatch.setattr(live_trace, "_count", 0)
    monkeypatch.delenv("JARVIS_FISH_LIVE_TRACE", raising=False)
    monkeypatch.setenv("JARVIS_FISH_QUALITY_OBSERVE", "1")
    assert live_trace.FishLiveTrace.maybe_start(private=True) is None
    assert live_trace.FishLiveTrace.maybe_start(private=False)._observe


def test_busy_observer_skips_without_spawning(tmp_path):
    assert live_trace._quality_slot.acquire(blocking=False)
    try:
        live_trace._run_quality_observer(tmp_path)
        assert json.loads((tmp_path / "quality.json").read_text())["status"] == "skipped_busy"
    finally:
        live_trace._quality_slot.release()
