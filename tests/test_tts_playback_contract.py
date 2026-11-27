"""El TTS confirma reproducción real; no basta con VoiceState.SPEAKING."""
from __future__ import annotations

from types import SimpleNamespace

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
