"""Regresiones del banco de progreso de JARVIS."""

from __future__ import annotations

import threading

import numpy as np

from backend.voice.manager import VoiceManager
from backend.voice.wake.ack import (
    PROGRESS_CATEGORIES,
    PROGRESS_PHRASES,
    PROGRESS_WARMUP_COUNT,
    classify_progress_category,
    save_ack_cache,
)


def test_progress_bank_has_variety_and_keeps_formal_address():
    assert len(PROGRESS_PHRASES) >= 60
    assert len(set(PROGRESS_PHRASES)) == len(PROGRESS_PHRASES)
    assert all("señor" in phrase.lower() for phrase in PROGRESS_PHRASES)
    assert PROGRESS_WARMUP_COUNT == 22
    assert PROGRESS_WARMUP_COUNT < len(PROGRESS_PHRASES)


def test_progress_categories_only_reference_existing_phrases():
    for category, indexes in PROGRESS_CATEGORIES.items():
        assert indexes, category
        assert all(0 <= index < len(PROGRESS_PHRASES) for index in indexes), category


def test_progress_classifier_uses_explicit_humor_intent():
    assert classify_progress_category("Cuéntame un chiste") == "witty"
    assert classify_progress_category("Quiero humor negro") == "dark_humor"
    assert classify_progress_category("Usa sarcasmo") == "sarcastic"
    assert classify_progress_category("Usa humor británico") == "british"
    assert classify_progress_category("El código Python tiene un error") == "technical"
    assert classify_progress_category("Compara estas alternativas") == "complex"


def test_phrase_cache_reuses_existing_audio_when_bank_expands(tmp_path):
    old_phrases = (
        "Un momento, señor.",
        "Por supuesto, señor. Permítame un instante.",
    )
    audio_a = np.asarray([0.1, 0.2], dtype=np.float32)
    audio_b = np.asarray([0.3, 0.4], dtype=np.float32)
    save_ack_cache(
        tmp_path,
        {0: (audio_a, 16000), 1: (audio_b, 16000)},
        voice_key="fish|voice|test",
        phrases=old_phrases,
    )

    manager = object.__new__(VoiceManager)
    manager._stop_event = threading.Event()
    manager._compute_ack_voice_key = lambda: "fish|voice|test"
    synthesized: list[str] = []

    def synthesize(phrase: str):
        synthesized.append(phrase)
        return np.asarray([0.5, 0.6], dtype=np.float32), 16000

    manager._synthesize_with_rate = synthesize
    expanded = old_phrases + ("Una frase nueva, señor.",)

    result = manager._synth_phrase_set(tmp_path, expanded)

    assert set(result) == {0, 1, 2}
    assert synthesized == ["Una frase nueva, señor."]
    np.testing.assert_array_equal(result[0][0], audio_a)
    np.testing.assert_array_equal(result[1][0], audio_b)
