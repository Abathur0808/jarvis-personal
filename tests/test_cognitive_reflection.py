from backend.memory.database import Database
from backend.memory.cognitive import CognitiveMemory, command
from backend.api.cloud_query import route

def test_review_correction_and_index(tmp_path, monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    path = tmp_path / "c.db"
    db = Database(path)
    m = CognitiveMemory(db)
    assert m.learn_from_message("a","Prefiero que me respondas con explicaciones breves.",1)
    lesson = m.recall("a")[0]["id"]
    assert "extraída" in m.handle("a",f"Revisa aprendizaje {lesson}")
    assert "No encontré" in m.handle("b",f"Corrige aprendizaje {lesson}: Texto ajeno.")
    assert "No guardé" in m.handle("a",f"Corrige aprendizaje {lesson}: mi password es secreto")
    assert "Corregí" in m.handle("a",f"Corrige aprendizaje {lesson}: Prefiero explicaciones detalladas.")
    assert not m.recall("a","breves")
    assert m.recall("a","detalladas")[0]["id"] == lesson
    assert "corregida explícitamente" in m.review("a",lesson)
    assert not db.query_one("SELECT 1 FROM cognitive_auto_sources WHERE lesson_id=?",(lesson,))
    db.close()
    db = Database(path)
    m = CognitiveMemory(db)
    assert "detalladas" in m.review("a",lesson)
    m.handle("a",f"Olvida aprendizaje {lesson}")
    assert not db.query_one("SELECT 1 FROM cognitive_reviews WHERE lesson_id=?",(lesson,))
    db.close()

def test_reflection_streaks_and_isolation(tmp_path,monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module,"has_headroom",lambda:True)
    db = Database(tmp_path/"c.db")
    m = CognitiveMemory(db)
    assert "Todavía" in m.handle("b","Analiza tus errores")
    m.observe("a","web","network")
    m.observe("a","web","timeout")
    m.observe("a","chat","completed")
    assert "2 fallos consecutivos" in m.reflect("a")
    assert "conectividad" in m.reflect("a")
    assert "Todavía" in m.reflect("b")
    m.observe("a","web","completed")
    assert "fallos consecutivos" not in m.reflect("a")
    m.observe("a","web","network")
    assert "1 fallos consecutivos" in m.reflect("a")
    db.close()

def test_v3_routing():
    assert route("Jarvis, analiza tus errores")[0] == "cognitive"
    assert route("Revisa aprendizaje número 2")[0] == "cognitive"
    assert command("Corrige aprendizaje 2: texto nuevo") == ("correct",2,"texto nuevo")
