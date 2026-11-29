import asyncio
import json
import httpx
import pytest

from backend.brain.cloud_client import (
    CloudChatClient, CloudRequestError, CloudStreamUnsupported, CloudUnavailable,
)


def collect(handler):
    client = CloudChatClient("https://example.com", "x" * 64,
                             transport=httpx.MockTransport(handler))
    async def run():
        return [event async for event in client.stream("Hola", "voice_test")]
    return asyncio.run(run())


def response(events):
    return httpx.Response(200, headers={"Content-Type": "application/x-ndjson"},
                          text="\n".join(json.dumps(e) for e in events))


def test_stream_contract():
    events = [
        {"type": "mark", "name": "prompt_ready", "ms": 1},
        {"type": "fragment", "text": "Hola."},
        {"type": "fragment", "text": "Estoy listo."},
        {"type": "done", "reply": "Hola. Estoy listo.", "provider": "groq", "stats": {}},
    ]
    def handle(request):
        assert request.url.path == "/chat/stream"
        assert request.headers["Authorization"] == "Bearer " + "x" * 64
        assert json.loads(request.content)["thread_id"] == "voice_test"
        return response(events)
    assert collect(handle) == events


def test_unsupported():
    with pytest.raises(CloudStreamUnsupported):
        collect(lambda request: httpx.Response(404))


def test_missing_done_never_retried():
    calls = []
    def handle(request):
        calls.append(request)
        return response([{"type": "fragment", "text": "Hola"}])
    with pytest.raises(CloudRequestError):
        collect(handle)
    assert len(calls) == 1


def test_server_error():
    with pytest.raises(CloudRequestError):
        collect(lambda request: response([{"type": "error", "error": "private details"}]))


def test_invalid_event():
    with pytest.raises(CloudRequestError):
        collect(lambda request: response([{"type": "fragment", "text": 3}]))


def test_connect_error():
    def handle(request):
        raise httpx.ConnectError("network down", request=request)
    with pytest.raises(CloudUnavailable):
        collect(handle)
