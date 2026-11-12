"""Tests E5 Etapa 4C: recuperación fiable de compromisos + herramienta."""

from __future__ import annotations

from backend.brain.tools import ToolRegistry
from backend.memory.commitments import (
    commitments_block,
    commitment_intent,
)
from backend.memory.database import Database
from backend.memory.service import MemoryService


def _svc(tmp_path):
    return MemoryService(Database(tmp_path / "c.db"))


# ----------------------------------------------------------------------
# Bloque estructurado
# ----------------------------------------------------------------------

def test_intent_detection():
    assert commitment_intent("¿Qué me prometiste?")
    assert commitment_intent("¿Qué pendientes tengo?")
    assert commitment_intent("¿Debo algo?")
    assert not commitment_intent("¿Qué tiempo hace hoy?")
    assert not commitment_intent("Hola, ¿cómo estás?")


def test_block_lists_pending_with_status_and_due(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe el viernes.")
    block = svc.commitments_block("u1", "¿Qué compromisos tengo?")
    assert block is not None
    assert "COMPROMISOS DEL USUARIO" in block
    assert "[pending]" in block
    assert "entregar el informe" in block
    assert "vence" in block
    assert "Nunca inventes" in block


def test_block_distinguishes_done(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    svc.process_commitments("u1", "Ya terminé llamar al banco.")
    block = svc.commitments_block("u1", "¿Qué me prometiste?")
    assert block is not None
    assert "[done]" in block
    assert "llamar al banco" in block


def test_block_explicit_empty_when_intent_no_records(tmp_path):
    svc = _svc(tmp_path)
    block = svc.commitments_block("u1", "¿Qué compromisos tengo?")
    assert block is not None
    assert "No hay compromisos registrados" in block


def test_block_none_when_irrelevant(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe.")
    assert svc.commitments_block("u1", "¿Qué tiempo hace hoy?") is None
    assert svc.commitments_block("u1", "Hola") is None


def test_block_relevant_by_tokens(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe.")
    block = svc.commitments_block("u1", "¿Cómo va el informe?")
    assert block is not None
    assert "informe" in block


def test_block_never_invents(tmp_path):
    """El bloque solo contiene lo que está en SQLite."""
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    block = svc.commitments_block("u1", "¿Qué me prometiste?")
    assert "informe" not in block  # no existe -> no aparece
    assert "banco" in block


# ----------------------------------------------------------------------
# Herramienta tipada commitments_list
# ----------------------------------------------------------------------

def test_tool_registered():
    reg = ToolRegistry()
    names = [t["name"] for t in reg.list_tools()]
    assert "commitments_list" in names


def test_tool_lists_from_db(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    reg = ToolRegistry()
    reg.bind(
        voice_status=lambda: {},
        memory_recall=lambda *a, **k: None,
        commitments_list=lambda user_id=None, status="pending": (
            svc.list_commitments(user_id or "default", status=status)
        ),
    )
    res = reg.execute("commitments_list", user_id="u1", status="pending")
    assert res["ok"] is True
    assert len(res["commitments"]) == 1
    assert "banco" in res["commitments"][0]["description"]


def test_tool_all_statuses(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    svc.process_commitments("u1", "Ya terminé llamar al banco.")
    reg = ToolRegistry()
    reg.bind(
        voice_status=lambda: {},
        memory_recall=lambda *a, **k: None,
        commitments_list=lambda user_id=None, status="pending": (
            svc.list_commitments(user_id or "default", status=status)
        ),
    )
    res = reg.execute("commitments_list", user_id="u1", status="all")
    assert res["ok"] is True
    assert len(res["commitments"]["done"]) == 1
    assert len(res["commitments"]["pending"]) == 0


def test_tool_unbound_returns_error():
    reg = ToolRegistry()
    res = reg.execute("commitments_list", user_id="u1")
    assert res["ok"] is False
