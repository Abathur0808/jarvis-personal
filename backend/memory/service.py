"""Servicio de memoria de recuerdos (Fase 2).

Orquesta:
- Extracción de candidatos desde mensajes (extractor.py).
- Almacenamiento con estados: pending -> approved | rejected | conflict.
- Recuperación contextual vía FTS5 (solo recuerdos aprobados).
- Gestión: consultar, corregir, eliminar, aprobar, rechazar.
- Seguridad: filtro de datos sensibles, aislamiento por usuario,
  memoria compartida controlada, restricción para menores.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from functools import wraps
import time
from dataclasses import dataclass
from typing import Any

from backend.memory.commitments import (
    commitments_block as _commitments_block,
    commitments_for_context as _commitments_for_context,
    extract_commitments,
    add_commitment,
    close_commitment,
)
from backend.memory.database import Database
from backend.memory.extractor import MemoryCandidate, extract_candidates
from backend.memory.fts import sanitize_recall_query

SHARED_OWNER = "home"
SHARED_SCOPE = "shared"
PRIVATE_SCOPE = "private"

VALID_STATUSES = ("pending", "approved", "rejected", "conflict", "superseded")

def _has_recall_coverage(row: Any, query_terms: list[str]) -> bool:
    """Evita aceptar un recuerdo por una sola coincidencia accidental.

    Para consultas con varios términos exige que al menos dos aparezcan en
    la clave, el valor o la categoría. Las consultas de un único término
    siguen funcionando, pero las preguntas de preferencias se enriquecen
    con sinónimos antes de aplicar esta cobertura.
    """
    terms = list(dict.fromkeys(term for term in query_terms if term))
    if not terms:
        return False
    text = " ".join(
        str(row[name] or "")
        for name in ("key", "value", "category")
        if name in row.keys()
    ).replace("_", " ").lower()
    normalized = unicodedata.normalize("NFKD", text)
    normalized = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    tokens = set(re.findall(r"[a-z0-9]+", normalized))
    matched = sum(term in tokens for term in terms)
    required = 1 if len(terms) == 1 else 2
    return matched >= required



def _atomic(method):
    """Ejecuta una operación de memoria y su auditoría en una transacción."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._db.transaction():
            return method(self, *args, **kwargs)
    return wrapped


@dataclass(frozen=True)
class MemoryItem:
    id: int
    owner_id: str
    scope: str
    category: str
    key: str
    value: str
    confidence: float
    status: str
    source: str
    source_message_id: int | None
    created_at: str
    updated_at: str
    kind: str | None = None
    importance: str | None = None
    epistemic: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    last_confirmed_at: str | None = None
    supersedes_id: int | None = None
    entity_id: int | None = None
    archived_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner_id": self.owner_id,
            "scope": self.scope,
            "category": self.category,
            "key": self.key,
            "value": self.value,
            "confidence": self.confidence,
            "status": self.status,
            "source": self.source,
            "source_message_id": self.source_message_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "kind": self.kind,
            "importance": self.importance,
            "epistemic": self.epistemic,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "last_confirmed_at": self.last_confirmed_at,
            "supersedes_id": self.supersedes_id,
            "entity_id": self.entity_id,
            "archived_at": self.archived_at,
        }


