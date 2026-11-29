"""No network required: test the desktop cloud transport and routing guards."""
import asyncio
import json

import httpx
import pytest

from backend.brain.cloud_client import (
    CloudChatClient, CloudRequestError, CloudUnavailable, eligible, spoken_reply,
)

URL = "https://example.com"
TOKEN = "x" * 64


def make_client(handler):
    return CloudChatClient(URL, TOKEN, transport=httpx.MockTransport(handler))


def test_authenticated_chat():
    def handle(req):
        assert str(req.url) == URL + "/chat"
        assert req.headers["Authorization"] == "Bearer " + TOKEN
        assert json.loads(req.content) == {
            "user_id": "default", "message": "hola", "thread_id": "voice_test", "mode": "chat",
        }
        return httpx.Response(200, json={"reply": "Hola", "provider": "groq", "user_id": "default"})
    assert asyncio.run(make_client(handle).chat("hola", "voice_test")) == {
        "reply": "Hola", "provider": "groq",
    }


@pytest.mark.parametrize("status", [401, 403, 302, 502, 503])
def test_http_errors_never_replayed(status):
    calls = []
    def handle(req):
        calls.append(req)
        return httpx.Response(status, headers={"Location": "https://other.example/"})
    with pytest.raises(CloudRequestError, match=str(status)):
        asyncio.run(make_client(handle).chat("hola"))
    assert len(calls) == 1


@pytest.mark.parametrize("error,expected", [
    (httpx.ConnectError, CloudUnavailable),
    (httpx.ConnectTimeout, CloudUnavailable),
    (httpx.ReadTimeout, CloudRequestError),
    (httpx.WriteError, CloudRequestError),
])
def test_transport_failure(error, expected):
    def handle(req):
        raise error("sensitive internal detail", request=req)
    with pytest.raises(expected) as exc:
        asyncio.run(make_client(handle).chat("hola"))
    assert "sensitive" not in str(exc.value)


def test_invalid_identity():
    def handle(req):
        return httpx.Response(200, json={"reply": "x", "provider": "groq", "user_id": "other"})
    with pytest.raises(CloudRequestError):
        asyncio.run(make_client(handle).chat("hola"))


def test_opt_in_and_private_guards(monkeypatch):
    monkeypatch.delenv("JARVIS_REMOTE_CHAT", raising=False)
    assert CloudChatClient.from_env() is None
    c = CloudChatClient(URL, TOKEN)
    assert eligible(c, user_id="default", private=False, is_minor=False)
    assert not eligible(c, user_id="default", private=True, is_minor=False)
    assert not eligible(c, user_id="default", private=False, is_minor=True)
    assert not eligible(c, user_id="other", private=False, is_minor=False)
    assert not eligible(None, user_id="default", private=False, is_minor=False)


@pytest.mark.parametrize("url", ["http://example.com", "https://user@example.com", "https://example.com/path"])
def test_reject_bad_url(url):
    with pytest.raises(ValueError):
        CloudChatClient(url, TOKEN)


def test_voice_web_reply_keeps_sources_out_of_tts():
    result = {"provider": "web", "reply": "Noticia.\nResultados consultados:\nhttps://example.com"}
    assert spoken_reply(result) == "Noticia."
    assert "https://example.com" in result["reply"]
