"""Tests del segmentador TTS por oraciones (M6-1)."""

from __future__ import annotations

from backend.voice.tts.segmenter import split_for_tts, split_sentences


def test_empty_and_none():
    assert split_sentences("") == []
    assert split_sentences(None) == []
    assert split_for_tts("") == []
    assert split_for_tts("   ") == []


def test_single_sentence():
    assert split_sentences("Hola, ¿cómo estás?") == ["Hola, ¿cómo estás?"]
    assert split_for_tts("Hola, ¿cómo estás?") == ["Hola, ¿cómo estás?"]


def test_multiple_sentences():
    text = "Primera frase. Segunda frase! Tercera frase?"
    s = split_sentences(text)
    assert len(s) == 3
    assert s[0] == "Primera frase."
    assert s[1] == "Segunda frase!"
    assert s[2] == "Tercera frase?"


def test_no_punctuation_single_chunk():
    text = "una respuesta sin puntuación final"
    assert split_for_tts(text) == [text]


def test_abbreviation_not_split():
    text = "El Sr. García llegó. Luego se fue."
    s = split_sentences(text)
    assert s[0] == "El Sr. García llegó."
    assert len(s) == 2


def test_decimal_not_split():
    text = "La versión 3.14 es estable. Otra más."
    s = split_sentences(text)
    assert s[0] == "La versión 3.14 es estable."
    assert len(s) == 2


def test_grouping_respects_max_chars():
    text = "Uno. Dos. Tres. Cuatro. Cinco. Seis. Siete. Ocho."
    chunks = split_for_tts(text, max_chars=12)
    # Cada chunk <= 12 chars (salvo oraciones más largas)
    for c in chunks:
        assert len(c) <= 12 or c.count(". ") == 0
    # No se pierde texto
    joined = " ".join(chunks)
    assert "Uno." in joined and "Ocho." in joined


def test_long_sentence_stays_alone():
    long_sent = "A" * 300 + "."
    chunks = split_for_tts(long_sent, max_chars=100)
    assert chunks == [long_sent]


def test_double_newline_boundary():
    text = "Párrafo uno.\n\nPárrafo dos."
    s = split_sentences(text)
    assert len(s) == 2


def test_closing_quote_after_punctuation():
    text = 'Dijo: "Hola." Luego salió.'
    s = split_sentences(text)
    assert s[0].endswith('"')
    assert len(s) == 2
