"""Pruebas E6-M1: migración, extracción clasificada, aprobación,
contradicción sin sobrescritura, archivado, trazabilidad, aislamiento
y decisión por voz. Todo contra SQLite real (tmp_path), sin mocks."""

from __future__ import annotations

import sqlite3

import pytest

from backend.memory.database import Database
from backend.memory.extractor import extract_candidates, is_sensitive
from backend.memory.service import MemoryService


@pytest.fixture()
def service(tmp_path) -> MemoryService:
    return MemoryService(Database(tmp_path / "mem.db"))


# ---------------------------------------------------------------------------
# Migración aditiva
# ---------------------------------------------------------------------------

def test_fresh_db_has_e6_columns(tmp_path):
    db = Database(tmp_path / "mem.db")
    cols = {r[1] for r in db.query("PRAGMA table_info(memories)")}
    for c in ("kind", "importance", "epistemic", "valid_from", "valid_to",
              "last_confirmed_at", "supersedes_id", "entity_id", "archived_at"):
        assert c in cols, f"falta columna {c}"
    tables = {r[0] for r in db.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "memory_events" in tables


def test_migration_on_old_db(tmp_path):
    """Una BD pre-E6 (memories sin columnas nuevas) migra sin perder datos."""
    path = tmp_path / "old.db"
    con = sqlite3.connect(str(path))
    con.executescript("""
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'private',
            category TEXT NOT NULL DEFAULT 'fact', key TEXT NOT NULL,
            value TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0.5,
            status TEXT NOT NULL DEFAULT 'pending',
            source TEXT NOT NULL DEFAULT 'inferred',
            source_message_id INTEGER,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(owner_id, scope, key));
        INSERT INTO memories(owner_id,scope,category,key,value,status,source)
        VALUES('alice','private','fact','name','Diego','approved','explicit');
    """)
    con.commit(); con.close()

    db = Database(path)  # ejecuta _migrate
    row = db.query_one("SELECT * FROM memories WHERE key='name'")
    assert row["value"] == "Diego" and row["status"] == "approved"
    cols = {r[1] for r in db.query("PRAGMA table_info(memories)")}
    assert "kind" in cols and "archived_at" in cols
    # Segunda apertura: idempotente, no falla por columna duplicada
    db2 = Database(path)
    assert db2.query_one("SELECT COUNT(*) c FROM memories")["c"] == 1


# ---------------------------------------------------------------------------
# Extracción clasificada (E6-M1)
# ---------------------------------------------------------------------------

def test_extract_fact_name():
    c = extract_candidates("Me llamo Diego")
    assert len(c) == 1
    assert c[0].kind == "fact" and c[0].importance == "high"
    assert c[0].epistemic == "inferred"


def test_extract_preference():
    c = extract_candidates("Me gusta el café")
    assert c and c[0].kind == "preference"


def test_extract_goal_not_request():
    # "quiero que..." es instrucción, NO objetivo
    assert extract_candidates("Quiero que empieces a recordar quién soy") == []
    c = extract_candidates("Mi objetivo es aprender robótica")
    assert c and c[0].kind == "goal"


def test_extract_decision():
    c = extract_candidates("Decidí usar Fish Audio para la voz")
    assert c and c[0].kind == "decision" and c[0].epistemic == "confirmed"


def test_extract_opinion_not_fact():
    c = extract_candidates("Creo que el diseño está bien")
    assert c and c[0].kind == "opinion" and c[0].epistemic == "opinion"


def test_extract_hypothesis():
    c = extract_candidates("Quizás el problema sea el driver")
    assert c and c[0].kind == "hypothesis" and c[0].epistemic == "hypothesis"


def test_discard_questions():
    assert extract_candidates("¿Me llamo Diego?") == []
    assert extract_candidates("¿Cuál es mi nombre?") == []
    assert extract_candidates("Me gusta el café?") == []


def test_discard_instructions():
    assert extract_candidates("Revisa el estado del sistema") == []
    assert extract_candidates("Analiza los logs del servidor") == []
    assert extract_candidates("Quiero que dividas el trabajo en pasos") == []
    assert extract_candidates("Busca en la memoria quién soy") == []


def test_discard_agent_task_mid_sentence():
    # Caso real de la auditoría E6-1.1
    txt = ("JARVIS, realiza un análisis de las capacidades actuales de tu "
           "propio agente. Divide el trabajo en varios pasos y no modifiques archivos.")
    assert extract_candidates(txt) == []


def test_discard_code():
    assert extract_candidates("def hello():\n    return 'x'") == []
    assert extract_candidates("```python\nimport os\n```") == []


def test_discard_junk_values():
    assert extract_candidates("me gusta y") == []
    assert extract_candidates("me gusta que") == []


def test_explicit_still_works():
    c = extract_candidates("Recuerda que me gusta el café")
    assert c and c[0].source == "explicit" and c[0].epistemic == "confirmed"


def test_sensitive_still_blocked():
    assert extract_candidates("mi contraseña es hunter2") == []
    assert is_sensitive("api_key=abc123")


# ---------------------------------------------------------------------------
# Persistencia y estados
# ---------------------------------------------------------------------------

def test_pending_then_approve(service):
    items = service.process_user_message("alice", "Me gusta el chocolate")
    assert items[0].status == "pending"
    assert items[0].kind == "preference"
    approved = service.approve(items[0].id, "alice")
    assert approved.status == "approved"
    assert approved.last_confirmed_at is not None


def test_reject_keeps_others(service):
    a = service.process_user_message("alice", "Me gusta el chocolate")
    b = service.process_user_message("alice", "Me gusta el té")
    service.reject(a[0].id, "alice")
    assert service.get_memory(b[0].id, "alice").status == "pending"


def test_archive_unarchive(service):
    items = service.process_user_message("alice", "Recuerda que vivo en Santiago")
    mid = items[0].id
    assert items[0].status == "approved"
    arch = service.archive(mid, "alice")
    assert arch.archived_at is not None
    # Archivada: no se recupera como vigente
    assert service.recall_key("alice", "city") is None
    # Sigue existiendo como historial
    assert service.get_memory(mid, "alice") is not None
    un = service.unarchive(mid, "alice")
    assert un.archived_at is None
    assert service.recall_key("alice", "city") == "Santiago"


def test_archive_requires_approved(service):
    items = service.process_user_message("alice", "Me gusta el café")
    assert service.archive(items[0].id, "alice") is None  # pending no archivable


# ---------------------------------------------------------------------------
# Contradicción: nunca sobrescribir confirmados
# ---------------------------------------------------------------------------

def test_contradiction_does_not_overwrite_approved(service):
    service.process_user_message("alice", "Recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "Recuerda que vivo en Valpo")
    # El confirmado sigue intacto
    base = service.recall_key("alice", "city")
    assert base == "Santiago"
    # El candidato contradictorio queda en conflict (clave #alt)
    assert items[0].status == "conflict"
    assert items[0].key.endswith("#alt")


def test_contradiction_reject_keeps_original(service):
    service.process_user_message("alice", "Recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "Recuerda que vivo en Valpo")
    service.reject(items[0].id, "alice")
    assert service.recall_key("alice", "city") == "Santiago"


def test_contradiction_approve_replaces(service):
    service.process_user_message("alice", "Recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "Recuerda que vivo en Valpo")
    alt_id = items[0].id
    approved = service.approve(alt_id, "alice")
    assert approved.status == "approved"
    assert approved.key == "city"  # recupera la clave base
    assert service.recall_key("alice", "city") == "Valpo"
    # El anterior queda superseded (historial conservado)
    old = service._db.query_one(
        "SELECT * FROM memories WHERE owner_id='alice' AND key LIKE 'city#old%'")
    assert old is not None and old["status"] == "superseded"
    assert old["value"] == "Santiago"


# ---------------------------------------------------------------------------
# Dedup y trazabilidad
# ---------------------------------------------------------------------------

def test_dedup_same_value(service):
    service.process_user_message("alice", "Recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "Recuerda que vivo en Santiago")
    # Mismo contenido: no duplica ni contradice
    assert service.recall_key("alice", "city") == "Santiago"
    rows = service._db.query(
        "SELECT COUNT(*) c FROM memories WHERE owner_id='alice' AND key='city'")
    assert rows[0]["c"] == 1


def test_traceability_source_message(service):
    items = service.process_user_message(
        "alice", "Recuerda que me gusta el café", source_message_id=42)
    assert items[0].source_message_id == 42
    events = service.list_events("alice", memory_id=items[0].id)
    assert any(e["event"] == "proposed" for e in events)


def test_events_logged(service):
    items = service.process_user_message("alice", "Me gusta el té")
    mid = items[0].id
    service.approve(mid, "alice")
    events = [e["event"] for e in service.list_events("alice", memory_id=mid)]
    assert "proposed" in events and "approved" in events


# ---------------------------------------------------------------------------
# Aislamiento
# ---------------------------------------------------------------------------

def test_user_isolation(service):
    service.process_user_message("alice", "Recuerda que vivo en Santiago")
    assert service.recall_key("bob", "city") is None
    assert all(i.key != "city" for i in service.list_memories("bob"))
    # bob no puede aprobar el recuerdo de alice
    mid = service.list_memories("alice")[0].id
    assert service.approve(mid, "bob") is None


# ---------------------------------------------------------------------------
# Decisión por voz
# ---------------------------------------------------------------------------

def _propose(service, user="alice"):
    items = service.process_user_message(user, "Me gusta el chocolate")
    prop = service.propose_for_voice(user, items)
    return prop


def test_voice_approve(service):
    prop = _propose(service)
    assert prop is not None
    d = service.handle_voice_decision("alice", "Sí, recuérdalo")
    assert d["action"] == "approved"
    assert service.get_memory(prop.id, "alice").status == "approved"


def test_voice_reject(service):
    prop = _propose(service)
    d = service.handle_voice_decision("alice", "No, olvídalo")
    assert d["action"] == "rejected"
    assert service.get_memory(prop.id, "alice").status == "rejected"


def test_voice_ambiguous_not_approved(service):
    prop = _propose(service)
    # «claro» solo NO aprueba
    assert service.handle_voice_decision("alice", "Claro") is None
    assert service.get_memory(prop.id, "alice").status == "pending"
    # «bueno» solo tampoco
    assert service.handle_voice_decision("alice", "Bueno") is None
    assert service.get_memory(prop.id, "alice").status == "pending"


def test_voice_correct_then_approve(service):
    prop = _propose(service)
    d = service.handle_voice_decision("alice", "No, quise decir vainilla")
    assert d["action"] == "corrected"
    assert service.get_memory(prop.id, "alice").value == "vainilla"
    # Sigue pendiente; ahora sí aprueba
    d2 = service.handle_voice_decision("alice", "Sí, recuérdalo")
    assert d2["action"] == "approved"


def test_voice_no_pending_returns_none(service):
    assert service.handle_voice_decision("alice", "Sí, recuérdalo") is None


def test_voice_proposal_single(service):
    # Varios candidatos -> solo UNO propuesto por turno
    items = service.process_user_message(
        "alice", "Me gusta el café y me gusta el té")
    # (el extractor puede devolver 1 o 2; la propuesta es única)
    prop = service.propose_for_voice("alice", items)
    assert prop is not None
    assert service.pending_voice_proposal("alice").id == prop.id
