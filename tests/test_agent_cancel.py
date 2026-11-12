"""Tests: cancelación cooperativa real del agente (Fase 7.2 bugfix)."""

from __future__ import annotations

import asyncio
import json
import time

from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import Step, StepState, Task, TaskState, new_task_id
from backend.brain.tools import Tool, ToolRegistry


def _run(coro):
    return asyncio.run(coro)


async def _wait_terminal(task: Task, timeout_s=10.0) -> Task:
    for _ in range(int(timeout_s / 0.02)):
        await asyncio.sleep(0.02)
        if task.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
            return task
    return task


def _registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(Tool(
        name="slow_tool", description="Herramienta lenta de prueba.", risk="low",
        parameters={}, handler=lambda: {"ok": True},
    ))
    reg.register(Tool(
        name="slow_tool_2", description="Segunda herramienta lenta.", risk="low",
        parameters={}, handler=lambda: {"ok": True},
    ))
    return reg


def _plan_json(*tools: str) -> str:
    return json.dumps({"steps": [
        {"description": f"paso {t}", "tool": t, "params": {}} for t in tools
    ]})


# ---------- 1. Cancelar durante la planificación (LLM en curso) ----------

def test_cancel_during_planning():
    reg = _registry()
    events: list[dict] = []
    stored: list[str] = []

    async def gen(messages, system="", max_tokens=1024):
        # Bloquear hasta que se pida cancelación
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return _plan_json("slow_tool")
    gen.cancelled = False

    agent = AgentManager(reg, gen, AgentLimits(),
                         event_fn=lambda ev: events.append(ev),
                         store_fn=lambda t: stored.append(t.state.value))

    async def main():
        task = agent.run("default", "objetivo de prueba")
        await asyncio.sleep(0.1)  # dejar que entre en planificación
        assert agent.cancel(task.id)
        gen.cancelled = True  # liberar el LLM
        return await _wait_terminal(agent.get(task.id))

    task = _run(main())
    assert task.state == TaskState.CANCELLED
    assert stored[-1] == "cancelled"
    types = [e["type"] for e in events]
    assert "task_cancelled" in types
    assert "task_finished" not in types


# ---------- 2. Cancelar durante la respuesta sin herramientas ----------

def test_cancel_during_chat_reply():
    reg = _registry()

    async def gen(messages, system="", max_tokens=1024):
        if "planificador" in system.lower() or "JSON" in messages[0]["content"]:
            return json.dumps({"steps": []})  # sin herramientas
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return "respuesta"
    gen.cancelled = False

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "hola, ¿qué tal?")
        # Esperar a que entre en _chat_reply (state RUNNING sin pasos)
        for _ in range(200):
            await asyncio.sleep(0.02)
            t = agent.get(task.id)
            if t.state == TaskState.RUNNING and not t.steps:
                break
        assert agent.cancel(task.id)
        gen.cancelled = True
        return await _wait_terminal(agent.get(task.id))

    task = _run(main())
    assert task.state == TaskState.CANCELLED


# ---------- 3. Cancelar durante un paso: no ejecutar pasos posteriores ----------

def test_cancel_mid_steps_skips_rest():
    reg = ToolRegistry()
    executed: list[str] = []

    def slow_handler():
        executed.append("slow_tool")
        time.sleep(0.3)  # simula trabajo
        return {"ok": True}

    reg.register(Tool(name="slow_tool", description="lenta", risk="low",
                      parameters={}, handler=slow_handler))
    reg.register(Tool(name="slow_tool_2", description="segunda", risk="low",
                      parameters={}, handler=lambda: executed.append("slow_tool_2") or {"ok": True}))

    async def gen(messages, system="", max_tokens=1024):
        return _plan_json("slow_tool", "slow_tool_2")

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "haz dos cosas")
        # Esperar a que el primer paso esté en ejecución
        for _ in range(200):
            await asyncio.sleep(0.02)
            t = agent.get(task.id)
            if t.steps and t.steps[0].state == StepState.RUNNING:
                break
        assert agent.cancel(task.id)
        return await _wait_terminal(agent.get(task.id))

    task = _run(main())
    assert task.state == TaskState.CANCELLED
    assert "slow_tool_2" not in executed, "se ejecutó un paso posterior a la cancelación"


