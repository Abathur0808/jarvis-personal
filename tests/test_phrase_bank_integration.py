"""Integración del banco general de expresiones con el cerebro conversacional."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from backend.brain.context import build_messages
from backend.voice.manager import VoiceManager
from backend.voice.phrases import (
    PHRASE_BANK,
    PHRASE_GROUPS,
    build_phrase_bank_guidance,
    classify_phrase_groups,
    get_phrase_count,
)
from backend.voice.state import VoiceState


def test_every_legacy_phrase_category_is_mapped_to_a_context_group():
    mapped = {
        category
        for categories in PHRASE_GROUPS.values()
        for category in categories
    }
    assert mapped == set(PHRASE_BANK)
    assert get_phrase_count() == 316


@pytest.mark.parametrize(
    ("message", "expected_group"),
    [
        ("Hola, Jarvis", "greetings"),
        ("Muchas gracias", "comprehension"),
        ("Perfecto", "confirmations"),
        ("Retomando lo que hablábamos", "transitions"),
        ("Explíqueme cómo funciona", "explanations"),
        ("No entiendo este punto", "questions"),
        ("Necesito registrar mi voz", "onboarding"),
        ("Revise el estado del sistema", "diagnostics"),
        ("El micrófono no funciona", "errors"),
        ("Abra el navegador", "actions"),
        ("¿Qué hora es?", "daily"),
        ("¿Cómo va la tarea?", "progress"),
        ("Cuénteme un chiste", "personality"),
        ("Compare estas alternativas", "response_starters"),
    ],
)
def test_phrase_router_selects_contextual_groups(message, expected_group):
    assert expected_group in classify_phrase_groups(message)


def test_guidance_is_optional_and_contains_safety_constraints():
    guidance = build_phrase_bank_guidance("Abra el navegador")
    assert "BIBLIOTECA CONTEXTUAL DE EXPRESIONES" in guidance
    assert "Integra como máximo una expresión" in guidance
    assert "No afirmes que una acción se ejecutó" in guidance


def test_build_messages_injects_only_contextual_phrase_guidance():
    system, messages = build_messages(
        [{"role": "user", "content": "Hola, ¿cómo estás?"}]
    )
    assert "BIBLIOTECA CONTEXTUAL DE EXPRESIONES" in system
    assert "Grupos pertinentes: greetings, personality." in system
    assert messages[-1]["content"] == "Hola, ¿cómo estás?"


def test_daily_templates_require_verified_live_values():
    guidance = build_phrase_bank_guidance("¿Qué hora es?")
    assert "plantillas" in guidance
    assert "nunca invente una hora o fecha" in guidance
    assert "Son las..." not in guidance


def test_empty_turn_does_not_receive_phrase_guidance():
    assert classify_phrase_groups("") == ()
    assert build_phrase_bank_guidance("") == ""


@pytest.mark.parametrize("idle_state", [VoiceState.STANDBY, VoiceState.LISTENING])
def test_deferred_progress_phrase_warms_in_both_idle_voice_modes(
    tmp_path, idle_state
):
    manager = object.__new__(VoiceManager)
    manager._stop_event = threading.Event()
    manager.state = SimpleNamespace(state=idle_state)
    manager._progress_warm_lock = threading.Lock()
    manager._progress_warming = {0}
    manager._progress_cache = {}
    manager._progress_lock = threading.Lock()
    manager._progress_cache_dir = tmp_path
    manager._compute_ack_voice_key = lambda: "fish|voice|test"
    manager._synthesize_with_rate = lambda phrase: (
        np.asarray([0.1, 0.2, 0.3], dtype=np.float32),
        16000,
    )
    manager._cycle_event = lambda *args, **kwargs: None

    manager._warm_progress_index(0)

    assert 0 in manager._progress_cache
    assert manager._progress_warming == set()
