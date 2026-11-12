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
