"""Tests Fase 7.2: autorizaciones, deduplicación, persistencia."""

from __future__ import annotations

import asyncio
import time

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import Step, StepState, Task, TaskState, new_task_id
from backend.brain.tools import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


def _make_agent(registry=None, **kwargs) -> AgentManager:
    reg = registry or ToolRegistry()

    async def gen(messages, system="", max_tokens=1024):
        return "respuesta del modelo"

    return AgentManager(reg, gen, AgentLimits(), **kwargs)


def _registry_with_high_tool() -> ToolRegistry:
    """Registro con una herramienta HIGH que sí se ejecuta (para tests)."""
    from backend.brain.tools import Tool
    reg = ToolRegistry()
    reg.register(Tool(
        name="test_high_action",
        description="Acción de prueba de riesgo alto.",
        risk="high",
        parameters={},
        handler=lambda: {"ok": True, "done": True},
    ))
    return reg


async def _wait(task, timeout_s=10.0):
    for _ in range(int(timeout_s / 0.05)):
        await asyncio.sleep(0.05)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


def _high_step_task(agent: AgentManager, tool: str = "delete_file") -> Task:
    task = Task(id=new_task_id(), user_id="default", objective="test")
    task.events = []
    task.steps = [Step(id="s1", description="acción sensible", tool=tool, risk="high")]
    return task


# ---------- Autorizaciones ----------

def test_auth_approve_executes_step():
    agent = _make_agent(registry=_registry_with_high_tool(), permission_fn=lambda u, r: True)

    async def main():
        task = _high_step_task(agent, tool="test_high_action")
        async def runner():
            await agent._run_steps(task, time.time() + 30, confirm_high=False)
        t = asyncio.create_task(runner())
        # Esperar a que aparezca la autorización
        for _ in range(100):
            await asyncio.sleep(0.05)
            pending = agent.pending_auths("default")
            if pending:
                break
        assert pending, "no se generó autorización"
        aid = pending[0]["auth_id"]
        assert agent.approve_auth(aid, user_id="default")
        await t
        return task

    task = _run(main())
    assert task.steps[0].state == StepState.COMPLETED


def test_auth_reject_blocks_step():
    agent = _make_agent(permission_fn=lambda u, r: True)

    async def main():
        task = _high_step_task(agent)
        async def runner():
            await agent._run_steps(task, time.time() + 30, confirm_high=False)
        t = asyncio.create_task(runner())
        for _ in range(100):
            await asyncio.sleep(0.05)
            pending = agent.pending_auths("default")
            if pending:
                break
        aid = pending[0]["auth_id"]
        assert agent.reject_auth(aid, user_id="default")
        await t
        return task

    task = _run(main())
    assert task.steps[0].state == StepState.BLOCKED
    assert "rejected" in (task.steps[0].error or "")


def test_auth_single_use():
    agent = _make_agent()

    async def main():
        task = _high_step_task(agent)
        async def runner():
            await agent._run_steps(task, time.time() + 30, confirm_high=False)
        t = asyncio.create_task(runner())
        for _ in range(100):
            await asyncio.sleep(0.05)
            pending = agent.pending_auths("default")
            if pending:
                break
        aid = pending[0]["auth_id"]
        assert agent.approve_auth(aid, user_id="default")
        await t
        # Segunda aprobación del mismo auth_id debe fallar
        assert not agent.approve_auth(aid, user_id="default")
        return task

    _run(main())


def test_auth_wrong_user_rejected():
    agent = _make_agent()

    async def main():
        task = _high_step_task(agent)
        async def runner():
            await agent._run_steps(task, time.time() + 30, confirm_high=False)
        t = asyncio.create_task(runner())
        for _ in range(100):
            await asyncio.sleep(0.05)
            pending = agent.pending_auths("default")
            if pending:
                break
        aid = pending[0]["auth_id"]
        # Otro usuario no puede aprobar
        assert not agent.approve_auth(aid, user_id="otro_usuario")
        agent.reject_auth(aid, user_id="default")
        await t
        return task

    _run(main())


def test_auth_expiry():
    agent = _make_agent(permission_fn=lambda u, r: True)
    agent.limits.auth_timeout_s = 1  # 1 segundo

    async def main():
        task = _high_step_task(agent)
        await agent._run_steps(task, time.time() + 30, confirm_high=False)
        return task

    task = _run(main())
    assert task.steps[0].state == StepState.BLOCKED
    assert "expired" in (task.steps[0].error or "")


# ---------- Deduplicación ----------

def test_dedup_same_objective():
    async def main():
        agent = _make_agent()
        t1 = agent.run("default", "dime qué hora es")
        t2 = agent.run("default", "dime qué hora es")
        assert t1.id == t2.id  # misma tarea
        await _wait(t1)
        return t1

    _run(main())


def test_dedup_different_users():
    async def main():
        agent = _make_agent()
        t1 = agent.run("user_a", "dime qué hora es")
        t2 = agent.run("user_b", "dime qué hora es")
        assert t1.id != t2.id
        await _wait(t1)
        await _wait(t2)

    _run(main())


# ---------- Persistencia / restauración ----------

def test_persist_and_restore():
    stored = []

    def store_fn(task):
        stored.append({
            "id": task.id, "user_id": task.user_id, "objective": task.objective,
            "state": task.state.value, "summary": task.summary, "error": task.error,
            "steps": [s.to_dict() for s in task.steps], "llm_calls": task.llm_calls,
            "created_at": task.created_at, "finished_at": task.finished_at,
        })

    def load_fn():
        return stored

    agent = _make_agent(store_fn=store_fn, load_fn=load_fn)

    async def main():
        task = agent.run("default", "dime qué hora es")
        return await _wait(task)

    task = _run(main())
    assert task.state == TaskState.COMPLETED
    assert len(stored) >= 1

    # Simular reinicio: nuevo agente con las mismas funciones
    agent2 = _make_agent(store_fn=store_fn, load_fn=load_fn)
    n = agent2.restore()
    assert n >= 1
    restored = agent2.get(task.id)
    assert restored is not None
    assert restored.state == TaskState.COMPLETED
    assert restored.summary


def test_restore_marks_interrupted_as_failed():
    stored = [{
        "id": "abc123", "user_id": "default", "objective": "tarea larga",
        "state": "running", "summary": "", "error": None,
        "steps": [], "llm_calls": 1, "created_at": time.time(), "finished_at": None,
    }]
    agent = _make_agent(load_fn=lambda: stored)
    agent.restore()
    t = agent.get("abc123")
    assert t is not None
    assert t.state == TaskState.FAILED  # interrumpida por reinicio
