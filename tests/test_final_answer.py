"""Tests de regresión: respuesta final determinista con valor de recall_memory."""

from __future__ import annotations

import asyncio
import json

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import TaskState
from backend.brain.tools import Tool, ToolRegistry


def _run(coro):
    return asyncio.run(coro)


async def _wait(task, timeout_s=10.0):
    for _ in range(int(timeout_s / 0.02)):
        await asyncio.sleep(0.02)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


def _agent_with_recall(value):
    reg = ToolRegistry()
    reg.register(Tool(
        name="recall_memory", description="recuerda", risk="low",
        parameters={"key": "clave"},
        handler=lambda **kw: {"ok": True, "key": kw.get("key"), "value": value},
    ))

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "recuerda", "tool": "recall_memory",
                                      "params": {"key": "prueba_manual_jarvis"}}]})

    return AgentManager(reg, gen, AgentLimits())


def test_final_answer_uses_exact_memory_value():
    agent = _agent_with_recall("resultado correcto guardado")

    async def main():
        task = agent.run("default", "¿Qué recuerdas sobre prueba_manual_jarvis?")
        return await _wait(agent.get(task.id))

    t = _run(main())
    assert t.state == TaskState.COMPLETED
    assert "resultado correcto guardado" in t.summary
    assert "prueba_manual_jarvis" in t.summary


def test_final_answer_not_contradicted():
    """La respuesta nunca debe decir que no tiene acceso si la herramienta devolvió valor."""
    agent = _agent_with_recall("valor exacto 123")

    async def main():
        task = agent.run("default", "recuerda prueba_manual_jarvis")
        return await _wait(agent.get(task.id))

    t = _run(main())
    assert "no tengo acceso" not in t.summary.lower()
    assert "valor exacto 123" in t.summary


def test_final_answer_other_tools_unchanged():
    """Sin recall_memory, el resumen de pasos se mantiene."""
    reg = ToolRegistry()
    reg.register(Tool(name="get_time", description="hora", risk="low",
                      parameters={}, handler=lambda: {"time": "10:00:00"}))

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "hora", "tool": "get_time", "params": {}}]})

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "qué hora es")
        return await _wait(agent.get(task.id))

    t = _run(main())
    assert t.state == TaskState.COMPLETED
    assert "10:00:00" in t.summary
