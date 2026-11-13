"""Tests de optimización del sistema de memoria (comportamiento
conversacional tipo ChatGPT).

Cubre los 10 casos obligatorios:
1. Pregunta general sin menciones de recuerdos personales.
2. Pregunta relacionada recupera el recuerdo correcto.
3. Cambio de tema sin arrastre de recuerdos anteriores.
4. «¿Qué recuerdas?» recupera explícitamente.
5. Corrección del usuario prevalece sobre recuerdo anterior.
6. Recuerdos duplicados no se inyectan dos veces.
7. Consulta sin coincidencias funciona normalmente.
8. Conversación larga conserva continuidad sin repetir recuerdos.
9. El prompt instruye no anunciar la memoria.
10. La extracción no convierte comentarios pasajeros en recuerdos.
"""

from __future__ import annotations

import asyncio

import pytest

from backend.brain.context import build_messages
from backend.memory.conversation import ConversationManager, _is_memory_query
from backend.memory.database import Database
from backend.memory.extractor import extract_candidates
from backend.memory.repository import MemoryRepository
from backend.memory.service import MemoryService


class FakeBrain:
    """Cerebro falso que captura el system prompt recibido."""

    def __init__(self):
        self.systems: list[str] = []
        self.last_provider = "fake"
        self.last_provider_stats: dict = {}

    def describe(self):
        return "fake (test)"

    async def generate(self, messages, system=None):
        self.systems.append(system or "")
        return "respuesta de prueba", "fake"

    async def generate_stream(self, messages, system=None):
        self.systems.append(system or "")
        yield "respuesta"


def _make(tmp_path, user_id="u1"):
    db = Database(tmp_path / "test.db")
    repo = MemoryRepository(db)
    svc = MemoryService(db)
    brain = FakeBrain()
    conv = ConversationManager(repo, brain, memory_service=svc)
    return db, repo, svc, brain, conv


def _chat(conv, user_id, text):
    return asyncio.run(conv.chat(user_id, text))


def _system(brain):
    return brain.systems[-1]


# ----------------------------------------------------------------------
# 1. Pregunta general: sin recuerdos personales en el prompt
# ----------------------------------------------------------------------

