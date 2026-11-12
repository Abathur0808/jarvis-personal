"""Extractor de recuerdos desde texto libre (español) — E6-M1.

Dos vías:
1. Explícita: el usuario dice "recuerda que...", "no olvides...",
   "anota que..." -> source='explicit', epistemic='confirmed'.
2. Inferida: patrones del lenguaje ("me gusta X", "mi proyecto es Y")
   -> source='inferred', status='pending' (requiere aprobación).

E6-M1 añade:
- Clasificación rica: kind (10 tipos), importance y epistemic,
  separados de la confidence de extracción.
- Descarte de preguntas, instrucciones dirigidas a JARVIS/agentes,
  código y fragmentos sin valor de recuerdo.
- Validación de valores (longitud mínima, stopwords, sin sensibles).

Filtro de seguridad: nunca extrae contraseñas, tokens ni datos
sensibles (tarjetas, claves privadas, números largos).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Filtro de datos sensibles
# ---------------------------------------------------------------------------

SENSITIVE_PATTERNS = [
    re.compile(r"contrase[nñ]a", re.IGNORECASE),
    re.compile(r"password", re.IGNORECASE),
    re.compile(r"api[_\- ]?key", re.IGNORECASE),
    re.compile(r"token", re.IGNORECASE),
    re.compile(r"secret", re.IGNORECASE),
    re.compile(r"cvv", re.IGNORECASE),
    re.compile(r"tarjeta", re.IGNORECASE),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY", re.IGNORECASE),
    re.compile(r"\b\d{13,19}\b"),  # posibles números de tarjeta/cuenta
    re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b"),
]


def is_sensitive(text: str) -> bool:
    """True si el texto parece contener un secreto o dato sensible."""
    return any(p.search(text) for p in SENSITIVE_PATTERNS)


# ---------------------------------------------------------------------------
# Guardas de descarte (E6-M1)
# ---------------------------------------------------------------------------

# Pregunta: termina en ? (con o sin ¿ inicial)
_QUESTION_RE = re.compile(r"^\s*¿?[\s\S]*\?\s*$")

# Instrucción dirigida a JARVIS/agente: el mensaje ES una orden de trabajo,
# no un dato personal. No se convierte en recuerdo.
_INSTRUCTION_RE = re.compile(
    r"^\s*(?:"
    r"quiero que|necesito que|puedes?|revisa|revisar|analiza|analizar|"
    r"investiga|investigar|ejecuta|ejecutar|planifica|planificar|"
    r"comprueba|comprobar|verifica|verificar|busca|buscar|dime|"
    r"expl[ií]came|ens[eé][nñ]ame|haz|div[ií]delo|dividir|"
    r"no modifiques|sin modificar|paso a paso|"
    r"what|check|analyze|review|run|execute|search|tell me|show me"
    r")\b",
    re.IGNORECASE,
)

# Tarea de agente aunque no empiece la frase (p. ej. "JARVIS, realiza un
# análisis... Divide el trabajo en varios pasos y no modifiques archivos").
_AGENT_TASK_RE = re.compile(
    r"\b(?:divide el trabajo|no modifiques archivos|varios pasos|"
    r"analiza\s+(?:las|los|tu|el)|revisa\s+(?:las|los|tu|el)|"
    r"realiza\s+un\s+an[aá]lisis|paso a paso|"
    r"capacidades actuales de tu propio agente)\b",
    re.IGNORECASE,
)

# Código: bloques ``` o líneas con sintaxis típica
_CODE_RE = re.compile(
    r"```|^\s*(def |class |import |from |function |const |let |var |#include|SELECT |INSERT |UPDATE |DELETE )",
    re.MULTILINE,
)

# Valores que no constituyen un recuerdo (stopwords / fragmentos)
_VALUE_STOPWORDS = {
    "y", "que", "el", "la", "lo", "los", "las", "un", "una", "unos", "unas",
    "de", "del", "en", "con", "por", "para", "me", "te", "se", "mi", "mis",
    "tu", "tus", "su", "sus", "no", "si", "ya", "ok", "vale", "eso", "esto",
    "aquel", "aquella", "cosa", "algo", "nada", "todo", "toda", "como",
    "cuando", "donde", "quien", "cual", "cuales", "porque", "pero", "muy",
    "mas", "menos", "tambien", "entonces", "asi", "aqui", "alli",
}

_MIN_VALUE_LEN = 2
_MAX_VALUE_LEN = 300


def _valid_value(value: str) -> bool:
    """True si el valor es lo bastante sustancial para ser un recuerdo."""
    v = value.strip(" .!?,;:")
    if len(v) < _MIN_VALUE_LEN or len(v) > _MAX_VALUE_LEN:
        return False
    norm = unicodedata.normalize("NFKD", v.lower())
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    if norm in _VALUE_STOPWORDS:
        return False
    # Rechazar valores que son solo la continuación de una pregunta
    # (p. ej. "y quién eres tú" capturado por error).
    if norm.startswith(("y ", "o ", "que ", "quien ")) and len(norm.split()) <= 4:
        return False
    return True


def _is_question(text: str) -> bool:
    t = text.strip()
    return bool(t) and bool(_QUESTION_RE.match(t))


# ---------------------------------------------------------------------------
# Candidato de memoria (E6-M1: clasificación rica)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MemoryCandidate:
    key: str
    value: str
    category: str          # preference | project | goal | fact | note (legado)
    confidence: float
    source: str            # explicit | inferred | manual | llm
    kind: str = ""         # fact|preference|goal|project|decision|commitment|opinion|hypothesis|instruction|temporary
    importance: str = ""   # critical|high|medium|low|temporary
    epistemic: str = ""    # confirmed|inferred|hypothesis|opinion

    def resolved_kind(self) -> str:
        if self.kind:
            return self.kind
        return {
            "preference": "preference",
            "project": "project",
            "goal": "goal",
            "fact": "fact",
            "note": "fact",
        }.get(self.category, "fact")

    def resolved_importance(self) -> str:
        return self.importance or "medium"

    def resolved_epistemic(self) -> str:
        if self.epistemic:
            return self.epistemic
        return "confirmed" if self.source in ("explicit", "manual") else "inferred"


def _slug(text: str, max_len: int = 40) -> str:
    """Convierte texto libre en una clave estable y legible."""
    norm = unicodedata.normalize("NFKD", text.lower())
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    norm = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
    return norm[:max_len] or "memoria"


# (regex, función que produce (key, value, category, confidence, kind, importance, epistemic))
_PATTERNS: list[tuple[re.Pattern, object]] = []


def _p(pattern: str, fn):
    _PATTERNS.append((re.compile(pattern, re.IGNORECASE), fn))


# Hechos personales estables -> kind=fact, importance=high, epistemic=inferred
_p(
    r"\bme llamo\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+)",
    lambda m: ("name", m.group(1).strip(), "fact", 0.85, "fact", "high", "inferred"),
)
_p(
    r"\bmi nombre es\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+)",
    lambda m: ("name", m.group(1).strip(), "fact", 0.85, "fact", "high", "inferred"),
)
_p(
    r"\bvivo en\s+(.+?)[.!?]?$",
    lambda m: ("city", m.group(1).strip(), "fact", 0.8, "fact", "high", "inferred"),
)
_p(
    r"\btrabajo en\s+(.+?)[.!?]?$",
    lambda m: ("job", m.group(1).strip(), "fact", 0.75, "fact", "high", "inferred"),
)
_p(
    r"\bmi cumplea[nñ]os es\s+(.+?)[.!?]?$",
    lambda m: ("birthday", m.group(1).strip(), "fact", 0.85, "fact", "high", "inferred"),
)
_p(
    r"\bmi (?:perro|gato|mascota) se llama\s+(.+?)[.!?]?$",
    lambda m: ("pet_name", m.group(1).strip(), "fact", 0.85, "fact", "medium", "inferred"),
)
_p(
    r"\btengo (?:un|una)\s+(\w+)\s+llamad[oa]\s+(.+?)[.!?]?$",
    lambda m: (f"owns:{m.group(1).lower()}", m.group(2).strip(), "fact", 0.7, "fact", "medium", "inferred"),
)

# Proyectos -> kind=project
_p(
    r"\bmi proyecto (?:es|se llama)\s+(.+?)[.!?]?$",
    lambda m: (f"project:{_slug(m.group(1))}", m.group(1).strip(), "project", 0.8, "project", "high", "inferred"),
)
_p(
    r"\bestoy trabajando en\s+(.+?)[.!?]?$",
    lambda m: (f"project:{_slug(m.group(1))}", m.group(1).strip(), "project", 0.75, "project", "high", "inferred"),
)

# Objetivos -> kind=goal (solo formulaciones de meta, no peticiones)
_p(
    r"\b(?:mi objetivo es|mi meta es|quiero lograr|quiero conseguir|mi plan es)\s+(.+?)[.!?]?$",
    lambda m: (f"goal:{_slug(m.group(1))}", m.group(1).strip(), "goal", 0.7, "goal", "high", "inferred"),
)

# Decisiones -> kind=decision, epistemic=confirmed (el usuario las afirma)
_p(
    r"\b(?:decid[ií]|decidimos|hemos decidido|vamos a usar|usaremos|me decid[ií] por)\s+(.+?)[.!?]?$",
    lambda m: (f"decision:{_slug(m.group(1))}", m.group(1).strip(), "fact", 0.8, "decision", "high", "confirmed"),
)

# Preferencias -> kind=preference
_p(
    r"\bme gusta(?:n)?\s+(.+?)[.!?]?$",
    lambda m: (f"likes:{_slug(m.group(1))}", m.group(1).strip(), "preference", 0.7, "preference", "medium", "inferred"),
)
_p(
    r"\bno me gusta(?:n)?\s+(.+?)[.!?]?$",
    lambda m: (f"dislikes:{_slug(m.group(1))}", m.group(1).strip(), "preference", 0.7, "preference", "medium", "inferred"),
)
_p(
    r"\bprefiero\s+(.+?)[.!?]?$",
    lambda m: (f"prefers:{_slug(m.group(1))}", m.group(1).strip(), "preference", 0.75, "preference", "medium", "inferred"),
)
# Favorito genérico (E6-M1.1): «mi estación favorita del año es el otoño»,
# «mi comida favorita son las empanadas de pino». El sustantivo es libre
# (no lista cerrada); admite «del <algo>» intermedio y «es|son».
_p(
    r"\bmi\s+(.+?)\s+favorit[oa](?:\s+del\s+.+?)?\s+(?:es|son)\s+(.+?)[.!?]?$",
    lambda m: (
        f"favorite:{_slug(m.group(1))}",
        m.group(2).strip(),
        "preference",
        0.85,
        "preference",
        "high",
        "inferred",
    ),
)

# Opiniones -> kind=opinion, epistemic=opinion (no se convierten en verdad)
_p(
    r"\b(?:creo que|me parece que|opino que|pienso que|en mi opini[oó]n)\s+(.+?)[.!?]?$",
    lambda m: (f"opinion:{_slug(m.group(1))}", m.group(1).strip(), "note", 0.6, "opinion", "low", "opinion"),
)

# Hipótesis -> kind=hypothesis, epistemic=hypothesis
_p(
    r"\b(?:quiz[aá]s|tal vez|puede que|supongo que|imagino que|posiblemente)\s+(.+?)[.!?]?$",
    lambda m: (f"hypothesis:{_slug(m.group(1))}", m.group(1).strip(), "note", 0.5, "hypothesis", "low", "hypothesis"),
)

# Prefijo explícito: "recuerda que X", "no olvides X", "anota que X",
# "quiero que recuerdes/recuerdes/guardes que X" (E6-M1.1: variantes
# naturales en subjuntivo y con wake word ya eliminada).
_EXPLICIT_RE = re.compile(
    r"^(?:por favor[,\s]+)?"
    r"(?:(?:quiero\s+que\s+)?recuerd\w*(?:\s+que)?|"
    r"(?:quiero\s+que\s+)?guard\w*(?:\s+que)?|"
    r"no\s+olvides(?:\s+que)?|acu[eé]rdate(?:\s+de)?(?:\s+que)?|"
    r"anota(?:\s+que)?|toma\s+nota(?:\s+de)?)[,:\s]+(.+)$",
    re.IGNORECASE,
)

# Wake word inicial («JARVIS, ...», «Yarvis ...») — se elimina antes de
# clasificar para que las vías explícita e inferida vean el contenido.
_WAKE_RE = re.compile(r"^(?:jarvis|yarvis)\b[,!\s]+", re.IGNORECASE)

# «A partir de ahora ...» — marcador temporal explícito: se elimina y el
# resto se procesa con las vías normales.
_APARTIR_RE = re.compile(r"^a\s+partir\s+de\s+ahora\b[,:\s]*", re.IGNORECASE)


def extract_candidates(text: str) -> list[MemoryCandidate]:
    """Extrae candidatos a recuerdo de un mensaje del usuario.

    E6-M1: descarta preguntas, instrucciones a JARVIS/agentes, código
    y valores sin sustancia. Devuelve [] si hay datos sensibles.
    """
    text = text.strip()
    if not text or is_sensitive(text):
        return []

    # 0) Normalización de marco: wake word inicial y «a partir de ahora».
    text = _WAKE_RE.sub("", text).strip()
    text = _APARTIR_RE.sub("", text).strip()
    if not text:
        return []

    # 1) Vía explícita: el usuario ordena recordar -> siempre válida
    #    (salvo sensibles), aunque el resto sea una pregunta/instrucción.
    m = _EXPLICIT_RE.match(text)
    if m:
        remainder = m.group(1).strip()
        if remainder and not is_sensitive(remainder) and _valid_value(remainder):
            inner = _match_patterns(remainder)
            if inner:
                # Los patrones internos heredan fuente 'explicit'.
                return [
                    MemoryCandidate(
                        key=c.key,
                        value=c.value,
                        category=c.category,
                        confidence=max(c.confidence, 0.9),
                        source="explicit",
                        kind=c.kind,
                        importance=c.importance or "high",
                        epistemic="confirmed",
                    )
                    for c in inner
                ]
            return [
                MemoryCandidate(
                    key=f"note:{_slug(remainder)}",
                    value=remainder,
                    category="note",
                    confidence=0.9,
                    source="explicit",
                    kind="fact",
                    importance="high",
                    epistemic="confirmed",
                )
            ]
        return []

    # 2) Guardas de la vía inferida: preguntas, instrucciones, código,
    #    tareas de agente.
    if (
        _is_question(text)
        or _INSTRUCTION_RE.match(text)
        or _AGENT_TASK_RE.search(text)
        or _CODE_RE.search(text)
    ):
        return []

    # 3) Vía inferida: todos los patrones que coincidan
    return _match_patterns(text)


def _match_patterns(text: str) -> list[MemoryCandidate]:
    out: list[MemoryCandidate] = []
    seen_keys: set[str] = set()
    for regex, fn in _PATTERNS:
        m = regex.search(text)
        if not m:
            continue
        try:
            key, value, category, confidence, kind, importance, epistemic = fn(m)
        except Exception:  # noqa: BLE001 - un patrón roto no rompe todo
            continue
        value = value.strip(" .!?,;:")
        if not value or not _valid_value(value) or is_sensitive(value):
            continue
        if key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(
            MemoryCandidate(
                key=key,
                value=value,
                category=category,
                confidence=confidence,
                source="inferred",
                kind=kind,
                importance=importance,
                epistemic=epistemic,
            )
        )
    return out
