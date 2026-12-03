from backend.memory.database import Database
from backend.memory.cognitive import CognitiveMemory, command
from backend.api.cloud_query import route

def test_topic_isolation_and_exact_count(tmp_path):
    db=Database(tmp_path/"scope.db")
    m=CognitiveMemory(db)
    for lesson in ("Mi lenguaje de prueba es Java","Mi lenguaje de prueba es Python",
                   "Mi animal de prueba favorito es el gato","Mi animal de prueba favorito es el perro"):
        m.learn("a","knowledge",lesson)
    m.learn("b","knowledge","Mi animal de prueba favorito es un caballo")
    result=m.handle("a","Busca contradicciones sobre mi animal de prueba")
    assert "gato" in result and "perro" in result
    assert "Python" not in result and "Java" not in result and "caballo" not in result
    result=m.handle("a","Qué has aprendido sobre mi animal de prueba")
    assert "gato" in result and "perro" in result and "Python" not in result
    status=m.handle("a","Cuántos recuerdos tienes guardados")
    assert "4 enseñanzas" in status and "4 de conocimiento" in status
    assert "no incluye la memoria convencional" in status
    assert "1 enseñanzas" in m.handle("b","Estado del aprendizaje")
    assert "No detecté" in m.audit("a","animal de prueba inexistente")
    db.close()

def test_voice_command_variants():
    for phrase in ("Jarvis, estado del aprendizaje.","¿Cuántos recuerdos tienes?",
                   "¿Cuántas enseñanzas tienes guardadas?",
                   "Jarvis, detecta contradicciones sobre mi animal de prueba.",
                   "¿Hay contradicciones en mi animal de prueba?"):
        assert route(phrase)[0]=="cognitive"
    assert command("No busques contradicciones sobre mi animal") is None
