from backend.memory.database import Database
from backend.memory.cognitive import CognitiveMemory
from backend.api.cloud_query import route

def test_links_persistence_cleanup_and_context(tmp_path,monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    path=tmp_path/"links.db"
    db=Database(path)
    m=CognitiveMemory(db)
    m.learn("a","knowledge","Python facilita automatizaciones")
    first=m.recall("a","Python")[0]["id"]
    m.learn("a","experience","SQLite conserva registros")
    second=m.recall("a","SQLite")[0]["id"]
    assert "Relacioné" in m.handle("a",f"Consolida aprendizajes {first} y {second}")
    assert "ya están" in m.relate("a",second,first)
    assert "SQLite" in m.context("a","Python")
    assert len(m.recall("a"))==2
    assert not m.linked("b",first)
    assert "Necesito" in m.relate("b",first,second)
    db.close()
    db=Database(path)
    m=CognitiveMemory(db)
    assert "SQLite" in m.show_links("a",first)
    assert "Eliminé la relación" in m.unlink("a",first,second)
    assert len(m.recall("a"))==2
    m.relate("a",first,second)
    m.correct("a",second,"SQLite guarda datos")
    assert not m.linked("a",first)
    m.relate("a",first,second)
    m.handle("a",f"Olvida aprendizaje {second}")
    assert not m.linked("a",first)
    db.close()

def test_contradictions_and_no_automatic_mutation(tmp_path):
    db=Database(tmp_path/"audit.db")
    m=CognitiveMemory(db)
    m.learn("a","knowledge","Mi lenguaje de prueba es Java")
    m.learn("a","knowledge","Mi lenguaje de prueba es Python")
    first,second=[r["id"] for r in m.recall("a")]
    assert "posibles valores" in m.compare("a",first,second)
    assert "posibles valores" in m.audit("a","lenguaje de prueba")
    assert "Revisa" in m.relate("a",first,second)
    assert not m.linked("a",first)
    assert len(m.recall("a"))==2
    assert "No detecté" in m.audit("b","lenguaje de prueba")
    db.close()

def test_v4_commands():
    for phrase in ("Consolida aprendizajes 1 y 2","Desvincula aprendizajes 1 y 2",
                   "Compara aprendizajes 1 y 2","Muestra los aprendizajes relacionados con el aprendizaje 1",
                   "Busca contradicciones sobre Python"):
        assert route(phrase)[0]=="cognitive"
