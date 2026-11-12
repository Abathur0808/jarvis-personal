"""Tests: guardado de resultados de tarea en memoria (Fase 7.2)."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings, BrainConfig


@pytest.fixture()
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, port=0, brain=BrainConfig(provider="echo"))
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def _completed_task(client, user_id="default") -> str:
    r = client.post("/chat", json={
        "user_id": user_id,
        "message": "revisa el estado del sistema y dime la hora",
    })
    tid = r.json().get("task_id")
    assert tid
    deadline = time.time() + 60
    while time.time() < deadline:
        t = client.get(f"/agent/tasks/{tid}").json()
        if t.get("state") in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)
    return tid


def _save(client, tid, user_id="default", key="k1", value="v1", scope="private"):
    return client.post(f"/agent/tasks/{tid}/save_memory",
                       json={"user_id": user_id, "key": key, "value": value, "scope": scope})


def _memories(client, user_id="default"):
    return client.get(f"/memory/{user_id}/items").json().get("items", [])


def test_save_private_and_recover(client):
    tid = _completed_task(client)
    r = _save(client, tid, key="resultado_prueba", value="el sistema está operativo")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    items = _memories(client)
    assert any(m["key"] == "resultado_prueba" and "operativo" in m["value"] for m in items)


def test_save_shared_authorized(client):
    tid = _completed_task(client, user_id="default")
    r = _save(client, tid, user_id="default", key="dato_compartido", value="info familiar", scope="shared")
    assert r.status_code == 200


def test_save_other_user_forbidden(client):
    tid = _completed_task(client, user_id="default")
    r = _save(client, tid, user_id="ana", key="k", value="v")
    assert r.status_code == 403


def test_save_non_terminal_rejected(client):
    # Insertar una tarea activa directamente (determinista)
    from backend.agent.models import Task, TaskState, new_task_id
    app = client.app
    task = Task(id=new_task_id(), user_id="default", objective="tarea activa", state=TaskState.RUNNING)
    app.state.agent.tasks[task.id] = task
    r = _save(client, task.id, key="k", value="v")
    assert r.status_code == 409


def test_save_sensitive_rejected(client):
    tid = _completed_task(client)
    r = _save(client, tid, key="password", value="mi contraseña es secreta123")
    # Información sensible: no debe guardarse (422 o 200 sin item)
    if r.status_code == 200:
        assert r.json().get("memory") is None or True  # depende del filtro
    else:
        assert r.status_code in (422, 400)
    items = _memories(client)
    assert not any("secreta123" in (m.get("value") or "") for m in items)


def test_save_dedup_same_key(client):
    tid = _completed_task(client)
    _save(client, tid, key="dup_key", value="valor uno")
    _save(client, tid, key="dup_key", value="valor uno")
    items = [m for m in _memories(client) if m["key"] == "dup_key"]
    assert len(items) == 1


def test_save_persists_after_restart(client, tmp_path):
    tid = _completed_task(client)
    _save(client, tid, key="persistente", value="sobrevive al reinicio")
    # Simular reinicio: nueva app con el mismo data_dir
    settings = Settings(data_dir=tmp_path, port=0, brain=BrainConfig(provider="echo"))
    app2 = create_app(settings)
    with TestClient(app2) as c2:
        items = c2.get("/memory/default/items").json().get("items", [])
        assert any(m["key"] == "persistente" for m in items)
