"""Tests: recall_memory lee del store correcto (memories) con aislamiento."""

from __future__ import annotations

import pytest

from backend.memory.database import Database
from backend.memory.service import MemoryService
from backend.brain.tools import ToolRegistry


@pytest.fixture()
def db(tmp_path):
    return Database(tmp_path / "test.db")


@pytest.fixture()
def svc(db):
    return MemoryService(db)


def test_recall_key_private(svc):
    svc.store_manual("default", "prueba_manual_jarvis", "resultado correcto guardado", scope="private")
    assert svc.recall_key("default", "prueba_manual_jarvis") == "resultado correcto guardado"


def test_recall_key_other_user_cannot_see_private(svc):
    svc.store_manual("default", "dato_privado", "valor privado", scope="private")
    assert svc.recall_key("ana", "dato_privado") is None


def test_recall_key_shared_requires_permission(svc):
    svc.store_manual("default", "dato_familiar", "info compartida", scope="shared")
    assert svc.recall_key("ana", "dato_familiar") is None
    assert svc.recall_key("ana", "dato_familiar", allow_shared=True) == "info compartida"


def test_recall_key_pending_not_returned(svc):
    # Crear un recuerdo pending vía extractor (no manual)
    from backend.memory.extractor import MemoryCandidate
    cand = MemoryCandidate(key="pendiente", value="no aprobado", category="fact", confidence=0.5, source="inferred")
    svc._store_candidate("default", cand, source_message_id=None, is_minor=False, allow_shared=False)
    assert svc.recall_key("default", "pendiente") is None


def test_recall_key_missing_returns_none(svc):
    assert svc.recall_key("default", "no_existe") is None


def test_tool_recall_memory_with_user_id(svc):
    svc.store_manual("ana", "clave_ana", "valor de ana", scope="private")
    reg = ToolRegistry()
    reg.bind(voice_status=lambda: {}, memory_recall=lambda key, user_id=None: svc.recall_key(user_id or "default", key))
    # Con user_id correcto
    r = reg.execute("recall_memory", key="clave_ana", user_id="ana")
    assert r["ok"] is True and r["value"] == "valor de ana"
    # Sin user_id (fallback default): no debe ver el privado de ana
    r2 = reg.execute("recall_memory", key="clave_ana")
    assert r2["ok"] is False


def test_tool_recall_memory_missing_key(svc):
    reg = ToolRegistry()
    reg.bind(voice_status=lambda: {}, memory_recall=lambda key, user_id=None: svc.recall_key(user_id or "default", key))
    r = reg.execute("recall_memory", key="")
    assert r["ok"] is False
