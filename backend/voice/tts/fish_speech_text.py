"""Speech-only cleanup and stable Fish S2.1 settings."""
from __future__ import annotations

import re
import unicodedata

FISH_LANGUAGE = "es-MX"
FISH_TEMPERATURE = 0.5
FISH_TOP_P = 0.6


def fish_speech_text(text: str) -> str:
    """Remove presentation markup, preserving words and punctuation.

    Idempotent: applied before queueing and defensively in adapters.
    Language configures text normalization, not acoustic language.
    """
    text = unicodedata.normalize("NFC", text or "")
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]", "", text)
    text = re.sub(r"<\|[^<>\r\n]*\|>", " ", text)
    text = re.sub(r"!\[([^\]\r\n]*)\]\([^\)\r\n]*\)", r"\1", text)
    text = re.sub(r"\[([^\]\r\n]+)\]\((?:https?://|www\.)[^\)\r\n]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s<>]+|(?<!\w)www\.[^\s<>]+",
                  lambda m: (re.search(r"[.,;:!?]+$", m.group()).group()
                             if re.search(r"[.,;:!?]+$", m.group()) else " "), text)
    text = re.sub(r"\[(?:\d+(?:\s*[,–-]\s*\d+)*)\]", "", text)
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^[ \t]*[-*+•][ \t]+", "", text)
    text = re.sub(r"(?<!\S)[-*+•]\s+(?=\*\*)", "", text)
    text = re.sub(r"(?<=[.!?])\s+[-*+•]\s+", " ", text)
    text = re.sub(r"\*{2,}|_{2,}|~{2,}|\x60+", "", text)
    text = re.sub(r"(?<!\w)[*_](?=\w)|(?<=\w)[*_](?!\w)", "", text)
    # Square brackets can be interpreted as Fish performance directives.
    text = text.translate(str.maketrans({"[": "", "]": "", "“": '"', "”": '"', "‘": "'", "’": "'", "\u00a0": " ", "\u202f": " "}))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text if any(ch.isalnum() for ch in text) else ""
