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


ACCOUNT_ID = "g_" + "a" * 64
DEVICE_TOKEN = "d_" + "b" * 43
DEVICE_ORIGIN = "https://jarvis-personal.chilecentral.cloudapp.azure.com"


def account_client(handler):
    return CloudChatClient(DEVICE_ORIGIN, DEVICE_TOKEN, account_id=ACCOUNT_ID,
                           transport=httpx.MockTransport(handler))


def test_account_stream_and_chat():
    events = [
        {"type":"fragment","text":"Interestelar", "user_id":ACCOUNT_ID},
        {"type":"done","reply":"Interestelar","provider":"memory","stats":{}, "user_id":ACCOUNT_ID},
    ]
    def handle(req):
        assert str(req.url) == DEVICE_ORIGIN + "/device/chat/stream"
        assert req.headers["Authorization"] == "Bearer " + DEVICE_TOKEN
        assert json.loads(req.content) == {"message":"Hola", "thread_id":"voice_test"}
        return response(events)
    client = account_client(handle)
    async def run():
        return [event async for event in client.stream("Hola", "voice_test")]
    assert asyncio.run(run()) == events
    assert asyncio.run(client.chat("Hola", "voice_test")) == {"reply":"Interestelar","provider":"memory"}


@pytest.mark.parametrize("identity", [None, "default", "g_" + "c"*64])
def test_account_rejects_foreign_fragments(identity):
    client = account_client(lambda req: response([
        {"type":"fragment","text":"foreign", "user_id":identity}
    ]))
    async def run():
        async for event in client.stream("Hola"):
            pytest.fail("Foreign fragment must never be yielded")
    with pytest.raises(CloudRequestError, match="Identidad"):
        asyncio.run(run())


@pytest.mark.parametrize("status", [401, 404, 503])
def test_account_does_not_retry_legacy(status):
    calls = []
    def handle(req):
        calls.append(req.url.path)
        return httpx.Response(status)
    with pytest.raises(CloudRequestError, match=str(status)):
        asyncio.run(account_client(handle).chat("Hola"))
    assert calls == ["/device/chat/stream"]


def test_account_connection_error_does_not_trigger_legacy_fallback():
    def handle(req):
        raise httpx.ConnectError("internal detail", request=req)
    with pytest.raises(CloudRequestError):
        asyncio.run(account_client(handle).chat("Hola"))


def test_account_opt_in_uses_stored_credential(monkeypatch):
    from backend.brain import cloud_credential
    monkeypatch.setenv("JARVIS_REMOTE_CHAT", "1")
    monkeypatch.setenv("JARVIS_REMOTE_ACCOUNT", "1")
    monkeypatch.setenv("JARVIS_CLOUD_TOKEN", "legacy" * 8)
    monkeypatch.setattr(cloud_credential, "read_device_credential",
                        lambda: {"origin":DEVICE_ORIGIN,"token":DEVICE_TOKEN,"user_id":ACCOUNT_ID})
    assert CloudChatClient.from_env().account_id == ACCOUNT_ID
    def fail():
        raise ValueError("invalid paired device")
    monkeypatch.setattr(cloud_credential, "read_device_credential", fail)
    with pytest.raises(ValueError):
        CloudChatClient.from_env()


def test_account_token_not_sent_to_another_origin():
    with pytest.raises(ValueError):
        CloudChatClient("https://example.com", DEVICE_TOKEN, account_id=ACCOUNT_ID)


@pytest.mark.parametrize("provider", ["clock","local","gmail","brief","weather"])
def test_new_cloud_capabilities(provider):
    client = account_client(lambda req: response([
        {"type":"fragment","text":"Respuesta", "user_id":ACCOUNT_ID},
        {"type":"done","reply":"Respuesta","provider":provider,"user_id":ACCOUNT_ID}
    ]))
    assert asyncio.run(client.chat("Hola"))["provider"] == provider

def test_old_origin_rejected():
    with pytest.raises(ValueError):
        CloudChatClient("https://jarvis-personal.go.altare.global", DEVICE_TOKEN, account_id=ACCOUNT_ID)
