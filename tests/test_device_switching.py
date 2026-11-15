"""Tests de integración de cambio de dispositivos (MARK 7.5).

Simula cambios de hardware con mocks deterministas (sin hardware real).
Verifica: selección de micrófono, salida que sigue Windows, transición
segura de salida, calibración por combinación, referencia AEC3.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from backend.voice.audio import AudioDevice
from backend.voice.calibration_store import CalibrationProfile, combination_id
from backend.voice.device_manager import DeviceEvent, DeviceManager
from backend.voice.manager import VoiceConfig, VoiceManager


def _dev(index, name, hostapi="WASAPI", in_ch=0, out_ch=0, sr=48000.0):
    return AudioDevice(
        index=index, name=name, max_input_channels=in_ch,
        max_output_channels=out_ch, default_samplerate=sr,
        hostapi=0, hostapi_name=hostapi,
    )


# Escenario base: AVerMedia mic + Realtek out; audífonos como alt salida.
BASE_DEVICES = [
    _dev(50, "Speaker (Realtek(R) Audio)", out_ch=2),
    _dev(58, "Headphones (Realtek(R) Audio)", out_ch=2),
    _dev(63, "Micrófono (AVerMedia AM310 USB Microphone)", in_ch=1),
    _dev(67, "Varios micrófonos (2- Intel Smart Sound Technology)", in_ch=2),
]


class _FakeAudio:
    sample_rate = 16000
    block_size = 512

    def __init__(self):
        self.input_device = None
        self.output_device = None
        self._ref = np.zeros(16000 * 6, dtype=np.float32)
        self._ref_w = 0
        self._ref_n = 0
        self._ref_listener = None
        self.played = []
        self.cleared = 0
        self.stopped = 0
        self.restarted = 0

    def set_devices(self, *, input_device=None, output_device=None):
        if input_device is not None:
            self.input_device = input_device
        if output_device is not None:
            self.output_device = output_device

    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def restart_capture(self): self.restarted += 1
    def stop_playback(self): self.stopped += 1
    def is_playing(self): return False
    def set_reference_listener(self, l): self._ref_listener = l
    def clear_reference(self):
        self.cleared += 1
        self._ref.fill(0.0); self._ref_w = 0; self._ref_n = 0

    def _ref_append(self, samples):
        samples = np.asarray(samples, dtype=np.float32).ravel()
        n = samples.size
        if n == 0:
            return
        first = min(n, self._ref.size - self._ref_w)
        self._ref[self._ref_w:self._ref_w + first] = samples[:first]
        if first < n:
            self._ref[:n - first] = samples[first:]
        self._ref_w = (self._ref_w + n) % self._ref.size
        self._ref_n = min(self._ref_n + n, self._ref.size)

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(np.asarray(audio, dtype=np.float32).copy())


class _STT:
    sample_rate = 16000


class _TTS:
    sample_rate = 16000


async def _chat(u, t):
    return {"reply": "ok", "provider": "fake"}


def _make_vm(tmp_path, devices, default_in, default_out, **cfg_kw):
    """Construye un VoiceManager con dispositivos mockeados."""
    import backend.voice.audio as audio_mod
    import backend.voice.device_manager as dm_mod

    # Mockear list_devices y defaults a nivel de AudioManager (usado por DeviceManager).
    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device

    audio_mod.AudioManager.list_devices = staticmethod(lambda: devices)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: default_in)
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: default_out)
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: default_out)

    cfg_kw.setdefault("full_duplex_engine", False)
    cfg = VoiceConfig(**cfg_kw)
    audio = _FakeAudio()
    vm = VoiceManager(
        audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
        config=cfg, config_path=tmp_path / "vc.json",
    )
    # Aislar el store de calibración por test (evita contaminación entre tests).
    from backend.voice.calibration_store import CalibrationStore
    vm._calibration_store = CalibrationStore(tmp_path / "cal.json")
    # Restaurar mocks (DeviceManager los volverá a consultar en cada llamada;
    # pero para tests deterministas los dejamos activos durante el test).
    return vm, audio, (orig_list, orig_in, orig_out, orig_pick)


def _restore(orig):
    import backend.voice.audio as audio_mod
    audio_mod.AudioManager.list_devices = orig[0]
    audio_mod.AudioManager.default_input_device = orig[1]
    audio_mod.AudioManager.default_output_device = orig[2]
    audio_mod.AudioManager.pick_output_device = orig[3]


# ---------------------------------------------------------------------------
# Selección de micrófono
# ---------------------------------------------------------------------------


def test_mic_aver_selected_by_default(tmp_path):
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        assert audio.input_device == 63  # AVerMedia
        assert vm.config.input_device_id is not None
        assert "AM310" in vm.config.input_device_id
    finally:
        _restore(orig)


def test_mic_intel_manual_preference(tmp_path):
    vm, audio, orig = _make_vm(
        tmp_path, BASE_DEVICES, 63, 50, mic_preference="intel",
    )
    try:
        vm._apply_devices()
        assert audio.input_device == 67  # Intel
    finally:
        _restore(orig)


def test_mic_auto_falls_back_when_aver_absent(tmp_path):
    devices = [d for d in BASE_DEVICES if "AM310" not in d.name or d.max_input_channels == 0]
    devices = [d for d in BASE_DEVICES if not (d.max_input_channels > 0 and "AM310" in d.name)]
    vm, audio, orig = _make_vm(tmp_path, devices, 67, 50)
    try:
        vm._apply_devices()
        assert audio.input_device == 67  # Intel (aver no disponible)
    finally:
        _restore(orig)


# ---------------------------------------------------------------------------
# Salida sigue Windows
# ---------------------------------------------------------------------------


def test_output_follows_windows_default(tmp_path):
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        assert audio.output_device == 50  # Realtek (default Windows)
    finally:
        _restore(orig)


def test_output_switches_to_headphones(tmp_path):
    """Windows cambia default a audífonos -> JARVIS cambia salida."""
    state = {"out": 50}
    import backend.voice.audio as audio_mod
    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device
    audio_mod.AudioManager.list_devices = staticmethod(lambda: BASE_DEVICES)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: 63)
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: state["out"])
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: state["out"])

    vm, audio, _ = _make_vm.__wrapped__(tmp_path) if hasattr(_make_vm, "__wrapped__") else (None, None, None)
    # Construir manualmente para controlar el estado.
    cfg = VoiceConfig(full_duplex_engine=False)
    audio = _FakeAudio()
    vm = VoiceManager(audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
                      config=cfg, config_path=tmp_path / "vc.json")
    try:
        vm._apply_devices()
        assert audio.output_device == 50
        # Simular evento de cambio de salida de Windows.
        state["out"] = 58  # audífonos
        vm._on_device_event(DeviceEvent(
            kind="output_default_changed", stable_id="WASAPI|Headphones (Realtek(R) Audio)",
            index=58, name="Headphones",
        ))
        assert audio.output_device == 58
        assert vm.config.output_device_id is not None
        assert "Headphones" in vm.config.output_device_id
        # Referencia far invalidada.
        assert audio.cleared >= 1
    finally:
        _restore((orig_list, orig_in, orig_out, orig_pick))


# ---------------------------------------------------------------------------
# Calibración por combinación
# ---------------------------------------------------------------------------


def test_calibration_profiles_isolated_per_combination(tmp_path):
    """Cada combinación mic+salida conserva su propia calibración."""
    store_path = tmp_path / "cal.json"
    # Combinación 1: mic m + salida o1. Combinación 2: mic m + salida o2.
    cid1 = combination_id("m", "o1", 16000, "W", "W")
    cid2 = combination_id("m", "o2", 16000, "W", "W")
    assert cid1 != cid2

    from backend.voice.calibration_store import CalibrationStore
    store = CalibrationStore(store_path)
    store.put(CalibrationProfile(
        combination_id=cid1, mic_stable_id="m", out_stable_id="o1",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=42.0, confidence=0.9,
        total_observed_ms=42.0, aec3_alignment_delay_ms=42.0,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    ))
    store.put(CalibrationProfile(
        combination_id=cid2, mic_stable_id="m", out_stable_id="o2",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=55.0, confidence=0.85,
        total_observed_ms=55.0, aec3_alignment_delay_ms=55.0,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    ))
    assert store.get(cid1).aec3_delay_ms == 42.0
    assert store.get(cid2).aec3_delay_ms == 55.0
    # No se reutiliza entre combinaciones.
    assert store.find_for_devices("m", "o1", 16000, "W", "W").aec3_delay_ms == 42.0
    assert store.find_for_devices("m", "o2", 16000, "W", "W").aec3_delay_ms == 55.0
    # Cambiar de salida no sobrescribe el perfil de la otra.
    assert store.find_for_devices("m", "o1", 16000, "W", "W").aec3_delay_ms == 42.0


def test_apply_calibration_profile_sets_fd_delay(tmp_path):
    """La calibración válida se aplica al motor full-duplex."""
    vm, audio, orig = _make_vm(
        tmp_path, BASE_DEVICES, 63, 50, full_duplex_engine=False,
    )
    try:
        vm._apply_devices()
        # Inyectar un FD engine falso para verificar set_aec_delay_ms.
        class _FD:
            def __init__(self): self.delay = None
            def set_aec_delay_ms(self, ms): self.delay = ms
            def reset_far(self): pass
        fd = _FD()
        vm._fd_engine = fd
        # Guardar calibración para la combinación activa.
        comb = vm._current_combination()
        assert comb is not None
        vm._calibration_store.put(CalibrationProfile(
            combination_id=comb["combination_id"],
            mic_stable_id=comb["mic_stable_id"],
            out_stable_id=comb["out_stable_id"],
            sample_rate=comb["sample_rate"],
            hostapi_in=comb["hostapi_in"], hostapi_out=comb["hostapi_out"],
            aec3_delay_ms=63.0, confidence=0.95,
            total_observed_ms=63.0, aec3_alignment_delay_ms=63.0,
            separation_reliable=True,
            timestamp_alignment_valid=True,
            callback_continuity_valid=True,
            schema_version=2,
        ))
        vm._apply_calibration_profile()
        assert fd.delay == 63.0
        assert vm.config.aec3_delay_ms == 63.0
        assert vm.calibration_status()["state"] == "calibrated"
    finally:
        _restore(orig)


def test_apply_calibration_profile_pending_without_profile(tmp_path):
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        vm._apply_calibration_profile()
        status = vm.calibration_status()
        assert status["state"] == "pending"
        assert status["combination_id"] is not None
    finally:
        _restore(orig)


# ---------------------------------------------------------------------------
# Referencia AEC3 / full-duplex no se rompe
# ---------------------------------------------------------------------------


def test_output_change_invalidates_far_reference(tmp_path):
    """Al cambiar salida, la referencia far de la salida anterior se limpia."""
    state = {"out": 50}
    import backend.voice.audio as audio_mod
    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device
    audio_mod.AudioManager.list_devices = staticmethod(lambda: BASE_DEVICES)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: 63)
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: state["out"])
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: state["out"])

    cfg = VoiceConfig(full_duplex_engine=False)
    audio = _FakeAudio()
    vm = VoiceManager(audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
                      config=cfg, config_path=tmp_path / "vc.json")
    try:
        vm._apply_devices()
        # Simular reproducción con referencia far.
        audio._ref_append(np.ones(1600, dtype=np.float32))
        assert audio._ref_n > 0
        state["out"] = 58
        vm._on_device_event(DeviceEvent(
            kind="output_default_changed", index=58, name="Headphones",
        ))
        # Referencia limpiada.
        assert audio._ref_n == 0
        assert audio.cleared >= 1
    finally:
        _restore((orig_list, orig_in, orig_out, orig_pick))


def test_output_change_during_manual_mode_ignored(tmp_path):
    """Si la salida es manual, un cambio de Windows default no la afecta."""
    state = {"out": 50}
    import backend.voice.audio as audio_mod
    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device
    audio_mod.AudioManager.list_devices = staticmethod(lambda: BASE_DEVICES)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: 63)
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: state["out"])
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: state["out"])

    cfg = VoiceConfig(
        full_duplex_engine=False,
        output_device_mode="manual",
        output_device_id="WASAPI|Speaker (Realtek(R) Audio)",
    )
    audio = _FakeAudio()
    vm = VoiceManager(audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
                      config=cfg, config_path=tmp_path / "vc.json")
    try:
        vm._apply_devices()
        assert audio.output_device == 50
        state["out"] = 58
        vm._on_device_event(DeviceEvent(
            kind="output_default_changed", index=58, name="Headphones",
        ))
        # Manual: no cambia.
        assert audio.output_device == 50
    finally:
        _restore((orig_list, orig_in, orig_out, orig_pick))


def test_output_change_no_output_available_no_crash(tmp_path):
    """Si Windows no da salida utilizable, no hay bucle de reinicios."""
    import backend.voice.audio as audio_mod
    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device
    audio_mod.AudioManager.list_devices = staticmethod(lambda: BASE_DEVICES)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: 63)
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: None)
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: None)

    cfg = VoiceConfig(full_duplex_engine=False)
    audio = _FakeAudio()
    vm = VoiceManager(audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
                      config=cfg, config_path=tmp_path / "vc.json")
    try:
        vm._apply_devices()
        # Evento de cambio pero sin salida disponible.
        vm._on_device_event(DeviceEvent(kind="output_default_changed", index=None))
        # No debe crashear; output_device queda como estaba o None.
        assert vm._last_error is None or "output" in (vm._last_error or "")
    finally:
        _restore((orig_list, orig_in, orig_out, orig_pick))
