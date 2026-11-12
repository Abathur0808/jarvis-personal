"""Tests: persistencia y restauración de tareas del agente (Fase 7.2)."""

from __future__ import annotations

import asyncio
import json
import time

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import StepState, TaskState
from backend.brain.tools import Tool, ToolRegistry


def _run(coro):
    return asyncio.run(coro)


async def _wait_terminal(task, timeout_s=10.0):
    for _ in range(int(timeout_s / 0.02)):
        await asyncio.sleep(0.02)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


class FakeStore:
    """Simula la tabla SQLite agent_tasks (upsert por id)."""

    def __init__(self):
        self.rows: dict[str, dict] = {}

    def store(self, task):
        self.rows[task.id] = {
            "id": task.id, "user_id": task.user_id, "objective": task.objective,
            "state": task.state.value, "summary": task.summary, "error": task.error,
            "steps": [s.to_dict() for s in task.steps], "llm_calls": task.llm_calls,
            "created_at": task.created_at, "finished_at": task.finished_at,
        }

    def load(self):
        return [dict(r, steps=r["steps"]) for r in self.rows.values()]


def _make_agent(store: FakeStore, gen=None, registry=None) -> AgentManager:
    reg = registry or ToolRegistry()

    async def default_gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": []})

    return AgentManager(reg, gen or default_gen, AgentLimits(),
                        store_fn=store.store, load_fn=store.load)


def test_completed_task_persists_and_restores():
    store = FakeStore()
    agent = _make_agent(store)

    async def main():
        task = agent.run("default", "hola")
        await _wait_terminal(agent.get(task.id))
        assert agent.get(task.id).state == TaskState.COMPLETED
        # "Reinicio": nuevo manager con el mismo store
        agent2 = _make_agent(store)
        n = agent2.restore()
        return agent2, n

    agent2, n = _run(main())
    assert n == 1
    t = agent2.get(next(iter(store.rows)))
    assert t.state == TaskState.COMPLETED
    assert t.objective == "hola"
    assert t.user_id == "default"


def test_cancelled_task_restores_as_cancelled():
    store = FakeStore()

    async def gen(messages, system="", max_tokens=1024):
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return json.dumps({"steps": []})
    gen.cancelled = False

    agent = _make_agent(store, gen=gen)

    async def main():
        task = agent.run("default", "objetivo")
        await asyncio.sleep(0.1)
        agent.cancel(task.id)
        gen.cancelled = True
        await _wait_terminal(agent.get(task.id))
        assert agent.get(task.id).state == TaskState.CANCELLED
        agent2 = _make_agent(store, gen=gen)
        agent2.restore()
        return agent2.get(task.id)

    t = _run(main())
    assert t.state == TaskState.CANCELLED


def test_failed_task_restores_with_error():
    store = FakeStore()

    async def gen(messages, system="", max_tokens=1024):
        raise RuntimeError("fallo del modelo")

    agent = _make_agent(store, gen=gen)

    async def main():
        task = agent.run("default", "objetivo")
        await _wait_terminal(agent.get(task.id))
        assert agent.get(task.id).state == TaskState.FAILED
        agent2 = _make_agent(store)
        agent2.restore()
        return agent2.get(task.id)

    t = _run(main())
    assert t.state == TaskState.FAILED
    assert t.error


def test_interrupted_task_marked_failed_and_persisted():
    """Una tarea RUNNING al 'cerrar' se restaura como FAILED y se persiste."""
    store = FakeStore()

    async def gen(messages, system="", max_tokens=1024):
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return json.dumps({"steps": []})
    gen.cancelled = False

    agent = _make_agent(store, gen=gen)

    async def main():
        task = agent.run("default", "objetivo largo")
        await asyncio.sleep(0.1)  # queda en PLANNING/RUNNING
        # Simular cierre: guardar estado intermedio directamente
        store.store(agent.get(task.id))
        gen.cancelled = True
        # Cancelar la tarea real para no dejarla colgada en este manager
        agent.cancel(task.id)
        await _wait_terminal(agent.get(task.id))
        # Forzar el estado intermedio en el store (como si el proceso muriera)
        store.rows[task.id]["state"] = "running"
        store.rows[task.id]["error"] = None
        # "Reinicio"
        agent2 = _make_agent(store)
        agent2.restore()
        return agent2.get(task.id), store.rows[task.id]

    t, row = _run(main())
    assert t.state == TaskState.FAILED
    assert "interrumpida" in (t.error or "")
    # Persistido: la fila SQLite también quedó en failed
    assert row["state"] == "failed"


def test_restore_no_duplicates():
    store = FakeStore()
    agent = _make_agent(store)

    async def main():
        task = agent.run("default", "hola")
        await _wait_terminal(agent.get(task.id))
        agent2 = _make_agent(store)
        agent2.restore()
        agent2.restore()  # segunda vez: no debe duplicar
        return agent2

    agent2 = _run(main())
    assert len(agent2.tasks) == 1


def test_restore_preserves_user_isolation():
    store = FakeStore()
    agent = _make_agent(store)

    async def main():
        t1 = agent.run("ana", "hola ana")
        t2 = agent.run("default", "hola default")
        await _wait_terminal(agent.get(t1.id))
        await _wait_terminal(agent.get(t2.id))
        agent2 = _make_agent(store)
        agent2.restore()
        return agent2

    agent2 = _run(main())
    users = {t.user_id for t in agent2.tasks.values()}
    assert users == {"ana", "default"}
    assert agent2.get([t for t in agent2.tasks.values() if t.user_id == "ana"][0].id).objective == "hola ana"


def test_restore_preserves_steps_and_results():
    store = FakeStore()
    reg = ToolRegistry()
    reg.register(Tool(name="slow_tool", description="lenta", risk="low",
                      parameters={}, handler=lambda: {"ok": True, "value": 42}))

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "paso", "tool": "slow_tool", "params": {}}]})

    agent = _make_agent(store, gen=gen, registry=reg)

    async def main():
        task = agent.run("default", "ejecuta la herramienta")
        await _wait_terminal(agent.get(task.id))
        assert agent.get(task.id).state == TaskState.COMPLETED
        agent2 = _make_agent(store, gen=gen, registry=reg)
        agent2.restore()
        return agent2.get(task.id)

    t = _run(main())
    assert t.state == TaskState.COMPLETED
    assert len(t.steps) == 1
    assert t.steps[0].state == StepState.COMPLETED
    assert t.steps[0].result and t.steps[0].result.get("value") == 42
