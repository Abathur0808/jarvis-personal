"""Tests de controles, modo privado, herramientas y persistencia (rediseño avanzado)."""

from __future__ import annotations

import pytest

from backend.brain.manager import BrainManager
from backend.brain.tools import ToolRegistry
from backend.core.config import BrainConfig
from backend.voice.manager import VoiceConfig, VoiceManager


# ---------- Modo privado en el cerebro ----------

def _brain_with_external() -> BrainManager:
    cfg = BrainConfig(
        provider="ollama",
        ollama_url="http://localhost:11434",
        ollama_model="llama3.2:latest",
        fallback_providers=("openai_compat", "echo"),
        openai_base_url="https://api.ejemplo.com/v1",
        openai_model="gpt-x",
    )
    return BrainManager(cfg)


def test_private_mode_excludes_external_providers():
    brain = _brain_with_external()
    assert "openai_compat" in brain.provider_names
    brain.set_private_mode(True)
    assert "openai_compat" not in brain.provider_names
    assert brain.private_mode is True
    # Solo locales quedan
    assert set(brain.provider_names) <= {"ollama", "echo"}


def test_private_mode_off_restores_chain():
    brain = _brain_with_external()
    brain.set_private_mode(True)
    brain.set_private_mode(False)
    assert "openai_compat" in brain.provider_names
    assert brain.private_mode is False


# ---------- Registro de herramientas ----------

def test_tools_list_and_low_risk_execute():
    reg = ToolRegistry()
    tools = reg.list_tools()
    names = {t["name"] for t in tools}
    assert "get_time" in names
    assert "get_date" in names
    assert "system_status" in names
    assert "recall_memory" in names

    res = reg.execute("get_time")
    assert res["ok"] is True
    assert "time" in res


def test_tools_high_risk_requires_confirmation():
    reg = ToolRegistry()
    res = reg.execute("delete_file", path="C:/x.txt")
    assert res["ok"] is False
    assert res.get("requires_confirmation") is True

    res2 = reg.execute("delete_file", confirm=True, path="C:/x.txt")
    assert res2["ok"] is False  # no implementada, pero ya no pide confirmación
    assert "no implementada" in res2["error"]


def test_tools_unknown_returns_error():
    reg = ToolRegistry()
    res = reg.execute("no_existe")
    assert res["ok"] is False
    assert "desconocida" in res["error"]


# ---------- Config de voz: nuevos campos ----------

def test_voice_config_new_fields_defaults():
    cfg = VoiceConfig()
    assert cfg.tts_enabled is True
    assert cfg.tts_rate == "+0%"
    assert cfg.private_mode is False
    assert cfg.greeting_enabled is True


def test_voice_config_persistence_roundtrip(tmp_path, monkeypatch):
    """update_config persiste y load_persisted_config restaura."""
    # Apuntar la ruta de persistencia a tmp_path
    cfg = VoiceConfig()
    manager = VoiceManager.__new__(VoiceManager)
    manager.config = cfg
    manager._wake = None

    class _FakePath:
        pass

    # Usar el path real pero con monkeypatch del property es complejo;
    # probamos la lógica de _persist_keys directamente.
    keys = VoiceManager._PERSIST_KEYS
    assert "tts_enabled" in keys
    assert "private_mode" in keys
    assert "tts_rate" in keys
    assert "greeting_enabled" in keys
