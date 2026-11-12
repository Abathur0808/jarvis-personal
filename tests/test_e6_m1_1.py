"""Pruebas E6-M1.1: extracción natural, integridad de pendientes,
propuesta de voz independiente del turno, TTL/cooldown y autorización
explícita. SQLite real (tmp_path), sin mocks."""

from __future__ import annotations

import time

import pytest

from backend.memory.database import Database
from backend.memory.extractor import extract_candidates
from backend.memory.service import MemoryService


@pytest.fixture()
def service(tmp_path) -> MemoryService:
    return MemoryService(Database(tmp_path / "mem.db"))


# ---------------------------------------------------------------------------
# Extracción natural (positivas)
# ---------------------------------------------------------------------------

def test_extract_wake_word_quiere_que_recuerdes_estacion():
    c = extract_candidates(
        "JARVIS, quiero que recuerdes que mi estación favorita del año es el otoño."
    )
    assert len(c) == 1
    assert c[0].key == "favorite:estacion"
    assert c[0].value == "el otoño"
    assert c[0].source == "explicit"
    assert c[0].epistemic == "confirmed"


def test_extract_comida_favorita_son():
    c = extract_candidates("Mi comida favorita son las empanadas de pino.")
    assert c and c[0].key == "favorite:comida"
    assert c[0].value == "las empanadas de pino"


def test_extract_recuerda_prefiero():
    c = extract_candidates("Recuerda que prefiero trabajar de noche.")
    assert c and c[0].key == "prefers:trabajar_de_noche"
    assert c[0].source == "explicit"


def test_extract_perro_se_llama():
    c = extract_candidates("Mi perro se llama Max.")
    assert c and c[0].key == "pet_name" and c[0].value == "Max"


def test_extract_quiero_que_recuerdes_sin_wake():
    c = extract_candidates("Quiero que recuerdes que vivo en Santiago.")
    assert c and c[0].key == "city" and c[0].source == "explicit"


def test_extract_a_partir_de_ahora():
    c = extract_candidates("A partir de ahora prefiero el café sin azúcar.")
    assert c and c[0].key.startswith("prefers:")


def test_extract_recuerdes_subjuntivo():
    c = extract_candidates("JARVIS, que recuerdes mi color favorito es el azul.")
    # «que recuerdes» no es prefijo explícito; la vía inferida debe capturar
    # el favorito igualmente.
    assert c and c[0].key == "favorite:color"


# ---------------------------------------------------------------------------
# Extracción natural (negativas)
# ---------------------------------------------------------------------------

def test_extract_negative_question():
    assert extract_candidates("JARVIS, ¿cuál es mi comida favorita?") == []


def test_extract_negative_instruction_third_party():
    assert extract_candidates(
        "Dile a mi hermano que recuerde comprar pan"
    ) == []


def test_extract_negative_code():
    assert extract_candidates("```python\nrecuerda = 1\n```") == []


def test_extract_negative_ambiguous():
    assert extract_candidates("JARVIS.") == []
    assert extract_candidates("ok") == []


# ---------------------------------------------------------------------------
# Integridad: pending nunca sobrescrito in-place
# ---------------------------------------------------------------------------

def test_pending_not_overwritten_new_value_creates_alt(service):
    items1 = service.process_user_message(
        "alice", "Mi comida favorita es el chocolate")
    assert items1[0].status == "pending"
    original_id, original_value = items1[0].id, items1[0].value

    items2 = service.process_user_message(
        "alice", "Mi comida favorita es la vainilla")
    # Nuevo valor -> conflicto #alt; el pending original intacto
    assert items2[0].status == "conflict"
    assert items2[0].key.endswith("#alt")
    base = service.get_memory(original_id, "alice")
    assert base.value == original_value
    assert base.status == "pending"
    # Evento con old/new
    events = service.list_events("alice", memory_id=original_id)
    assert any(e["event"] == "proposed" for e in events)
    alt_events = service.list_events("alice", memory_id=items2[0].id)
    assert any(e["event"] == "conflict_detected" for e in alt_events)


def test_pending_same_value_no_duplicate(service):
    i1 = service.process_user_message("alice", "Me gusta el chocolate")
    i2 = service.process_user_message("alice", "Me gusta el chocolate")
    assert i1[0].id == i2[0].id  # mismo recuerdo, sin duplicar


