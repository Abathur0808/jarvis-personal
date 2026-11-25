"""Segmentador semántico incremental para streaming LLM → TTS (E1).

Convierte un flujo de tokens en fragmentos naturales y seguros para
pronunciar: corta en límites de oración/cláusula, nunca a mitad de
número, nombre propio ni palabra. No altera el texto: solo decide
CUÁNDO emitir cada fragmento.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator

# Fin de oración fuerte: punto, interrogación, exclamación, elipsis.
_STRONG_END = re.compile(r"[.!?…]+[\"'»)\]]*\s*$")
# Fin de cláusula: punto y coma, dos puntos, coma seguida de espacio.
_CLAUSE_END = re.compile(r"[;:][\"'»)\]]*\s*$|,\s+$")


def _safe_boundary(
    buf: str, *, min_chars: int, clause_min: int = 60
) -> bool:
    """True si `buf` termina en un límite natural y es seguro emitirlo."""
    s = buf.rstrip()
    if len(s) < min_chars:
        return False
    # No cortar si termina en dígito (posible número a medias) o en
    # guion/conector (palabra partida).
    if s[-1].isdigit() or s[-1] in "-—–":
        return False
    if _STRONG_END.search(buf):
        return True
    # Cláusula (coma/punto y coma/dos puntos) solo si el fragmento ya es
    # lo bastante largo: evita trocear cada coma en llamadas TTS pequeñas.
    return len(s) >= clause_min and bool(_CLAUSE_END.search(buf))


def _drain(buf: str, min_chars: int, max_chars: int, clause_min: int = 60, once: bool = False):
    """Emite fragmentos completos de `buf`; devuelve (fragmentos, resto).

    `once=True` emite como máximo un fragmento (modo primer fragmento:
    el resto del buffer se reevalúa con los umbrales normales)."""
    frags: list[str] = []
    # Un delta puede contener una oración entera y el inicio de la próxima.
    if once:
        for boundary in re.finditer(r"""[.!?…]+["'»)\]]*\s+""", buf):
            cut = boundary.end()
            if cut < len(buf) and len(buf[:cut].strip()) >= min_chars:
                return [buf[:cut].strip()], buf[cut:]
    while True:
        if _safe_boundary(buf, min_chars=min_chars, clause_min=clause_min):
            frag = buf.strip()
            if frag:
                frags.append(frag)
            buf = ""
            if once:
                break
            continue
        if len(buf) >= max_chars:
            cut = buf.rfind(" ", 0, max_chars)
            if cut > min_chars:
                frag = buf[:cut].strip()
                if frag:
                    frags.append(frag)
                buf = buf[cut:].lstrip()
                continue
        break
    return frags, buf


async def semantic_fragments(
    tokens: AsyncIterator[str],
    *,
    min_chars: int = 40,
    max_chars: int = 180,
    first_min_chars: int = 16,
    first_clause_min: int = 32,
) -> AsyncIterator[str]:
    """Agrupa tokens async en fragmentos hablables (streaming LLM).

    E5 5F: el PRIMER fragmento del turno usa umbrales más cortos
    (`first_min_chars`/`first_clause_min`) para que JARVIS empiece a
    hablar antes, siempre en un límite de oración/cláusula natural y
    nunca a mitad de palabra o número. Los fragmentos siguientes
    conservan `min_chars`/cláusula 60.
    """
    buf = ""
    emitted = False
    async for tok in tokens:
        buf += tok
        if emitted:
            frags, buf = _drain(buf, min_chars, max_chars)
        else:
            frags, buf = _drain(
                buf, first_min_chars, min(max_chars, max(first_min_chars + 1, 72)),
                clause_min=first_clause_min, once=True,
            )
        for f in frags:
            emitted = True
            yield f
    tail = buf.strip()
    if tail:
        yield tail


def semantic_fragments_sync(
    tokens: Iterator[str],
    *,
    min_chars: int = 40,
    max_chars: int = 180,
    first_min_chars: int = 16,
    first_clause_min: int = 32,
) -> Iterator[str]:
    """Versión síncrona (tests / proveedores no async)."""
    buf = ""
    emitted = False
    for tok in tokens:
        buf += tok
        if emitted:
            frags, buf = _drain(buf, min_chars, max_chars)
        else:
            frags, buf = _drain(
                buf, first_min_chars, min(max_chars, max(first_min_chars + 1, 72)),
                clause_min=first_clause_min, once=True,
            )
        for f in frags:
            emitted = True
            yield f
    tail = buf.strip()
    if tail:
        yield tail
