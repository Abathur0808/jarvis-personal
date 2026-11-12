"""Tests: system_status estructurado (voz y cerebro separados)."""

from __future__ import annotations

import asyncio
import json

from backend.brain.tools import ToolRegistry
from backend.agent.executor import AgentManager, AgentLimits
from backend.agent.models import TaskState


def _run(coro):
    return asyncio.run(coro)


def _registry():
    reg = ToolRegistry()
    reg.bind(
        voice_status=lambda: {
            "state": "disabled",
            "wake_mode": "wake_word",
            "stt": {"engine": "whisper", "model": "base", "ready": True},
            "tts": {"engine": "piper", "ready": True},
            "mic_level": 0.0,
            "last_error": None,
        },
        memory_recall=lambda key, user_id=None: None,
        brain_status=lambda: {
            "active_provider": "ollama",
            "providers": ["ollama", "echo"],
            "private_mode": False,
            "ollama": {"url": "http://localhost:11434", "model": "llama3.2:latest", "reachable": True},
        },
    )
    return reg


def test_system_status_structured():
    reg = _registry()
    r = reg.execute("system_status")
    assert r["ok"] is True
    assert r["voice"]["state"] == "disabled"
    assert r["voice"]["stt_ready"] is True
    assert r["voice"]["tts_ready"] is True
    assert r["brain"]["active_provider"] == "ollama"
    assert r["brain"]["ollama"]["reachable"] is True
    # No debe exponer claves planas antiguas que mezclaban estados
    assert "voice_state" not in r


def test_system_status_without_brain_getter():
    reg = ToolRegistry()
    reg.bind(voice_status=lambda: {"state": "idle", "stt": {"ready": False}, "tts": {"ready": False}},
             memory_recall=lambda key, user_id=None: None)
    r = reg.execute("system_status")
    assert r["voice"]["state"] == "idle"
    assert "error" in r["brain"]


def test_final_answer_system_status_readable():
    reg = _registry()

    async def gen(messages, system="", max_tokens=1024):
        return json.dumps({"steps": [{"description": "estado", "tool": "system_status", "params": {}}]})

    agent = AgentManager(reg, gen, AgentLimits())

    async def main():
        task = agent.run("default", "revisa el estado del sistema")
        for _ in range(300):
            await asyncio.sleep(0.02)
            t = agent.get(task.id)
            if t.state in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED):
                return t
        return task

    t = _run(main())
    assert t.state == TaskState.COMPLETED
    assert "Voz:" in t.summary and "Cerebro:" in t.summary
    assert "disabled" in t.summary  # estado de voz, no del cerebro
    assert "ollama" in t.summary
