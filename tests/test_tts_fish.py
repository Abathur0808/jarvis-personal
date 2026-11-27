"""Tests del adaptador Fish Audio TTS (con mocks, sin red real)."""

from __future__ import annotations

import io

import numpy as np
import pytest

from backend.voice.tts import fish as fish_mod
from backend.voice.tts.base import TTSError
from backend.voice.tts.fish import (
    FISH_DEFAULT_MODEL,
    FISH_SAMPLE_RATE,
    JARVIS_FISH_REFERENCE_ID,
    FishAudioTTS,
)


def _wav_bytes(seconds: float = 0.1, sr: int = FISH_SAMPLE_RATE) -> bytes:
    import soundfile as sf

    t = np.linspace(0, seconds, int(sr * seconds), endpoint=False)
    audio = (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, audio, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class FakeResponse:
    def __init__(self, content: bytes, status_code: int = 200):
        self.content = content
        self.status_code = status_code


class FakeClient:
    """httpx.Client falso: captura la petición y devuelve audio WAV."""

    last_request = None

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None, headers=None):
        FakeClient.last_request = {
            "url": url, "json": json, "headers": headers,
        }
        return FakeResponse(_wav_bytes())


@pytest.fixture
def fake_httpx(monkeypatch):
    FakeClient.last_request = None
    monkeypatch.setattr(fish_mod.httpx, "Client", FakeClient)
    return FakeClient


def test_not_ready_without_api_key(monkeypatch):
    monkeypatch.delenv("FISH_API_KEY", raising=False)
    tts = FishAudioTTS(api_key="")
    assert not tts.is_ready()
    with pytest.raises(TTSError):
        tts.synthesize("hola")


def test_ready_with_api_key(monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "test-key")
    tts = FishAudioTTS()
    assert tts.is_ready()


def test_synthesize_sends_correct_payload(fake_httpx, monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "sk-test-secret")
    tts = FishAudioTTS()
    audio = tts.synthesize("Hola, soy Jarvis.")
    req = FakeClient.last_request
    assert req["url"] == "https://api.fish.audio/v1/tts"
    assert req["json"]["text"] == "Hola, soy Jarvis."
    assert req["json"]["reference_id"] == JARVIS_FISH_REFERENCE_ID
    assert req["json"]["format"] == "wav"
    assert req["json"]["language"] == "es-MX"
    assert req["json"]["temperature"] == 0.5
    assert req["json"]["top_p"] == 0.6
    assert req["json"]["sample_rate"] == FISH_SAMPLE_RATE
    assert req["headers"]["model"] == FISH_DEFAULT_MODEL
    assert req["headers"]["Authorization"] == "Bearer sk-test-secret"
    assert audio.dtype == np.float32
    assert audio.size > 0


def test_empty_text_returns_empty(fake_httpx, monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "k")
    tts = FishAudioTTS()
    assert tts.synthesize("   ").size == 0
    assert FakeClient.last_request is None  # no llamó a la API


def test_http_error_raises_tts_error(fake_httpx, monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "k")

    class BadClient(FakeClient):
        def post(self, url, json=None, headers=None):
            return FakeResponse(b"{}", status_code=401)

    monkeypatch.setattr(fish_mod.httpx, "Client", BadClient)
    tts = FishAudioTTS()
    with pytest.raises(TTSError, match="HTTP 401"):
        tts.synthesize("hola")


def test_network_error_raises_tts_error(fake_httpx, monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "k")

    class NetClient(FakeClient):
        def post(self, url, json=None, headers=None):
            raise fish_mod.httpx.ConnectError("sin conexión")

    monkeypatch.setattr(fish_mod.httpx, "Client", NetClient)
    tts = FishAudioTTS()
    with pytest.raises(TTSError):
        tts.synthesize("hola")


def test_api_key_never_leaked(monkeypatch):
    secret = "sk-fish-SECRET-123"
    monkeypatch.setenv("FISH_API_KEY", secret)
    tts = FishAudioTTS()
    status = tts.status()
    assert secret not in str(status)
    assert status["has_api_key"] is True
    assert status["reference_id"] == JARVIS_FISH_REFERENCE_ID
    # Errores HTTP no deben contener la clave
    class BadClient(FakeClient):
        def post(self, url, json=None, headers=None):
            return FakeResponse(b"unauthorized", status_code=403)

    monkeypatch.setattr(fish_mod.httpx, "Client", BadClient)
    with pytest.raises(TTSError) as exc:
        tts.synthesize("hola")
    assert secret not in str(exc.value)


def test_custom_model_and_reference(monkeypatch):
    monkeypatch.setenv("FISH_API_KEY", "k")
    tts = FishAudioTTS(reference_id="otro-id", model="s2.1-pro-free")
    assert tts.reference_id == "otro-id"
    assert tts.model == "s2.1-pro-free"


def test_provider_selection_via_engines():
    """VoiceManager elige el motor según config.tts_provider."""
    from backend.voice.manager import VoiceConfig, VoiceManager

    class DummyAudio:
        sample_rate = 16000

        def start_capture(self, cb): pass
        def stop_capture(self): pass
        def play(self, audio, *, sample_rate=None, cancel_check=None): pass
        def stop_playback(self): pass

    class DummySTT:
        name = "dummy"
        model_size = "dummy"
        def is_ready(self): return True
        def transcribe(self, audio, *, sample_rate): return ""

    class DummyTTS:
        name = "dummy-tts"
        sample_rate = 16000
        def __init__(self, tag): self.tag = tag; self.calls = []
        def is_ready(self): return True
        def synthesize(self, text):
            self.calls.append(text)
            return np.zeros(100, dtype=np.float32)

    async def chat_fn(user_id, text):
        return {"reply": "ok", "provider": "echo"}

    fish_eng = DummyTTS("fish")
    edge_eng = DummyTTS("edge")
    piper_eng = DummyTTS("piper")
    mgr = VoiceManager(
        audio=DummyAudio(), stt=DummySTT(), tts=fish_eng, chat_fn=chat_fn,
        config=VoiceConfig(tts_provider="fish"),
        tts_engines={"fish": fish_eng, "edge": edge_eng, "piper": piper_eng},
    )
    mgr._synthesize("hola")
    assert fish_eng.calls == ["hola"]
    mgr.config.tts_provider = "piper"
    mgr._synthesize("hola")
    assert piper_eng.calls == ["hola"]
    mgr.config.tts_provider = "edge"
    mgr._synthesize("hola")
    assert edge_eng.calls == ["hola"]
