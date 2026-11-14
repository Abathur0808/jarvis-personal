"""Pruebas de la API HTTP: chat, memoria y usuarios."""

from __future__ import annotations

import pytest


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_chat_echo(client):
    resp = client.post(
        "/chat", json={"user_id": "alice", "message": "hola JARVIS"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "echo"
    assert "hola JARVIS" in data["reply"]


def test_chat_keeps_context(client):
    client.post("/chat", json={"user_id": "alice", "message": "me llamo Ana"})
    client.post("/chat", json={"user_id": "alice", "message": "¿cómo me llamo?"})
    # El historial debe tener 4 mensajes (2 turnos)
    resp = client.get("/memory/alice/search?q=Ana")
    assert resp.status_code == 200


def test_memory_remember_and_recall(client):
    resp = client.post(
        "/memory/alice/remember",
        json={"key": "color", "value": "azul"},
    )
    assert resp.status_code == 200

    resp = client.get("/memory/alice")
    assert resp.json()["memories"]["color"] == "azul"

    # bob no ve la memoria privada de alice
    resp = client.get("/memory/bob")
    assert "color" not in resp.json()["memories"]


def test_api_rejects_sensitive_legacy_memory(client):
    resp = client.post(
        "/memory/alice/remember",
        json={"key": "wifi_password", "value": "Casa2024"},
    )
    assert resp.status_code == 422


def test_api_does_not_overwrite_existing_profile(client):
    first = client.post(
        "/users", json={"user_id": "same", "display_name": "Original"}
    )
    second = client.post(
        "/users", json={"user_id": "same", "display_name": "Changed"}
    )
    assert first.status_code == 201
    assert second.status_code == 409
    assert client.get("/users/same").json()["display_name"] == "Original"


def test_shared_memory(client):
    # El test provisiona admins directamente: el endpoint público no permite
    # que un usuario se autoasigne privilegios.
    client.app.state.profiles.create("alice", "Alice", permissions="admin")
    client.app.state.profiles.create("bob", "Bob", permissions="admin")
    created = client.post(
        "/memory/alice/remember",
        json={"key": "wifi", "value": "Casa2024", "shared": True},
    )
    assert created.status_code == 200
    resp = client.get("/memory/bob?shared=true")
    assert resp.status_code == 200
    assert resp.json()["memories"]["wifi"] == "Casa2024"


def test_shared_memory_requires_adult_admin_profile(client):
    client.app.state.profiles.create("alice", "Alice", permissions="admin")
    client.app.state.profiles.create("child", "Child", is_minor=True, permissions="restricted")
    created = client.app.state.memory_service.store_manual(
        "alice", "family_note", "nota del hogar", scope="shared"
    )

    assert client.get("/memory/child?shared=true").status_code == 403
    assert client.post(
        "/memory/child/remember",
        json={"key": "unauthorized", "value": "no", "shared": True},
    ).status_code == 403
    assert client.get("/memory/child/items").json()["items"] == []
    assert client.post(
        f"/memory/child/memories/{created.id}/archive"
    ).status_code == 404
    assert client.delete(
        f"/memory/child/memories/{created.id}"
    ).status_code == 404


def test_api_cannot_self_assign_admin(client):
    resp = client.post(
        "/users",
        json={"user_id": "self_admin", "display_name": "Admin", "permissions": "admin"},
    )
    assert resp.status_code == 403


def test_users_crud(client):
    resp = client.post(
        "/users",
        json={
            "user_id": "pedro",
            "display_name": "Pedro",
            "is_minor": True,
            "permissions": "restricted",
        },
    )
    assert resp.status_code == 201

    resp = client.get("/users/pedro")
    assert resp.json()["display_name"] == "Pedro"
    assert resp.json()["is_minor"] is True

    # menor no puede ser admin
    resp = client.post(
        "/users",
        json={
            "user_id": "niño",
            "display_name": "Niño",
            "is_minor": True,
            "permissions": "admin",
        },
    )
    assert resp.status_code == 400


def test_forget_memory(client):
    client.post(
        "/memory/alice/remember", json={"key": "temp", "value": 1}
    )
    resp = client.delete("/memory/alice/remember/temp")
    assert resp.json()["ok"] is True
    resp = client.get("/memory/alice")
    assert "temp" not in resp.json()["memories"]


# ---------------- Fase 2: recuerdos estructurados ----------------

def test_chat_extracts_explicit_memory(client):
    resp = client.post(
        "/chat",
        json={"user_id": "alice", "message": "recuerda que me gusta el café"},
    )
    assert resp.status_code == 200
    items = client.get("/memory/alice/items").json()["items"]
    assert any(i["value"] == "me gusta el café" or "café" in i["value"] for i in items)


def test_memory_items_lifecycle(client):
    # Inferido -> pending
    client.post("/chat", json={"user_id": "alice", "message": "me gusta el té"})
    items = client.get("/memory/alice/items?status=pending").json()["items"]
    assert len(items) >= 1
    mid = items[0]["id"]

    # Aprobar
    resp = client.post(f"/memory/alice/memories/{mid}/approve")
    assert resp.status_code == 200
    assert resp.json()["memory"]["status"] == "approved"

    # Corregir
    resp = client.patch(
        f"/memory/alice/memories/{mid}", json={"value": "me encanta el té"}
    )
    assert resp.status_code == 200
    assert resp.json()["memory"]["value"] == "me encanta el té"

    # Eliminar
    resp = client.delete(f"/memory/alice/memories/{mid}")
    assert resp.status_code == 200


def test_minor_cannot_shared_via_api(client):
    client.post(
        "/users",
        json={
            "user_id": "kid",
            "display_name": "Kid",
            "is_minor": True,
            "permissions": "restricted",
        },
    )
    resp = client.post(
        "/memory/kid/remember",
        json={"key": "x", "value": "y", "shared": True},
    )
    assert resp.status_code == 403


# ---------------- Fase 3: voz ----------------

def test_voice_status(client):
    resp = client.get("/voice/status")
    assert resp.status_code == 200
    data = resp.json()
    # En CI sin micrófono el manager puede no crearse -> available False
    assert "state" in data


def test_voice_activation_requires_completed_onboarding(client):
    start = client.post("/voice/start")
    if start.status_code == 503:
        pytest.skip("voz no disponible")
    assert start.status_code == 409

    ptt = client.post("/voice/push-to-talk")
    assert ptt.status_code == 409


def test_voice_config(client):
    resp = client.get("/voice/config")
    if resp.status_code == 503:
        pytest.skip("voz no disponible")
    data = resp.json()
    assert data["wake_word"] == "jarvis"

    resp = client.post("/voice/config", json={"wake_mode": "manual"})
    assert resp.status_code == 200
    assert resp.json()["config"]["wake_mode"] == "manual"


def test_voice_devices(client):
    resp = client.get("/voice/devices")
    assert resp.status_code == 200
    body = resp.json()
    assert "inputs" in body and "outputs" in body


def test_brain_provider_change_does_not_disable_private_mode(client):
    # El cambio de proveedor no puede sacar a la aplicación del modo privado.
    client.app.state.brain.set_private_mode(True)

    response = client.post(
        "/brain/config",
        json={
            "provider": "gemini",
            "model": "gemini-3.8-flash",
            "fallback_providers": ["ollama", "echo"],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["private_mode"] is True
    assert "gemini" not in data["providers"]
    assert data["provider"] in {"ollama", "echo"}
