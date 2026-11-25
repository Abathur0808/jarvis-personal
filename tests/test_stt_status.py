"""Tests: status() de FasterWhisperSTT distingue instalado/descargado/cargado."""

from __future__ import annotations

from pathlib import Path

from backend.voice.stt.whisper import FasterWhisperSTT


def test_status_levels(tmp_path):
    stt = FasterWhisperSTT(model_size="small", download_root=tmp_path)
    s = stt.status()
    assert s["engine"] == "faster-whisper"
    assert s["model"] == "small"
    assert s["engine_installed"] is True  # faster-whisper instalado en el venv
    assert s["model_downloaded"] is False  # tmp_path vacío
    assert s["loaded"] is False
    assert s["ready"] is False


def test_status_model_downloaded(tmp_path):
    model_dir = tmp_path / "models--Systran--faster-whisper-small"
    model_dir.mkdir(parents=True)
    stt = FasterWhisperSTT(model_size="small", download_root=tmp_path)
    assert stt.status()["model_downloaded"] is True


def test_status_without_download_root():
    stt = FasterWhisperSTT(model_size="tiny")
    s = stt.status()
    assert s["model_downloaded"] is False
    assert s["loaded"] is False


def test_default_stt_prompt_does_not_seed_wake_word():
    assert FasterWhisperSTT().initial_prompt is None
    assert FasterWhisperSTT(initial_prompt="contexto explícito").initial_prompt == "contexto explícito"
