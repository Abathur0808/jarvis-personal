"""Tests de la exclusión centralizada de mensajes de prueba del contexto."""

from __future__ import annotations

import pathlib

from backend.memory.context_filter import EXCLUDED_MESSAGE_IDS
from backend.memory.database import Database
from backend.memory.repository import MemoryRepository

EXPECTED_IDS = (
    set(range(103, 111))
    | set(range(117, 125))
    | set(range(127, 133))
    | {96, 98, 102, 114, 116}
)


def test_exclusion_set_exact():
    assert EXCLUDED_MESSAGE_IDS == EXPECTED_IDS
    # 22 IDs de tests + 5 IDs nuevos de atribución incorrecta = 27
    # (110 ya estaba incluido en el rango 103-110)
    assert len(EXCLUDED_MESSAGE_IDS) == 27


def test_get_history_excludes_ids_but_keeps_others(tmp_path, monkeypatch):
    repo = MemoryRepository(Database(tmp_path / "h.db"))
    # Insertar 5 mensajes; excluir los ids 2 y 4
    ids = [repo.add_message("default", "user", f"msg {i}") for i in range(5)]
    monkeypatch.setattr(
        "backend.memory.repository.EXCLUDED_MESSAGE_IDS",
        frozenset({ids[1], ids[3]}),
    )
    hist = repo.get_history("default", limit=20)
    contents = [h["content"] for h in hist]
    assert contents == ["msg 0", "msg 2", "msg 4"]
    # Los registros siguen existiendo en SQLite
    all_rows = repo._db.query("SELECT COUNT(*) AS n FROM messages")
    assert all_rows[0]["n"] == 5


def test_get_history_limit_compensates_exclusions(tmp_path, monkeypatch):
    repo = MemoryRepository(Database(tmp_path / "h.db"))
    ids = [repo.add_message("default", "user", f"msg {i}") for i in range(6)]
    monkeypatch.setattr(
        "backend.memory.repository.EXCLUDED_MESSAGE_IDS",
        frozenset({ids[4], ids[5]}),
    )
    hist = repo.get_history("default", limit=4)
    assert [h["content"] for h in hist] == ["msg 0", "msg 1", "msg 2", "msg 3"]


def test_real_db_excluded_ids_still_exist_and_not_in_history():
    """Verificación con la BD real (solo lectura)."""
    db_path = pathlib.Path("data/jarvis.db")
    if not db_path.exists():
        return  # entorno sin datos reales
    db = Database(str(db_path))
    repo = MemoryRepository(db)

    # 1. Los 27 registros siguen existiendo intactos (si el historial de
    # pruebas fue limpiado con aprobación del usuario, se omite).
    rows = db.query(
        f"SELECT COUNT(*) AS n FROM messages WHERE id IN ({','.join(map(str, EXPECTED_IDS))})"
    )
    if rows[0]["n"] == 0:
        return  # datos de prueba eliminados: nada que verificar
    assert rows[0]["n"] == 27

    # 2. El historial excluye exactamente esos IDs (total dinámico)
    total = db.query(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id='default'"
    )[0]["n"]
    excluded_present = db.query(
        f"SELECT COUNT(*) AS n FROM messages WHERE user_id='default' AND id IN ({','.join(map(str, EXPECTED_IDS))})"
    )[0]["n"]
    # Los textos vacíos (respuestas fallidas) también se excluyen del contexto
    empty_present = db.query(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id='default' "
        "AND (text IS NULL OR TRIM(text)='')"
    )[0]["n"]
    # Y los informes técnicos mal persistidos como chat
    tech_present = db.query(
        "SELECT COUNT(*) AS n FROM messages WHERE user_id='default' "
        "AND role='assistant' AND (text LIKE '%Estado del sistema de voz%' "
        "OR text LIKE '%Whisper: instalado%' OR text LIKE '%Ollama: disponible%')"
    )[0]["n"]
    hist = repo.get_history("default", limit=1000)
    assert len(hist) == total - excluded_present - empty_present - tech_present

    # 3. Mensajes reales recientes sí llegan
    contents = [h["content"] for h in hist]
    assert any("Hola jarvis, como estas?" in c for c in contents)
    # Y los turnos de prueba del usuario (ids 113-116, NO excluidos) sí llegan
    assert any(c == "como me llamo?" for c in contents)


def test_same_excluded_ids_are_preserved_for_other_profiles(tmp_path, monkeypatch):
    repo = MemoryRepository(Database(tmp_path / "h.db"))
    ids = [repo.add_message("alice", "user", f"msg {i}") for i in range(3)]
    monkeypatch.setattr(
        "backend.memory.repository.EXCLUDED_MESSAGE_IDS",
        frozenset(ids),
    )
    hist = repo.get_history("alice", limit=20)
    assert [h["content"] for h in hist] == ["msg 0", "msg 1", "msg 2"]
