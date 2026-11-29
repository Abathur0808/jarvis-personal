import io
import wave

from fastapi.testclient import TestClient
import pytest

from voice_engine.service import create_app, valid_reference
from fastapi import HTTPException


class Fake:
    rate = 24000
    custom = False

    def __init__(self, folder):
        pass

    def wav(self, text):
        return b"test", .2, .5

    def stream(self, text):
        yield b"abc"

    def replace_reference(self, data):
        valid_reference(data)
        self.custom = True


def sample(seconds=5):
    b = io.BytesIO()
    with wave.open(b, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        f.writeframes(b"\x00\x00" * 16000 * seconds)
    return b.getvalue()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_VOICE_TOKEN", "a" * 64)
    monkeypatch.setenv("JARVIS_VOICE_DATA_DIR", str(tmp_path))
    with TestClient(create_app(Fake)) as c:
        yield c


AUTH = {"Authorization": "Bearer " + "a" * 64}


def test_health(client):
    assert client.get("/health").json() == {"ok": True, "mode": "voice"}


def test_all_private(client):
    for path in ["/tts", "/tts/stream"]:
        assert client.post(path, json={"text": "Hola"}).status_code == 401
    assert client.put("/voice/reference", content=sample()).status_code == 401
    assert client.get("/voice/status").status_code == 401


def test_wav(client):
    r = client.post("/tts", json={"text": "Hola"}, headers=AUTH)
    assert r.status_code == 200
    assert r.headers["x-first-audio-ms"] == "200"
    assert r.content == b"test"


def test_stream(client):
    r = client.post("/tts/stream", json={"text": "Hola"}, headers=AUTH)
    assert r.content == b"abc"
    assert r.headers["x-sample-rate"] == "24000"


def test_reference(client):
    assert client.put("/voice/reference", content=sample(1), headers=AUTH).status_code == 422
    assert client.put("/voice/reference", content=sample(), headers=AUTH).status_code == 200
    assert client.get("/voice/status", headers=AUTH).json()["custom_voice"]


def test_limits(client):
    assert client.post("/tts", json={"text": "x" * 401}, headers=AUTH).status_code == 422
    assert client.put("/voice/reference", content=b"x" * (6 * 1024 * 1024 + 1), headers=AUTH).status_code == 413
