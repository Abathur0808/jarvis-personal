"""Segmentación de texto para TTS por oraciones (M6-1).

Divide una respuesta larga en chunks sintetizables de forma independiente,
agrupando oraciones cortas para preservar la prosodia. El objetivo es
reducir el tiempo hasta el primer audio: el primer chunk se sintetiza y
reproduce mientras los siguientes se preparan en segundo plano.

Reglas:
- Corta en `.`, `!`, `?`, `…` seguidos de espacio (o salto de línea doble).
- No corta en abreviaturas (Sr., Dr., etc.) ni en decimales (3,14 / 3.14).
- Agrupa oraciones hasta `max_chars` por chunk (mínimo 1 oración).
- Texto sin puntuación -> un único chunk.
"""

from __future__ import annotations

import re

# Abreviaturas en español que terminan en punto y NO deben cortar.
_ABBREVIATIONS = {
    "sr", "sra", "srta", "dr", "dra", "ud", "uds", "etc", "p", "ej",
    "aprox", "av", "num", "art", "cap", "fig", "vs", "inc", "ltd",
    "obs", "pag", "ed", "ed.", "núm", "tel", "etc.",
}

def _is_protected(text: str, end_idx: int) -> bool:
    """True si el punto en `end_idx` pertenece a una abreviatura o decimal."""
    # Decimal: dígito antes y después del punto (3.14, 3,14 no aplica aquí)
    if end_idx > 0 and end_idx + 1 < len(text):
        prev = text[end_idx - 1]
        nxt = text[end_idx + 1] if end_idx + 1 < len(text) else ""
        if prev.isdigit() and nxt.isdigit():
            return True
    # Abreviatura: la palabra que precede al punto está en la lista
    start = end_idx - 1
    while start >= 0 and (text[start].isalpha() or text[start] in "."):
        start -= 1
    word = text[start + 1 : end_idx + 1].strip().lower().rstrip(".")
    # Quitar puntos internos (p. ej. -> p ej)
    word_clean = word.replace(".", "")
    return word_clean in {a.replace(".", "") for a in _ABBREVIATIONS}


def split_sentences(text: str) -> list[str]:
    """Divide el texto en oraciones. Conserva la puntuación en cada una."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    # Saltos de línea dobles actúan como frontera dura
    parts = re.split(r"\n\s*\n", text)
    sentences: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        sentences.extend(_split_part(part))
    return [s for s in sentences if s]


def _split_part(part: str) -> list[str]:
    out: list[str] = []
    start = 0
    i = 0
    n = len(part)
    while i < n:
        ch = part[i]
        if ch in ".!?…":
            # Fin de oración si va seguido de espacio o es el final
            j = i + 1
            # Cierres tras la puntuación ("...", ")", "]", "»")
            while j < n and part[j] in "\"'»»)\]":
                j += 1
            if j >= n or part[j].isspace():
                # Proteger abreviaturas/decimales solo para '.'
                if ch == "." and _is_protected(part, i):
                    i += 1
                    continue
                sentence = part[start:j].strip()
                if sentence:
                    out.append(sentence)
                # Saltar espacios
                k = j
                while k < n and part[k].isspace():
                    k += 1
                start = k
                i = k
                continue
        i += 1
    tail = part[start:].strip()
    if tail:
        out.append(tail)
    return out


def split_for_tts(text: str, *, max_chars: int = 180) -> list[str]:
    """Agrupa oraciones en chunks de hasta `max_chars` para sintetizar.

    El primer chunk es el más corto posible (1 oración) para minimizar el
    tiempo hasta el primer audio; los siguientes agrupan hasta max_chars.
    """
    sentences = split_sentences(text)
    if not sentences:
        return []
    chunks: list[str] = []
    current = ""
    for sent in sentences:
        candidate = f"{current} {sent}".strip() if current else sent
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = sent
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks
