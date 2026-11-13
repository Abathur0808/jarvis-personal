"""Repositorio de mensajes y recuerdos.

Separación de memoria:
- messages: historial por user_id (privado de cada usuario).
- kv_store con namespace "shared:home": memoria compartida del hogar.
- kv_store con namespace "user:<id>": preferencias/recuerdos privados.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from backend.memory.context_filter import EXCLUDED_MESSAGE_IDS, is_excluded
from backend.memory.database import Database
from backend.memory.extractor import is_sensitive
from backend.memory.fts import sanitize_recall_query

ROLES = ("user", "assistant", "system")

# Informes de estado técnico que quedaron persistidos como mensajes de chat
# (de depuraciones anteriores). No son conversación: si llegan al contexto,
# el modelo imita ese formato y responde a «¿Quién te creó?» con un informe
# de Whisper/Ollama. Se excluyen SOLO del contexto, nunca de la BD.
_TECHNICAL_REPORT_MARKERS = (
    "Estado del sistema de voz",
    "Whisper: instalado",
    "Ollama: disponible",
)


def _is_technical_report(role: str, text: str) -> bool:
    if role != "assistant":
        return False
    low = text.lower()
    return any(m.lower() in low for m in _TECHNICAL_REPORT_MARKERS)


def _ns_user(user_id: str) -> str:
    return f"user:{user_id}"


SHARED_NS = "shared:home"


class MemoryRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------------- Mensajes ----------------

    def add_message(
        self,
        user_id: str,
        role: str,
        text: str,
        *,
        thread_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> int:
        if role not in ROLES:
            raise ValueError(f"role inválido: {role}")
        cur = self._db.execute(
            """INSERT INTO messages
               (trace_id, user_id, thread_id, timestamp_ns, role, text,
                provider, model)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                uuid.uuid4().hex,
                user_id,
                thread_id,
                time.time_ns(),
                role,
                text,
                provider,
                model,
            ),
        )
        return int(cur.lastrowid)

    def get_history(
        self,
        user_id: str,
        limit: int = 20,
        thread_id: str | None = None,
        exclude_providers: tuple[str, ...] = (),
    ) -> list[dict[str, str]]:
        # Se piden filas extra para compensar las exclusiones del contexto.
        fetch = limit + len(EXCLUDED_MESSAGE_IDS) + 20
        if thread_id is not None:
            rows = self._db.query(
                """SELECT id, role, text, provider FROM messages
                   WHERE user_id=? AND thread_id=?
                   ORDER BY id DESC LIMIT ?""",
                (user_id, thread_id, fetch),
            )
        else:
            # Sin thread_id significa chat sin hilo explícito; no mezclar
            # sesiones de voz ni otros hilos del mismo perfil.
            rows = self._db.query(
                """SELECT id, role, text, provider FROM messages
                   WHERE user_id=? AND thread_id IS NULL
                   ORDER BY id DESC LIMIT ?""",
                (user_id, fetch),
            )
        # Exclusión centralizada: los mensajes de prueba no llegan al
        # modelo, pero permanecen intactos en SQLite.
        rows = [r for r in rows if not is_excluded(r["id"], user_id, EXCLUDED_MESSAGE_IDS)]
        # Respuestas vacías (fallos de generación persistidos) no aportan
        # contexto y confunden al modelo; se excluyen solo del contexto.
        rows = [r for r in rows if (r["text"] or "").strip()]
        # Los mensajes con posibles credenciales pueden permanecer en el
        # historial visible del usuario, pero nunca se reinyectan al LLM.
        rows = [r for r in rows if not is_sensitive(r["text"] or "")]
        rows = [
            r for r in rows
            if not _is_technical_report(r["role"], r["text"] or "")
        ]
        if exclude_providers:
            rows = [
                r for r in rows
                if (r["provider"] or "") not in exclude_providers
            ]
        # rows está en orden DESC (más reciente primero). Se toman los
        # `limit` MÁS RECIENTES (rows[:limit]) y se invierte a cronológico.
        # Antes se usaba rows[-limit:], que devolvía los más ANTIGUOS:
        # el mensaje actual del usuario quedaba fuera del contexto y el
        # payload terminaba en un mensaje del asistente, lo que hacía que
        # Ollama emitiera EOS inmediato (respuesta vacía).
        return [
            {"role": r["role"], "content": r["text"]}
            for r in reversed(rows[:limit])
        ]

    def clear_history(
        self,
        user_id: str,
        thread_id: str | None = None,
    ) -> int:
        """Elimina el historial de mensajes de un usuario.
        
        Args:
            user_id: ID del usuario
            thread_id: ID del thread (opcional, si None elimina todos los threads)
        
        Returns:
            Número de mensajes eliminados
        """
        if thread_id:
            cur = self._db.execute(
                "DELETE FROM messages WHERE user_id=? AND thread_id=?",
                (user_id, thread_id),
            )
        else:
            cur = self._db.execute(
                "DELETE FROM messages WHERE user_id=?",
                (user_id,),
            )
        return cur.rowcount

    def list_messages(
        self, user_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Historial completo para la UI: id, rol, texto y fecha."""
        rows = self._db.query(
            """SELECT id, role, text, timestamp_ns FROM messages
               WHERE user_id=? ORDER BY id DESC LIMIT ?""",
            (user_id, limit),
        )
        rows = [r for r in rows if not is_excluded(r["id"], user_id, EXCLUDED_MESSAGE_IDS)]
        return [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["text"],
                "ts": r["timestamp_ns"] / 1e9,
            }
            for r in reversed(rows)
        ]

    def search_messages(self, user_id: str, query: str, limit: int = 10) -> list[str]:
        """Busca contexto histórico relevante sin reinyectar datos excluidos."""
        fts_query = sanitize_recall_query(query)
        if not fts_query or limit <= 0:
            return []

        # Traer filas adicionales porque luego se excluyen mensajes de
        # depuración, informes técnicos y resultados del agente.
        fetch_limit = max(limit * 3, limit + len(EXCLUDED_MESSAGE_IDS) + 20)
        rows = self._db.query(
            """SELECT m.id, m.role, m.text, m.provider
               FROM messages m
               JOIN messages_fts f ON f.rowid = m.id
               WHERE messages_fts MATCH ? AND m.user_id = ?
                 AND m.role = 'user'
               ORDER BY bm25(messages_fts) ASC, m.timestamp_ns DESC
               LIMIT ?""",
            (fts_query, user_id, fetch_limit),
        )
        filtered = [
            r for r in rows
            if not is_excluded(r["id"], user_id, EXCLUDED_MESSAGE_IDS)
            and (r["text"] or "").strip()
            and not is_sensitive(r["text"] or "")
            and (r["provider"] or "") != "agent"
            and not _is_technical_report(r["role"], r["text"] or "")
        ]
        return [r["text"] for r in filtered[:limit]]

    # ---------------- kv_store (recuerdos/preferencias) ----------------

    def remember(
        self, user_id: str, key: str, value: Any, *, shared: bool = False
    ) -> None:
        from backend.memory.extractor import is_sensitive

        key = key.strip()
        serialized = json.dumps(value, ensure_ascii=False)
        if not key or is_sensitive(key) or is_sensitive(serialized):
            raise ValueError("la clave o el valor contiene datos sensibles")
        if len(key) > 200 or len(serialized) > 4000:
            raise ValueError("la clave o el valor supera el límite permitido")
        ns = SHARED_NS if shared else _ns_user(user_id)
        self._db.execute(
            """INSERT INTO kv_store (namespace, key, value_json, updated_at)
               VALUES (?,?,?,datetime('now'))
               ON CONFLICT(namespace, key) DO UPDATE SET
                 value_json=excluded.value_json,
                 updated_at=excluded.updated_at""",
            (ns, key, serialized),
        )

    def recall(
        self, user_id: str, key: str, *, shared: bool = False
    ) -> Any | None:
        ns = SHARED_NS if shared else _ns_user(user_id)
        row = self._db.query_one(
            "SELECT value_json FROM kv_store WHERE namespace=? AND key=?",
            (ns, key),
        )
        return json.loads(row["value_json"]) if row else None

    def list_memories(self, user_id: str, *, shared: bool = False) -> dict[str, Any]:
        ns = SHARED_NS if shared else _ns_user(user_id)
        rows = self._db.query(
            "SELECT key, value_json FROM kv_store WHERE namespace=?", (ns,)
        )
        return {r["key"]: json.loads(r["value_json"]) for r in rows}

    def forget(self, user_id: str, key: str, *, shared: bool = False) -> bool:
        ns = SHARED_NS if shared else _ns_user(user_id)
        cur = self._db.execute(
            "DELETE FROM kv_store WHERE namespace=? AND key=?", (ns, key)
        )
        return cur.rowcount > 0
