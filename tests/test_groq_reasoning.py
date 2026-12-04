import asyncio
import json
import httpx
import pytest
from backend.brain.providers import groq
from backend.brain.providers.ollama import ProviderError

def install_transport(monkeypatch, handler):
    real_client = httpx.AsyncClient
    monkeypatch.setenv("GROQ_API_KEY","test-key")
    monkeypatch.setattr(groq.httpx,"AsyncClient",lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))

def test_oss_complete_uses_reasoning_budget(monkeypatch):
    def handler(request):
        p = json.loads(request.content)
        assert p["max_completion_tokens"] == 512
        assert p["reasoning_effort"] == "low" and p["include_reasoning"] is False
        assert "max_tokens" not in p
        return httpx.Response(200,json={"choices":[{"message":{"content":"Hola"},"finish_reason":"stop"}]})
    install_transport(monkeypatch,handler)
    assert asyncio.run(groq.GroqProvider("openai/gpt-oss-120b").generate([],max_tokens=16))=="Hola"

def test_oss_empty_stream_recovers_once(monkeypatch):
    calls = []
    def handler(request):
        p = json.loads(request.content)
        calls.append(p)
        assert p["reasoning_effort"] == "low"
        if p.get("stream"):
            return httpx.Response(200,text='data: {"choices":[{"delta":{"reasoning":"not speech"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200,json={"choices":[{"message":{"content":"Hola"},"finish_reason":"stop"}]})
    install_transport(monkeypatch,handler)
    async def run():
        return [s async for s in groq.GroqProvider("openai/gpt-oss-120b").generate_stream([])]
    assert asyncio.run(run())==["Hola"]
    assert len(calls)==2 and calls[0]["stream"] and not calls[1].get("stream")

def test_stream_with_content_no_retry(monkeypatch):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,text='data: {"choices":[{"delta":{"content":"Hola"}}]}\n\ndata: [DONE]\n\n')
    install_transport(monkeypatch,handler)
    async def run():
        return [s async for s in groq.GroqProvider("openai/gpt-oss-120b").generate_stream([])]
    assert asyncio.run(run())==["Hola"] and len(calls)==1

def test_other_model_preserves_legacy_payload():
    p=groq.GroqProvider("llama-3.3-70b-versatile")._payload([],16)
    assert p["max_tokens"]==16 and "reasoning_effort" not in p

def test_empty_complete_rejected(monkeypatch):
    install_transport(monkeypatch,lambda req:httpx.Response(200,json={"choices":[{"message":{"content":""},"finish_reason":"length"}]}))
    with pytest.raises(ProviderError):
        asyncio.run(groq.GroqProvider("openai/gpt-oss-120b").generate([]))
