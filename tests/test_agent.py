"""Tests del motor de agente (Fase 7)."""

from __future__ import annotations

import asyncio

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import StepState, TaskState
from backend.agent.planner import _parse_llm_plan, _rule_plan, plan_objective
from backend.brain.tools import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


# ---------- Planificador ----------

def test_parse_llm_plan_valid():
    reg = ToolRegistry()
    text = '{"steps": [{"description": "Hora", "tool": "get_time", "params": {}}]}'
    steps = _parse_llm_plan(text, reg)
    assert len(steps) == 1
    assert steps[0].tool == "get_time"
    assert steps[0].risk == "low"


def test_parse_llm_plan_rejects_unknown_tool():
    reg = ToolRegistry()
    text = '{"steps": [{"description": "X", "tool": "rm_rf", "params": {}}]}'
    steps = _parse_llm_plan(text, reg)
    assert steps == []


def test_parse_llm_plan_filters_params():
    reg = ToolRegistry()
    text = '{"steps": [{"description": "R", "tool": "recall_memory", "params": {"key": "prefs", "evil": "x"}}]}'
    steps = _parse_llm_plan(text, reg)
    assert len(steps) == 1
    assert "evil" not in steps[0].params
    assert steps[0].params.get("key") == "prefs"


def test_rule_plan_time():
    reg = ToolRegistry()
    steps = _rule_plan("dime qué hora es", reg)
    assert any(s.tool == "get_time" for s in steps)


def test_plan_objective_fallback_when_llm_fails():
    reg = ToolRegistry()

    async def bad_generate(*a, **k):
        raise RuntimeError("ollama caído")

    steps, calls = _run(plan_objective("qué hora es", reg, bad_generate))
    assert calls == 0
    assert any(s.tool == "get_time" for s in steps)


# ---------- Ejecutor ----------

def _make_agent() -> AgentManager:
    reg = ToolRegistry()

    async def gen(messages, system="", max_tokens=1024):
        return "respuesta del modelo"

    return AgentManager(reg, gen, AgentLimits())


async def _wait_task(task, timeout_s: float = 10.0):
    for _ in range(int(timeout_s / 0.05)):
        await asyncio.sleep(0.05)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


def test_agent_simple_task_completes():
    async def main():
        agent = _make_agent()
        task = agent.run("default", "dime qué hora es")
        return await _wait_task(task)
    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert any(s.tool == "get_time" and s.state == StepState.COMPLETED for s in task.steps)
    assert "time" in (task.steps[0].result or {})


def test_agent_no_tools_uses_chat():
    async def main():
        agent = _make_agent()
        task = agent.run("default", "cuéntame un chiste sobre robots")
        return await _wait_task(task)
    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert task.summary == "respuesta del modelo"


def test_agent_cancel():
    async def main():
        agent = _make_agent()
        task = agent.run("default", "dime qué hora es")
        agent.cancel(task.id)
        return await _wait_task(task)
    task = _run(main())
    assert task.state in (TaskState.CANCELLED, TaskState.COMPLETED)


def test_agent_unknown_objective_completes_via_chat():
    async def main():
        agent = _make_agent()
        task = agent.run("default", "borra el archivo x")
        return await _wait_task(task)
    task = _run(main())
    assert task.state == TaskState.COMPLETED