# ---------- 4. Cancelar durante un reintento ----------

def test_cancel_during_retry():
    reg = ToolRegistry()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("fallo transitorio")
        time.sleep(0.3)
        return {"ok": True}

    reg.register(Tool(name="slow_tool", description="inestable", risk="low",
                      parameters={}, handler=flaky))

    async def gen(messages, system="", max_tokens=1024):
        return _plan_json("slow_tool")

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "reintenta esto")
        # Esperar al primer fallo y al inicio del reintento
        for _ in range(300):
            await asyncio.sleep(0.02)
            t = agent.get(task.id)
            if t.steps and t.steps[0].attempts >= 1:
                break
        assert agent.cancel(task.id)
        return await _wait_terminal(agent.get(task.id))

    task = _run(main())
    assert task.state == TaskState.CANCELLED


# ---------- 5/6/7. Estados terminales y casos límite ----------

def test_cancel_completed_returns_false():
    reg = _registry()

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": []})

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "hola")
        await _wait_terminal(agent.get(task.id))
        assert agent.get(task.id).state == TaskState.COMPLETED
        assert agent.cancel(task.id) is False
        # El estado no cambia
        assert agent.get(task.id).state == TaskState.COMPLETED

    _run(main())


def test_cancel_nonexistent_returns_false():
    agent = AgentManager(_registry(), lambda *a, **k: asyncio.sleep(0), AgentLimits())
    assert agent.cancel("no-existe") is False


def test_cancelled_never_overwritten_by_completed():
    """Tras CANCELLED, ninguna transición posterior lo cambia."""
    reg = _registry()

    async def gen(messages, system="", max_tokens=1024):
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return _plan_json("slow_tool")
    gen.cancelled = False

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "objetivo")
        await asyncio.sleep(0.1)  # en planificación
        assert agent.cancel(task.id)
        gen.cancelled = True
        await _wait_terminal(agent.get(task.id))
        # Esperar un tiempo extra: nada debe sobrescribir CANCELLED
        await asyncio.sleep(0.3)
        return agent.get(task.id)

    task = _run(main())
    assert task.state == TaskState.CANCELLED


# ---------- 8/9/10. Persistencia y eventos SSE ----------

def test_cancel_persists_and_emits_correct_events():
    reg = _registry()
    events: list[dict] = []
    stored: list[Task] = []

    async def gen(messages, system="", max_tokens=1024):
        while not gen.cancelled:
            await asyncio.sleep(0.02)
        return _plan_json("slow_tool")
    gen.cancelled = False

    agent = AgentManager(
        reg, gen, AgentLimits(),
        event_fn=lambda ev: events.append(ev),
        store_fn=lambda t: stored.append(t),
    )

    async def main():
        task = agent.run("default", "objetivo")
        await asyncio.sleep(0.1)
        agent.cancel(task.id)
        gen.cancelled = True
        return await _wait_terminal(agent.get(task.id))

    task = _run(main())
    assert task.state == TaskState.CANCELLED
    # Persistencia: el último estado guardado es cancelled
    assert stored[-1].state == TaskState.CANCELLED
    # SSE: hay task_cancelled y NO hay task_finished con completed
    types = [e["type"] for e in events]
    assert "task_cancelled" in types
    assert "task_finished" not in types
    # Ningún evento terminal posterior contradice CANCELLED
    terminal = [e for e in events if e["type"] in ("task_finished", "task_cancelled", "task_error")]
    assert terminal[-1]["type"] == "task_cancelled"
