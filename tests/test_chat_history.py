"""Tests: historial persistente del CHAT (sin duplicados, con ids y orden)."""

from __future__ import annotations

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


def test_history_empty(client):
    r = client.get("/chat/history", params={"user_id": "default"})
    assert r.status_code == 200
    assert r.json()["messages"] == []


def test_history_persists_and_orders(client):
    # Simular mensajes vía el endpoint de chat (modo chat forzado)
    client.post("/chat", json={"user_id": "default", "message": "hola", "mode": "chat"})
    client.post("/chat", json={"user_id": "default", "message": "¿cómo estás?", "mode": "chat"})
    r = client.get("/chat/history", params={"user_id": "default", "limit": 50})
    msgs = r.json()["messages"]
    assert len(msgs) >= 4  # 2 user + 2 assistant
    roles = [m["role"] for m in msgs]
    # Orden cronológico: user, assistant, user, assistant
    assert roles[:4] == ["user", "assistant", "user", "assistant"]
    # Ids únicos y crecientes
    ids = [m["id"] for m in msgs]
    assert len(ids) == len(set(ids))
    assert ids == sorted(ids)
    # Contenido
    assert msgs[0]["content"] == "hola"
    assert msgs[2]["content"] == "¿cómo estás?"


def test_history_isolated_per_user(client):
    client.post("/chat", json={"user_id": "ana", "message": "secreto de ana", "mode": "chat"})
    r_default = client.get("/chat/history", params={"user_id": "default"})
    r_ana = client.get("/chat/history", params={"user_id": "ana"})
    assert all("secreto de ana" not in m["content"] for m in r_default.json()["messages"])
    assert any("secreto de ana" in m["content"] for m in r_ana.json()["messages"])


def test_history_no_duplicates_after_restart(tmp_path):
    """Los mensajes persisten en SQLite y no se duplican al reconstruir."""
    from backend.memory.database import Database
    from backend.memory.repository import MemoryRepository

    db_path = tmp_path / "jarvis.db"
    db1 = Database(db_path)
    mem1 = MemoryRepository(db1)
    mem1.add_message("default", "user", "uno")
    mem1.add_message("default", "assistant", "dos")
    db1.close()

    db2 = Database(db_path)
    mem2 = MemoryRepository(db2)
    msgs = mem2.list_messages("default", limit=50)
    assert [m["content"] for m in msgs] == ["uno", "dos"]
    db2.close()
