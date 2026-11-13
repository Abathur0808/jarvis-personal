"""Normalización segura de consultas para FTS5.

FTS5 interpreta caracteres como ``?``, ``¿``, comillas o operadores
(``AND``, ``OR``, ``NEAR``) como sintaxis, y trata los términos
separados por espacio como AND implícito (baja el recall en consultas
naturales). Esta función:

- Extrae solo tokens alfanuméricos Unicode (letras, números, tildes, ñ).
- Elimina puntuación, comillas y operadores FTS.
- Une los tokens con ``OR`` para que coincida cualquiera de ellos.
- Nunca lanza excepciones; entrada vacía -> "".
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)

# Palabras reservadas de FTS5 que no deben tratarse como términos.
_FTS_KEYWORDS = {"and", "or", "not", "near"}


def sanitize_fts_query(text: str) -> str:
    """Devuelve una consulta FTS5 segura o cadena vacía."""
    if not text:
        return ""
    tokens = [
        t for t in _TOKEN_RE.findall(text)
        if t.lower() not in _FTS_KEYWORDS
    ]
    return " OR ".join(tokens)


# Consultas de recuperación personal: retirar conectores y verbos de
# petición para que «¿qué hora es?» no coincida con cualquier recuerdo
# que contenga palabras frecuentes como «es», «mi» o «que».
_RECALL_STOPWORDS = {
    "a", "al", "algo", "ante", "asi", "aunque", "bajo", "bien", "cada",
    "como", "con", "contra", "cual", "cuales", "cuando", "cuanto", "cuanta",
    "cuantos", "cuantas", "de", "del", "desde", "donde", "dos", "durante",
    "e", "el", "ella", "ellas", "ello", "ellos", "en", "entre", "era", "erais",
    "eran", "eras", "eres", "es", "esa", "esas", "ese", "eso", "esos", "esta",
    "estaba", "estaban", "estado", "estamos", "estan", "estar", "estas", "este",
    "esto", "estos", "fue", "fueron", "ha", "habia", "habian", "han", "has",
    "hay", "la", "las", "le", "les", "lo", "los", "mas", "me", "mi", "mis",
    "muy", "nada", "ni", "no", "nos", "nosotros", "nuestra", "nuestro", "o",
    "os", "otra", "otro", "otros", "para", "pero", "poco", "por", "porque",
    "que", "quien", "quienes", "se", "sea", "ser", "si", "sin", "sobre", "son",
    "su", "sus", "te", "tengo", "tenemos", "tener", "tiene", "tienen", "tienes",
    "todo", "todos", "tu", "tus", "un", "una", "uno", "unos", "unas", "y", "ya",
    "yo", "dime", "puedes", "podrias", "quiero", "recuerda", "recuerdas",
    "recuerdo", "recuerdos", "memoria", "memorias", "guardado", "guardada",
    "guardados", "guardadas", "sabes", "saber", "sobre", "favor", "hablame",
    "cuentame", "aprendido", "aprendida",
}


_RECALL_SYNONYMS = {
    # Unifica preguntas de gustos con el tipo/campo usado por el extractor.
    "favorito": ("favorite", "preference"),
    "favorita": ("favorite", "preference"),
    "favoritos": ("favorite", "preference"),
    "favoritas": ("favorite", "preference"),
    "preferencia": ("preference", "favorite"),
    "preferido": ("preference", "favorite"),
    "preferida": ("preference", "favorite"),
    "prefiero": ("preference", "favorite"),
    "prefiere": ("preference", "favorite"),
    "gustar": ("like", "preference"),
    "gusta": ("like", "preference"),
    "gustan": ("like", "preference"),
}


def sanitize_recall_query(text: str) -> str:
    """Consulta FTS de memoria con tokens sustantivos, sin stopwords conversacionales."""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKD", text.lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    tokens = [
        token for token in _TOKEN_RE.findall(normalized)
        if len(token) >= 3
        and token not in _FTS_KEYWORDS
        and token not in _RECALL_STOPWORDS
    ]
    expanded: list[str] = []
    for token in tokens:
        expanded.append(token)
        expanded.extend(_RECALL_SYNONYMS.get(token, ()))
    # Evita consultas desproporcionadas generadas por transcripciones largas.
    return " OR ".join(dict.fromkeys(expanded[:16]))
