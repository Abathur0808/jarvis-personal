import time
from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice.stt.streaming_bridge import StreamingSTTBridge, Ticket
from backend.voice.vad.detector import VadConfig, VoiceActivityDetector


class FakeSession:
    def __init__(self, engine):
        self.engine = engine
    def __enter__(self):
        return self
    def __exit__(self, *_):
        pass
    def feed(self, audio):
        self.engine.blocks.append(audio.copy())
    def finish(self):
        return self.engine.text


class FakeEngine:
    model_size = "tiny"
    def __init__(self, text="Jarvis, hola"):
        self.text = text
        self.blocks = []
    def load(self):
        pass
    def close(self):
        pass
    def session(self, **kw):
        return FakeSession(self)


def ready(engine):
    bridge = StreamingSTTBridge(engine)
    bridge.start()
    assert bridge._ready.wait(2)
    return bridge


def test_bridge_streams_exact_vad_pcm_before_endpoint():
    engine = FakeEngine()
    bridge = ready(engine)
    vad = VoiceActivityDetector(VadConfig(silence_ms=32, min_speech_ms=1))
    try:
        blocks = [np.full(512, 0.1, dtype=np.float32)] * 3 + [np.zeros(512, dtype=np.float32)]
        ticket = None
        for block in blocks:
            before = vad.capture_token
            event, segment = vad.process(block)
            ticket = bridge.observe(before=before, after=vad.capture_token, event=event,
                                    block=block, segment=segment, allowed=True, sample_rate=16000)
        assert ticket is not None
        assert ticket.resolve(2) == "Jarvis, hola"
        np.testing.assert_array_equal(np.concatenate(engine.blocks), segment)
    finally:
        bridge.close()


def test_reset_never_reuses_old_ticket():
    bridge = ready(FakeEngine())
    vad = VoiceActivityDetector()
    try:
        block = np.full(512, 0.1, dtype=np.float32)
        event, segment = vad.process(block)
        bridge.observe(before=None, after=vad.capture_token, event=event, block=block,
                       segment=segment, allowed=True, sample_rate=16000)
        old = bridge._capture
        assert old is not None
        vad.reset()
        bridge.observe(before=None, after=None, event=None, block=block, segment=None,
                       allowed=True, sample_rate=16000)
        assert old.cancelled.is_set()
        assert bridge._capture is None
    finally:
        bridge.close()


def test_ticket_timeout_and_overflow_are_bounded():
    ticket = Ticket(16000)
    with pytest.raises(RuntimeError, match="timeout"):
        ticket.resolve(0.01)
    assert ticket.cancelled.is_set()
    ticket = Ticket(16000)
    for _ in range(129):
        ticket.append(np.zeros(512, dtype=np.float32))
    assert ticket.cancelled.is_set()
    with pytest.raises(RuntimeError, match="overflow"):
        ticket.resolve(0)


def test_successful_empty_is_not_failure():
    ticket = Ticket(16000)
    ticket.done.set()
    assert ticket.resolve(0) == ""