def _row_to_item(row: sqlite3.Row) -> MemoryItem:
    keys = set(row.keys())
    def _get(name: str) -> Any:
        return row[name] if name in keys else None
    return MemoryItem(
        id=row["id"],
        owner_id=row["owner_id"],
        scope=row["scope"],
        category=row["category"],
        key=row["key"],
        value=row["value"],
        confidence=row["confidence"],
        status=row["status"],
        source=row["source"],
        source_message_id=row["source_message_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        kind=_get("kind"),
        importance=_get("importance"),
        epistemic=_get("epistemic"),
        valid_from=_get("valid_from"),
        valid_to=_get("valid_to"),
        last_confirmed_at=_get("last_confirmed_at"),
        supersedes_id=_get("supersedes_id"),
        entity_id=_get("entity_id"),
        archived_at=_get("archived_at"),
    )


class MemoryService:
    def __init__(self, db: Database) -> None:
        self._db = db
        # Propuestas de voz pendientes de confirmación (E6-M1).
        # user_id -> {"memory_id": int, "ts": float}
        self._voice_pending: dict[str, dict[str, Any]] = {}
        # E6-M1.1: último recuerdo propuesto por voz (cooldown anti-repetición)
        self._voice_last_proposed: dict[str, dict[str, Any]] = {}
        self._VOICE_TTL = 180.0  # segundos

    # ------------------------------------------------------------------
    # Auditoría (E6-M1)
    # ------------------------------------------------------------------

    def _log_event(
        self,
        memory_id: int | None,
        owner_id: str,
        event: str,
        actor: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._db.execute(
            """INSERT INTO memory_events (memory_id, owner_id, event, actor, detail)
               VALUES (?,?,?,?,?)""",
            (memory_id, owner_id, event, actor, json.dumps(detail or {}, ensure_ascii=False)),
        )

    def list_events(
        self, user_id: str, *, memory_id: int | None = None,
        limit: int = 100, allow_shared: bool = False,
    ) -> list[dict[str, Any]]:
        """Eventos de auditoría privados; los del hogar requieren permiso explícito."""
        if memory_id is not None:
            visible = self.get_memory(
                memory_id, user_id, allow_shared=allow_shared
            )
            if visible is None:
                return []
            rows = self._db.query(
                """SELECT * FROM memory_events
                   WHERE owner_id=? AND memory_id=? ORDER BY id DESC LIMIT ?""",
                (visible.owner_id, memory_id, limit),
            )
        elif allow_shared:
            rows = self._db.query(
                """SELECT * FROM memory_events WHERE owner_id IN (?,?)
                   ORDER BY id DESC LIMIT ?""",
                (user_id, SHARED_OWNER, limit),
            )
        else:
            rows = self._db.query(
                """SELECT * FROM memory_events WHERE owner_id=?
                   ORDER BY id DESC LIMIT ?""",
                (user_id, limit),
            )
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Extracción y almacenamiento
    # ------------------------------------------------------------------

    @_atomic
    def process_user_message(
        self,
        user_id: str,
        text: str,
        *,
        source_message_id: int | None = None,
        is_minor: bool = False,
        allow_shared: bool = False,
    ) -> list[MemoryItem]:
        """Extrae recuerdos de un mensaje del usuario y los almacena.

        - Explícitos ("recuerda que...") -> approved directamente.
        - Inferidos (patrones) -> pending (requieren aprobación).
        - Nunca almacena datos sensibles.
        - Menores: no pueden crear recuerdos compartidos.
        """
        candidates = extract_candidates(text)
        stored: list[MemoryItem] = []
        for cand in candidates:
            item = self._store_candidate(
                user_id,
                cand,
                source_message_id=source_message_id,
                is_minor=is_minor,
                # Tener permiso para leer memoria compartida NO autoriza
                # a guardar automáticamente datos personales en el hogar.
                allow_shared=False,
            )
            if item is not None:
                stored.append(item)
        # E5 4B-2: compromisos explícitos del usuario (tabla aparte,
        # no son recuerdos kv ni memories).
        self.process_commitments(user_id, text, source_message_id=source_message_id)
        return stored

    # ------------------------------------------------------------------
    # Compromisos (E5 Etapa 4B)
    # ------------------------------------------------------------------

    def process_commitments(
        self,
        user_id: str,
        text: str,
        *,
        source_message_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Extrae y persiste compromisos/cierres de un mensaje del usuario.

        Conservador: solo patrones explícitos de primera persona; nunca
        inventa fechas ni registra deseos, hipótesis o terceros.
        """
        changed: list[dict[str, Any]] = []
        for cand in extract_commitments(text):
            if cand.action == "add":
                cid = add_commitment(self._db, user_id, cand, source_message_id)
                if cid is not None:
                    changed.append({"id": cid, "action": "add", "description": cand.description, "due": cand.due})
            else:
                if close_commitment(self._db, user_id, cand):
                    changed.append({"action": cand.action, "description": cand.description})
        return changed

    def commitments_for_context(self, user_id: str, query: str, *, limit: int = 3) -> list[str]:
        """Compromisos pendientes relevantes para el contexto del LLM."""
        return _commitments_for_context(self._db, user_id, query, limit=limit)

    def commitments_block(self, user_id: str, query: str, *, limit: int = 5) -> str | None:
        """Bloque estructurado de compromisos para el system prompt (E5 4C).

        Devuelve None cuando la consulta no tiene relación con
        compromisos (no se inyecta nada).
        """
        return _commitments_block(self._db, user_id, query, limit=limit)

    def list_commitments(self, user_id: str, *, status: str = "pending") -> list[dict[str, Any]]:
        rows = self._db.query(
            """SELECT id, description, due, status, created_at, updated_at
               FROM commitments WHERE owner_id=? AND status=?
               ORDER BY due IS NULL, due ASC, created_at DESC""",
            (user_id, status),
        )
        return [dict(r) for r in rows]

    def store_manual(
        self,
        user_id: str,
        key: str,
        value: str,
        *,
        category: str = "fact",
        scope: str = PRIVATE_SCOPE,
        is_minor: bool = False,
    ) -> MemoryItem:
        """Almacena un recuerdo creado manualmente por el usuario (approved)."""
        key = key.strip()
        value = value.strip()
        if scope not in (PRIVATE_SCOPE, SHARED_SCOPE):
            raise ValueError("scope debe ser private o shared")
        if not key or len(key) > 200 or not value or len(value) > 2000:
            raise ValueError("clave o valor vacío/supera el límite permitido")
        cand = MemoryCandidate(
            key=key,
            value=value,
            category=category,
            confidence=1.0,
            source="manual",
        )
        item = self._store_candidate(
            user_id,
            cand,
            source_message_id=None,
            is_minor=is_minor,
            allow_shared=(scope == SHARED_SCOPE),
            force_status="approved",
        )
        if item is None:
            raise ValueError("no se pudo almacenar el recuerdo")
        return item

    @_atomic
    def _store_candidate(
        self,
        user_id: str,
        cand: MemoryCandidate,
        *,
        source_message_id: int | None,
        is_minor: bool,
        allow_shared: bool,
        force_status: str | None = None,
    ) -> MemoryItem | None:
        from backend.memory.extractor import is_sensitive

        if is_sensitive(cand.value) or is_sensitive(cand.key):
            return None  # nunca guardar secretos

        # Decidir scope: compartido solo si se autoriza explícitamente
        # y el usuario no es menor.
        scope = PRIVATE_SCOPE
        owner_id = user_id
        if allow_shared and not is_minor:
            scope = SHARED_SCOPE
            owner_id = SHARED_OWNER

        # Estado inicial
        if force_status:
            status = force_status
        elif cand.source == "explicit":
            status = "approved"
        else:
            status = "pending"

        # ¿Ya existe un recuerdo con la misma clave?
        existing = self._db.query_one(
            "SELECT * FROM memories WHERE owner_id=? AND scope=? AND key=?",
            (owner_id, scope, cand.key),
        )

        kind = cand.resolved_kind()
        importance = cand.resolved_importance()
        epistemic = cand.resolved_epistemic()

        if existing is not None:
            if existing["value"] == cand.value:
                # Mismo contenido: refrescar confianza/actualización
                self._db.execute(
                    """UPDATE memories SET confidence=MAX(confidence, ?),
                       updated_at=datetime('now') WHERE id=?""",
                    (cand.confidence, existing["id"]),
                )
                return _row_to_item(
                    self._db.query_one(
                        "SELECT * FROM memories WHERE id=?", (existing["id"],)
                    )
                )
            # Valor diferente -> posible contradicción.
            # E6-M1/E6-M1.1: NUNCA sobrescribir un recuerdo existente
            # in-place (ni approved ni pending). Se crea un candidato
            # alternativo con clave sufijada '#alt' en estado 'conflict'
            # que conserva el registro original y la relación entre
            # ambos (evento conflict_detected con old_value/new_value).
            # El usuario decide; ningún proceso automático cambia la
            # autorización.
            return self._store_conflict_alt(
                owner_id=owner_id,
                scope=scope,
                cand=cand,
                existing=existing,
                source_message_id=source_message_id,
                kind=kind,
                importance=importance,
                epistemic=epistemic,
            )

        cur = self._db.execute(
            """INSERT INTO memories
               (owner_id, scope, category, key, value, confidence, status,
                source, source_message_id, kind, importance, epistemic)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                owner_id,
                scope,
                cand.category,
                cand.key,
                cand.value,
                cand.confidence,
                status,
                cand.source,
                source_message_id,
                kind,
                importance,
                epistemic,
            ),
        )
        new_id = cur.lastrowid
        self._log_event(
            new_id, owner_id, "proposed", "system",
            {
                "key": cand.key, "value": cand.value[:200],
                "kind": kind, "importance": importance, "epistemic": epistemic,
                "source": cand.source, "source_message_id": source_message_id,
                "initial_status": status,
            },
        )
        return _row_to_item(
            self._db.query_one("SELECT * FROM memories WHERE id=?", (new_id,))
        )

    @_atomic
    def _store_conflict_alt(
        self,
        *,
        owner_id: str,
        scope: str,
        cand: MemoryCandidate,
        existing: sqlite3.Row,
        source_message_id: int | None,
        kind: str,
        importance: str,
        epistemic: str,
    ) -> MemoryItem:
        """Candidato que contradice a un recuerdo existente.

        No toca el recuerdo original (approved o pending): crea una fila
        alternativa con clave '{key}#alt' en estado 'conflict'. El usuario
        decide: aprobarla (reemplaza al original) o rechazarla (se
        conserva el original intacto). E6-M1.1: aplica a cualquier
        estado del original; ningún proceso automático lo modifica.
        """
        alt_key = f"{cand.key}#alt"
        # Reutilizar solo una propuesta aún abierta. Una alternativa
        # rechazada conserva su historial y nunca se reactiva en silencio.
        alt = self._db.query_one(
            "SELECT * FROM memories WHERE owner_id=? AND scope=? AND key=?",
            (owner_id, scope, alt_key),
        )
        if alt is not None and alt["status"] not in ("pending", "conflict"):
            suffix = 2
            while True:
                candidate_key = f"{cand.key}#alt{suffix}"
                candidate_alt = self._db.query_one(
                    "SELECT * FROM memories WHERE owner_id=? AND scope=? AND key=?",
                    (owner_id, scope, candidate_key),
                )
                if candidate_alt is None or candidate_alt["status"] in ("pending", "conflict"):
                    alt_key = candidate_key
                    alt = candidate_alt
                    break
                suffix += 1
        if alt is not None and alt["status"] in ("pending", "conflict"):
            prev_value = alt["value"]
            self._db.execute(
                """UPDATE memories SET value=?, confidence=?, status='conflict',
                   source=?, source_message_id=?, kind=?, importance=?,
                   epistemic=?, updated_at=datetime('now') WHERE id=?""",
                (
                    cand.value, cand.confidence, cand.source, source_message_id,
                    kind, importance, epistemic, alt["id"],
                ),
            )
            self._log_event(
                alt["id"], owner_id, "conflict_detected", "system",
                {"conflicts_with": existing["id"],
                 "old_value": prev_value[:200],
                 "base_value": existing["value"][:200],
                 "new_value": cand.value[:200]},
            )
            return _row_to_item(
                self._db.query_one("SELECT * FROM memories WHERE id=?", (alt["id"],))
            )
        cur = self._db.execute(
            """INSERT INTO memories
               (owner_id, scope, category, key, value, confidence, status,
                source, source_message_id, kind, importance, epistemic)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                owner_id, scope, cand.category, alt_key, cand.value,
                cand.confidence, "conflict", cand.source, source_message_id,
                kind, importance, epistemic,
            ),
        )
        new_id = cur.lastrowid
        self._log_event(
            new_id, owner_id, "conflict_detected", "system",
            {
                "conflicts_with": existing["id"],
                "base_key": cand.key,
                "old_value": existing["value"][:200],
                "new_value": cand.value[:200],
                "source_message_id": source_message_id,
            },
        )
        return _row_to_item(
            self._db.query_one("SELECT * FROM memories WHERE id=?", (new_id,))
        )

    def recall_key(
        self, user_id: str, key: str, *, allow_shared: bool = False
    ) -> str | None:
        """Devuelve un recuerdo aprobado del perfil activo.

        La memoria compartida solo se consulta cuando el llamador acredita
        que el perfil tiene permiso para acceder a ella.
        """
        shared_clause = " OR (scope='shared' AND owner_id=?)" if allow_shared else ""
        params: tuple[Any, ...] = (key, user_id, SHARED_OWNER) if allow_shared else (key, user_id)
        row = self._db.query_one(
            f"""SELECT value FROM memories
                WHERE key=? AND status='approved' AND archived_at IS NULL
                  AND (scope='private' AND owner_id=?{shared_clause})
                ORDER BY CASE scope WHEN 'private' THEN 0 ELSE 1 END
                LIMIT 1""",
            params,
        )
        return row["value"] if row else None

    # ------------------------------------------------------------------
    # Recuperación contextual
    # ------------------------------------------------------------------

    def retrieve_context_records(
        self, user_id: str, query: str, *, limit: int = 5,
        allow_shared: bool = False,
    ) -> list[dict[str, Any]]:
        """Recupera recuerdos aprobados conservando su clasificación y vigencia.

        La consulta nunca devuelve candidatos pendientes, conflictos,
        recuerdos rechazados, archivados ni datos fuera del ámbito visible.
        """
        fts_query = sanitize_recall_query(query)
        if not fts_query or limit <= 0:
            return []
        query_terms = fts_query.split(" OR ")
        shared_clause = " OR (m.scope='shared' AND m.owner_id=?)" if allow_shared else ""
        params: tuple[Any, ...] = (fts_query, user_id, SHARED_OWNER, limit) if allow_shared else (fts_query, user_id, limit)
        try:
            rows = self._db.query(
                f"""SELECT m.id, m.owner_id, m.scope, m.key, m.value,
                           m.category, m.kind, m.importance, m.epistemic,
                           m.source, m.confidence, m.valid_from, m.valid_to,
                           m.last_confirmed_at, m.source_message_id,
                           m.created_at, m.updated_at
                    FROM memories m
                    JOIN memories_fts f ON f.rowid = m.id
                    WHERE memories_fts MATCH ?
                      AND m.status = 'approved'
                      AND m.archived_at IS NULL
                      AND (m.valid_from IS NULL OR date(m.valid_from) <= date('now'))
                      AND (m.valid_to IS NULL OR date(m.valid_to) >= date('now'))
                      AND ((m.scope='private' AND m.owner_id=?){shared_clause})
                    ORDER BY bm25(memories_fts) ASC, m.confidence DESC, m.updated_at DESC
                    LIMIT ?""",
                params,
            )
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows if _has_recall_coverage(r, query_terms)]

    def retrieve_for_context(
        self, user_id: str, query: str, *, limit: int = 5,
        allow_shared: bool = False,
    ) -> list[str]:
        """Compatibilidad: recuerdos aprobados en formato legible.

        La memoria compartida requiere opt-in explícito del llamador.
        """
        records = self.retrieve_context_records(
            user_id, query, limit=limit, allow_shared=allow_shared
        )
        return [f"{r['key']}: {r['value']}" for r in records]

    def retrieve_pending_for_context(
        self, user_id: str, query: str, *, limit: int = 3,
        allow_shared: bool = False,
    ) -> list[str]:
        """Recuerdos PENDIENTES pertinentes para `query` (E6-M1.2).

        Mismo mecanismo FTS que retrieve_for_context pero status='pending'.
        El llamador DEBE etiquetarlos como no confirmados; nunca se
        devuelven como hechos.
        """
        fts_query = sanitize_recall_query(query)
        if not fts_query:
            return []
        query_terms = fts_query.split(" OR ")
        shared_clause = " OR (m.scope='shared' AND m.owner_id=?)" if allow_shared else ""
        params: tuple[Any, ...] = (fts_query, user_id, SHARED_OWNER, limit) if allow_shared else (fts_query, user_id, limit)
        try:
            rows = self._db.query(
                f"""SELECT m.key, m.value, m.category FROM memories m
                    JOIN memories_fts f ON f.rowid = m.id
                    WHERE memories_fts MATCH ?
                      AND m.status = 'pending'
                      AND m.archived_at IS NULL
                      AND (m.scope='private' AND m.owner_id=?{shared_clause})
                    ORDER BY bm25(memories_fts) ASC, m.updated_at DESC
                    LIMIT ?""",
                params,
            )
        except sqlite3.OperationalError:
            return []
        return [
            f"{r['key']}: {r['value']}" for r in rows
            if _has_recall_coverage(r, query_terms)
        ]

    # ------------------------------------------------------------------
    # Gestión
    # ------------------------------------------------------------------

    def list_memories(
        self,
        user_id: str,
        *,
        status: str | None = None,
        scope: str | None = None,
        include_shared: bool = False,
    ) -> list[MemoryItem]:
        """Lista recuerdos visibles para el usuario.

        Privados propios + compartidos (si include_shared).
        """
        clauses = [
            "((owner_id=? AND scope='private')"
            + (" OR (owner_id=? AND scope='shared')" if include_shared else "")
            + ")"
        ]
        params: list[Any] = [user_id]
        if include_shared:
            params.append(SHARED_OWNER)
        if status:
            clauses.append("status=?")
            params.append(status)
        if scope:
            clauses.append("scope=?")
            params.append(scope)
        sql = (
            "SELECT * FROM memories WHERE "
            + " AND ".join(clauses)
            + " ORDER BY updated_at DESC"
        )
        return [_row_to_item(r) for r in self._db.query(sql, tuple(params))]

    def get_memory(
        self, memory_id: int, user_id: str, *, allow_shared: bool = False
    ) -> MemoryItem | None:
        """Obtiene un recuerdo privado propio o compartido con permiso explícito."""
        row = self._db.query_one("SELECT * FROM memories WHERE id=?", (memory_id,))
        if row is None:
            return None
        item = _row_to_item(row)
        if item.scope == PRIVATE_SCOPE and item.owner_id != user_id:
            return None
        if item.scope == SHARED_SCOPE and not allow_shared:
            return None
        return item

    @_atomic
    def approve(
        self, memory_id: int, user_id: str, *, actor: str = "user",
        allow_shared: bool = False,
    ) -> MemoryItem | None:
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None or item.status not in ("pending", "conflict"):
            return None
        if item.archived_at is not None:
            return None
        # Si era conflicto, el recuerdo anterior queda superseded.
        # Para claves '#alt' se resuelve el reemplazo explícito.
        if item.status == "conflict":
            self._resolve_conflict_approval(item, actor=actor)
        else:
            self._supersede_previous(item)
        self._db.execute(
            """UPDATE memories SET status='approved',
               last_confirmed_at=datetime('now'),
               updated_at=datetime('now') WHERE id=?""",
            (memory_id,),
        )
        self._log_event(memory_id, item.owner_id, "approved", actor, {"key": item.key})
        # Limpiar propuesta de voz si era la pendiente
        self._clear_voice_if(memory_id, user_id)
        return self.get_memory(memory_id, user_id, allow_shared=allow_shared)

    def _resolve_conflict_approval(self, item: MemoryItem, *, actor: str) -> None:
        """Al aprobar un '#alt', el confirmado base pasa a superseded
        y se le renombra la clave para liberar el UNIQUE(owner,scope,key)."""
        alt_match = re.fullmatch(r"(.+)#alt(?:\d+)?", item.key)
        if not alt_match:
            self._supersede_previous(item)
            return
        base_key = alt_match.group(1)
        # El confirmado vigente con la clave base
        base = self._db.query_one(
            """SELECT id FROM memories
               WHERE owner_id=? AND scope=? AND key=? AND status='approved'""",
            (item.owner_id, item.scope, base_key),
        )
        if base is not None:
            # Renombrar la clave del superseded para liberar el UNIQUE
            self._db.execute(
                """UPDATE memories SET status='superseded',
                   key=key || '#old' || id, updated_at=datetime('now')
                   WHERE id=?""",
                (base["id"],),
            )
            self._log_event(
                base["id"], item.owner_id, "superseded", actor,
                {"reason": "reemplazado_por", "new_memory_id": item.id},
            )
        # El alt toma la clave base (ya liberada) para que la recuperación
        # por clave ('name', 'city'...) lo encuentre como vigente.
        self._db.execute(
            "UPDATE memories SET key=?, supersedes_id=? WHERE id=?",
            (base_key, base["id"] if base else None, item.id),
        )

    @_atomic
    def reject(
        self, memory_id: int, user_id: str, *, actor: str = "user",
        allow_shared: bool = False,
    ) -> MemoryItem | None:
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None or item.status not in ("pending", "conflict"):
            return None
        self._db.execute(
            "UPDATE memories SET status='rejected', updated_at=datetime('now') WHERE id=?",
            (memory_id,),
        )
        self._log_event(memory_id, item.owner_id, "rejected", actor, {"key": item.key})
        self._clear_voice_if(memory_id, user_id)
        return self.get_memory(memory_id, user_id, allow_shared=allow_shared)

    @_atomic
    def archive(
        self, memory_id: int, user_id: str, *, actor: str = "user",
        allow_shared: bool = False,
    ) -> MemoryItem | None:
        """Archiva un recuerdo aprobado (M1: archived_at NOT NULL).

        No lo borra ni lo marca rejected: queda como historial recuperable
        con etiqueta temporal, excluido de la recuperación vigente.
        """
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None or item.status != "approved" or item.archived_at is not None:
            return None
        self._db.execute(
            "UPDATE memories SET archived_at=datetime('now'), updated_at=datetime('now') WHERE id=?",
            (memory_id,),
        )
        self._log_event(memory_id, item.owner_id, "archived", actor, {"key": item.key})
        return self.get_memory(memory_id, user_id, allow_shared=allow_shared)

    @_atomic
    def unarchive(
        self, memory_id: int, user_id: str, *, actor: str = "user",
        allow_shared: bool = False,
    ) -> MemoryItem | None:
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None or item.archived_at is None:
            return None
        self._db.execute(
            "UPDATE memories SET archived_at=NULL, updated_at=datetime('now') WHERE id=?",
            (memory_id,),
        )
        self._log_event(memory_id, item.owner_id, "unarchived", actor, {"key": item.key})
        return self.get_memory(memory_id, user_id, allow_shared=allow_shared)

    @_atomic
    def correct(
        self, memory_id: int, user_id: str, *, value: str | None = None,
        key: str | None = None, allow_shared: bool = False,
    ) -> MemoryItem | None:
        """Corrige valor o clave de un recuerdo propio o compartido autorizado."""
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None:
            return None
        old_value, old_key = item.value, item.key
        from backend.memory.extractor import is_sensitive
        clean_value = value.strip() if value is not None else None
        clean_key = key.strip() if key is not None else None
        if clean_value is not None:
            if not clean_value or is_sensitive(clean_value):
                raise ValueError("el valor está vacío o contiene datos sensibles")
            self._db.execute(
                "UPDATE memories SET value=?, updated_at=datetime('now') WHERE id=?",
                (clean_value, memory_id),
            )
        if clean_key is not None:
            if not clean_key or is_sensitive(clean_key):
                raise ValueError("la clave está vacía o contiene datos sensibles")
            duplicate = self._db.query_one(
                """SELECT id FROM memories
                   WHERE owner_id=? AND scope=? AND key=? AND id<>?""",
                (item.owner_id, item.scope, clean_key, memory_id),
            )
            if duplicate is not None:
                raise ValueError("ya existe un recuerdo con esa clave")
            self._db.execute(
                "UPDATE memories SET key=?, updated_at=datetime('now') WHERE id=?",
                (clean_key, memory_id),
            )
        self._log_event(
            memory_id, item.owner_id, "corrected", "user",
            {
                "old_value": old_value[:200],
                "new_value": (clean_value or old_value)[:200],
                "old_key": old_key,
                "new_key": clean_key or old_key,
            },
        )
        return self.get_memory(memory_id, user_id, allow_shared=allow_shared)

    @_atomic
    def delete(
        self, memory_id: int, user_id: str, *, allow_shared: bool = False
    ) -> bool:
        item = self.get_memory(memory_id, user_id, allow_shared=allow_shared)
        if item is None:
            return False
        # El servicio exige permiso explícito para cualquier operación
        # sobre memoria compartida; la API lo deriva del perfil activo.
        if item.scope == SHARED_SCOPE and not allow_shared:
            return False
        if item.scope == SHARED_SCOPE:
            self._db.execute(
                "UPDATE memories SET status='rejected', updated_at=datetime('now') WHERE id=?",
                (memory_id,),
            )
            self._log_event(memory_id, item.owner_id, "rejected", "user", {"key": item.key, "via": "delete_shared"})
        else:
            # Eliminación física: solo por acción explícita del usuario
            # (este método solo se invoca desde endpoints/UI con
            # confirmación). Siempre auditada antes del DELETE.
            self._log_event(
                memory_id, item.owner_id, "deleted", "user",
                {"key": item.key, "value": item.value[:200]},
            )
            self._db.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        return True

    # ------------------------------------------------------------------
    # Propuesta y decisión por voz (E6-M1)
    # ------------------------------------------------------------------

    _IMPORTANCE_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "temporary": 4}
    # E6-M1.1: ventana de recuperación de pendientes recientes cuando el
    # turno actual no produce candidatos, y cooldown anti-repetición.
    _VOICE_RECENT_WINDOW_S = 1800
    _VOICE_REPROPOSE_COOLDOWN_S = 600

    def _recent_pending_for_voice(self, user_id: str) -> list[MemoryItem]:
        """Pendientes/conflict privados recientes del usuario (E6-M1.1).

        Permite proponer un recuerdo pendiente aunque el turno actual no
        haya extraído candidatos nuevos. Acotado por ventana temporal y
        por owner_id (aislamiento).
        """
        rows = self._db.query(
            """SELECT * FROM memories
               WHERE status IN ('pending','conflict')
                 AND archived_at IS NULL
                 AND owner_id=? AND scope='private'
                 AND updated_at >= datetime('now', ?)
               ORDER BY updated_at DESC LIMIT 12""",
            (user_id, f"-{self._VOICE_RECENT_WINDOW_S} seconds"),
        )
        return [_row_to_item(r) for r in rows]

    def propose_for_voice(self, user_id: str, items: list[MemoryItem]) -> MemoryItem | None:
        """Elige el mejor candidato pending/conflict para proponer por voz.

        Como mucho UNO por turno: la confirmación hablada debe referirse
        a un único recuerdo inequívoco. E6-M1.1:
        - Si el turno no trajo candidatos, recupera pendientes recientes.
        - Expira la propuesta previa si superó el TTL (antes bloqueaba
          la re-propuesta del mismo recuerdo para siempre).
        - No re-propone el mismo recuerdo dentro del cooldown.
        """
        # Expirar propuesta previa si superó el TTL
        pending = self._voice_pending.get(user_id)
        if pending and time.time() - pending["ts"] > self._VOICE_TTL:
            self._voice_pending.pop(user_id, None)
            pending = None
        candidates = [
            i for i in items
            if i.status in ("pending", "conflict") and i.archived_at is None
        ]
        if not candidates:
            candidates = self._recent_pending_for_voice(user_id)
        if not candidates:
            return None
        # Excluir: el propuesto vigente (no anunciarlo como nuevo) y el
        # último propuesto dentro del cooldown (no repetir indefinidamente).
        exclude: set[int] = set()
        if pending and pending.get("memory_id") in {i.id for i in candidates}:
            exclude.add(pending["memory_id"])
        last = self._voice_last_proposed.get(user_id)
        if last and time.time() - last["ts"] < self._VOICE_REPROPOSE_COOLDOWN_S:
            exclude.add(last["memory_id"])
        candidates = [i for i in candidates if i.id not in exclude]
        if not candidates:
            return None
        def _rank(i: MemoryItem) -> tuple:
            return (
                self._IMPORTANCE_RANK.get(i.importance or "medium", 2),
                -i.confidence,
                -i.id,
            )
        best = min(candidates, key=_rank)
        self._voice_pending[user_id] = {"memory_id": best.id, "ts": time.time()}
        self._voice_last_proposed[user_id] = {
            "memory_id": best.id, "ts": time.time()
        }
        return best

    def voice_proposal_text(self, item: MemoryItem) -> str:
        """Frase natural de propuesta (una sola, inequívoca)."""
        value = item.value.strip().rstrip(".")
        if item.status == "conflict":
            return (
                f"Señor, he detectado una posible contradicción: "
                f"«{value}». ¿Desea que reemplace al recuerdo anterior?"
            )
        return (
            f"Señor, hay algo que convendría conservar para futuras "
            f"conversaciones: {value}. ¿Desea que lo recuerde?"
        )

    _APPROVE_RE = re.compile(
        r"^\s*(?:sí|si|claro|vale|ok|okay|bueno|adelante|correcto|exacto|perfecto|"
        r"de acuerdo|está bien|esta bien)?[\s,!.]*"
        r"(?:recu[eé]rdalo|recuerdalo|gu[aá]rdalo|guardalo|apr[uú][eé]balo|"
        r"conserva(?:lo|la)?|sí[,\s]+recu[eé]rdalo|adelante)\s*[.!?]*\s*$",
        re.IGNORECASE,
    )
    _REJECT_RE = re.compile(
        r"^\s*(?:no|nop|nel|negativo)[\s,!.]*"
        r"(?:lo recuerdes|lo guardes|lo conserves|lo apruebes|"
        r"recu[eé]rdalo|gu[aá]rdalo|olvídalo|olvidalo|descártalo|descartalo|"
        r"recházalo|rechazalo|no lo quiero)\s*[.!?]*\s*$",
        re.IGNORECASE,
    )
    _REJECT_PLAIN_RE = re.compile(
        r"^\s*(?:no|nop|nel|negativo|olvídalo|olvidalo|descártalo|descartalo|"
        r"recházalo|rechazalo)\s*[.!?]*\s*$",
        re.IGNORECASE,
    )
    _CORRECT_RE = re.compile(
        r"^\s*(?:no[,\s]+)?(?:quise decir|me refería a|me referia a|"
        r"corrige(?:lo)?(?:\s+a)?|cambia(?:lo)?(?:\s+a)?)[,:\s]+(.+?)[.!?]?\s*$",
        re.IGNORECASE,
    )

    def handle_voice_decision(self, user_id: str, text: str) -> dict[str, Any] | None:
        """Interpreta la respuesta del usuario a una propuesta de voz.

        Devuelve None si no hay propuesta pendiente o el texto no es una
        decisión inequívoca (nunca aprueba con «ya», «claro» o «bueno»
        solos: se exige el verbo de memoria o una negación explícita).
        """
        pending = self._voice_pending.get(user_id)
        if not pending:
            return None
        if time.time() - pending["ts"] > self._VOICE_TTL:
            self._voice_pending.pop(user_id, None)
            return None
        memory_id = pending["memory_id"]
        item = self.get_memory(memory_id, user_id)
        if item is None or item.status not in ("pending", "conflict"):
            self._voice_pending.pop(user_id, None)
            return None

        t = text.strip()
        # Corrección: "no, quise decir X" / "me refería a X"
        cm = self._CORRECT_RE.match(t)
        if cm and len(cm.group(1).strip()) >= 2:
            new_value = cm.group(1).strip()
            try:
                self.correct(memory_id, user_id, value=new_value)
            except ValueError:
                return {"action": "correct_failed", "memory": item}
            # Sigue pendiente: se re-propone con el valor corregido
            pending["ts"] = time.time()
            refreshed = self.get_memory(memory_id, user_id)
            return {"action": "corrected", "memory": refreshed}

        if self._APPROVE_RE.match(t):
            approved = self.approve(memory_id, user_id, actor="voice")
            self._voice_pending.pop(user_id, None)
            return {"action": "approved", "memory": approved}

        if self._REJECT_RE.match(t) or self._REJECT_PLAIN_RE.match(t):
            rejected = self.reject(memory_id, user_id, actor="voice")
            self._voice_pending.pop(user_id, None)
            return {"action": "rejected", "memory": rejected}

        # Respuesta ambigua: NO se aprueba ni se rechaza; la propuesta
        # sigue viva hasta el TTL o hasta una decisión explícita.
        return None

    def _clear_voice_if(self, memory_id: int, user_id: str) -> None:
        pending = self._voice_pending.get(user_id)
        if pending and pending.get("memory_id") == memory_id:
            self._voice_pending.pop(user_id, None)

    def pending_voice_proposal(self, user_id: str) -> MemoryItem | None:
        """Propuesta de voz vigente (para UI/diagnóstico)."""
        pending = self._voice_pending.get(user_id)
        if not pending:
            return None
        if time.time() - pending["ts"] > self._VOICE_TTL:
            self._voice_pending.pop(user_id, None)
            return None
        return self.get_memory(pending["memory_id"], user_id)

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    def _supersede_previous(self, item: MemoryItem) -> None:
        """Marca como superseded el recuerdo anterior con la misma clave."""
        rows = self._db.query(
            """SELECT id FROM memories
               WHERE owner_id=? AND scope=? AND key=? AND id!=?
                 AND status='approved'""",
            (item.owner_id, item.scope, item.key, item.id),
        )
        # En la práctica el UPDATE in-place reemplaza el valor; este método
        # cubre el caso de duplicados históricos.
        for r in rows:
            self._db.execute(
                "UPDATE memories SET status='superseded', updated_at=datetime('now') WHERE id=?",
                (r["id"],),
            )

    # ------------------------------------------------------------------
    # Extracción con LLM (opcional, Fase 2 avanzada)
    # ------------------------------------------------------------------

    async def extract_with_llm(
        self,
        user_id: str,
        text: str,
        *,
        provider_name: str,
        generate_fn,
        is_minor: bool = False,
        source_message_id: int | None = None,
    ) -> list[MemoryItem]:
        """Extracción inteligente usando el proveedor de IA activo.

        Solo debe llamarse cuando el proveedor NO es 'echo' y el usuario
        habilitó JARVIS_LLM_MEMORY. Nunca inventa recuerdos: si el modelo
        no devuelve JSON válido, devuelve [].
        """
        if provider_name == "echo":
            return []
        prompt = (
            "Extrae recuerdos persistentes del siguiente mensaje del usuario. "
            "Responde SOLO con un JSON array de objetos "
            '{"key": str, "value": str, "category": "preference|project|goal|fact|note"}. '
            "Incluye únicamente datos personales estables y útiles a futuro "
            "(nombre, gustos, proyectos, objetivos, datos del hogar). "
            "NO incluyas contraseñas, tokens ni datos sensibles. "
            "Si no hay nada que recordar, responde [].\n\n"
            f"Mensaje: {text}"
        )
        try:
            result = await generate_fn(
                [{"role": "user", "content": prompt}],
                system="Eres un extractor de datos personales. Solo JSON.",
            )
        except Exception:  # noqa: BLE001
            return []

        # BrainManager.generate devuelve (texto, proveedor); algunos
        # adaptadores/test doubles devuelven directamente texto. Normalizar
        # aquí evita pasar una tupla al parser JSON y fallar silenciosamente
        # después de haber completado la respuesta conversacional.
        raw = result[0] if isinstance(result, tuple) else result
        if not isinstance(raw, str) or not raw.strip():
            return []
        return self._parse_llm_memories(
            user_id, raw, is_minor=is_minor,
            source_message_id=source_message_id,
        )

    def _parse_llm_memories(
        self, user_id: str, raw: str, *, is_minor: bool,
        source_message_id: int | None = None,
    ) -> list[MemoryItem]:
        from backend.memory.extractor import is_sensitive

        # Extraer el primer array JSON del texto
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
        if not isinstance(data, list):
            return []

        stored: list[MemoryItem] = []
        for entry in data[:10]:  # máximo 10 recuerdos por mensaje
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key", "")).strip()[:80]
            value = str(entry.get("value", "")).strip()[:500]
            category = str(entry.get("category", "fact"))
            if category not in ("preference", "project", "goal", "fact", "note"):
                category = "fact"
            if not key or not value or is_sensitive(key) or is_sensitive(value):
                continue
            cand = MemoryCandidate(
                key=key, value=value, category=category,
                confidence=0.6, source="llm",
            )
            item = self._store_candidate(
                user_id, cand, source_message_id=source_message_id,
                is_minor=is_minor, allow_shared=False,
            )
            if item is not None:
                stored.append(item)
        return stored
