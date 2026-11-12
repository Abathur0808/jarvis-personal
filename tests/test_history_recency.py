"""Regresión: get_history debe devolver los mensajes MÁS RECIENTES.

Bug histórico: rows[-limit:] devolvía los más antiguos, dejando fuera el
mensaje actual del usuario y haciendo que el payload terminara en un
mensaje del asistente (Ollama -> EOS inmediato -> respuesta vacía).
"""
import pathlib
import sys

sys.path.insert(0, ".")

from backend.core.config import Settings
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository


def _repo(tmp_path):
    return MemoryRepository(Database(tmp_path / "t.db"))


def test_get_history_returns_most_recent(tmp_path):
    mem = _repo(tmp_path)
    for i in range(30):
        mem.add_message("u1", "user" if i % 2 == 0 else "assistant", f"msg {i}")
    h = mem.get_history("u1", limit=10)
    assert len(h) == 10
    # El más reciente es el último en orden cronológico
    assert h[-1]["content"] == "msg 29"
    assert h[0]["content"] == "msg 20"
    # Orden cronológico
    assert [m["content"] for m in h] == [f"msg {i}" for i in range(20, 30)]


def test_get_history_includes_current_user_message(tmp_path):
    mem = _repo(tmp_path)
    for i in range(25):
        mem.add_message("u1", "user" if i % 2 == 0 else "assistant", f"msg {i}")
    mem.add_message("u1", "user", "pregunta actual")
    h = mem.get_history("u1", limit=20)
    assert h[-1]["role"] == "user"
    assert h[-1]["content"] == "pregunta actual"
