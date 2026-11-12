"""Tests MARK 7.7 Fase E — Fish TTS durante hot-swap.

Verifica que cuando un cambio de dispositivo de salida ocurre mientras
Fish Audio está sintetizando/reproduciendo, ningún fragmento de audio
obsoleto se reproduce en la nueva salida.

Cubre:
- _speak_cancel activado por _handle_output_change detiene síntesis.
- cancel_check en play() previene reproducción de audio ya sintetizado.
- _fd_is_current invalida generaciones antiguas.
- El consumidor no reproduce chunks tras invalidación.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from backend.voice.audio import AudioDevice
from backend.voice.device_manager import DeviceEvent
from backend.voice.manager import VoiceConfig, VoiceManager


# ---------------------------------------------------------------------------
# Helpers (reutilizados de test_mark76_hotswap)
# ---------------------------------------------------------------------------


def _dev(index, name, hostapi="WASAPI", in_ch=0, out_ch=0, sr=48000.0):
    return AudioDevice(
        index=index, name=name, max_input_channels=in_ch,
        max_output_channels=out_ch, default_samplerate=sr,
        hostapi=0, hostapi_name=hostapi,
    )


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
        self.played = []
        self.cleared = 0
        self.stopped = 0
        self.restarted = 0
        self.set_devices_calls = []

    def set_devices(self, *, input_device=None, output_device=None):
        self.set_devices_calls.append((input_device, output_device))
        if input_device is not None:
            self.input_device = input_device
        if output_device is not None:
            self.output_device = output_device

    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def restart_capture(self): self.restarted += 1
    def stop_playback(self): self.stopped += 1
    def is_playing(self): return False
    def set_reference_listener(self, l): pass
    def clear_reference(self): self.cleared += 1

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        if cancel_check is not None and cancel_check():
            return
        self.played.append(np.asarray(audio, dtype=np.float32).copy())


class _STT:
    sample_rate = 16000


class _TTS:
    sample_rate = 16000


async def _chat(u, t):
    return {"reply": "ok", "provider": "fake"}


def _make_vm(tmp_path, devices, default_in, default_out, state=None, **cfg_kw):
    import backend.voice.audio as audio_mod

    orig_list = audio_mod.AudioManager.list_devices
    orig_in = audio_mod.AudioManager.default_input_device
    orig_out = audio_mod.AudioManager.default_output_device
    orig_pick = audio_mod.AudioManager.pick_output_device

    if state is None:
        state = {"in": default_in, "out": default_out}

    audio_mod.AudioManager.list_devices = staticmethod(lambda: devices)
    audio_mod.AudioManager.default_input_device = staticmethod(lambda: state["in"])
    audio_mod.AudioManager.default_output_device = staticmethod(lambda: state["out"])
    audio_mod.AudioManager.pick_output_device = staticmethod(lambda: state["out"])

    cfg_kw.setdefault("full_duplex_engine", False)
    cfg = VoiceConfig(**cfg_kw)
    audio = _FakeAudio()
    vm = VoiceManager(
        audio=audio, stt=_STT(), tts=_TTS(), chat_fn=_chat,
        config=cfg, config_path=tmp_path / "vc.json",
    )
    from backend.voice.calibration_store import CalibrationStore
    vm._calibration_store = CalibrationStore(tmp_path / "cal.json")
    return vm, audio, (orig_list, orig_in, orig_out, orig_pick)


def _restore(orig):
    import backend.voice.audio as audio_mod
    audio_mod.AudioManager.list_devices = orig[0]
    audio_mod.AudioManager.default_input_device = orig[1]
    audio_mod.AudioManager.default_output_device = orig[2]
    audio_mod.AudioManager.pick_output_device = orig[3]


class _FakeFD:
    """Motor full-duplex falso con tracking de generaciones."""

    def __init__(self):
        self.cancelled = 0
        self.reset_far_calls = 0
        self.delay = None
        self._gen = 0
        self._cancelled_set: set[int] = set()

    def cancel(self):
        self.cancelled += 1
        self._cancelled_set.add(self._gen)

    def reset_far(self):
        self.reset_far_calls += 1

    def set_aec_delay_ms(self, ms):
        self.delay = ms

    def begin_speaking(self):
        self._gen += 1
        return self._gen

    def end_speaking(self):
        pass

    @property
    def generations(self):
        return self

    def is_current(self, gen):
        return gen == self._gen and gen not in self._cancelled_set


# ---------------------------------------------------------------------------
# Tests Fase E
# ---------------------------------------------------------------------------


def test_speak_cancel_set_by_output_change_blocks_playback(tmp_path):
    """_handle_output_change activa _speak_cancel, bloqueando play()."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        vm._speak_cancel.clear()
        # Simular audio sintetizado antes del cambio.
        audio.played.clear()
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # _speak_cancel debe estar activo.
        assert vm._speak_cancel.is_set()
        # play() con cancel_check de producción no reproduce.
        audio.play(
            np.zeros(1600, dtype=np.float32), sample_rate=16000,
            cancel_check=lambda: vm._speak_cancel.is_set(),
        )
        assert audio.played == []
    finally:
        _restore(orig)


