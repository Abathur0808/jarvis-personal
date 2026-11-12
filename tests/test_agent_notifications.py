"""Tests: task_id estructurado y aislamiento SSE por usuario."""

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


def _wait_task(client, task_id: str, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"/agent/tasks/{task_id}")
        if r.status_code == 200 and r.json().get("state") in (
            "completed", "failed", "cancelled",
        ):
            return r.json()
        time.sleep(0.2)
    raise TimeoutError(task_id)


def test_chat_agent_response_has_task_id(client):
    r = client.post(
        "/chat",
        json={"user_id": "default", "message": "revisa el estado del sistema y dime la hora"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] == "agent"
    assert data.get("task_id"), "task_id estructurado ausente"
    _wait_task(client, data["task_id"])


def _run_task(client, user_id: str) -> str:
    r = client.post(
        "/agent/run",
        json={"user_id": user_id, "objective": "revisa el estado del sistema y dime la hora"},
    )
    assert r.status_code == 200, r.text
    return r.json()["task_id"]


def test_sse_fanout_isolates_users(client):
    """Las colas SSE por usuario solo contienen eventos de ese usuario."""
    app = client.app
    ta = _run_task(client, "ana")
    td = _run_task(client, "default")
    _wait_task(client, ta)
    _wait_task(client, td)
    time.sleep(0.3)  # dejar que los eventos lleguen a las colas

    events = app.state.agent_events
    # Sin suscriptores SSE activos en el test, las colas no existen hasta
    # que alguien se suscribe; verificamos el fan-out emitiendo eventos
    # directamente a través del manager y comprobando el aislamiento.
    subs_ana: list = []
    subs_def: list = []
    import asyncio as _aio
    q_ana = _aio.Queue()
    q_def = _aio.Queue()
    subs_ana.append(q_ana)
    subs_def.append(q_def)
    events["ana"] = subs_ana
    events["default"] = subs_def

    # Emitir un evento de finalización para cada usuario vía el manager
    ta_obj = app.state.agent.get(ta)
    td_obj = app.state.agent.get(td)
    app.state.agent._emit(ta_obj, "task_finished", state="completed", summary="ok ana")
    app.state.agent._emit(td_obj, "task_finished", state="completed", summary="ok default")

    ev_ana = [q_ana.get_nowait() for _ in range(q_ana.qsize())]
    ev_def = [q_def.get_nowait() for _ in range(q_def.qsize())]
    assert all(e.get("user_id") == "ana" for e in ev_ana)
    assert all(e.get("user_id") == "default" for e in ev_def)
    assert {e["task_id"] for e in ev_ana} == {ta}
    assert {e["task_id"] for e in ev_def} == {td}


def test_agent_events_include_user_id(client):
    app = client.app
    tid = _run_task(client, "ana")
    _wait_task(client, tid)
    task = app.state.agent.get(tid)
    for ev in task.events:
        assert ev.get("user_id") == "ana"
