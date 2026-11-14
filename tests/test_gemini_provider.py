"""Regresiones del adaptador Gemini; todas las llamadas remotas están simuladas."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import backend.brain.providers.gemini as gemini_module
from backend.brain.providers.gemini import DEFAULT_GEMINI_MODEL, GeminiProvider
from backend.brain.providers.ollama import ProviderError
from backend.core.config import BrainConfig


class FakeTypes:
    class HttpOptions:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Part:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class Content:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class GenerateContentConfig:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)


class FakeGenai:
    def __init__(self, client):
        self.client = client
        self.options = None

    def Client(self, **kwargs):
        self.options = kwargs
        return self.client


def _install_fake_sdk(monkeypatch, client):
    fake_genai = FakeGenai(client)
    monkeypatch.setattr(gemini_module, "genai", fake_genai)
    monkeypatch.setattr(gemini_module, "types", FakeTypes)
    return fake_genai


def test_gemini_uses_current_stable_default_model():
    assert DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
    assert BrainConfig().gemini_model == DEFAULT_GEMINI_MODEL
    assert GeminiProvider().model == DEFAULT_GEMINI_MODEL


async def test_generate_sends_system_instruction_and_maps_roles(monkeypatch):
    response = SimpleNamespace(
        text="Hola, soy Gemini",
        candidates=[],
        usage_metadata=SimpleNamespace(
            prompt_token_count=12,
            candidates_token_count=7,
            total_token_count=19,
        ),
    )
    generate = AsyncMock(return_value=response)
    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=generate)
        )
    )
    fake_genai = _install_fake_sdk(monkeypatch, client)
    monkeypatch.setattr(
        gemini_module, "get_secret", lambda *args: "fake-key"
    )

    provider = GeminiProvider(model="gemini-3.8-flash", timeout=37)
    reply = await provider.generate(
        [
            {"role": "user", "content": "Hola"},
            {"role": "assistant", "content": "Buenos días"},
            {"role": "user", "content": "¿Cómo estás?"},
        ],
        system="Eres Yarbis.",
        max_tokens=128,
    )

    assert reply == "Hola, soy Gemini"
    assert [item.role for item in generate.await_args.kwargs["contents"]] == [
        "user", "model", "user"
    ]
    config = generate.await_args.kwargs["config"]
    assert config.system_instruction == "Eres Yarbis."
    assert config.max_output_tokens == 128
    assert fake_genai.options["http_options"].timeout == 37000
    assert provider.last_stats == {
        "prompt_tokens": 12,
        "completion_tokens": 7,
        "total_tokens": 19,
    }


async def test_generate_stream_yields_text_and_tracks_usage(monkeypatch):
    async def fake_stream():
        yield SimpleNamespace(text="Hola", usage_metadata=None)
        yield SimpleNamespace(
            text=" Yarbis",
            usage_metadata=SimpleNamespace(
                prompt_token_count=5,
                candidates_token_count=2,
                total_token_count=7,
            ),
        )

    generate_stream = AsyncMock(return_value=fake_stream())
    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content_stream=generate_stream)
        )
    )
    _install_fake_sdk(monkeypatch, client)
    monkeypatch.setattr(
        gemini_module, "get_secret", lambda *args: "fake-key"
    )

    provider = GeminiProvider()
    chunks = [
        chunk async for chunk in provider.generate_stream(
            [{"role": "user", "content": "Preséntate"}],
            system="Tu nombre es Yarbis.",
        )
    ]

    assert chunks == ["Hola", " Yarbis"]
    assert generate_stream.await_count == 1
    assert generate_stream.await_args.kwargs["config"].system_instruction == (
        "Tu nombre es Yarbis."
    )
    assert provider.last_stats["total_tokens"] == 7


async def test_missing_api_key_fails_with_actionable_message(monkeypatch):
    client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace()))
    _install_fake_sdk(monkeypatch, client)
    monkeypatch.setattr(gemini_module, "get_secret", lambda *args: "")

    provider = GeminiProvider()
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        await provider.generate([{"role": "user", "content": "Hola"}])


async def test_missing_google_genai_package_does_not_crash_other_providers(monkeypatch):
    monkeypatch.setattr(gemini_module, "genai", None)
    monkeypatch.setattr(gemini_module, "types", None)

    provider = GeminiProvider()
    assert provider.sdk_installed is False
    assert provider.ready is False
    with pytest.raises(ProviderError, match="google-genai"):
        await provider.generate([{"role": "user", "content": "Hola"}])

 
def test_google_api_key_environment_variable_is_supported(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "google-test-key")

    provider = GeminiProvider()
    assert provider.api_key_configured is True
