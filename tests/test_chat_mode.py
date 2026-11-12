"""Tests: selector manual de modo CHAT/AGENTE en /chat."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings, BrainConfig


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path, port=0, brain=BrainConfig(provider="echo")
    )
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def test_mode_chat_skips_classifier(client):
    """mode=chat: mensaje con pinta de tarea NO crea tarea de agente."""
    r = client.post(
        "/chat",
        json={
            "user_id": "default",
            "message": "revisa el estado del sistema y dime la hora",
            "mode": "chat",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] != "agent"
    assert data.get("task_id") is None


def test_mode_agent_skips_classifier(client):
    """mode=agent: mensaje casual SÍ crea tarea de agente."""
    r = client.post(
        "/chat",
        json={"user_id": "default", "message": "hola, ¿qué tal?", "mode": "agent"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] == "agent"
    assert data.get("task_id")
    # Esperar finalización para no dejar tareas colgadas
    deadline = time.time() + 30
    while time.time() < deadline:
        t = client.get(f"/agent/tasks/{data['task_id']}").json()
        if t.get("state") in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)


def test_mode_auto_unchanged(client):
    """mode=auto (default): clasificador actual sigue funcionando."""
    r = client.post(
        "/chat",
        json={"user_id": "default", "message": "revisa el estado del sistema y dime la hora"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] == "agent"
    assert data.get("task_id")
    deadline = time.time() + 30
    while time.time() < deadline:
        t = client.get(f"/agent/tasks/{data['task_id']}").json()
        if t.get("state") in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)
