"""Pruebas de la capa de memoria: persistencia, FTS y aislamiento."""

from __future__ import annotations

from backend.memory.database import Database
from backend.memory.repository import MemoryRepository


def _repo(tmp_path) -> MemoryRepository:
    return MemoryRepository(Database(tmp_path / "test.db"))


def test_add_and_history(tmp_path):
    repo = _repo(tmp_path)
    repo.add_message("alice", "user", "hola")
    repo.add_message("alice", "assistant", "buenas")
    history = repo.get_history("alice")
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[0]["content"] == "hola"


def test_history_isolated_per_user(tmp_path):
    repo = _repo(tmp_path)
    repo.add_message("alice", "user", "mensaje privado de alice")
    repo.add_message("bob", "user", "hola bob")
    assert repo.get_history("alice")[0]["content"] == "mensaje privado de alice"
    assert all("alice" not in m["content"] for m in repo.get_history("bob"))


def test_fts_search(tmp_path):
    repo = _repo(tmp_path)
    repo.add_message("alice", "user", "me gusta el café")
    repo.add_message("alice", "assistant", "anotado")
    results = repo.search_messages("alice", "café")
    assert any("café" in r for r in results)


def test_remember_private_vs_shared(tmp_path):
    repo = _repo(tmp_path)
    repo.remember("alice", "color_favorito", "azul")
    repo.remember("alice", "wifi_network_name", "CasaWifi", shared=True)

    assert repo.recall("alice", "color_favorito") == "azul"
    # La memoria compartida es visible para otro usuario del hogar
    assert repo.recall("bob", "wifi_network_name", shared=True) == "CasaWifi"
    # Pero la privada de alice NO es visible para bob
    assert repo.recall("bob", "color_favorito") is None


def test_forget(tmp_path):
    repo = _repo(tmp_path)
    repo.remember("alice", "temp", "x")
    assert repo.forget("alice", "temp") is True
    assert repo.recall("alice", "temp") is None
    assert repo.forget("alice", "temp") is False


def test_legacy_kv_rejects_credentials(tmp_path):
    import pytest
    repo = _repo(tmp_path)
    with pytest.raises(ValueError, match="datos sensibles"):
        repo.remember("alice", "wifi_password", "Casa2024")
    with pytest.raises(ValueError, match="datos sensibles"):
        repo.remember("alice", "note", "mi contraseña es secreta")
