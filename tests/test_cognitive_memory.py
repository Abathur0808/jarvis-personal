import asyncio

from backend.memory.database import Database
from backend.memory.repository import MemoryRepository
from backend.memory.cognitive import CognitiveMemory, command
from backend.memory.conversation import ConversationManager
from backend.api.cloud_query import route


def test_commands_and_private_routing():
    assert command("Jarvis, aprende que las pausas crean tensión")[0] == "learn"
    assert route("Aprende que Gmail es un servicio")[0] == "cognitive"
    assert command("No aprendas que esto es cierto") is None
    assert command("¿Qué has aprendido sobre comedia?") == ("recall","comedia")


def test_persistence_isolation_and_forget(tmp_path):
    path = tmp_path/"c.db"
    db = Database(path)
    m = CognitiveMemory(db)
    assert "guardado" in m.handle("a","Aprende de esta experiencia: las pausas de comedia crean tensión")
    assert "ya está guardada" in m.handle("a","Aprende de esta experiencia: las pausas de comedia crean tensión")
    assert not m.recall("b","comedia")
    row = m.recall("a","tension")[0]
    db.close()
    db = Database(path)
    m = CognitiveMemory(db)
    assert m.recall("a","comedia")[0]["id"] == row["id"]
    assert "No encontré" in m.handle("b",f"Olvida aprendizaje {row['id']}")
    assert "Eliminé" in m.handle("a",f"Olvida aprendizaje {row['id']}")
    assert not m.recall("a","comedia")
    db.close()


def test_secret_and_resource_guard(tmp_path,monkeypatch):
    import backend.memory.cognitive as module
    db = Database(tmp_path/"c.db")
    m = CognitiveMemory(db)
    assert "No guardé" in m.handle("a","Aprende que mi password es hola123")
    m.handle("a","Aprende que la comedia usa pausas")
    monkeypatch.setattr(module,"has_headroom",lambda:False)
    assert m.context("a","comedia") == ""
    m.observe("a","web","completed")
    assert "0 respuestas" in m.handle("a","estado de tu aprendizaje")
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    assert "pausas" in m.context("a","comedia")
    assert not m.context("b","comedia")
    assert not m.context("a","mi correo comedia")
    m.observe("a","web","network")
    m.observe("a","chat","completed")
    assert "1 respuestas completadas y 1 fallos" in m.handle("a","estado de tu aprendizaje")
    db.close()


def test_conversation_and_stream(tmp_path,monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    db = Database(tmp_path/"c.db")
    class Brain:
        async def generate(self,messages,*,system):
            assert "ENSEÑANZAS DEL USUARIO" in system
            assert "remate" in system
            return "ok","fake"
    conv = ConversationManager(MemoryRepository(db),Brain(),cognitive=CognitiveMemory(db))
    async def run():
        events = [e async for e in conv.chat_stream("a","Aprende que la comedia usa remate")]
        assert events[-1]["provider"] == "local"
        assert (await conv.chat("a","Explica la comedia"))["reply"] == "ok"
    asyncio.run(run())
    db.close()
