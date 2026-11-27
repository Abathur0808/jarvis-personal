from types import SimpleNamespace
import numpy as np
import pytest
from backend.voice.stt.base import STTError
from backend.voice.stt.moonshine import MoonshineSTT, MoonshineSession


class Stream:
    def __init__(self):
        self.closed = False
        self.chunks = []
    def add_listener(self, cb):
        self.cb = cb
    def start(self):
        pass
    def add_audio(self, audio, rate):
        self.chunks.append((audio, rate))
        self.cb(SimpleNamespace(line=SimpleNamespace(line_id=1, start_time=0, text="Yar")))
        self.cb(SimpleNamespace(line=SimpleNamespace(line_id=1, start_time=0, text="Yarbis")))
    def stop(self):
        return SimpleNamespace(lines=[SimpleNamespace(text="Yarbis"), SimpleNamespace(text="Hola")])
    def close(self):
        self.closed = True


def test_session_deduplicates_partials_and_closes():
    stream = Stream()
    partials = []
    model = SimpleNamespace(create_stream=lambda **kw: stream)
    with MoonshineSession(model, 16000, partials.append) as s:
        s.feed(np.ones(1600, dtype=np.float32))
        assert s.finish() == "Yarbis Hola"
        assert partials[-1] == "Yarbis"
        with pytest.raises(STTError):
            s.feed(np.ones(1))
    assert stream.closed
    assert len(stream.chunks[0][0]) == 1600


def test_invalid_pcm_does_not_reach_native_stream():
    stream = Stream()
    with MoonshineSession(SimpleNamespace(create_stream=lambda **kw: stream), 16000) as s:
        with pytest.raises(STTError):
            s.feed(np.array([np.nan]))
        with pytest.raises(STTError):
            s.feed(np.zeros((10, 2)))
    assert stream.closed
    assert not stream.chunks


def test_constructor_is_lazy_and_empty_audio_no_load():
    engine = MoonshineSTT("tiny")
    assert not engine.is_ready()
    assert engine.transcribe(np.empty(0), sample_rate=16000) == ""
    assert not engine.is_ready()
    with pytest.raises(ValueError):
        MoonshineSTT("base")
