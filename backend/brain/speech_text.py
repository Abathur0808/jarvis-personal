"""Lightweight speech formatting for cloud clients; no native audio imports."""
import re
import unicodedata

ORAL_STYLE = (
    "Esta respuesta será pronunciada en voz alta. Habla de forma conversacional, "
    "natural y directa, con frases completas y transiciones fluidas. "
    "No uses emojis, viñetas, listas numeradas, encabezados Markdown, tablas "
    "ni símbolos decorativos. No enumeres por defecto; si el usuario pide pasos, "
    "explícalos oralmente con transiciones como primero, luego y finalmente. "
    "Conserva cifras, fechas, nombres, incertidumbre y hechos importantes."
)

_EMOJI = re.compile(
    r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B50\u2B55]"
    r"[\ufe0e\ufe0f]?"
)

def spoken_text(text):
    """Strip visual formatting without discarding factual numbers or words."""
    text = unicodedata.normalize("NFC", text or "")
    text = re.sub(r"\d\ufe0f?\u20e3|[#*]\ufe0f?\u20e3", " ", text)
    text = _EMOJI.sub(" ", text)
    text = re.sub(r"[\u200b-\u200f\u2060\ufe0e\ufe0f]", "", text)
    text = re.sub(r"!\[([^\]\n]*)\]\([^)\n]*\)", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\((?:https?://|www\.)[^)\n]*\)", r"\1", text)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:[-*+]|\d{1,2}[.)])[ \t]+", "", text)
    text = re.sub(r"[•●◦▪▫‣⁃■□◆◇]", " ", text)
    text = re.sub(r"(?m)^[ \t]*(?:[-*_]{3,}|[|:\- ]+)[ \t]*$", "", text)
    text = re.sub(r"\*{2,}|_{2,}|~{2,}|\x60+", "", text)
    text = re.sub(r"(?<!\w)[*_](?=\w)|(?<=\w)[*_](?!\w)", "", text)
    text = re.sub(r"(?<=\w)[ \t]*\|[ \t]*(?=\w)", ", ", text)
    text = re.sub(r"(?m)^[ \t]*\||\|[ \t]*$", "", text)
    # A line break between list items becomes an oral pause.
    text = re.sub(r"(?<=[\w)])\s*\n+\s*(?=\w)", ". ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text if any(c.isalnum() for c in text) else ""
