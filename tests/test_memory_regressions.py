"""Regresiones de memoria/contexto detectadas en la auditoría MARK 8."""

from __future__ import annotations

import asyncio

import pytest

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
            source_message_id=42,
        )
    )

    assert len(items) == 1
    assert items[0].source_message_id == 42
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


def test_database_transaction_rolls_back_all_writes(tmp_path):
    db = Database(tmp_path / "atomic.db")
    try:
        with db.transaction():
            db.execute(
                "INSERT INTO profiles(user_id, display_name) VALUES(?, ?)",
                ("alice", "Alice"),
            )
            db.execute(
                "INSERT INTO profiles(user_id, display_name) VALUES(?, ?)",
                ("alice", "duplicate"),
            )
    except Exception:
        pass
    assert db.query_one("SELECT user_id FROM profiles WHERE user_id='alice'") is None
    db.close()


def test_structured_context_preserves_provenance_and_scope(tmp_path):
    service = MemoryService(Database(tmp_path / "provenance.db"))
    service.store_manual("alice", "favorite_food", "pastel de choclo", category="preference")
    service.store_manual("alice", "home_note", "shared fact", scope="shared")
    private = service.retrieve_context_records("alice", "favorite food")
    assert len(private) == 1
    assert private[0]["category"] == "preference"
    assert private[0]["kind"] == "preference"
    assert private[0]["epistemic"] == "confirmed"
    assert private[0]["source"] == "manual"
    assert all(item["key"] != "home_note" for item in private)
    shared = service.retrieve_context_records("alice", "home note", allow_shared=True)
    assert any(item["key"] == "home_note" for item in shared)


def test_profile_delete_cascades_private_data_atomically(tmp_path):
    from backend.memory.database import Database
    from backend.memory.repository import MemoryRepository
    from backend.memory.service import MemoryService
    from backend.users.profiles import ProfileStore

    db = Database(tmp_path / "profile-delete.db")
    profiles = ProfileStore(db)
    repo = MemoryRepository(db)
    service = MemoryService(db)
    profiles.create("alice", "Alice")
    repo.add_message("alice", "user", "mi conversación privada")
    repo.remember("alice", "favorite_color", "azul")
    service.store_manual("alice", "city", "Calama")
    service.store_manual("alice", "household_note", "dato compartido", scope="shared")

    assert profiles.delete("alice") is True
    assert profiles.get("alice") is None
    assert repo.get_history("alice") == []
    assert repo.list_memories("alice") == {}
    assert service.list_memories("alice", include_shared=False) == []
    assert any(
        item.key == "household_note"
        for item in service.list_memories("bob", include_shared=True)
    )
    db.close()


def test_sensitive_history_is_not_reinjected_into_model_context(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "sensitive-history.db"))
    repo.add_message("alice", "user", "hola, mi password es secreto123")
    repo.add_message("alice", "user", "estoy trabajando en JARVIS")
    history = repo.get_history("alice")
    assert [item["content"] for item in history] == ["estoy trabajando en JARVIS"]
    assert repo.search_messages("alice", "password OR JARVIS", limit=10) == [
        "estoy trabajando en JARVIS"
    ]


def test_unthreaded_chat_history_excludes_voice_sessions(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "thread-isolation.db"))
    repo.add_message("alice", "user", "chat message")
    repo.add_message("alice", "user", "voice session message", thread_id="voice_session_1")
    repo.add_message("alice", "user", "another voice message", thread_id="voice_session_2")
    assert [m["content"] for m in repo.get_history("alice")] == ["chat message"]
    assert [
        m["content"] for m in repo.get_history("alice", thread_id="voice_session_1")
    ] == ["voice session message"]


def test_profile_persists_primary_speaker_link(tmp_path):
    from backend.memory.database import Database
    from backend.users.profiles import ProfileStore

    profiles = ProfileStore(Database(tmp_path / "speaker-link.db"))
    profiles.create("alice", "Alice")
    updated = profiles.update_voice_prefs(
        "alice",
        {"primary_speaker_id": "speaker_alice", "speaker_enrolled": True},
    )
    assert updated is not None
    assert updated.voice_prefs["primary_speaker_id"] == "speaker_alice"
    assert updated.voice_prefs["speaker_enrolled"] is True
