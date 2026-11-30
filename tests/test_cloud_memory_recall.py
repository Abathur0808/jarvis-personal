"""Regression tests for explicit cloud memory reads."""
import asyncio

import pytest

from backend.memory.conversation import ConversationManager, _CLOUD_KEY_QUERY
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository


class Brain:
    def describe(self):
        return "fake"

    async def generate(self, messages, *, system=""):
        return "normal conversation", "fake"


@pytest.mark.parametrize("question", [
    "Que recuerdas sobre prueba_cloud?",
    "Dime el valor exacto del recuerdo guardado con la clave prueba_cloud",
    "¿Qué recuerdas sobre prueba_cloud?",
])
def test_cloud_memory_exact_key(tmp_path, monkeypatch, question):
    monkeypatch.setenv("JARVIS_CLOUD_MODE", "1")
    repo = MemoryRepository(Database(tmp_path / "mem.db"))
    repo.remember("default", "prueba_cloud", "Protocolo Mark 8 operativo")
    conv = ConversationManager(repo, Brain())
    result = asyncio.run(conv.chat("default", question, thread_id="new"))
    assert result == {"reply": "Protocolo Mark 8 operativo", "provider": "memory"}


def test_cloud_memory_other_user_not_revealed(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_CLOUD_MODE", "1")
    repo = MemoryRepository(Database(tmp_path / "mem.db"))
    repo.remember("other", "prueba_cloud", "private")
    conv = ConversationManager(repo, Brain())
    result = asyncio.run(conv.chat("default", "Que recuerdas sobre prueba_cloud?"))
    assert result["provider"] == "fake"
    assert "private" not in result["reply"]


def test_cloud_key_match_not_ordinary_question():
    assert _CLOUD_KEY_QUERY.fullmatch("Que recuerdas sobre mi proyecto?") is None
    assert _CLOUD_KEY_QUERY.fullmatch("Dime el valor exacto de 2 + 2") is None
