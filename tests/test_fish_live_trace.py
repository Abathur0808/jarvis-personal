import numpy as np
from backend.voice.tts import live_trace


def test_opt_in_and_private(monkeypatch):
    monkeypatch.setattr(live_trace, "_count", 0)
    monkeypatch.delenv("JARVIS_FISH_LIVE_TRACE", raising=False)
    assert live_trace.FishLiveTrace.maybe_start(private=False) is None
    monkeypatch.setenv("JARVIS_FISH_LIVE_TRACE", "1")
    assert live_trace.FishLiveTrace.maybe_start(private=True) is None
    assert live_trace.FishLiveTrace.maybe_start(private=False) is not None


def test_capture_is_bounded_and_copied(monkeypatch):
    monkeypatch.setattr(live_trace, "_MAX_SECONDS", 1)
    trace = live_trace.FishLiveTrace()
    source = np.ones(12, dtype=np.float32)
    trace.audio("fish_received", source, 10)
    source[:] = 0
    trace.audio("fish_received", source, 10)
    blocks = trace._audio["fish_received"]
    assert len(blocks) == 1
    assert blocks[0][0].size == 10
    assert np.all(blocks[0][0] == 1)
    assert trace._truncated


def test_private_finish_does_not_write(monkeypatch):
    trace = live_trace.FishLiveTrace()
    trace.audio("player_input", np.ones(10), 10)
    def forbidden(*args, **kwargs):
        raise AssertionError("private turn must not write")
    monkeypatch.setattr(live_trace.threading, "Thread", forbidden)
    trace.finish(private=True, cancelled=False, session={})
    assert trace._closed