def test_general_question_no_personal_memories(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    # Datos personales guardados que NO deben aparecer en una pregunta general
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    svc.store_manual("u1", "city", "Valparaíso", category="fact")
    repo.remember("u1", "favorite_color", "azul")
    _chat(conv, "u1", "¿qué hora es?")
    sys = _system(brain)
    assert "lasaña" not in sys
    assert "Valparaíso" not in sys
    assert "azul" not in sys
    db.close()


# ----------------------------------------------------------------------
# 2. Pregunta relacionada recupera el recuerdo correcto
# ----------------------------------------------------------------------

def test_related_question_retrieves_memory(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    _chat(conv, "u1", "¿cuál es mi comida favorita?")
    sys = _system(brain)
    assert "lasaña" in sys
    db.close()


def test_legacy_kv_is_only_loaded_on_explicit_memory_request(tmp_path):
    """El KV heredado carece de aprobación/procedencia y no entra automáticamente."""
    db, repo, svc, brain, conv = _make(tmp_path)
    repo.remember("u1", "favorite_color", "azul")
    repo.remember("u1", "wifi_network_hint", "router del salón")
    # Simular credenciales antiguas guardadas antes del nuevo filtro.
    db.execute(
        "INSERT INTO kv_store(namespace, key, value_json) VALUES(?,?,?)",
        ("user:u1", "wifi_password", '"secreto-antiguo"'),
    )
    _chat(conv, "u1", "¿cuál es mi color favorito?")
    assert "azul" not in _system(brain)
    assert "router" not in _system(brain)
    _chat(conv, "u1", "¿qué recuerdas de mí?")
    sys = _system(brain)
    assert "azul" in sys
    assert "router" in sys
    assert "MEMORIA LEGADA PRIVADA" in sys
    assert "secreto-antiguo" not in sys
    db.close()


# ----------------------------------------------------------------------
# 3. Cambio de tema: no arrastra recuerdos anteriores
# ----------------------------------------------------------------------

def test_topic_change_no_memory_drag(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    _chat(conv, "u1", "¿cuál es mi comida favorita?")
    assert "lasaña" in _system(brain)
    _chat(conv, "u1", "¿qué tiempo hace hoy?")
    assert "lasaña" not in _system(brain)
    db.close()


# ----------------------------------------------------------------------
# 4. «¿Qué recuerdas?» recupera explícitamente
# ----------------------------------------------------------------------

def test_explicit_memory_query(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    svc.store_manual("u1", "city", "Valparaíso", category="fact")
    assert _is_memory_query("¿qué recuerdas de mí?")
    _chat(conv, "u1", "¿qué recuerdas de mí?")
    sys = _system(brain)
    assert "lasaña" in sys
    assert "Valparaíso" in sys
    db.close()


# ----------------------------------------------------------------------
# 5. Corrección del usuario prevalece sobre recuerdo anterior
# ----------------------------------------------------------------------

def test_correction_prevails(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "city", "Valparaíso", category="fact")
    # El usuario corrige: nuevo valor explícito -> conflicto -> aprobar
    svc.process_user_message("u1", "recuerda que vivo en Santiago")
    conflict = [
        i for i in svc.list_memories("u1", status="conflict")
        if i.key == "city#alt"
    ]
    assert conflict, "la corrección debe generar un conflicto"
    svc.approve(conflict[0].id, "u1")
    # La corrección prevalece: la clave 'city' ahora devuelve Santiago
    # y el recuerdo anterior quedó superseded.
    assert svc.recall_key("u1", "city") == "Santiago"
    old = svc.recall_key("u1", "city")
    assert old != "Valparaíso"
    db.close()


# ----------------------------------------------------------------------
# 6. Duplicados no se inyectan dos veces
# ----------------------------------------------------------------------

def test_no_duplicate_injection(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    # kv_store con el mismo dato (duplicado legado)
    repo.remember("u1", "favorite_comida", "lasaña")
    _chat(conv, "u1", "¿cuál es mi comida favorita?")
    sys = _system(brain)
    assert sys.count("lasaña") == 1  # el KV heredado no se mezcla con memoria aprobada
    # build_messages dedup exacto
    _, msgs = build_messages([], memories=["a: 1", "a: 1", "b: 2"])
    assert msgs == []
    db.close()


def test_build_messages_dedup():
    system, _ = build_messages([], memories=["x: 1", "x: 1", "y: 2"])
    assert system.count("x: 1") == 1
    assert system.count("y: 2") == 1


# ----------------------------------------------------------------------
# 7. Consulta sin coincidencias funciona normalmente
# ----------------------------------------------------------------------

def test_no_match_query_works(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    reply = _chat(conv, "u1", "¿qué es la fotosíntesis?")
    assert reply["reply"] == "respuesta de prueba"
    sys = _system(brain)
    assert "lasaña" not in sys
    db.close()


# ----------------------------------------------------------------------
# 8. Conversación larga: continuidad sin repetir recuerdos
# ----------------------------------------------------------------------

def test_long_conversation_no_memory_repetition(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    # Varias preguntas sin relación con la comida
    for q in ["hola", "¿qué hora es?", "cuéntame algo", "¿cómo estás?"]:
        _chat(conv, "u1", q)
    # Ningún turno posterior a la pregunta de comida debe inyectarla
    for sys in brain.systems[1:]:
        assert "lasaña" not in sys, f"memoria arrastrada en: {sys[:80]}"
    db.close()


# ----------------------------------------------------------------------
# 9. El prompt instruye no anunciar la memoria
# ----------------------------------------------------------------------

def test_prompt_instructs_silent_memory(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "favorite:comida", "lasaña", category="preference")
    _chat(conv, "u1", "¿cuál es mi comida favorita?")
    sys = _system(brain)
    assert "NO lo menciones" in sys or "contexto silencioso" in sys.lower()
    assert "no lo enumeres" in sys.lower() or "no lo enumeres" in sys
    db.close()


def test_build_messages_memory_instruction():
    system, _ = build_messages([], memories=["x: 1"])
    assert "Contexto interno de memoria" in system
    assert "no lo enumeres" in system


# ----------------------------------------------------------------------
# 10. Extracción: comentarios pasajeros no se vuelven recuerdos
# ----------------------------------------------------------------------

def test_extraction_rejects_passing_comments():
    # Preguntas, bromas y comentarios sin sustancia -> sin candidatos
    assert extract_candidates("¿qué hora es?") == []
    assert extract_candidates("jaja qué gracioso") == []
    assert extract_candidates("ok vale") == []
    assert extract_candidates("quiero que analices el proyecto") == []
    # Hipótesis/opiniones se marcan como tales, no como hechos
    cands = extract_candidates("creo que el proyecto va bien")
    assert cands
    assert cands[0].resolved_epistemic() == "opinion"
    assert cands[0].resolved_kind() == "opinion"
    # Preferencia estable sí se extrae
    cands = extract_candidates("me gusta el café")
    assert cands
    assert cands[0].resolved_kind() == "preference"



def test_memory_recall_orders_by_full_text_relevance_not_recency_or_confidence(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    # Ambos recuerdos coinciden con "comida"; solo el primero coincide además
    # con "favorita". El registro menos pertinente tiene mayor confianza.
    svc.store_manual("u1", "comida_favorita", "lasaña", category="preference")
    svc.store_manual("u1", "comida", "pizza", category="fact")
    db.execute(
        "UPDATE memories SET confidence=0.99, updated_at='2999-01-01' WHERE key='comida'"
    )
    db.execute(
        "UPDATE memories SET confidence=0.50, updated_at='2000-01-01' WHERE key='comida_favorita'"
    )

    records = svc.retrieve_context_records("u1", "comida favorita", limit=5)
    assert records
    assert records[0]["key"] == "comida_favorita"
    db.close()


def test_memory_recall_does_not_rank_recency_above_relevance(tmp_path):
    db, repo, svc, brain, conv = _make(tmp_path)
    svc.store_manual("u1", "humor_negro", "prefiero humor negro", category="preference")
    svc.store_manual("u1", "proyecto_programacion", "desarrollo de software", category="project")
    db.execute(
        "UPDATE memories SET confidence=1.0, updated_at='2999-01-01' WHERE key='humor_negro'"
    )
    db.execute(
        "UPDATE memories SET confidence=0.4, updated_at='2000-01-01' WHERE key='proyecto_programacion'"
    )

    records = svc.retrieve_context_records("u1", "proyecto programacion software", limit=5)
    assert records
    assert records[0]["key"] == "proyecto_programacion"
    db.close()


def test_extraction_explicit_still_works():
    cands = extract_candidates("recuerda que vivo en Santiago")
    assert cands
    assert cands[0].source == "explicit"
    assert cands[0].value == "Santiago"
