"""Tests Fase 7.1: memoria contextual, permisos, eventos SSE, run_and_wait."""

from __future__ import annotations

import asyncio

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import StepState, TaskState
from backend.brain.tools import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


def _make_agent(**kwargs) -> AgentManager:
    reg = ToolRegistry()

    async def gen(messages, system="", max_tokens=1024):
        return "respuesta del modelo"

    return AgentManager(reg, gen, AgentLimits(), **kwargs)


async def _wait(task, timeout_s=10.0):
    for _ in range(int(timeout_s / 0.05)):
        await asyncio.sleep(0.05)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


# ---------- Memoria contextual ----------

def test_context_fn_called_before_planning():
    calls = []

    async def context_fn(user_id):
        calls.append(user_id)
        return "- [private] color_favorito: azul"

    agent = _make_agent(context_fn=context_fn)

    async def main():
        task = agent.run("default", "dime qué hora es")
        return await _wait(task)

    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert calls == ["default"]


# ---------- Permisos por perfil ----------

def test_permission_denies_high_risk_for_restricted():
    def perm(user_id, risk):
        return risk == "low"  # solo riesgo bajo permitido

    agent = _make_agent(permission_fn=perm)

    async def main():
        # Probar _run_steps directamente con un paso de riesgo alto
        from backend.agent.models import Step, Task
        from backend.agent.models import new_task_id
        import time as _time
        task = Task(id=new_task_id(), user_id="default", objective="test")
        task.events = []
        task.steps = [Step(id="s1", description="borrar", tool="delete_file", risk="high")]
        await agent._run_steps(task, _time.time() + 30, confirm_high=True)
        return task

    task = _run(main())
    assert task.steps[0].state == StepState.BLOCKED
    assert "permiso denegado" in (task.steps[0].error or "")
    assert len(agent.denied_log) == 1


def test_permission_allows_low_risk():
    def perm(user_id, risk):
        return True

    agent = _make_agent(permission_fn=perm)

    async def main():
        task = agent.run("default", "dime qué hora es")
        return await _wait(task)

    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert agent.denied_log == []


# ---------- Eventos SSE ----------

def test_events_emitted_during_task():
    events = []

    def event_fn(ev):
        events.append(ev)

    agent = _make_agent(event_fn=event_fn)

    async def main():
        task = agent.run("default", "dime qué hora es")
        return await _wait(task)

    task = _run(main())
    types = [e["type"] for e in events]
    assert "task_created" in types
    assert "planning" in types
    assert "plan_generated" in types
    assert "step_started" in types
    assert "step_completed" in types
    assert "task_finished" in types


def test_events_since_returns_task_events():
    agent = _make_agent()

    async def main():
        task = agent.run("default", "dime qué hora es")
        return await _wait(task)

    task = _run(main())
    evs = agent.events_since(task.id)
    assert len(evs) > 0
    assert evs[0]["type"] == "task_created"


# ---------- run_and_wait ----------

def test_run_and_wait_returns_completed_task():
    async def main():
        agent = _make_agent()
        task = await agent.run_and_wait("default", "dime qué hora es", timeout=15)
        return task

    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert task.summary


# ---------- Cancelación ----------

def test_cancel_during_execution():
    async def main():
        agent = _make_agent()
        task = agent.run("default", "dime qué hora es")
        agent.cancel(task.id)
        return await _wait(task)

    task = _run(main())
    assert task.state in (TaskState.CANCELLED, TaskState.COMPLETED)
