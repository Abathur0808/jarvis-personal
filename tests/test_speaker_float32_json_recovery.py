"""Pruebas de recuperación del error NumPy float32 del onboarding.

Sin GPU, micrófono, SpeechBrain ni archivos reales del usuario.
"""
import json

import numpy as np
import pytest

from scripts import recover_biometric_float32 as recovery


@pytest.fixture
def installed_files(tmp_path, monkeypatch):
    model = tmp_path / "data" / "speaker_models" / "embeddings.json"
    state = tmp_path / "data" / "onboarding_state.json"
    profiles = tmp_path / "data" / "speaker_profiles" / "profiles.json"
    for path in (model, state, profiles):
        path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(recovery, "EMBEDDINGS", model)
    monkeypatch.setattr(recovery, "STATE", state)
    monkeypatch.setattr(recovery, "PROFILES", profiles)
    state.write_text(json.dumps({
        "status": "in_progress",
        "current_step": "biometric_training",
        "user_name": "Diego", "user_id": "default",
        "completed_steps": ["welcome", "microphone_setup", "identity"],
        "failed_steps": ["biometric_training"],
        "skipped_steps": [],
        "registered_speakers": [],
        "test_results": {},
    }), encoding="utf-8")
    profiles.write_text("{}", encoding="utf-8")
    return model, state, profiles


def _make_truncated_float32(model):
    data = {
        "speaker_default": {
            "speaker_id": "speaker_default",
            "embedding": np.full(192, 0.032, dtype=np.float32).tolist(),
            "created_at": 1732000000.0,
            "sample_count": 5,
            "quality_score": np.float32(0.42),
        }
    }
    with pytest.raises(TypeError, match="float32"):
        with model.open("w", encoding="utf-8") as output:
            json.dump(data, output, indent=2)


def test_recover_numpy_float32_embedding_without_repeating_voice(installed_files):
    model, state, profiles = installed_files
    _make_truncated_float32(model)
    broken = model.read_bytes()

    report = recovery.recover()
    assert "RECUPERABLE" in report
    assert "muestras=5" in report
    assert model.read_bytes() == broken

    result = recovery.recover(apply=True)
    assert "RECUPERACIÓN APLICADA" in result
    emb = json.loads(model.read_text(encoding="utf-8"))
    assert emb["speaker_default"]["sample_count"] == 5
    assert len(emb["speaker_default"]["embedding"]) == 192
    assert emb["speaker_default"]["quality_score"] == 0.0
    assert json.loads(profiles.read_text(encoding="utf-8"))["speaker_default"]["name"] == "Diego"
    loaded = json.loads(state.read_text(encoding="utf-8"))
    assert loaded["primary_speaker_id"] == "speaker_default"
    assert "biometric_training" in loaded["completed_steps"]
    assert "biometric_training" not in loaded["failed_steps"]
    assert list(model.parent.glob("embeddings.json.bak-*"))
    assert next(model.parent.glob("embeddings.json.bak-*")).read_bytes() == broken


def test_recovery_refuses_truncated_vector(installed_files):
    model, state, profiles = installed_files
    model.write_text(
        '{"speaker_default":{"speaker_id":"speaker_default",'
        '"embedding":[0.01],"created_at":1.0,"sample_count":5,'
        '"quality_score": ',
        encoding="utf-8",
    )
    before = model.read_bytes()
    with pytest.raises(ValueError, match="192"):
        recovery.recover(apply=True)
    assert model.read_bytes() == before
    assert not list(model.parent.glob("*.bak-*"))


def test_recovery_is_idempotent_with_valid_json(installed_files):
    model, state, profiles = installed_files
    _make_truncated_float32(model)
    recovery.recover(apply=True)
    recovery.recover(apply=True)
    data = json.loads(state.read_text(encoding="utf-8"))
    assert data["registered_speakers"] == ["speaker_default"]
    assert data["completed_steps"].count("biometric_training") == 1
