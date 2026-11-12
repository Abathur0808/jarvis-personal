"""Pruebas de la capa de cerebro: fallback y contexto."""

from __future__ import annotations

import pytest

from backend.brain.context import build_messages
from backend.brain.manager import BrainManager
from backend.brain.providers.echo import EchoProvider
from backend.brain.providers.ollama import ProviderError
from backend.core.config import BrainConfig


class FailingProvider:
    name = "failing"

    async def generate(self, messages, *, system="", max_tokens=1024):
        raise ProviderError("simulated failure")


async def test_echo_provider():
    provider = EchoProvider()
    text = await provider.generate(
        [{"role": "user", "content": "hola"}], system="sos JARVIS"
    )
    assert "hola" in text


async def test_manager_fallback():
    config = BrainConfig(provider="ollama", fallback_providers=("echo",))
    # ollama apuntará a un puerto muerto -> debe caer a echo
    config = BrainConfig(
        provider="ollama",
        ollama_url="http://127.0.0.1:1",  # puerto inválido
        ollama_model="no-existe",
        fallback_providers=("echo",),
    )
    manager = BrainManager(config)
    text, provider_name = await manager.generate(
        [{"role": "user", "content": "prueba"}]
    )
    assert provider_name == "echo"
    assert "prueba" in text


async def test_manager_all_fail():
    manager = BrainManager(BrainConfig(provider="ollama", ollama_url="http://127.0.0.1:1"))
    with pytest.raises(ProviderError):
        await manager.generate([{"role": "user", "content": "x"}])


def test_build_messages_injects_memories():
    history = [{"role": "user", "content": "hola"}]
    system, messages = build_messages(
        history, system="sos JARVIS", memories=["le gusta el café"]
    )
    assert "JARVIS" in system
    assert "café" in system
    assert messages == history
