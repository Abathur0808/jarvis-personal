"""Tests de identidad JARVIS vs usuario y consistencia de prompts."""

from __future__ import annotations

import asyncio

from backend.agent.executor import AgentManager, AgentLimits
from backend.brain.context import ASSISTANT_NAME, DEFAULT_SYSTEM_PROMPT, build_messages, identity_block
from backend.brain.tools import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


# ---------- Prompt central ----------

def test_prompt_defines_yarbis_identity():
    assert ASSISTANT_NAME == "Yarbis"
    assert "Yarbis" in DEFAULT_SYSTEM_PROMPT
    assert "nunca lo pronuncies «Jarvis» con jota" in DEFAULT_SYSTEM_PROMPT
    assert "Tu nombre es Yarbis" in DEFAULT_SYSTEM_PROMPT
    assert "nunca el tuyo" in DEFAULT_SYSTEM_PROMPT
    assert "Me llamo Yarbis" in DEFAULT_SYSTEM_PROMPT
    assert "Me llamo JARVIS" not in DEFAULT_SYSTEM_PROMPT


def test_prompt_person_rule():
    # Trato formal para el usuario; primera persona para JARVIS.
    assert "cómo se llama el usuario" in DEFAULT_SYSTEM_PROMPT
    assert "Usted se llama <nombre>" in DEFAULT_SYSTEM_PROMPT
    assert "nunca 'Me llamo <nombre>'" in DEFAULT_SYSTEM_PROMPT
    assert "TRATO FORMAL" in DEFAULT_SYSTEM_PROMPT
    assert "de usted" in DEFAULT_SYSTEM_PROMPT
    assert "nunca lo tutees" in DEFAULT_SYSTEM_PROMPT
    assert "'Me llamo Yarbis'" in DEFAULT_SYSTEM_PROMPT
    assert "primera y segunda persona" in DEFAULT_SYSTEM_PROMPT
    assert "El nombre del proyecto es JARVIS" in DEFAULT_SYSTEM_PROMPT
    identity = identity_block("gemini (gemini-3.8-flash)")
    assert "Te llamas Yarbis" in identity
    assert "Te llamas JARVIS" not in identity
    # Diego no está hardcodeado: la regla es dinámica
    assert "Diego" not in DEFAULT_SYSTEM_PROMPT



def test_creator_identity_query_is_answered_deterministically():
    from backend.memory.conversation import _creator_identity_reply

    reply = _creator_identity_reply("¿Quién te creó?")
    assert reply == "Me creó Diego como parte del proyecto JARVIS PERSONAL, señor."
    assert _creator_identity_reply("¿Quién creó a Diego?") is None
    assert _creator_identity_reply("¿Qué modelo utilizas?") is None


def test_prompt_defines_memory_rules():
    assert "memoria persistente" in DEFAULT_SYSTEM_PROMPT
    assert "Nunca afirmes que no tienes memoria" in DEFAULT_SYSTEM_PROMPT
    assert "NO significa necesariamente" in DEFAULT_SYSTEM_PROMPT
    assert "Nunca conviertas una hipótesis u opinión en un hecho" in DEFAULT_SYSTEM_PROMPT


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
    assert "Tú eres Yarbis" in system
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
    assert "Tu nombre es Yarbis" in captured["system"]
    assert "BIBLIOTECA CONTEXTUAL DE EXPRESIONES" in captured["system"]


# ---------- Aislamiento (regresión) ----------

def test_other_user_cannot_see_diego_memories(tmp_path):
    from backend.memory.database import Database
    from backend.memory.service import MemoryService

    svc = MemoryService(Database(tmp_path / "i.db"))
    svc.store_manual("default", "name", "Diego")
    items = svc.retrieve_for_context("otro", "nombre Diego", limit=5)
    assert not any("Diego" in i for i in items)


def test_yarbis_wake_name_is_treated_as_activation_only():
    from backend.memory.conversation import _is_degenerate_input

    assert _is_degenerate_input("Yarbis.")


def test_gemini_streaming_capability_is_declared_without_claiming_vision():
    from backend.brain.router import capabilities_for

    caps = capabilities_for("gemini")
    assert caps.supports_text is True
    assert caps.supports_streaming is True
    assert caps.supports_vision is False
    assert caps.supports_tools is False
