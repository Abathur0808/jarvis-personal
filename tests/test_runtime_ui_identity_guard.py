"""Regresiones: evitar React obsoleto y nombres inventados por Whisper.

Todo se ejecuta sin abrir micrófono, sin iniciar backend ni cambiar perfiles.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
import desktop.backend_manager as desktop_backend


def test_ambiguous_stt_is_never_treated_as_name(tmp_path):
    manager = OnboardingManager(
        state_manager=OnboardingStateManager(tmp_path / "identity.json")
    )
    for text in ["como¿", "Cómo?", "qué", "hola", "Jarvis", "me llamo como", ""]:
        assert manager._extract_name_from_text(text) is None
    assert manager._extract_name_from_text("Me llamo Diego") == "Diego"
    assert manager._extract_name_from_text("Diego") == "Diego"


def test_voice_identity_is_proposed_not_saved(tmp_path):
    states = OnboardingStateManager(tmp_path / "identity.json")
    manager = OnboardingManager(state_manager=states)
    manager._speak = AsyncMock()
    manager._wait_for_user_response = AsyncMock(return_value=True)
    manager._capture_audio_sample = AsyncMock(
        return_value=np.full(16000, .005, dtype=np.float32)
    )
    manager._transcribe_audio = AsyncMock(return_value="Me llamo Diego")
    asyncio.run(manager._run_identity_step())
    assert OnboardingStep.IDENTITY not in states.state.completed_steps
    assert OnboardingStep.IDENTITY in states.state.failed_steps
    assert states.state.user_name is None
    capture = states.state.test_results["identity_capture"]
    assert capture == {
        "transcription": "Me llamo Diego",
        "candidate": "Diego",
        "confirmed": False,
        "source": "stt",
    }


def test_bad_identity_transcription_does_not_overwrite_legacy_name(tmp_path):
    states = OnboardingStateManager(tmp_path / "identity.json")
    states.set_user_info("Diego", "default")
    manager = OnboardingManager(state_manager=states)
    manager._speak = AsyncMock()
    manager._wait_for_user_response = AsyncMock(return_value=True)
    manager._capture_audio_sample = AsyncMock(
        return_value=np.full(16000, .005, dtype=np.float32)
    )
    manager._transcribe_audio = AsyncMock(return_value="como¿")
    asyncio.run(manager._run_identity_step())
    assert states.state.user_name == "Diego"
    assert states.state.test_results["identity_capture"]["candidate"] is None


def test_desktop_checks_existing_backend_version_and_ui_html(monkeypatch, tmp_path):
    import urllib.request

    index = tmp_path / "frontend-next" / "dist" / "index.html"
    index.parent.mkdir(parents=True)
    html = b'<!doctype html><meta name="jarvis-interface" content="MARK VIII / REACT" />'
    index.write_bytes(html)
    sha = hashlib.sha256(html).hexdigest()[:16]
    monkeypatch.setattr(desktop_backend, "PROJECT_ROOT", tmp_path)

    def compatible(req, timeout=3):
        url = req.full_url
        if "/health" in url:
            return io.BytesIO(json.dumps({
                "ok": True,
                "runtime_build": "mark-viii-identity-confirm-v1",
                "ui_build": sha,
            }).encode())
        return io.BytesIO(html)

    monkeypatch.setattr(urllib.request, "urlopen", compatible)
    manager = desktop_backend.BackendManager()
    assert manager.verify_running_revision() is True

    def stale(req, timeout=3):
        return io.BytesIO(json.dumps({"ok": True, "version": "0.2.0"}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", stale)
    assert manager.verify_running_revision() is False


def test_react_has_identity_correction_and_visible_configuration_shortcut():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    onboarding = (root / "frontend-next/src/Onboarding.tsx").read_text(encoding="utf-8")
    core = (root / "frontend-next/src/MarkVIIICore.tsx").read_text(encoding="utf-8")
    app = (root / "frontend-next/src/App.tsx").read_text(encoding="utf-8")
    api = (root / "backend/api/main.py").read_text(encoding="utf-8")

    assert "status?.identity_capture" in onboarding
    assert 'selected === "identity" && <div' in onboarding
    assert '"Corregir nombre"' in onboarding
    assert "onOpenOnboarding" in core
    assert "onOpenOnboarding={()=>setOnboardingOpen(true)}" in app
    assert '"runtime_build": "mark-viii-identity-confirm-v1"' in api
