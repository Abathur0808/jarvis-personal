"""Tests de identidad JARVIS vs usuario y consistencia de prompts."""

from __future__ import annotations

import asyncio

from backend.agent.executor import AgentManager, AgentLimits
from backend.brain.context import DEFAULT_SYSTEM_PROMPT, build_messages
from backend.brain.tools import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


# ---------- Prompt central ----------

def test_prompt_defines_jarvis_identity():
    assert "Tu nombre es JARVIS" in DEFAULT_SYSTEM_PROMPT
    assert "nunca el tuyo" in DEFAULT_SYSTEM_PROMPT
    assert "Me llamo JARVIS" in DEFAULT_SYSTEM_PROMPT


def test_prompt_person_rule():
    # Segunda persona para el usuario, primera para JARVIS
    assert "Te llamas <nombre>" in DEFAULT_SYSTEM_PROMPT
    assert "nunca 'Me llamas <nombre>'" in DEFAULT_SYSTEM_PROMPT
    assert "'Me llamo JARVIS'" in DEFAULT_SYSTEM_PROMPT
    assert "primera y segunda persona" in DEFAULT_SYSTEM_PROMPT
    # Diego no está hardcodeado: la regla es dinámica
    assert "Diego" not in DEFAULT_SYSTEM_PROMPT


def test_prompt_defines_memory_rules():
    assert "memoria persistente" in DEFAULT_SYSTEM_PROMPT
    assert "Nunca afirmes que no tienes memoria" in DEFAULT_SYSTEM_PROMPT


def test_build_messages_injects_memories_as_user_data():
    system, _ = build_messages(
        [{"role": "user", "content": "hola"}],
        memories=["name: Diego"],
    )
    assert "name: Diego" in system
    assert "Contexto interno de memoria" in system


# ---------- Identidad dinámica ----------

def test_build_messages_dynamic_user_name():
    system, _ = build_messages(
        [{"role": "user", "content": "hola"}], user_name="Diego"
    )
    assert "el usuario es Diego" in system
    assert "Tú eres JARVIS" in system
    assert "Nunca atribuyas el nombre del usuario al asistente" in system


def test_build_messages_no_name_no_identity_block():
    system, _ = build_messages([{"role": "user", "content": "hola"}])
    assert "Identidad explícita" not in system


def test_dynamic_name_not_hardcoded():
    # Otro usuario recibe su propio nombre
    system, _ = build_messages(
        [{"role": "user", "content": "hola"}], user_name="Ana"
    )
    assert "el usuario es Ana" in system
    assert "el usuario es Diego" not in system


def test_prompt_memory_vs_reminders():
    assert "recordatorios programados" in DEFAULT_SYSTEM_PROMPT
    assert "memoria conversacional" in DEFAULT_SYSTEM_PROMPT
    assert "recuerdos persistentes" in DEFAULT_SYSTEM_PROMPT


# ---------- Agente usa el mismo prompt central ----------

def test_agent_chat_reply_uses_central_prompt():
    captured = {}

    async def gen(messages, system="", max_tokens=1024):
        captured["system"] = system
        return "ok"

    agent = AgentManager(ToolRegistry(), gen, AgentLimits())

    async def main():
        task = agent.run("default", "hola")
        for _ in range(200):
            await asyncio.sleep(0.05)
            if task.state.value in ("completed", "failed", "cancelled"):
                break

    _run(main())
    assert captured["system"].startswith(DEFAULT_SYSTEM_PROMPT[:80])
    assert "Tu nombre es JARVIS" in captured["system"]


# ---------- Aislamiento (regresión) ----------

def test_other_user_cannot_see_diego_memories(tmp_path):
    from backend.memory.database import Database
    from backend.memory.service import MemoryService

    svc = MemoryService(Database(tmp_path / "i.db"))
    svc.store_manual("default", "name", "Diego")
    items = svc.retrieve_for_context("otro", "nombre Diego", limit=5)
    assert not any("Diego" in i for i in items)


def test_formal_register_and_creator_identity():
    from backend.brain.context import identity_block
    assert "exclusivamente de usted o señor" in DEFAULT_SYSTEM_PROMPT
    assert "no digas que te creaste a ti mismo" in identity_block("test")