def test_approved_contradiction_still_conflict(service):
    service.process_user_message("alice", "recuerda que vivo en Santiago")
    items = service.process_user_message("alice", "recuerda que vivo en Valpo")
    assert items[0].status == "conflict"
    assert service.recall_key("alice", "city") == "Santiago"


def test_no_approved_without_authorization(service):
    service.process_user_message("alice", "Me gusta el chocolate")
    rows = service._db.query(
        "SELECT status FROM memories WHERE owner_id='alice'")
    assert all(r["status"] != "approved" for r in rows)


def test_correct_event_has_old_new(service):
    items = service.process_user_message("alice", "Me gusta el chocolate")
    service.correct(items[0].id, "alice", value="la vainilla")
    events = service.list_events("alice", memory_id=items[0].id)
    corr = [e for e in events if e["event"] == "corrected"][-1]
    detail = corr["detail"]
    assert "old_value" in detail and "new_value" in detail


# ---------------------------------------------------------------------------
# Propuesta de voz independiente del turno
# ---------------------------------------------------------------------------

def test_voice_proposal_recovers_recent_pending_without_candidates(service):
    # Turno 1: crea pendiente
    service.process_user_message("alice", "Me gusta el chocolate")
    # Turno 2: SIN candidatos nuevos -> items vacío
    prop = service.propose_for_voice("alice", [])
    assert prop is not None and prop.status == "pending"
    assert service._voice_pending["alice"]["memory_id"] == prop.id


def test_voice_proposal_not_repeated_within_cooldown(service):
    service.process_user_message("alice", "Me gusta el chocolate")
    p1 = service.propose_for_voice("alice", [])
    # Misma propuesta vigente: no se re-anuncia como nueva
    p2 = service.propose_for_voice("alice", [])
    assert p2 is None or p2.id != p1.id


def test_voice_proposal_expired_ttl_allows_reproposal(service):
    service.process_user_message("alice", "Me gusta el chocolate")
    p1 = service.propose_for_voice("alice", [])
    # Envejecer la propuesta más allá del TTL
    service._voice_pending["alice"]["ts"] = time.time() - 400
    service._voice_last_proposed["alice"]["ts"] = time.time() - 700
    p2 = service.propose_for_voice("alice", [])
    assert p2 is not None and p2.id == p1.id  # re-propuesta tras expiración


def test_voice_proposal_deterministic(service):
    service.process_user_message(
        "alice", "Me gusta el café y me gusta el té")
    p1 = service.propose_for_voice("alice", [])
    service2 = MemoryService(Database(service._db.path))
    # Mismo estado -> misma elección (ranking determinista)
    p2 = service2.propose_for_voice("alice", [])
    assert p1 is not None and p2 is not None and p1.id == p2.id


# ---------------------------------------------------------------------------
# Autorización explícita
# ---------------------------------------------------------------------------

def _propose(service):
    service.process_user_message("alice", "Me gusta el chocolate")
    return service.propose_for_voice("alice", [])


@pytest.mark.parametrize("text", ["Claro", "Bueno", "Sí", "Ya", "claro", "bueno"])
def test_voice_ambiguous_words_do_not_approve(service, text):
    prop = _propose(service)
    assert service.handle_voice_decision("alice", text) is None
    assert service.get_memory(prop.id, "alice").status == "pending"


@pytest.mark.parametrize("text", ["Sí, recuérdalo", "Guárdalo", "Apruébalo"])
def test_voice_explicit_approval(service, text):
    prop = _propose(service)
    d = service.handle_voice_decision("alice", text)
    assert d is not None and d["action"] == "approved"
    assert service.get_memory(prop.id, "alice").status == "approved"


def test_voice_expired_proposal_cannot_approve(service):
    prop = _propose(service)
    service._voice_pending["alice"]["ts"] = time.time() - 400
    assert service.handle_voice_decision("alice", "Sí, recuérdalo") is None
    assert service.get_memory(prop.id, "alice").status == "pending"


def test_voice_silence_no_decision(service):
    prop = _propose(service)
    assert service.handle_voice_decision("alice", "") is None
    assert service.handle_voice_decision("alice", "   ") is None
    assert service.get_memory(prop.id, "alice").status == "pending"
