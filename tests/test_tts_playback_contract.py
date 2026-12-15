"""El TTS confirma reproducción real; no basta con VoiceState.SPEAKING."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from backend.voice import audio as devices
from backend.voice.manager import VoiceManager
from backend.voice.tts.base import TTSError


def _manager(fn):
    manager = VoiceManager.__new__(VoiceManager)
    states = []
    manager.state = SimpleNamespace(set=states.append)
    manager._last_error = "old failure"
    manager._last_spoken_text = ""
    manager._fd_begin_speaking = lambda: None
    manager._speak_streaming = fn
    manager._finish_speech = lambda: states.append("finished")
    return manager, states


def test_playback_success_is_explicit_and_clears_stale_error():
    delivered = []
    manager, states = _manager(lambda text: delivered.append(text))
    assert manager.speak_text("Una pregunta") is True
    assert delivered == ["Una pregunta"]
    assert manager._last_error is None
    assert states[-1] == "finished"


def test_playback_failure_not_reported_as_spoken():
    def fail(_text):
        raise TTSError("no pudo sintetizar")

    manager, states = _manager(fail)
    assert manager.speak_text("Una pregunta") is False
    assert "no pudo sintetizar" in manager._last_error
    assert states[-1] == "finished"


def test_empty_speech_not_reported_as_played():
    manager, _ = _manager(lambda _text: None)
    assert manager.speak_text("  ") is False


def test_playback_gain_limits_peaks_and_matches_echo_reference(monkeypatch):
    played = np.empty((4, 1), dtype=np.float32)

    class Output:
        active = False

        def __init__(self, *, callback, **kwargs):
            self.callback = callback

        def start(self):
            self.callback(played, len(played), None, None)

        def stop(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(devices, "sd", SimpleNamespace(OutputStream=Output))
    audio = devices.AudioManager(playback_gain=2.0)
    monkeypatch.setattr(audio, "_device_samplerate", lambda _: 16000)
    samples = np.array([0.1, -0.3, 0.95, -0.95], dtype=np.float32)
    original = samples.copy()

    audio.play(samples)

    np.testing.assert_allclose(played[:2, 0], [0.2, -0.6])
    assert 0.95 < played[2, 0] < 1.0
    assert played[3, 0] == -played[2, 0]
    np.testing.assert_array_equal(audio.playback_reference(4), played[:, 0])
    np.testing.assert_array_equal(samples, original)
