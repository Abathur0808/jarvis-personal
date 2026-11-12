"""Regresión: Ollama puede devolver content vacío (EOS inmediato).

El proveedor debe reintentar un número limitado de veces y nunca tratar
una respuesta vacía como exitosa.
"""
import asyncio

import httpx
import pytest

from backend.brain.providers.ollama import OllamaProvider, ProviderError


def _run(coro):
    return asyncio.run(coro)


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _patch(monkeypatch, responses):
    calls = {"n": 0}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            idx = min(calls["n"], len(responses) - 1)
            calls["n"] += 1
            return _FakeResp(responses[idx])

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return calls


def test_empty_then_content_retries(monkeypatch):
    _patch(monkeypatch, [
        {"message": {"content": ""}, "done_reason": "stop", "eval_count": 1},
        {"message": {"content": "  "}, "done_reason": "stop", "eval_count": 1},
        {"message": {"content": "Hola, estoy bien."}, "done_reason": "stop"},
    ])
    p = OllamaProvider("http://x", "m")
    text = _run(p.generate([{"role": "user", "content": "hola"}]))
    assert text == "Hola, estoy bien."


def test_always_empty_raises_provider_error(monkeypatch):
    _patch(monkeypatch, [
        {"message": {"content": ""}, "done_reason": "stop", "eval_count": 1},
    ])
    p = OllamaProvider("http://x", "m")
    with pytest.raises(ProviderError, match="respuesta vacía"):
        _run(p.generate([{"role": "user", "content": "hola"}]))


def test_unexpected_payload_raises(monkeypatch):
    _patch(monkeypatch, [{"unexpected": True}])
    p = OllamaProvider("http://x", "m")
    with pytest.raises(ProviderError, match="respuesta inesperada"):
        _run(p.generate([{"role": "user", "content": "hola"}]))


def test_http_error_raises(monkeypatch):
    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            raise httpx.ConnectError("boom")

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    p = OllamaProvider("http://x", "m")
    with pytest.raises(ProviderError, match="ollama"):
        _run(p.generate([{"role": "user", "content": "hola"}]))
