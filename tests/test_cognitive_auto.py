from backend.memory.database import Database
from backend.memory.cognitive import CognitiveMemory

def test_auto_learning(tmp_path, monkeypatch):
    import backend.memory.cognitive as module
    monkeypatch.setattr(module, "has_headroom", lambda: True)
    db = Database(tmp_path / "auto.db")
    m = CognitiveMemory(db)
    text = "Prefiero que me respondas con explicaciones breves."
    assert m.learn_from_message("a", text, 1)
    assert not m.learn_from_message("a", text, 2)
    assert not m.learn_from_message("a", "Prefiero que me respondas con explicaciones largas.", 3)
    assert not m.learn_from_message("a", "Prefiero que me respondas con ejemplos?", 4)
    assert not m.learn_from_message("a", "Prefiero que me hables despacio.", 5, is_minor=True)
    assert not m.learn_from_message("a", "He comprobado que mi password es secreto.", 6)
    assert not m.learn_from_message("a", "La comedia tiene remates.", 7)
    assert m.learn_from_message("a", "He comprobado que las pausas mejoran la comedia.", 8)
    assert not m.recall("b")
    row = m.recall("a", "explicaciones")[0]
    assert db.query_one("SELECT source_message_id FROM cognitive_auto_sources WHERE lesson_id=?", (row["id"],))["source_message_id"] == "1"
    m.handle("a", f"Olvida aprendizaje {row['id']}")
    assert not db.query_one("SELECT source_message_id FROM cognitive_auto_sources WHERE lesson_id=?", (row["id"],))
    db.close()
