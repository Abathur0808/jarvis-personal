from collections import deque
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.voice.personal_voice import PersonalVoice, VoiceProfile
from backend.voice.speaker.live_gate import GateResult
from backend.voice.state import VoiceState
from backend.voice.voice_setup import VoiceSetup, voice_setup_router


def test_setup_activates_only_after_fresh_question_and_background_rejection(tmp_path, monkeypatch):
    personal = PersonalVoice(tmp_path)
    checks = deque([GateResult(True, "accepted", 0.85), GateResult(False, "other", 0.12)])
    pcm = np.full(80000, 0.03, dtype=np.float32)
    texts = deque([
        "Estoy configurando mi voz. Ahora hablo con mi micrófono.",
        "Por favor, dime qué hora es en este momento.",
        "Esta es la conversación de la televisión.",
    ])
    history = []
    monkeypatch.setattr(personal, "prepare", lambda: None)
    monkeypatch.setattr(personal, "embedding", lambda audio: np.array([1.0], dtype=np.float32))
    monkeypatch.setattr(personal, "_isolate", lambda reference, audio: audio)
    monkeypatch.setattr(personal, "isolate", lambda profile, audio: audio)
    monkeypatch.setattr(personal, "check", lambda profile, audio: checks.popleft())
    voice = SimpleNamespace(
        config=SimpleNamespace(user_id="default", input_gain=4),
        _onboarding_audio_pause=Event(),
        _stop_event=Event(),
        state=SimpleNamespace(state=VoiceState.STANDBY),
        _audio=SimpleNamespace(record_from_active_capture=lambda seconds: pcm[:int(seconds * 16000)]),
        _stt=SimpleNamespace(transcribe=lambda *a, **k: texts.popleft()),
        _handle_direct_query=lambda text: "Son las 14:00.",
        device_status=lambda: {"effective_input_id": "Intel"},
        _capture_active=lambda: True,
        start=lambda: None,
    )
    voice.pause_for_onboarding = lambda: (history.append("pause"), voice._onboarding_audio_pause.set())
    voice.resume_after_onboarding = lambda: (history.append("resume"), voice._onboarding_audio_pause.clear())
    setup = VoiceSetup(voice, personal)
    assert setup.run("prepare")["stage"] == "reference"
    assert setup.run("reference")["stage"] == "question"
    assert personal.profile is None
    with pytest.raises(ValueError, match="Primero"):
        setup.run("background")
    assert setup.run("question")["answer"] == "Son las 14:00."
    assert personal.profile is None
    assert setup.run("background")["stage"] == "ready"
    assert history == ["pause", "resume"] * 3
    restored = PersonalVoice(tmp_path)
    assert restored.matching("default", "Intel").version == 2
    assert restored.matching("default", "otro micrófono") is None
    assert restored.matching("otro usuario", "Intel") is None


def test_matched_processing_recognizes_owner_and_still_rejects_another_voice(tmp_path, monkeypatch):
    personal = PersonalVoice(tmp_path)
    silence = np.zeros(16000, dtype=np.float32)
    reference = np.full(48000, 0.09, dtype=np.float32)
    enrollment = np.concatenate((silence, reference, silence))
    query = np.concatenate((silence, reference[:24000], silence))
    background = np.concatenate((silence, np.full(24000, -0.09, dtype=np.float32), silence))
    lengths = []

    def isolate(sample, pcm):
        assert sample is reference
        return pcm * 2

    def embed(pcm):
        lengths.append(len(pcm))
        if pcm.min() < -0.15:
            return np.array([0.0, 1.0], dtype=np.float32)
        if pcm.max() > 0.15:
            return np.array([1.0, 0.0], dtype=np.float32)
        return np.array([0.36, np.sqrt(1 - 0.36 ** 2)], dtype=np.float32)

    monkeypatch.setattr(personal, "_isolate", isolate)
    monkeypatch.setattr(personal, "embedding", embed)
    legacy = VoiceProfile("default", "Intel", reference, embed(reference))
    old_result = personal.check(legacy, personal.isolate(legacy, query))
    assert not old_result.accepted and old_result.score == pytest.approx(0.36)

    profile = personal.enroll("default", "Intel", reference, enrollment)
    assert personal.check(profile, personal.isolate(profile, query)).accepted
    assert not personal.check(profile, personal.isolate(profile, background)).accepted
    assert not personal.check(profile, silence).accepted
    assert lengths[-3] < len(enrollment) and lengths[-2] < len(query)


def test_old_profile_without_version_preserves_its_comparison(tmp_path):
    profile_path = tmp_path / "voice_setup" / "profile.npz"
    profile_path.parent.mkdir()
    np.savez(profile_path, user_id="default", device_id="Intel",
             reference=np.ones(48000, dtype=np.float32), embedding=np.ones(1, dtype=np.float32))
    assert PersonalVoice(tmp_path).matching("default", "Intel").version == 1


def test_setup_rejects_background_matching_owner_before_overwriting_profile(tmp_path, monkeypatch):
    personal = PersonalVoice(tmp_path)
    existing = VoiceProfile("default", "Intel", np.ones(48000, dtype=np.float32),
                            np.array([1.0], dtype=np.float32))
    personal.save(existing)
    setup = VoiceSetup(SimpleNamespace(), personal)
    setup._candidate = VoiceProfile("default", "Intel", np.zeros(48000, dtype=np.float32),
                                    np.array([1.0], dtype=np.float32))
    setup._passed = True
    setup._expires = float("inf")
    monkeypatch.setattr(setup, "_identity", lambda: ("default", "Intel"))
    monkeypatch.setattr(setup, "_capture", lambda *a: np.zeros(64000, dtype=np.float32))
    monkeypatch.setattr(setup, "_decode", lambda pcm: ["es", "una", "conversacion"])
    monkeypatch.setattr(setup, "_live_pcm", lambda pcm: pcm)
    monkeypatch.setattr(personal, "isolate", lambda profile, audio: audio)
    monkeypatch.setattr(personal, "check", lambda profile, audio: GateResult(True, "accepted", 0.7))
    with pytest.raises(ValueError, match="confundió"):
        setup.run("background")
    assert personal.profile is existing
    assert np.array_equal(PersonalVoice(tmp_path).profile.reference, existing.reference)


def test_setup_page_and_consent_token_are_local():
    import re

    app = FastAPI()
    app.include_router(voice_setup_router())
    app.state.voice_setup = SimpleNamespace(run=lambda action: {"stage": "reference"})
    with TestClient(app, base_url="http://127.0.0.1:47821", client=("127.0.0.1", 50000)) as client:
        response = client.get("/voice/setup")
        assert response.status_code == 200
        assert "Configurar mi voz" in response.text
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        embedded = client.get("/voice/setup?embedded=1")
        assert embedded.status_code == 200
        assert 'data-layout="embedded"' in embedded.text
        assert "frame-ancestors 'self'" in embedded.headers["content-security-policy"]
        token = re.search(r'name="setup-token" content="([^"]+)"', response.text).group(1)
        assert client.post("/voice/setup/prepare").status_code == 403
        headers = {"X-Jarvis-Voice-Setup": token}
        assert client.post("/voice/setup/prepare", headers=headers).json()["stage"] == "reference"
        assert client.post("/voice/setup/prepare", headers={**headers, "Origin": "http://other.test"}).status_code == 403
