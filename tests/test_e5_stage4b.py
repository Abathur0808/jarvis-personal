"""Tests E5 Etapa 4B: personalidad conductual + compromisos."""

from __future__ import annotations

from datetime import date, timedelta

from backend.brain.context import DEFAULT_SYSTEM_PROMPT
from backend.memory.commitments import (
    extract_commitments,
    commitments_for_context,
    _similarity,
)
from backend.memory.database import Database
from backend.memory.service import MemoryService


# ----------------------------------------------------------------------
# 4B-1: prompt de personalidad
# ----------------------------------------------------------------------

def test_prompt_has_five_sections():
    for section in ("IDENTIDAD:", "REGISTRO DE VOZ:", "CRITERIO:",
                    "PRESENCIA:", "CONTINUIDAD:"):
        assert section in DEFAULT_SYSTEM_PROMPT, section


def test_prompt_humor_rules():
    p = DEFAULT_SYSTEM_PROMPT
    assert "humor británico" in p
    assert "ironía fina" in p
    assert "no bromees en cada respuesta" in p
    assert "situaciones delicadas" in p
    assert "sarcasmo hostil" in p
    assert "muletillas" in p
    assert "sabe cuándo ser" in p


def test_prompt_criterio():
    p = DEFAULT_SYSTEM_PROMPT
    assert "discrepa respetuosamente" in p
    assert "Distingue hechos, hipótesis y opiniones" in p
    assert "no estás de acuerdo automáticamente" in p
    assert "no lo sé" in p


def test_prompt_presencia():
    p = DEFAULT_SYSTEM_PROMPT
    assert "no respondas siempre con listas" in p
    assert "frases genéricas" in p
    assert "la mejor respuesta es breve y callar" in p


def test_prompt_identity_rules_preserved():
    # Strings exigidos por test_identity.py
    for s in ("Tu nombre es Yarbis", "nunca el tuyo", "Me llamo Yarbis",
              "Usted se llama <nombre>", "primera y segunda persona",
              "memoria persistente", "Nunca afirmes que no tienes memoria",
              "recordatorios programados", "memoria conversacional",
              "recuerdos persistentes", "humor británico", "proactiva",
              "permisos"):
        assert s in DEFAULT_SYSTEM_PROMPT, s
    assert "Diego" not in DEFAULT_SYSTEM_PROMPT


# ----------------------------------------------------------------------
# 4B-2: extracción de compromisos
# ----------------------------------------------------------------------

def test_extract_tengo_que():
    c = extract_commitments("Tengo que terminar el informe mañana.")
    assert len(c) == 1
    assert c[0].action == "add"
    assert "informe" in c[0].description
    assert c[0].due == (date.today() + timedelta(days=1)).isoformat()


def test_extract_manana_voy_a():
    c = extract_commitments("Mañana voy a llamar al banco.")
    assert len(c) == 1
    assert "llamar al banco" in c[0].description


def test_extract_comprometi():
    c = extract_commitments("Me comprometí a entregar el proyecto el viernes.")
    assert len(c) == 1
    assert c[0].due is not None  # viernes -> fecha


def test_extract_no_puedo_olvidar():
    c = extract_commitments("No puedo olvidar que debo pagar la cuenta.")
    assert len(c) == 1
    assert "pagar la cuenta" in c[0].description


def test_extract_tengo_pendiente():
    c = extract_commitments("Tengo pendiente revisar el contrato.")
    assert len(c) == 1


def test_no_extract_questions():
    assert extract_commitments("¿Tengo que llamar al banco?") == []
    assert extract_commitments("¿Debo entregar el informe?") == []


def test_no_extract_wishes_hypotheticals():
    assert extract_commitments("Me gustaría terminar el informe.") == []
    assert extract_commitments("Ojalá pueda terminar el informe.") == []
    assert extract_commitments("Quizás tengo que llamar al banco.") == []


def test_no_extract_third_person():
    assert extract_commitments("Mi jefe tiene que entregar el informe.") == []
    assert extract_commitments("Mi hermano debe llamar al banco.") == []


def test_no_extract_examples_or_jokes():
    assert extract_commitments("Por ejemplo, tengo que llamar al banco.") == []
    assert extract_commitments("Ejemplo: debo entregar el informe.") == []


def test_no_invented_dates():
    c = extract_commitments("Tengo que llamar al banco.")
    assert c[0].due is None  # sin expresión temporal -> sin fecha


def test_extract_close_done():
    c = extract_commitments("Ya terminé el informe.")
    assert len(c) == 1
    assert c[0].action == "done"
    assert "informe" in c[0].description


def test_extract_close_cancelled():
    c = extract_commitments("Cancelé la reunión de mañana.")
    assert len(c) == 1
    assert c[0].action == "cancelled"


# ----------------------------------------------------------------------
# 4B-2: persistencia y dedup
# ----------------------------------------------------------------------

def _svc(tmp_path):
    return MemoryService(Database(tmp_path / "c.db"))


def test_commitment_persist_and_dedup(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que terminar el informe.")
    svc.process_commitments("u1", "Tengo que terminar el informe.")  # dup
    pend = svc.list_commitments("u1")
    assert len(pend) == 1


def test_commitment_close_updates_status(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que terminar el informe.")
    svc.process_commitments("u1", "Ya terminé el informe.")
    pend = svc.list_commitments("u1", status="pending")
    done = svc.list_commitments("u1", status="done")
    assert len(pend) == 0
    assert len(done) == 1


def test_commitment_persistence_across_reopen(tmp_path):
    db_path = tmp_path / "c.db"
    svc = MemoryService(Database(db_path))
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    # Reabrir
    svc2 = MemoryService(Database(db_path))
    pend = svc2.list_commitments("u1")
    assert len(pend) == 1
    assert "banco" in pend[0]["description"]


def test_commitments_isolated_per_user(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que llamar al banco.")
    assert svc.list_commitments("u2") == []


# ----------------------------------------------------------------------
# 4B-2: recuperación contextual selectiva
# ----------------------------------------------------------------------

def test_context_commitment_intent(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe.")
    out = svc.commitments_for_context("u1", "¿Qué me prometiste?")
    assert len(out) == 1
    assert "informe" in out[0]


def test_context_commitment_related(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe.")
    out = svc.commitments_for_context("u1", "¿Cómo va el informe?")
    assert len(out) == 1


def test_context_no_commitment_unrelated(tmp_path):
    svc = _svc(tmp_path)
    svc.process_commitments("u1", "Tengo que entregar el informe.")
    out = svc.commitments_for_context("u1", "¿Qué tiempo hace hoy?")
    assert out == []  # no interroga en conversaciones no relacionadas


def test_context_max_three(tmp_path):
    svc = _svc(tmp_path)
    for i in range(6):
        svc.process_commitments("u1", f"Tengo que hacer la tarea número {i}.")
    out = svc.commitments_for_context("u1", "¿Qué pendientes tengo?")
    assert len(out) <= 3


def test_similarity_helper():
    assert _similarity("terminar el informe", "terminar el informe") == 1.0
    assert _similarity("terminar el informe", "comprar pan") < 0.3
