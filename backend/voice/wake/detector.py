"""Detección de palabra de activación (wake word).

Estado actual (Fase 3):
- Modo 'whisper': el VAD segmenta la voz; cada segmento se transcribe
  con el STT local y se comprueba si empieza con la palabra de activación.
- Modo 'manual': activación por botón (push-to-talk) — siempre disponible.

Pronunciación: el nombre canónico es «jarvis», pero se aceptan las
variantes que Whisper produce para la pronunciación natural en
español chileno (yeísmo): «yarvis», «llarvis», «i arvis», «y arvis»,
más errores típicos de reconocimiento («javier», «charvis»).

La normalización (minúsculas, sin diacríticos, puntuación tolerada)
se aplica SOLO a la wake word; nunca se transforman textos del usuario.
"""

from __future__ import annotations

import re
import unicodedata


# Variantes aceptadas (todas en minúsculas, sin diacríticos).
# Incluye la pronunciación chilena «yarvis/llarvis» y separaciones
# típicas del STT («i arvis», «y arvis»), además de errores de Whisper.
WAKE_VARIANTS = (
    "jarvis",
    "yarvis",
    "llarvis",
    "i arvis",
    "y arvis",
    "javier",
    "charvis",
)

# Errores observados en el diagnóstico real tras eliminar el prompt
# alucinatorio. Solo se aceptan al inicio, no en menciones incidentales.
# Familia fonética observada en grabaciones reales: gervies / gerbis.
# No aceptar expresiones españolas corrientes como "ya veis".
WAKE_PREFIX_ALIASES = ("gerbys", "gervis", "yarbis", "gervies", "gerbis", "jervis")

# Cortesías iniciales + errores típicos de Whisper («Ode» por «Oye»).
_COURTESY_PREFIX = (
    r"hey|ok|okay|hola|oye que|oye|ode|o de|hoy|eh|um|a ver|oiga"
)

_SEPARATORS = r"[\s,!.:;¡¿?…—–-]"


def _normalize(text: str) -> str:
    """Minúsculas sin diacríticos. Solo para matching."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


class WhisperWakeDetector:
    """Wake word basada en la transcripción STT (modo 'whisper')."""

    def __init__(self, wake_word: str = "jarvis", aliases: tuple = ()) -> None:
        self.wake_word = wake_word.lower()
        variants = (self.wake_word, *WAKE_VARIANTS, *WAKE_PREFIX_ALIASES, *aliases)
        self.variants = list(dict.fromkeys(
            normalized for variant in variants
            if (normalized := " ".join(_normalize(variant).split()))
        ))
        pat = "|".join(
            r"\s+".join(re.escape(word) for word in variant.split())
            for variant in sorted(self.variants, key=len, reverse=True)
        )
        # La misma regla se usa para detectar y extraer. Una mención en
        # medio de otra conversación no puede activar el asistente.
        self._pattern = re.compile(
            rf"^{_SEPARATORS}*(?:(?:{_COURTESY_PREFIX}){_SEPARATORS}+)?"
            rf"(?:{pat})\b{_SEPARATORS}*"
        )

    def check(self, transcript: str) -> bool:
        """True si el segmento empieza con el nombre o una cortesía y el nombre."""
        return self._pattern.match(_normalize(transcript)) is not None

    def strip_wake_word(self, transcript: str) -> str:
        """Devuelve el texto original tras el nombre cuando este va al inicio."""
        match = self._pattern.match(_normalize(transcript))
        if match is None:
            return transcript.strip()
        # Traducir la posición normalizada al texto original para preservar
        # los acentos, la puntuación y las mayúsculas de la consulta.
        normalized_length = 0
        for end, char in enumerate(transcript, start=1):
            normalized_length += len(_normalize(char))
            if normalized_length >= match.end():
                break
        while end < len(transcript) and unicodedata.combining(transcript[end]):
            end += 1
        return transcript[end:].strip(" ,.!;:-¡¿")


class ManualWakeDetector:
    """Activación manual (push-to-talk). Siempre 'detecta'."""

    def check(self, transcript: str) -> bool:
        return True

    def strip_wake_word(self, transcript: str) -> str:
        return transcript.strip()