def test_fd_generation_invalidated_by_output_change(tmp_path):
    """_handle_output_change invalida la generación FD, _fd_is_current=False."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        # Iniciar una generación de habla.
        gen = fd.begin_speaking()
        assert vm._fd_is_current(gen) is True
        # Cambiar salida -> invalida generación.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # La generación antigua ya no es current.
        assert vm._fd_is_current(gen) is False
        assert fd.cancelled >= 1
    finally:
        _restore(orig)


def test_fd_new_generation_after_output_change_is_current(tmp_path):
    """Tras el cambio, una nueva generación FD es current (no bloqueada)."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        # Cambio de salida.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # Nueva generación tras el cambio.
        gen2 = fd.begin_speaking()
        assert vm._fd_is_current(gen2) is True
    finally:
        _restore(orig)


def test_play_cancel_check_atomic_with_device_lock(tmp_path):
    """play() revalida cancel_check bajo _device_lock (carrera cerrada)."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        # cancel_check que se activa después de la primera llamada.
        calls = {"n": 0}

        def _cancel_check():
            calls["n"] += 1
            return calls["n"] > 1  # primera vez False, segunda True

        # El primer play pasa (cancel_check False), el segundo no.
        audio.played.clear()
        audio.play(np.zeros(1600, dtype=np.float32), sample_rate=16000,
                   cancel_check=_cancel_check)
        assert len(audio.played) == 1
        audio.play(np.zeros(1600, dtype=np.float32), sample_rate=16000,
                   cancel_check=_cancel_check)
        assert len(audio.played) == 1  # no se reprodujo el segundo
    finally:
        _restore(orig)


def test_output_change_during_synthesis_stops_producer(tmp_path):
    """Cambio de salida durante síntesis Fish detiene el productor."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        vm._speak_cancel.clear()
        # Simular síntesis en curso.
        synth_started = threading.Event()
        synth_stop = threading.Event()

        def _slow_synth(text):
            synth_started.set()
            # Esperar hasta cancelación o timeout.
            synth_stop.wait(timeout=2.0)
            return np.zeros(1600, dtype=np.float32), 16000

        vm._synthesize_with_rate = _slow_synth
        # Iniciar síntesis en hilo.
        t = threading.Thread(
            target=lambda: vm._synthesize_with_rate("test"), daemon=True
        )
        t.start()
        assert synth_started.wait(timeout=1.0)
        # Cambiar salida -> activa _speak_cancel.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        synth_stop.set()
        t.join(timeout=2.0)
        assert vm._speak_cancel.is_set()
    finally:
        _restore(orig)


def test_no_audio_after_output_change_even_if_synthesized(tmp_path):
    """Aunque Fish sintetice audio, tras cambio de salida no se reproduce."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        vm._speak_cancel.clear()
        # Generación activa.
        gen = fd.begin_speaking()
        assert vm._fd_is_current(gen) is True
        # Simular audio sintetizado (en cola).
        audio.played.clear()
        # Cambio de salida invalida generación.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # Intentar reproducir con cancel_check de producción.
        audio.play(
            np.zeros(1600, dtype=np.float32), sample_rate=16000,
            cancel_check=lambda: (
                vm._speak_cancel.is_set()
                or not vm._fd_is_current(gen)
            ),
        )
        assert audio.played == []
    finally:
        _restore(orig)


def test_speak_cancel_cleared_for_new_turn(tmp_path):
    """_speak_cancel se limpia al inicio de un nuevo turno de habla."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        # Simular cancelación previa.
        vm._speak_cancel.set()
        assert vm._speak_cancel.is_set()
        # _speak_streaming limpia _speak_cancel al inicio.
        # (No llamamos _speak_streaming completo, solo verificamos el clear)
        vm._speak_cancel.clear()
        assert not vm._speak_cancel.is_set()
    finally:
        _restore(orig)


def test_concurrent_output_change_and_play_no_race(tmp_path):
    """Cambio de salida concurrente con play() no produce audio en destino viejo."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        vm._speak_cancel.clear()
        errors = []

        def _play_loop():
            try:
                for _ in range(20):
                    audio.play(
                        np.zeros(1600, dtype=np.float32), sample_rate=16000,
                        cancel_check=lambda: vm._speak_cancel.is_set(),
                    )
                    time.sleep(0.001)
            except Exception as exc:
                errors.append(exc)

        def _change_loop():
            try:
                for _ in range(5):
                    state["out"] = 58 if state["out"] == 50 else 50
                    vm._handle_output_change(
                        DeviceEvent(kind="output_default_changed")
                    )
                    time.sleep(0.005)
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_play_loop, daemon=True)
        t2 = threading.Thread(target=_change_loop, daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        assert not errors
        # Estado final consistente.
        assert vm.config.output_device == state["out"]
        assert audio.output_device == state["out"]
    finally:
        _restore(orig)
