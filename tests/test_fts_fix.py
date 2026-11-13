"""Tests de la corrección FTS5 y recuperación de recuerdos."""

from __future__ import annotations

from backend.memory.database import Database
from backend.memory.fts import sanitize_fts_query, sanitize_recall_query
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService


# ---------- sanitize_fts_query ----------

def test_sanitize_removes_punctuation():
    assert sanitize_fts_query("¿Qué sabes de mí?") == "Qué OR sabes OR de OR mí"


def test_sanitize_keeps_unicode_accents():
    assert sanitize_fts_query("niño, acción, pingüino") == "niño OR acción OR pingüino"


def test_sanitize_empty_and_no_tokens():
    assert sanitize_fts_query("") == ""
    assert sanitize_fts_query("   ") == ""
    assert sanitize_fts_query("¿?!") == ""


def test_sanitize_removes_fts_operators():
    # AND/OR/NOT/NEAR son palabras reservadas de FTS5
    assert sanitize_fts_query('"hola" AND "adiós"') == "hola OR adiós"
    assert sanitize_fts_query("cerca NEAR lejos") == "cerca OR lejos"


# ---------- retrieve_for_context con puntuación ----------

def test_retrieve_with_punctuation_and_accents(tmp_path):
    svc = MemoryService(Database(tmp_path / "f.db"))
    svc.store_manual("alice", "name", "Ana María")
    # Query con ¿? y tildes: antes lanzaba OperationalError -> []
    items = svc.retrieve_for_context(
        "alice", "¿Cuál es el nombre de Ana María?", limit=5
    )
    assert any("Ana María" in i for i in items)


def test_retrieve_without_punctuation(tmp_path):
    svc = MemoryService(Database(tmp_path / "f.db"))
    svc.store_manual("alice", "goal", "aprender python")
    items = svc.retrieve_for_context("alice", "objetivo aprender python", limit=5)
    assert any("python" in i for i in items)


def test_retrieve_empty_query(tmp_path):
    svc = MemoryService(Database(tmp_path / "f.db"))
    assert svc.retrieve_for_context("alice", "", limit=5) == []
    assert svc.retrieve_for_context("alice", "¿?!", limit=5) == []


def test_pending_excluded_approved_included(tmp_path):
    svc = MemoryService(Database(tmp_path / "f.db"))
    svc.store_manual("alice", "aprobado", "valor aprobado")
    # Crear uno pendiente forzando source=inferred
    from backend.memory.service import MemoryCandidate
    svc._store_candidate(
        "alice",
        MemoryCandidate(key="pendiente", value="valor pendiente",
                        category="fact", confidence=0.5, source="inferred"),
        source_message_id=None, is_minor=False, allow_shared=False,
    )
    items = svc.retrieve_for_context("alice", "valor", limit=10)
    assert any("valor aprobado" in i for i in items)
    assert not any("valor pendiente" in i for i in items)


def test_isolation_between_users_fts(tmp_path):
    svc = MemoryService(Database(tmp_path / "f.db"))
    svc.store_manual("alice", "dato", "valor privado de alice")
    items = svc.retrieve_for_context("bob", "valor privado alice", limit=5)
    assert not any("valor privado de alice" in i for i in items)


# ---------- search_messages con puntuación ----------

def test_search_messages_with_punctuation(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "s.db"))
    repo.add_message("alice", "user", "me gusta el café con leche")
    repo.add_message("alice", "assistant", "anotado")
    results = repo.search_messages("alice", "¿Te gusta el café?", limit=5)
    assert any("café" in r for r in results)


def test_search_messages_empty_query(tmp_path):
    repo = MemoryRepository(Database(tmp_path / "s.db"))
    repo.add_message("alice", "user", "hola")
    assert repo.search_messages("alice", "", limit=5) == []
    assert repo.search_messages("alice", "¿?!", limit=5) == []


def test_recall_query_removes_conversational_stopwords():
    assert sanitize_recall_query("¿Qué hora es?") == "hora"
    assert sanitize_recall_query("¿Qué recuerdas de mí?") == ""
    query = sanitize_recall_query("¿Cuál es mi comida favorita?")
    assert "comida" in query
    assert "favorita" in query
    assert "favorite" in query
    assert "preference" in query




def test_context_recall_requires_two_matching_terms_for_multi_term_queries(tmp_path):
    svc = MemoryService(Database(tmp_path / "coverage.db"))
    # Coincidir solo con "comida" no basta para atribuir al usuario una
    # preferencia específica que la pregunta no está consultando.
    svc.store_manual("alice", "comida", "pizza", category="fact")
    assert svc.retrieve_for_context("alice", "comida favorita") == []


def test_common_question_words_do_not_recall_unrelated_memory(tmp_path):
    svc = MemoryService(Database(tmp_path / "stopwords.db"))
    svc.store_manual("alice", "favorite_food", "mi comida favorita es pizza")
    assert svc.retrieve_for_context("alice", "¿qué hora es?") == []
