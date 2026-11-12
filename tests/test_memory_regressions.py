"""Regresiones de memoria/contexto detectadas en la auditoría MARK 8."""

from __future__ import annotations

import asyncio

from backend.memory.context_filter import is_excluded
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService


def test_debug_message_exclusions_are_scoped_to_default_profile():
    # IDs SQLite son globales: los IDs auditados solo pertenecen al perfil
    # default y no deben ocultar mensajes de otros perfiles.
    assert is_excluded(103, "default") is True
    assert is_excluded(103, "alice") is False
    assert is_excluded(1, "default") is False


def test_historical_search_excludes_agent_and_technical_reports(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "history.db"))
    repo.add_message("alice", "user", "mi proyecto se llama JARVIS")
    repo.add_message(
        "alice", "assistant", "JARVIS proyecto respuesta antigua no verificada",
        provider="ollama",
    )
    repo.add_message(
        "alice", "assistant", "JARVIS proyecto informe agente",
        provider="agent",
    )
    repo.add_message(
        "alice", "assistant", "JARVIS proyecto Whisper: instalado",
        provider="ollama",
    )
    results = repo.search_messages("alice", "JARVIS proyecto", limit=10)
    assert results == ["mi proyecto se llama JARVIS"]


def test_search_messages_returns_empty_for_non_positive_limit(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "history.db"))
    repo.add_message("alice", "user", "mi proyecto JARVIS")
    assert repo.search_messages("alice", "JARVIS", limit=0) == []
    assert repo.search_messages("alice", "JARVIS", limit=-1) == []


def test_llm_memory_extraction_accepts_brainmanager_tuple(tmp_path):
    service = MemoryService(Database(tmp_path / "memory.db"))

    async def generate(messages, *, system="", max_tokens=1024):
        return (
            '[{"key":"proyecto_actual","value":"JARVIS personal",'
            '"category":"project"}]',
            "ollama",
        )

    items = asyncio.run(
        service.extract_with_llm(
            "alice",
            "Estoy trabajando en JARVIS personal",
            provider_name="ollama",
            generate_fn=generate,
        )
    )

    assert len(items) == 1
    assert items[0].key == "proyecto_actual"
    assert items[0].value == "JARVIS personal"
    assert items[0].status == "pending"


def test_llm_memory_extraction_still_accepts_plain_text_result(tmp_path):
    service = MemoryService(Database(tmp_path / "memory.db"))

    async def generate(messages, *, system="", max_tokens=1024):
        return '[{"key":"objetivo","value":"aprender robótica","category":"goal"}]'

    items = asyncio.run(
        service.extract_with_llm(
            "alice",
            "Mi objetivo es aprender robótica",
            provider_name="ollama",
            generate_fn=generate,
        )
    )

    assert len(items) == 1
    assert items[0].value == "aprender robótica"
