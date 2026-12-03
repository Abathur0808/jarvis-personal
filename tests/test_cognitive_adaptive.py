from backend.memory.database import Database
from backend.memory.cognitive import CognitiveMemory
from backend.memory.conversation import ConversationManager
from backend.memory.repository import MemoryRepository
from backend.api.cloud_query import route

def test_adaptation_bounded_and_account_local(tmp_path, monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    path=tmp_path/"adaptive.db"
    db=Database(path)
    m=CognitiveMemory(db)
    m.observe("a","web","network")
    assert m.adaptive_notice("a","web") is None
    m.observe("a","web","timeout")
    assert 0<m.adaptive_wait("a","web")<=30
    assert "no inicié" in m.adaptive_notice("a","web")
    assert "pausa de protección" in m.handle("a","Estado de tu estrategia")
    assert m.adaptive_notice("b","web") is None
    assert m.adaptive_notice("a","mail") is None
    assert m.adaptive_notice("a","chat") is None
    assert m.adaptive_notice("a","clock") is None
    assert m.adaptive_notice("a","cognitive") is None
    assert db.query_one("SELECT sum(count) AS n FROM cognitive_outcomes WHERE owner_id='a'")["n"]==2
    db.close()
    db=Database(path)
    m=CognitiveMemory(db)
    assert m.adaptive_wait("a","web")>0
    db.execute("UPDATE cognitive_outcomes SET updated_at=datetime('now','-31 seconds') WHERE owner_id='a'")
    assert m.adaptive_notice("a","web") is None
    m.observe("a","web","completed")
    m.observe("a","web","network")
    assert m.adaptive_notice("a","web") is None
    m.observe("a","web","storage")
    assert m.adaptive_notice("a","web") is None
    db.close()

def test_conversation_adaptive_guard(tmp_path, monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    db=Database(tmp_path/"guard.db")
    m=CognitiveMemory(db)
    conv=ConversationManager(MemoryRepository(db),object(),cognitive=m)
    m.observe("a","web","quota")
    m.observe("a","web","quota")
    assert conv.adaptive_notice("a","web")
    assert conv.adaptive_notice("a","mail") is None
    monkeypatch.setattr(m,"adaptive_notice",lambda *args: (_ for _ in ()).throw(RuntimeError()))
    assert conv.adaptive_notice("a","web") is None
    db.close()

def test_adaptive_command_routing():
    for phrase in ("Jarvis, estado de tu estrategia","¿Cómo te adaptas?","¿Qué estrategia utilizas?"):
        assert route(phrase)[0]=="cognitive"
