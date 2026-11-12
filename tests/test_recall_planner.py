"""Tests de regresión: extracción de clave para recall_memory y detalle de error."""

from __future__ import annotations

import asyncio
import json
import time

from backend.agent.planner import _extract_memory_key, _rule_plan, plan_objective
from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import TaskState
from backend.brain.tools import Tool, ToolRegistry


def _run(coro):
    return asyncio.run(coro)


def test_extract_memory_key_sobre():
    assert _extract_memory_key("¿Qué recuerdas sobre prueba_manual_jarvis?") == "prueba_manual_jarvis"


def test_extract_memory_key_clave():
    assert _extract_memory_key("Busca en tu memoria el recuerdo cuya clave es prueba_manual_jarvis.") == "prueba_manual_jarvis"


def test_extract_memory_key_final():
    assert _extract_memory_key("recuerda mi color favorito") == "favorito"


def test_rule_plan_recall_memory_with_key():
    reg = ToolRegistry()
    reg.register(Tool(name="recall_memory", description="recuerda", risk="low",
                      parameters={"key": "clave"}, handler=lambda **kw: {"ok": True}))
    steps = _rule_plan("¿Qué recuerdas sobre prueba_manual_jarvis?", reg)
    assert steps and steps[0].tool == "recall_memory"
    assert steps[0].params.get("key") == "prueba_manual_jarvis"


def test_llm_plan_recall_memory_key_filled():
    reg = ToolRegistry()
    reg.register(Tool(name="recall_memory", description="recuerda", risk="low",
                      parameters={"key": "clave"}, handler=lambda **kw: {"ok": True}))

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "recuerda", "tool": "recall_memory", "params": {}}]})

    async def main():
        steps, _ = await plan_objective("¿Qué recuerdas sobre prueba_manual_jarvis?", reg, gen)
        return steps

    steps = _run(main())
    assert steps[0].params.get("key") == "prueba_manual_jarvis"


def test_failed_task_error_includes_step_detail():
    reg = ToolRegistry()
    reg.register(Tool(name="recall_memory", description="recuerda", risk="low",
                      parameters={"key": "clave"},
                      handler=lambda **kw: {"ok": False, "error": "recuerdo no encontrado"}))

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "recuerda", "tool": "recall_memory",
                                      "params": {"key": "no_existe"}}]})

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "recuerda no_existe")
        for _ in range(300):
            await asyncio.sleep(0.02)
            t = agent.get(task.id)
            if t.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
                return t
        return task

    t = _run(main())
    assert t.state == TaskState.FAILED
    assert "recuerdo no encontrado" in (t.error or "")
