"""Tests E5 Etapa 1: keep_alive en Ollama + prompt consolidado."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend.brain.context import (
    DEFAULT_SYSTEM_PROMPT,
    build_messages,
    identity_block,
)
from backend.brain.providers.ollama import OllamaProvider


def _run(coro):
    return asyncio.run(coro)


# ----------------------------------------------------------------------
# keep_alive
# ----------------------------------------------------------------------

def _capture_client(monkeypatch, stream_lines=None):
    """Fake httpx.AsyncClient que captura el payload JSON enviado."""
    captured = {}

    class FakeStreamResp:
        status_code = 200

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            for line in (stream_lines or []):
                yield line

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            captured["post"] = json
            return type("R", (), {
                "raise_for_status": lambda s: None,
                "json": lambda s: {"message": {"content": "ok"}},
            })()

        def stream(self, method, url, json=None):
            captured["stream"] = json
            return FakeStreamResp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    return captured


def test_keep_alive_in_generate(monkeypatch):
    cap = _capture_client(monkeypatch)
    p = OllamaProvider("http://x", "m", keep_alive="30m")
    _run(p.generate([{"role": "user", "content": "hola"}]))
    assert cap["post"]["keep_alive"] == "30m"
    assert cap["post"]["stream"] is False


def test_keep_alive_in_generate_stream(monkeypatch):
    cap = _capture_client(
        monkeypatch,
        stream_lines=[json.dumps({"message": {"content": "hola"}, "done": True})],
    )
    p = OllamaProvider("http://x", "m", keep_alive="30m")

    async def main():
        out = []
        async for tok in p.generate_stream([{"role": "user", "content": "hola"}]):
            out.append(tok)
        return out

    out = _run(main())
    assert out == ["hola"]
    assert cap["stream"]["keep_alive"] == "30m"
    assert cap["stream"]["stream"] is True


def test_keep_alive_default_30m():
    p = OllamaProvider("http://x", "m")
    assert p._keep_alive == "30m"


def test_brainmanager_passes_keep_alive():
    from backend.brain.manager import BrainManager
    from backend.core.config import BrainConfig
    bm = BrainManager(BrainConfig(
        provider="ollama", ollama_url="http://x",
        ollama_model="m", ollama_keep_alive="45m",
    ))
    prov = bm._providers[0]
    assert prov._keep_alive == "45m"


# ----------------------------------------------------------------------
# Prompt consolidado
# ----------------------------------------------------------------------

def test_identity_block_only_dynamic_facts():
    block = identity_block("ollama/llama3.2:latest")
    # Hechos dinámicos presentes
    assert "creado por Diego" in block
    assert "ollama/llama3.2:latest" in block
    assert "PROYECTO JARVIS" in block
    # Reglas de identidad NO duplicadas (viven en DEFAULT_SYSTEM_PROMPT)
    assert "Te llamas <nombre>" not in block
    assert "primera y segunda persona" not in block
    assert "Nunca afirmes que no tienes memoria" not in block


def test_default_prompt_keeps_identity_rules():
    # Reglas que los tests de identidad exigen
    for s in ("Tu nombre es Yarbis", "nunca el tuyo", "Me llamo Yarbis",
              "Usted se llama <nombre>", "primera y segunda persona",
              "memoria persistente", "Nunca afirmes que no tienes memoria",
              "recordatorios programados", "memoria conversacional",
              "recuerdos persistentes"):
        assert s in DEFAULT_SYSTEM_PROMPT, s
    assert "Diego" not in DEFAULT_SYSTEM_PROMPT


def test_default_prompt_personality_traits():
    # Rasgos exigidos por el usuario: humor británico, proactiva, permisos
    assert "humor británico" in DEFAULT_SYSTEM_PROMPT
    assert "proactiva" in DEFAULT_SYSTEM_PROMPT
    assert "permisos" in DEFAULT_SYSTEM_PROMPT


def test_consolidated_prompt_smaller():
    """El system total (identity + default) no debe crecer vs antes."""
    system = identity_block("ollama/m") + "\n\n" + DEFAULT_SYSTEM_PROMPT
    # E5 4B: el prompt creció a 5 secciones (~3500 chars default) por las
    # reglas de humor/criterio/presencia. E6-M1.1: +~300 chars por las
    # reglas de honestidad de recuerdos pending. E6-M1.2: +~430 chars por
    # el aislamiento semántico de memoria (etiquetas pending/histórico,
    # no intercambiar categorías). Umbral actualizado a 5600.
    assert len(system) < 5600


def test_build_messages_still_works():
    system, msgs = build_messages(
        [{"role": "user", "content": "hola"}],
        memories=["name: Diego"], user_name="Diego",
    )
    assert "name: Diego" in system
    assert "el usuario es Diego" in system
