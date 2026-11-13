"""Capa de base de datos SQLite.

Esquema propio inspirado en dodaios/memory/schema.sql (Apache-2.0),
simplificado para la Fase 1:

- messages: turnos de conversación con FTS5 para búsqueda full-text.
- kv_store: datos clave-valor por namespace (preferencias, recuerdos).
- profiles: usuarios del hogar con permisos.

Todo es idempotente: puede ejecutarse en cada arranque.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id     TEXT NOT NULL,
    user_id      TEXT NOT NULL,
    thread_id    TEXT,
    timestamp_ns INTEGER NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('user','assistant','system')),
    text         TEXT NOT NULL,
    provider     TEXT,
    model        TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_messages_user   ON messages(user_id);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id);
CREATE INDEX IF NOT EXISTS idx_messages_ts     ON messages(timestamp_ns);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text,
    content='messages',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
END;

CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
    INSERT INTO messages_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE TABLE IF NOT EXISTS kv_store (
    namespace   TEXT NOT NULL,
    key         TEXT NOT NULL,
    value_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (namespace, key)
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id     TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    is_minor    INTEGER NOT NULL DEFAULT 0,
    permissions TEXT NOT NULL DEFAULT 'standard',
    voice_prefs TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Recuerdos estructurados (Fase 2).
-- owner_id: user_id del dueño; 'home' para la memoria compartida.
-- scope: 'private' (solo el dueño) | 'shared' (todo el hogar).
-- status: pending -> approved | rejected; conflict = posible contradicción.
CREATE TABLE IF NOT EXISTS memories (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     TEXT NOT NULL,
    scope        TEXT NOT NULL DEFAULT 'private'
                 CHECK (scope IN ('private','shared')),
    category     TEXT NOT NULL DEFAULT 'fact'
                 CHECK (category IN ('preference','project','goal','fact','note')),
    key          TEXT NOT NULL,
    value        TEXT NOT NULL,
    confidence   REAL NOT NULL DEFAULT 0.5,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','approved','rejected','conflict','superseded')),
    source       TEXT NOT NULL DEFAULT 'inferred'
                 CHECK (source IN ('explicit','inferred','manual','llm')),
    source_message_id INTEGER,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now')),
    -- E6-M1: clasificación, vigencia y archivado (aditivo; en BDs
    -- pre-E6 las añade Database._migrate vía ALTER TABLE).
    kind         TEXT,   -- fact|preference|goal|project|decision|commitment|opinion|hypothesis|instruction|temporary
    importance   TEXT,   -- critical|high|medium|low|temporary
    epistemic    TEXT,   -- confirmed|inferred|hypothesis|opinion
    valid_from   TEXT,
    valid_to     TEXT,
    last_confirmed_at TEXT,
    supersedes_id INTEGER,
    entity_id    INTEGER,
    archived_at  TEXT,   -- NOT NULL = archivada (M1; status nativo en M3)
    UNIQUE(owner_id, scope, key)
);

CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(owner_id, scope);
CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status);

-- Tareas del motor de agente (Fase 7.2): persistencia para recuperación tras reinicio.
CREATE TABLE IF NOT EXISTS agent_tasks (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    objective   TEXT NOT NULL,
    state       TEXT NOT NULL,
    summary     TEXT,
    error       TEXT,
    steps_json  TEXT,
    llm_calls   INTEGER DEFAULT 0,
    created_at  REAL NOT NULL,
    finished_at REAL
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_user ON agent_tasks(user_id, created_at);

-- Compromisos del usuario (E5 Etapa 4B): tareas/pendientes expresados
-- explícitamente en conversación. Aditiva: no toca tablas existentes.
CREATE TABLE IF NOT EXISTS commitments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id     TEXT NOT NULL,
    description  TEXT NOT NULL,
    due          TEXT,               -- fecha límite ISO (YYYY-MM-DD) si fue expresada
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','done','cancelled')),
    source_message_id INTEGER,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_commitments_owner ON commitments(owner_id, status);

-- E6-M1: auditoría de memoria (quién/qué/cuándo/por qué cambió).
CREATE TABLE IF NOT EXISTS memory_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id    INTEGER,
    owner_id     TEXT NOT NULL,
    event        TEXT NOT NULL,
    actor        TEXT NOT NULL,
    detail       TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_memory_events_mem ON memory_events(memory_id);
CREATE INDEX IF NOT EXISTS idx_memory_events_owner ON memory_events(owner_id, created_at);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    key,
    value,
    category,
    content='memories',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, key, value, category)
    VALUES (new.id, new.key, new.value, new.category);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, key, value, category)
    VALUES ('delete', old.id, old.key, old.value, old.category);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, key, value, category)
    VALUES ('delete', old.id, old.key, old.value, old.category);
    INSERT INTO memories_fts(rowid, key, value, category)
    VALUES (new.id, new.key, new.value, new.category);
END;
"""


class Database:
    """Acceso SQLite síncrono y mínimo (suficiente para Fase 1)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    # Columnas E6-M1 añadidas a memories en BDs existentes (ALTER aditivo).
    _MEMORY_MIGRATIONS = (
        "kind TEXT",
        "importance TEXT",
        "epistemic TEXT",
        "valid_from TEXT",
        "valid_to TEXT",
        "last_confirmed_at TEXT",
        "supersedes_id INTEGER",
        "entity_id INTEGER",
        "archived_at TEXT",
    )

    def _migrate(self) -> None:
        """Migraciones aditivas idempotentes para BDs pre-E6.

        ALTER TABLE ADD COLUMN no toca datos existentes; solo se ejecuta
        si la columna falta (PRAGMA table_info). Reversible: las columnas
        nuevas son nullable y pueden ignorarse o eliminarse con rebuild.
        """
        cols = {
            r[1] for r in self._conn.execute("PRAGMA table_info(memories)")
        }
        for decl in self._MEMORY_MIGRATIONS:
            name = decl.split()[0]
            if name not in cols:
                self._conn.execute(
                    f"ALTER TABLE memories ADD COLUMN {decl}"
                )

    @contextmanager
    def transaction(self):
        """Transacción atómica y segura ante concurrencia sobre la conexión compartida."""
        with self._lock:
            depth = getattr(self._local, "transaction_depth", 0)
            savepoint = f"jarvis_sp_{depth}"
            if depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            else:
                self._conn.execute(f"SAVEPOINT {savepoint}")
            self._local.transaction_depth = depth + 1
            try:
                yield self
            except BaseException:
                if depth == 0:
                    self._conn.rollback()
                else:
                    self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                raise
            else:
                try:
                    if depth == 0:
                        self._conn.commit()
                    else:
                        self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                except BaseException:
                    if depth == 0:
                        self._conn.rollback()
                    else:
                        self._conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                        self._conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                    raise
            finally:
                self._local.transaction_depth = depth

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            if getattr(self._local, "transaction_depth", 0) == 0:
                self._conn.commit()
            return cur

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
