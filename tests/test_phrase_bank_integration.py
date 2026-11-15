"""Integración del banco general de expresiones con el cerebro conversacional."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np
import pytest
from unittest.mock import AsyncMock, Mock

from backend.brain.context import build_messages
from backend.voice.manager import VoiceManager
from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStep
from backend.voice.phrases import (
    PHRASE_BANK,
    PHRASE_GROUPS,
    build_phrase_bank_guidance,
    classify_phrase_groups,
    get_daily_template,
    get_phrase_by_index,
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
        ("¿Cómo estás?", "personality"),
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


@pytest.mark.parametrize(
    ("kind", "valid_phrases"),
    [
        ("time", (
            "Son las...", "En este momento...", "Actualmente...",
            "Por el momento...", "En este instante...", "Ahora mismo...",
            "En este preciso momento...",
        )),
        ("date", ("La fecha de hoy es...", "Hoy es...")),
        ("tomorrow", ("Mañana será...",)),
        ("yesterday", ("Ayer fue...",)),
        ("next_week", ("La semana que viene...",)),
        ("next_month", ("El mes próximo...",)),
        ("next_year", ("El año que viene...",)),
    ],
)
def test_daily_templates_are_backed_by_real_bank_entries(kind, valid_phrases):
    assert get_daily_template(kind) in valid_phrases


def test_direct_time_date_and_wellbeing_replies_use_phrase_banks():
    manager = object.__new__(VoiceManager)

    time_reply = manager._handle_direct_query("¿Qué hora es?")
    tomorrow_reply = manager._handle_direct_query("¿Qué fecha será mañana?")
    week_reply = manager._handle_direct_query("¿Cuándo empieza la semana que viene?")
    wellbeing_reply = manager._handle_direct_query("¿Cómo estás?")

    assert time_reply and time_reply.endswith(", señor.")
    assert tomorrow_reply and tomorrow_reply.startswith("Mañana será ")
    assert tomorrow_reply.endswith(", señor.")
    assert week_reply and week_reply.startswith("La semana que viene comienza el ")
    assert "lunes lunes" not in week_reply
    assert wellbeing_reply in PHRASE_BANK["personality"]


def test_direct_identity_replies_match_the_central_yarbis_identity():
    manager = object.__new__(VoiceManager)

    assert manager._handle_direct_query("¿Quién eres?") == (
        "Soy Yarbis, su asistente personal. JARVIS es el nombre del proyecto, señor."
    )
    assert manager._handle_direct_query("¿Cómo te llamas?") == (
        "Me llamo Yarbis, señor. JARVIS es el nombre del proyecto."
    )


def test_midnight_and_noon_use_correct_spanish_clock_phrasing(monkeypatch):
    import datetime

    class FrozenDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 15, 0, 0)

    monkeypatch.setattr(datetime, "datetime", FrozenDateTime)
    manager = object.__new__(VoiceManager)
    midnight_reply = manager._handle_direct_query("¿Qué hora es?")
    assert "es medianoche" in midnight_reply.casefold()
    assert midnight_reply.endswith(", señor.")

    class FrozenAfterMidnight(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 15, 0, 1)

    monkeypatch.setattr(datetime, "datetime", FrozenAfterMidnight)
    assert "las 12 de la noche y un minuto" in manager._handle_direct_query("¿Qué hora es?")

    class FrozenNoon(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 15, 12, 0)

    monkeypatch.setattr(datetime, "datetime", FrozenNoon)
    noon_reply = manager._handle_direct_query("¿Qué hora es?")
    assert "es mediodía" in noon_reply.casefold()
    assert noon_reply.endswith(", señor.")

    class FrozenAfterNoon(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 15, 12, 1)

    monkeypatch.setattr(datetime, "datetime", FrozenAfterNoon)
    assert "las 12 del mediodía y un minuto" in manager._handle_direct_query("¿Qué hora es?")


@pytest.mark.asyncio
async def test_onboarding_welcome_uses_the_phrase_bank_and_formal_treatment():
    manager = object.__new__(OnboardingManager)
    manager._state_manager = SimpleNamespace(
        update_step=Mock(),
        mark_step_completed=Mock(),
    )
    manager._show_instruction = Mock()
    manager._update_progress = Mock()
    manager._check_cancelled = Mock()
    manager._speak = AsyncMock()
    manager._capture_audio_sample = AsyncMock(
        return_value=np.ones(16000, dtype=np.float32)
    )
    manager._transcribe_audio = AsyncMock(return_value="sí")

    await manager._run_welcome_step()

    spoken = manager._speak.await_args.args[0]
    expected_greeting = get_phrase_by_index("additional_greetings", 1)
    assert spoken.startswith(expected_greeting)
    assert "su asistente personal" in spoken
    assert "¿Está listo para comenzar?" in spoken
    assert "tu asistente" not in spoken
    manager._state_manager.mark_step_completed.assert_called_once_with(
        OnboardingStep.WELCOME
    )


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
