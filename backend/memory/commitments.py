"""Compromisos del usuario (E5 Etapa 4B).

Extracción CONSERVADORA de compromisos/tareas pendientes expresados
explícitamente en primera persona. Reglas:

- Solo patrones explícitos de primer persona («tengo que», «mañana voy
  a», «me comprometí a», «debo entregar», «no puedo olvidar que»).
- No se registran deseos, hipótesis, ejemplos, bromas ni compromisos
  de terceros.
- No se inventan fechas: `due` solo se llena con expresiones temporales
  reconocibles (mañana, hoy, día de semana, fecha explícita).
- Detección de cierre: «ya terminé», «completé», «cancelé», «ya no
  debo» actualizan el estado del compromiso pendiente más similar.
- Deduplicación por similitud de descripción normalizada.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class CommitmentCandidate:
    description: str
    due: str | None = None          # ISO YYYY-MM-DD
    action: str = "add"             # 'add' | 'done' | 'cancelled'


# ----------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------

def _norm(text: str) -> str:
    """Normaliza para comparar descripciones (minúsculas, sin acentos,
    solo alfanumérico + espacios)."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^a-z0-9ñ\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(text: str) -> set[str]:
    return {t for t in _norm(text).split() if len(t) > 3}


def _similarity(a: str, b: str) -> float:
    """Solapamiento de tokens (Jaccard simple)."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


_WEEKDAYS = {
    "lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2,
    "jueves": 3, "viernes": 4, "sábado": 5, "sabado": 5, "domingo": 6,
}


def _next_weekday(day_name: str, today: date) -> date:
    target = _WEEKDAYS[day_name]
    delta = (target - today.weekday()) % 7
    if delta == 0:
        delta = 7  # «el viernes» dicho un viernes = próximo viernes
    return today + timedelta(days=delta)


def _parse_due(text: str, today: date | None = None) -> str | None:
    """Extrae fecha límite ISO de expresiones temporales reconocibles."""
    today = today or date.today()
    t = _norm(text)
    # OJO: _norm elimina acentos -> buscar formas sin tilde.
    if re.search(r"\bpasado manana\b", t):
        return (today + timedelta(days=2)).isoformat()
    if re.search(r"\bmanana\b", t):
        return (today + timedelta(days=1)).isoformat()
    if re.search(r"\bhoy\b", t):
        return today.isoformat()
    m = re.search(r"\b(?:el|este|proximo)?\s*(lunes|martes|miercoles|jueves|viernes|sabado|domingo)\b", t)
    if m:
        return _next_weekday(m.group(1), today).isoformat()
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m:
        d, mo = int(m.group(1)), int(m.group(2))
        yr = int(m.group(3) or today.year)
        if yr < 100:
            yr += 2000
        try:
            return date(yr, mo, d).isoformat()
        except ValueError:
            return None
    return None


# ----------------------------------------------------------------------
# Patrones de extracción (conservadores, primera persona)
# ----------------------------------------------------------------------

# Cierre: «ya terminé X», «completé X», «cancelé X», «ya no debo X»
_CLOSE_PATTERNS = [
    (re.compile(r"\b(?:ya\s+)?(?:termin[ée]|complet[ée]|finalic[ée]|listo con|acabo de hacer)\s+(?:el|la|lo|mi|mis)?\s*(.+?)[.!?]?$", re.I), "done"),
    (re.compile(r"\b(?:cancel[ée]|anul[ée]|ya no (?:debo|tengo que|voy a))\s+(?:el|la|lo|mi|mis)?\s*(.+?)[.!?]?$", re.I), "cancelled"),
]

# Apertura: compromisos explícitos
_OPEN_PATTERNS = [
    # «mañana voy a X», «mañana tengo que X», «el viernes debo entregar X»
    (re.compile(r"^(?:mañana|pasado mañana|hoy|el\s+\w+|este\s+\w+|próximo\s+\w+|proximo\s+\w+)\s+(?:voy a|tengo que|debo|toca|hay que)\s+(.+?)[.!?]?$", re.I), "add"),
    # «tengo que X», «debo X», «me toca X» (sin fecha)
    (re.compile(r"^(?:yo\s+)?(?:tengo que|debo|me toca|toca)\s+(.+?)[.!?]?$", re.I), "add"),
    # «me comprometí a X» / «me comprometí con X»
    (re.compile(r"^me compromet[íi](?:\s+a|\s+con|\s+para)?\s+(.+?)[.!?]?$", re.I), "add"),
    # «no puedo olvidar que X»
    (re.compile(r"^no puedo olvidar(?:me)?(?:\s+de)?(?:\s+que)?\s+(.+?)[.!?]?$", re.I), "add"),
    # «tengo pendiente X»
    (re.compile(r"^tengo pendiente\s+(.+?)[.!?]?$", re.I), "add"),
]

# Exclusiones: no son compromisos del usuario
_EXCLUDE_RE = re.compile(
    r"^(?:¿|quién|quien|qué|que|cómo|como|cuándo|cuando|dónde|donde|por qué|porque|"
    r"si\s|ojalá|ojala|me gustaría|me gustaria|quiero que|espera|ejemplo|por ejemplo|"
    r"él\s|ella\s|ellos\s|mi jefe\s|mi hermano\s|mi hermana\s)",
    re.I,
)


_TEMPORAL_SUFFIX_RE = re.compile(
    r"\s+(?:mañana|manana|pasado mañana|pasado manana|hoy|"
    r"lunes|martes|miércoles|miercoles|jueves|viernes|sábado|sabado|domingo|"
    r"(?:el|este|próximo|proximo)\s+(?:lunes|martes|miércoles|miercoles|"
    r"jueves|viernes|sábado|sabado|domingo)|"
    r"\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\s*[.!?]?$",
    re.I,
)


def _clean_description(desc: str) -> str:
    """Quita la expresión temporal del final de la descripción."""
    prev = None
    while prev != desc:
        prev = desc
        desc = _TEMPORAL_SUFFIX_RE.sub("", desc).strip(" .,!?")
    return desc


def extract_commitments(text: str, today: date | None = None) -> list[CommitmentCandidate]:
    """Extrae candidatos de compromiso de un mensaje del usuario.

    Devuelve lista (0 o 1 en la práctica: un mensaje suele expresar un
    solo compromiso; si hay varios patrones, se toman todos los válidos).
    """
    text = text.strip()
    if not text or len(text) > 500:
        return []
    # Preguntas no son compromisos
    if text.endswith("?"):
        return []
    if _EXCLUDE_RE.match(text):
        return []

    out: list[CommitmentCandidate] = []
    for pattern, action in _CLOSE_PATTERNS:
        m = pattern.match(text)
        if m:
            desc = _clean_description(m.group(1))
            if len(desc) >= 4:
                out.append(CommitmentCandidate(description=desc, action=action))
            return out  # cierre tiene prioridad
    for pattern, action in _OPEN_PATTERNS:
        m = pattern.match(text)
        if m:
            desc = _clean_description(m.group(1))
            if len(desc) < 4:
                continue
            due = _parse_due(text, today)
            out.append(CommitmentCandidate(description=desc, due=due, action=action))
    return out


# ----------------------------------------------------------------------
# Persistencia (la tabla vive en Database; aquí solo SQL)
# ----------------------------------------------------------------------

def add_commitment(db: sqlite3.Connection | object, owner_id: str,
                   cand: CommitmentCandidate, source_message_id: int | None) -> int | None:
    """Inserta un compromiso pendiente. Dedup por similitud ≥0.6."""
    rows = db.query(
        "SELECT id, description FROM commitments WHERE owner_id=? AND status='pending'",
        (owner_id,),
    )
    for r in rows:
        if _similarity(r["description"], cand.description) >= 0.6:
            return None  # duplicado
    cur = db.execute(
        """INSERT INTO commitments (owner_id, description, due, status, source_message_id)
           VALUES (?,?,?,?,?)""",
        (owner_id, cand.description[:300], cand.due, "pending", source_message_id),
    )
    return cur.lastrowid


def close_commitment(db: sqlite3.Connection | object, owner_id: str,
                     cand: CommitmentCandidate) -> bool:
    """Marca como done/cancelled el compromiso pendiente más similar."""
    rows = db.query(
        "SELECT id, description FROM commitments WHERE owner_id=? AND status='pending'",
        (owner_id,),
    )
    best_id, best_sim = None, 0.0
    for r in rows:
        sim = _similarity(r["description"], cand.description)
        if sim > best_sim:
            best_id, best_sim = r["id"], sim
    if best_id is None or best_sim < 0.4:
        return False
    db.execute(
        "UPDATE commitments SET status=?, updated_at=datetime('now') WHERE id=?",
        (cand.action, best_id),
    )
    return True


def pending_commitments(db: sqlite3.Connection | object, owner_id: str,
                        limit: int = 10) -> list[dict]:
    rows = db.query(
        """SELECT id, description, due, status, created_at FROM commitments
           WHERE owner_id=? AND status='pending'
           ORDER BY due IS NULL, due ASC, created_at DESC LIMIT ?""",
        (owner_id, limit),
    )
    return [dict(r) for r in rows]


def commitments_for_context(db: sqlite3.Connection | object, owner_id: str,
                            query: str, limit: int = 3) -> list[str]:
    """Compromisos relevantes para el contexto.

    - Si la consulta pide explícitamente pendientes («qué me prometiste»,
      «tengo algo pendiente»), devuelve hasta `limit` pendientes.
    - Si no, solo devuelve los que comparten tokens significativos con la
      consulta (relación clara). Nunca inyecta todos.
    """
    pend = pending_commitments(db, owner_id, limit=20)
    if not pend:
        return []
    if commitment_intent(query):
        out = []
        for c in pend[:limit]:
            due = f" (vence {c['due']})" if c.get("due") else ""
            out.append(f"compromiso pendiente: {c['description']}{due}")
        return out
    # Relación por tokens
    q_tokens = _tokens(query)
    scored = []
    for c in pend:
        sim = _similarity(query, c["description"])
        if sim >= 0.2 or q_tokens & _tokens(c["description"]):
            scored.append((sim, c))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, c in scored[:limit]:
        due = f" (vence {c['due']})" if c.get("due") else ""
        out.append(f"compromiso relacionado: {c['description']}{due}")
    return out


# ----------------------------------------------------------------------
# E5 4C: bloque estructurado y fiable para el system prompt
# ----------------------------------------------------------------------

_COMMITMENT_INTENT_RE = re.compile(
    r"promet|compromis|pendiente|debo|tengo que|olvid|recordatorio|"
    r"qu[eé] me dijiste|qued[oó]|tareas? pendientes|qu[eé] tengo que hacer",
    re.I,
)


def commitment_intent(query: str) -> bool:
    """True si la consulta pregunta por compromisos/pendientes/promesas."""
    return bool(_COMMITMENT_INTENT_RE.search(query or ""))


def _closed_commitments(db: sqlite3.Connection | object, owner_id: str,
                        limit: int = 5) -> list[dict]:
    rows = db.query(
        """SELECT id, description, due, status, updated_at FROM commitments
           WHERE owner_id=? AND status IN ('done','cancelled')
           ORDER BY updated_at DESC LIMIT ?""",
        (owner_id, limit),
    )
    return [dict(r) for r in rows]


def _fmt_commitment(c: dict) -> str:
    status = c.get("status", "pending")
    due = f", vence {c['due']}" if c.get("due") else ""
    return f'- [{status}] "{c["description"]}"{due}'


_BLOCK_HEADER = (
    "COMPROMISOS DEL USUARIO (registro real consultado en base de datos; "
    "datos verificados, no inventes ni completes ninguno):"
)
_BLOCK_RULES = (
    "Reglas: estos son los ÚNICOS compromisos registrados. Si el usuario "
    "pregunta por uno que no aparece aquí, no existe registro: dilo con "
    "honestidad. Distingue pendiente/completado/cancelado. Nunca inventes "
    "compromisos, fechas ni estados; nunca afirmes que el usuario prometió "
    "algo que no esté listado."
)


def commitments_block(db: sqlite3.Connection | object, owner_id: str,
                      query: str, limit: int = 5) -> str | None:
    """Bloque estructurado para el system prompt (E5 4C).

    - Con intención explícita: lista pendientes + cierres recientes, o
      declara explícitamente que no hay registros.
    - Sin intención: solo si hay solapamiento de tokens con algún
      pendiente (contexto relevante, máx. 3).
    - Devuelve None cuando no aplica (no inyectar nada).
    """
    intent = commitment_intent(query)
    pend = pending_commitments(db, owner_id, limit=20)
    closed = _closed_commitments(db, owner_id, limit=5)

    if intent:
        lines = [_fmt_commitment(c) for c in pend[:limit]]
        lines += [_fmt_commitment(c) for c in closed[:3]]
        if not lines:
            return (
                _BLOCK_HEADER + "\n"
                "- No hay compromisos registrados para este usuario.\n"
                + _BLOCK_RULES
            )
        return _BLOCK_HEADER + "\n" + "\n".join(lines) + "\n" + _BLOCK_RULES

    # Sin intención: relevancia por tokens
    q_tokens = _tokens(query)
    relevant = [
        c for c in pend
        if _similarity(query, c["description"]) >= 0.2
        or q_tokens & _tokens(c["description"])
    ]
    if not relevant:
        return None
    lines = [_fmt_commitment(c) for c in relevant[:3]]
    return _BLOCK_HEADER + "\n" + "\n".join(lines) + "\n" + _BLOCK_RULES
