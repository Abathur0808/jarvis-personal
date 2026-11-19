"""MARK VIII: contrato visual/telemetría sin cambiar dispositivos de audio."""
from __future__ import annotations

import time
from pathlib import Path

from backend.voice.audio import AudioManager


def test_pcm_envelope_zeroes_when_audio_is_stale():
    # __new__ evita abrir sounddevice o tocar Realtek/Fish.
    audio = AudioManager.__new__(AudioManager)
    audio._output_level = 0.42
    audio._output_last_ts = time.monotonic()
    assert 0.40 <= audio.output_level <= 0.44

    audio._output_last_ts -= 1.0
    assert audio.output_level == 0.0


def test_pcm_envelope_clamped_even_on_bad_input():
    audio = AudioManager.__new__(AudioManager)
    audio._output_last_ts = time.monotonic()
    audio._output_level = 7.0
    assert audio.output_level == 1.0
    audio._output_level = -2.0
    assert audio.output_level == 0.0


def test_mark_viii_frontend_reuses_existing_actions():
    root = Path(__file__).resolve().parents[1]
    app = (root / "frontend-next/src/App.tsx").read_text(encoding="utf-8")
    hud = (root / "frontend-next/src/MarkVIIICore.tsx").read_text(encoding="utf-8")
    orb = (root / "frontend-next/src/Orb.tsx").read_text(encoding="utf-8")
    css = (root / "frontend-next/src/mark-viii.css").read_text(encoding="utf-8")

    assert 'import MarkVIIICore from "./MarkVIIICore"' in app
    assert "onToggleVoice={toggleVoice}" in app
    assert "onPushToTalk={ptt}" in app
    assert "<ChatPanel " in app
    for route in ('page==="chat"', 'page==="memory"', 'page==="agent"',
                  'page==="systems"', 'page==="settings"'):
        assert route in app

    assert "transparent />" in hud
    assert "m8-reactor" in hud
    assert "m8-left-hud" in hud and "m8-right-hud" in hud
    assert "--m8-energy" in css and "--m8-voice" in css
    assert 'state==="speaking"?Math.max(0,Math.min(1,amplitude))' in orb
    assert "fallbackSpeech" not in orb


def test_voice_sse_exposes_real_output_amplitude():
    root = Path(__file__).resolve().parents[1]
    manager = (root / "backend/voice/manager.py").read_text(encoding="utf-8")
    backend = (root / "backend/api/main.py").read_text(encoding="utf-8")
    audio = (root / "backend/voice/audio.py").read_text(encoding="utf-8")

    assert '"output_level": round(' in manager
    assert '"mic_level": round(' in manager
    assert 'payload.get("state") == "speaking"' in backend
    assert 'self._output_level = 0.48 * self._output_level' in audio
    assert "self._output_last_ts = time.monotonic()" in audio
