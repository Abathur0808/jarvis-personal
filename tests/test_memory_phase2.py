"""Pruebas de la Fase 2: extracción, persistencia y gestión de recuerdos."""

from __future__ import annotations

import pytest

from backend.memory.database import Database
from backend.memory.extractor import extract_candidates, is_sensitive
from backend.memory.service import MemoryService


@pytest.fixture()
def service(tmp_path) -> MemoryService:
    return MemoryService(Database(tmp_path / "mem.db"))


# ---------------- Extractor ----------------

def test_extract_explicit():
    cands = extract_candidates("recuerda que me gusta el café")
    assert len(cands) == 1
    assert cands[0].source == "explicit"
    assert cands[0].confidence >= 0.9


def test_extract_inferred_name():
    cands = extract_candidates("Hola, me llamo Carlos")
    assert any(c.key == "name" and c.value == "Carlos" for c in cands)


def test_extract_inferred_project():
    cands = extract_candidates("Estoy trabajando en el proyecto JARVIS")
    assert any(c.category == "project" for c in cands)


def test_extract_goal():
    cands = extract_candidates("Mi objetivo es aprender robótica")
    assert any(c.category == "goal" for c in cands)


def test_no_extract_sensitive():
    assert extract_candidates("mi contraseña es hunter2") == []
    assert extract_candidates("recuerda que mi api_key es abc123") == []
    assert is_sensitive("tarjeta 4111 1111 1111 1111")


# ---------------- Persistencia ----------------

def test_explicit_memory_persists_approved(service):
    items = service.process_user_message(
        "alice", "recuerda que me gusta el café"
    )
    assert len(items) == 1
    assert items[0].status == "approved"
    assert items[0].source == "explicit"


def test_inferred_memory_pending(service):
    items = service.process_user_message("alice", "me gusta el té")
    assert len(items) == 1
    assert items[0].status == "pending"


def test_memory_survives_restart(tmp_path):
    db_path = tmp_path / "mem.db"
    svc1 = MemoryService(Database(db_path))
    svc1.process_user_message("alice", "recuerda que vivo en Santiago")

    # Nueva instancia sobre la misma DB = "reinicio"
    svc2 = MemoryService(Database(db_path))
    items = svc2.list_memories("alice")
    assert any(i.value == "Santiago" for i in items)


# ---------------- Recuperación contextual ----------------

def test_retrieve_only_approved(service):
    service.process_user_message("alice", "recuerda que me gusta el café")
    service.process_user_message("alice", "me gusta el té")  # pending
    results = service.retrieve_for_context("alice", "café")
    assert any("café" in r for r in results)
    # el pendiente (té) no debe aparecer aunque coincida
    results_tea = service.retrieve_for_context("alice", "té")
    assert not any("té" in r for r in results_tea)


def test_retrieve_shared_visible_to_all(service):
    service.store_manual(
        "alice", "wifi", "Casa2024", scope="shared"
    )
    results = service.retrieve_for_context("bob", "wifi", allow_shared=True)
    assert any("Casa2024" in r for r in results)



def test_structured_shared_memory_requires_explicit_visibility_for_all_operations(service):
    item = service.store_manual(
        "alice", "house_rule", "cerrar la puerta", scope="shared"
    )

    assert service.list_memories("bob") == []
    assert service.get_memory(item.id, "bob") is None
    assert service.list_events("bob", memory_id=item.id) == []
    assert service.archive(item.id, "bob") is None
    assert service.delete(item.id, "bob") is False

    visible = service.get_memory(item.id, "bob", allow_shared=True)
    assert visible is not None
    assert service.list_memories("bob", include_shared=True)
    assert service.list_events("bob", memory_id=item.id, allow_shared=True)
    assert service.archive(item.id, "bob", allow_shared=True) is not None


def test_private_not_visible_to_others(service):
    service.store_manual("alice", "dato_familiar", "valor-x")
    assert service.retrieve_for_context("bob", "dato_familiar") == []
    # bob ni siquiera puede ver el item en su lista
    assert all(i.key != "dato_familiar" for i in service.list_memories("bob"))

def test_shared_memory_is_not_retrieved_without_explicit_permission(service):
    service.store_manual("alice", "wifi", "dato compartido", scope="shared")
    assert service.retrieve_for_context("bob", "wifi") == []
    assert service.retrieve_for_context("bob", "wifi", allow_shared=True) == ["wifi: dato compartido"]


def test_rejected_conflict_alternative_does_not_block_future_proposal(service):
    service.process_user_message("alice", "recuerda que vivo en Santiago")
    first = service.process_user_message("alice", "recuerda que vivo en Valparaíso")[0]
    assert first.status == "conflict"
    service.reject(first.id, "alice")
    second = service.process_user_message("alice", "recuerda que vivo en Antofagasta")[0]
    assert second.status == "conflict"
    assert second.key == "city#alt2"
    approved = service.approve(second.id, "alice")
    assert approved is not None and approved.status == "approved"
    assert service.recall_key("alice", "city") == "Antofagasta"


def test_correct_rejects_duplicate_key_without_mutating_memory(service):
    first = service.store_manual("alice", "city", "Santiago")
    service.store_manual("alice", "region", "Antofagasta")
    with pytest.raises(ValueError, match="ya existe"):
        service.correct(first.id, "alice", key="region")
    assert service.get_memory(first.id, "alice").key == "city"



# ---------------- Gestión ----------------

def test_approve_pending(service):
    items = service.process_user_message("alice", "me gusta el chocolate")
    mid = items[0].id
    assert items[0].status == "pending"
    approved = service.approve(mid, "alice")
    assert approved is not None and approved.status == "approved"


def test_reject_pending(service):
    items = service.process_user_message("alice", "me gusta el chocolate")
    rejected = service.reject(items[0].id, "alice")
    assert rejected is not None and rejected.status == "rejected"


def test_cannot_modify_others_private(service):
    items = service.process_user_message("alice", "recuerda que vivo en Santiago")
    mid = items[0].id
    assert service.approve(mid, "bob") is None
    assert service.delete(mid, "bob") is False


def test_correct_value(service):
    items = service.process_user_message("alice", "recuerda que vivo en Santiago")
    mid = items[0].id
    updated = service.correct(mid, "alice", value="Valparaíso")
    assert updated is not None and updated.value == "Valparaíso"


def test_delete_memory(service):
    items = service.process_user_message("alice", "recuerda que vivo en Santiago")
    mid = items[0].id
    assert service.delete(mid, "alice") is True
    assert service.get_memory(mid, "alice") is None


def test_contradiction_detected(service):
    service.process_user_message("alice", "recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "recuerda que vivo en Valpo")
    # El nuevo valor contradice al anterior -> conflict
    assert items[0].status == "conflict"


def test_minor_cannot_shared(service):
    items = service.process_user_message(
        "kid", "recuerda que me gusta jugar", is_minor=True,
        allow_shared=True,
    )
    assert all(i.scope == "private" for i in items)

def test_admin_read_permission_does_not_auto_share_personal_memories(service):
    items = service.process_user_message(
        "admin", "recuerda que me gusta el café", allow_shared=True,
    )
    assert len(items) == 1
    assert items[0].scope == "private"
    assert service.retrieve_context_records("other", "café", allow_shared=True) == []



def test_manual_store_sensitive_blocked(service):
    with pytest.raises(ValueError):
        service.store_manual("alice", "wifi_pass", "mi contraseña es x")
