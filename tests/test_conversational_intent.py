"""Tests: intención conversacional — saludos no ejecutan herramientas/agente."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings, BrainConfig
from backend.brain.context import DEFAULT_SYSTEM_PROMPT


@pytest.fixture()
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, port=0, brain=BrainConfig(provider="echo"))
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


GREETINGS = [
    "Hola.",
    "Hola, ¿cómo estás?",
    "Buenos días.",
    "Buenas tardes.",
    "¿Qué tal, JARVIS?",
    "¿Cómo va todo?",
    "Gracias.",
    "Jajaja.",
    "Qué bueno.",
    "Cuéntame algo.",
]


@pytest.mark.parametrize("msg", GREETINGS)
def test_greetings_do_not_create_agent_tasks(client, msg):
    r = client.post("/chat", json={"user_id": "default", "message": msg, "mode": "auto"})
    assert r.status_code == 200
    body = r.json()
    assert body.get("provider") != "agent", f"{msg!r} no debe ir al agente"
    assert not body.get("task_id")


def test_explicit_status_query_uses_agent(client):
    r = client.post(
        "/chat",
        json={"user_id": "default", "message": "Revisa el estado completo de tu sistema", "mode": "auto"},
    )
    body = r.json()
    assert body.get("provider") == "agent"
    assert body.get("task_id")


def test_explicit_memory_query_uses_agent(client):
    r = client.post(
        "/chat",
        json={"user_id": "default", "message": "Busca prueba_manual en tu memoria", "mode": "auto"},
    )
    body = r.json()
    assert body.get("provider") == "agent"


def test_system_prompt_has_conversational_guidance():
    p = DEFAULT_SYSTEM_PROMPT.lower()
    assert "conversación natural" in p
    assert "sin informes técnicos" in p
    assert "solo se menciona cuando el usuario lo pide explícitamente" in p


def test_greeting_reply_is_conversational_not_technical(client):
    """Con proveedor echo la respuesta es determinista; lo importante es que
    NO se cree tarea de agente ni se invoquen herramientas."""
    r = client.post("/chat", json={"user_id": "default", "message": "Hola, ¿cómo estás?", "mode": "auto"})
    body = r.json()
    assert body.get("provider") != "agent"
    # El historial no debe contener resúmenes de system_status tras el saludo
    h = client.get("/chat/history", params={"user_id": "default", "limit": 4}).json()["messages"]
    last_assistant = [m for m in h if m["role"] == "assistant"][-1]
    assert "whisper" not in last_assistant["content"].lower() or "estado" not in last_assistant["content"].lower()
