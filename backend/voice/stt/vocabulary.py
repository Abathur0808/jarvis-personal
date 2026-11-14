"""Vocabulario de dominio para orientar la transcripción de comandos.

Se aplica solo después de activar JARVIS o al procesar una interrupción.
No se usa en STANDBY: sesgar la detección continua con todos estos términos
aumentaría el riesgo de transcripciones inventadas desde TV, podcasts o eco.
"""

from __future__ import annotations

from collections.abc import Iterable


COMMAND_VOCABULARY: tuple[str, ...] = (
    "JARVIS",  # palabra de activación histórica
    "YARVIS",  # variante fonética antigua del wake word
    "YARBIS",  # nombre correcto del asistente
    "Fish Audio",
    "Ollama",
    "Whisper",
    "Python",
    "PowerShell",
    "GitHub",
    "FastAPI",
    "SQLite",
    "WebSocket",
    "WebRTC",
    "AEC3",
    "VAD",
    "TTS",
    "STT",
    "Push-to-Talk",
    "barge-in",
    "Opera GX",
    "Supabase",
    "Firebase",
    "Cloudflare",
)


def build_command_prompt(
    base_prompt: str | None,
    extra_terms: Iterable[str] = (),
) -> str:
    """Construye un prompt corto de vocabulario sin afirmar esos términos.

    Whisper debe escribir la grafía indicada únicamente cuando escuche
    realmente el término. El banco se limita a turnos de comando/interrupción,
    no a la escucha permanente de la wake word.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for raw in (*COMMAND_VOCABULARY, *tuple(extra_terms)):
        term = " ".join(str(raw).split()).strip()
        key = term.casefold()
        if term and key not in seen:
            seen.add(key)
            terms.append(term)

    prefix = (base_prompt or "Transcripción en español.").strip()
    if not terms:
        return prefix
    vocabulary = ", ".join(terms)
    return (
        f"{prefix} Reconoce con esta grafía los nombres y términos "
        f"técnicos solo si se pronuncian realmente: {vocabulary}."
    )
