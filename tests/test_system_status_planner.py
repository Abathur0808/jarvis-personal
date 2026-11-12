"""Tests de regresión: system_status se planifica para consultas de estado."""

from __future__ import annotations

import asyncio
import json

from backend.agent.planner import _rule_plan, plan_objective
from backend.brain.tools import Tool, ToolRegistry


def _run(coro):
    return asyncio.run(coro)


def _registry():
    reg = ToolRegistry()
    for name in ("system_status", "get_time", "get_date", "recall_memory"):
        reg.register(Tool(name=name, description=name, risk="low", parameters={}, handler=lambda **kw: {"ok": True}))
    return reg


OBJECTIVE = ("Comprueba el estado completo de mi sistema. Revisa por separado el estado de voz, "
             "STT, TTS y cerebro Ollama. Indica si Whisper está instalado, si el modelo está "
             "descargado y si está cargado en memoria. No actives el micrófono ni modifiques "
             "ninguna configuración")


def test_rule_plan_system_status_for_full_objective():
    steps = _rule_plan(OBJECTIVE, _registry())
    assert any(s.tool == "system_status" for s in steps)


def test_llm_empty_plan_falls_back_to_rules():
    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": []})

    async def main():
        return await plan_objective(OBJECTIVE, _registry(), gen)

    steps, _ = _run(main())
    assert any(s.tool == "system_status" for s in steps)


def test_llm_wrong_tool_falls_back_to_rules():
    """Si el LLM devuelve solo get_time para una consulta de estado, se usa el plan de reglas."""
    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "hora", "tool": "get_time", "params": {}}]})

    async def main():
        return await plan_objective(OBJECTIVE, _registry(), gen)

    steps, _ = _run(main())
    assert any(s.tool == "system_status" for s in steps)


def test_llm_correct_plan_preserved():
    """Si el LLM ya incluye system_status, no se sustituye."""
    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [
            {"description": "estado", "tool": "system_status", "params": {}},
            {"description": "hora", "tool": "get_time", "params": {}},
        ]})

    async def main():
        return await plan_objective(OBJECTIVE, _registry(), gen)

    steps, _ = _run(main())
    tools = [s.tool for s in steps]
    assert "system_status" in tools and "get_time" in tools
