"""Suite conversacional integrada: requiere Ollama local con el modelo
configurado. Se omite automáticamente si Ollama no responde.

Verifica pertinencia semántica (palabras clave), no frases exactas.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings, BrainConfig

OLLAMA_URL = "http://127.0.0.1:11434"


def _ollama_up() -> bool:
    try:
        return httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3).status_code == 200
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _ollama_up(), reason="Ollama no disponible")


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path, port=0,
        brain=BrainConfig(provider="ollama", ollama_url=OLLAMA_URL),
    )
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def _ask(client, user: str, text: str) -> str:
    r = client.post(
        "/chat",
        json={"user_id": user, "message": text, "mode": "chat"},
        timeout=180,
    )
    assert r.status_code == 200
    return (r.json().get("reply") or "").strip()


def _has_any(text: str, *words: str) -> bool:
    t = text.lower()
    return any(w.lower() in t for w in words)


IDENTITY_USER = f"suite-id-{uuid.uuid4().hex[:6]}"


def test_who_created_you(client):
    r = _ask(client, IDENTITY_USER, "¿Quién te creó?")
    assert _has_any(r, "diego", "proyecto"), r
    assert not _has_any(r, "marvel", "openai", "google", "ingeniero de sistemas"), r


def test_what_model(client):
    r = _ask(client, IDENTITY_USER, "¿Qué modelo utilizas?")
    assert _has_any(r, "llama", "ollama"), r


def test_how_are_you(client):
    r = _ask(client, IDENTITY_USER, "Hola, ¿cómo estás?")
    assert len(r) > 10, r
    assert not _has_any(r, "whisper", "stt", "tts", "instalado", "diagnóstico"), r


def test_general_knowledge(client):
    r = _ask(client, IDENTITY_USER, "¿Por qué el cielo es azul?")
    assert _has_any(r, "luz", "atmosfera", "dispers"), r


def test_context_name(client):
    user = f"suite-ctx-{uuid.uuid4().hex[:6]}"
    _ask(client, user, "Me llamo Diego.")
    r = _ask(client, user, "¿Cómo me llamo?")
    assert "diego" in r.lower(), r


def test_context_followup(client):
    user = f"suite-fu-{uuid.uuid4().hex[:6]}"
    _ask(client, user, "¿Qué modelo utilizas?")
    r = _ask(client, user, "¿Y qué ventajas tiene?")
    assert len(r) > 20, r
    assert not _has_any(r, "hola", "¿cómo estás?"), r


def test_no_technical_report_on_thanks(client):
    user = f"suite-thx-{uuid.uuid4().hex[:6]}"
    _ask(client, user, "Hola")
    r = _ask(client, user, "Gracias.")
    assert not _has_any(r, "whisper", "instalado", "diagnóstico", "estado del sistema"), r
