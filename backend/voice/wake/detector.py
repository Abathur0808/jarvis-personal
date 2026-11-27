"""Detección de palabra de activación (wake word).

Estado actual (Fase 3):
- Modo 'whisper': el VAD segmenta la voz; cada segmento se transcribe
  con el STT local y se comprueba si contiene la palabra de activación.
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
from typing import Protocol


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
    r"(?:hey|ok|okay|hola|oye|ode|o de|hoy|eh|um|a ver|oye que|oiga)?"
)

_TRAILING_PUNCT = r"[\s,!.:;¡¿?-]*"


def _normalize(text: str) -> str:
    """Minúsculas, sin diacríticos, espacios colapsados. Solo para matching."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).strip()


class WhisperWakeDetector:
    """Wake word basada en la transcripción STT (modo 'whisper')."""

    def __init__(self, wake_word: str = "jarvis", aliases: tuple = ()) -> None:
        self.wake_word = wake_word.lower()
        variants = [self.wake_word, *WAKE_VARIANTS, *aliases]
        # Deduplicar manteniendo orden
        seen = set()
        self.variants = [v for v in variants if not (v in seen or seen.add(v))]
        pat = "|".join(
            re.escape(v) for v in sorted(self.variants, key=len, reverse=True)
        )
        # Detección sobre texto normalizado (sin diacríticos ni mayúsculas)
        self._contains = re.compile(rf"\b(?:{pat})\b")
        # Extracción sobre el texto original (con puntuación española)
        self._pattern = re.compile(
            rf"^{_COURTESY_PREFIX}\s*(?:{pat})\b{_TRAILING_PUNCT}",
            re.IGNORECASE,
        )
        # Búsqueda de la variante en texto original para el fallback
        self._search = re.compile(rf"\b(?:{pat})\b", re.IGNORECASE)
        alias_pat = "|".join(re.escape(a) for a in WAKE_PREFIX_ALIASES)
        self._alias_prefix = re.compile(
            rf"^[\s¡¿]*{_COURTESY_PREFIX}\s*(?:{alias_pat})\b[\s,!.:;¡¿?—-]*",
            re.IGNORECASE,
        )

    def check(self, transcript: str) -> bool:
        """True si la transcripción contiene la wake word (normalizada)."""
        return bool(self._contains.search(_normalize(transcript))
                    or self._alias_prefix.match(transcript))

    def strip_wake_word(self, transcript: str) -> str:
        """Elimina la wake word y la cortesía inicial; devuelve la consulta."""
        # Quitar signos de apertura para que el patrón case al inicio
        text = transcript.strip().strip("¡¿").strip()
        # Los alias nuevos deben usar exactamente el mismo criterio de
        # extracción que de activación. No dejar el nombre como consulta.
        alias = self._alias_prefix.match(text)
        if alias:
            return text[alias.end():].strip(" ,.!;:-¡¿")
        # Intento 1: wake word al inicio (con cortesía opcional)
        stripped = self._pattern.sub("", text)
        if stripped != text:
            return stripped.strip(" ,.!;:-¡¿")
        # Intento 2: wake word en cualquier posición -> quitar solo la palabra
        m = self._search.search(text)
        if not m:
            return text
        return (text[: m.start()] + text[m.end():]).strip(" ,.!;:-¡¿")


class ManualWakeDetector:
    """Activación manual (push-to-talk). Siempre 'detecta'."""

    def check(self, transcript: str) -> bool:
        return True

    def strip_wake_word(self, transcript: str) -> str:
        return transcript.strip()
