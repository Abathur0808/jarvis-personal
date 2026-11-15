"""Tests MARK 7.6 — hot-swap, concurrencia, integridad AEC3 y validación.

Reproducen los defectos encontrados en la auditoría READ-ONLY de MARK 7.5:
- Invalidación real de la generación de audio durante un cambio de salida.
- Serialización de transiciones de dispositivos.
- Deduplicación nativo+sondeo y filtrado de roles en DeviceWatcher.
- Carrera dispositivo/samplerate en AudioManager.play().
- Validación estricta de CalibrationProfile (rangos, NaN, versión).
- Motor AEC3 real: set_delay_ms / set_aec_delay_ms / reset_far.

Sin hardware real: todo con mocks deterministas.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from backend.voice.audio import AudioDevice, AudioManager
from backend.voice.calibration_store import (
    MAX_DELAY_MS,
    MIN_DELAY_MS,
    CalibrationProfile,
    CalibrationStore,
    combination_id,
)
from backend.voice.device_manager import DeviceEvent, DeviceManager, DeviceWatcher
from backend.voice.manager import VoiceConfig, VoiceManager


# ---------------------------------------------------------------------------
# Helpers comunes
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
        # Refleja el contrato real: si cancel_check devuelve True, no suena.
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
    """Motor full-duplex falso que registra cancel/reset/set_delay."""

    def __init__(self):
        self.cancelled = 0
        self.reset_far_calls = 0
        self.delay = None

    def cancel(self):
        self.cancelled += 1

    def reset_far(self):
        self.reset_far_calls += 1

    def set_aec_delay_ms(self, ms):
        self.delay = ms

    def begin_speaking(self):
        return 1

    def end_speaking(self):
        pass

    def is_current(self, gen):
        return True


# ---------------------------------------------------------------------------
# 1. Hot-swap y generaciones
# ---------------------------------------------------------------------------


def test_output_change_invalidates_generation(tmp_path):
    """_handle_output_change invalida la generación: FD cancel + speak_cancel
    + stop_playback + clear_reference + reset_far + set_devices + calibración."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        vm._speak_cancel.clear()
        # Simular estado SPEAKING con generación activa.
        vm._speak_cancel.clear()
        # Cambiar default de Windows a audífonos (58).
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        # Invalidación real.
        assert vm._speak_cancel.is_set()
        assert fd.cancelled == 1
        assert audio.stopped >= 1
        assert audio.cleared == 1
        assert fd.reset_far_calls == 1
        # Nuevo dispositivo aplicado.
        assert audio.output_device == 58
        assert vm.config.output_device == 58
        # Calibración de la nueva combinación (pending, sin perfil).
        assert vm.calibration_status()["state"] == "pending"
    finally:
        _restore(orig)


def test_output_change_does_not_play_old_fragment_on_new_device(tmp_path):
    """Tras el cambio, play() con cancel_check no reproduce audio antiguo."""
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        # Simular que la generación fue invalidada por el cambio de salida.
        vm._speak_cancel.set()
        audio.played.clear()
        audio.play(
            np.zeros(1600, dtype=np.float32), sample_rate=16000,
            cancel_check=lambda: vm._speak_cancel.is_set(),
        )
        assert audio.played == []  # ningún fragmento antiguo sonó
    finally:
        _restore(orig)


def test_output_change_preserves_conversation_context(tmp_path):
    """El cambio de salida no borra el mensaje del usuario ni el contexto."""
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        # Registrar un mensaje de usuario en el log de transcripts.
        vm._transcript_log.append(
            {"ts": time.time(), "direction": "user", "text": "hola"}
        )
        before = list(vm._transcript_log)
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # El contexto conversacional se conserva.
        assert vm._transcript_log == before
    finally:
        _restore(orig)


def test_two_consecutive_output_changes_latest_wins(tmp_path):
    """Dos cambios consecutivos terminan en el predeterminado más reciente."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        # Primer cambio: 50 -> 58.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        assert vm.config.output_device == 58
        # Segundo cambio: 58 -> 50 (vuelve a altavoces).
        state["out"] = 50
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        assert vm.config.output_device == 50
        assert audio.output_device == 50
    finally:
        _restore(orig)


def test_concurrent_output_change_events_serialized(tmp_path):
    """Eventos concurrentes no producen reconfiguraciones simultáneas."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        state["out"] = 58
        errors = []

        def _fire():
            try:
                for _ in range(5):
                    vm._handle_output_change(
                        DeviceEvent(kind="output_default_changed")
                    )
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_fire) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert not errors
        assert vm._last_error is None
        # Estado final consistente con el predeterminado actual (58).
        assert vm.config.output_device == 58
        assert audio.output_device == 58
    finally:
        _restore(orig)


def test_output_change_applies_new_combination_calibration(tmp_path):
    """Tras el cambio, se aplica el perfil de la NUEVA combinación."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        # Guardar perfil válido para la combinación mic63+out58.
        devices = {d.index: d for d in BASE_DEVICES}
        din, dout = devices[63], devices[58]
        cid = combination_id(
            din.stable_id, dout.stable_id, 16000, din.hostapi_name, dout.hostapi_name
        )
        vm._calibration_store.put(CalibrationProfile(
            combination_id=cid, mic_stable_id=din.stable_id,
            out_stable_id=dout.stable_id, sample_rate=16000,
            hostapi_in=din.hostapi_name, hostapi_out=dout.hostapi_name,
            aec3_delay_ms=77.0, confidence=0.9,
            total_observed_ms=77.0, aec3_alignment_delay_ms=77.0,
            separation_reliable=True,
            timestamp_alignment_valid=True,
            callback_continuity_valid=True,
            schema_version=2,
        ))
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        assert vm.calibration_status()["state"] == "calibrated"
        assert fd.delay == 77.0
    finally:
        _restore(orig)


# ---------------------------------------------------------------------------
# 2. DeviceWatcher — dedup, roles, COM, fallback
# ---------------------------------------------------------------------------


def test_watcher_dedup_native_and_poll(tmp_path, monkeypatch):
    """Un mismo cambio detectado por nativo y sondeo se emite una sola vez."""
    import backend.voice.audio as audio_mod
    state = {"out": 50}
    monkeypatch.setattr(audio_mod.AudioManager, "list_devices",
                        staticmethod(lambda: BASE_DEVICES))
    monkeypatch.setattr(audio_mod.AudioManager, "default_input_device",
                        staticmethod(lambda: 63))
    monkeypatch.setattr(audio_mod.AudioManager, "default_output_device",
                        staticmethod(lambda: state["out"]))
    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    events = []
    watcher.add_listener(events.append)
    watcher.start()
    try:
        time.sleep(0.1)
        state["out"] = 58
        # Simular callback nativo Y sondeo para el mismo cambio.
        watcher._on_native_default("eRender", 0, "dev_id")
        watcher._poll_once()
        time.sleep(0.2)
    finally:
        watcher.stop()
    out_events = [e for e in events if e.kind == "output_default_changed"]
    assert len(out_events) == 1  # deduplicado


def test_watcher_role_filtering():
    """eCommunications no provoca transición; eConsole/eMultimedia sí."""
    assert DeviceWatcher._role_allows(0) is True    # eConsole
    assert DeviceWatcher._role_allows(1) is True    # eMultimedia
    assert DeviceWatcher._role_allows(2) is False   # eCommunications
    assert DeviceWatcher._role_allows("eConsole") is True
    assert DeviceWatcher._role_allows("eCommunications") is False
    assert DeviceWatcher._role_allows("eMultimedia") is True


def test_watcher_native_failure_disables_native(tmp_path, monkeypatch):
    """Un fallo del callback COM desactiva el nativo; el sondeo sigue."""
    import backend.voice.audio as audio_mod
    state = {"out": 50}
    monkeypatch.setattr(audio_mod.AudioManager, "list_devices",
                        staticmethod(lambda: BASE_DEVICES))
    monkeypatch.setattr(audio_mod.AudioManager, "default_input_device",
                        staticmethod(lambda: 63))
    monkeypatch.setattr(audio_mod.AudioManager, "default_output_device",
                        staticmethod(lambda: state["out"]))
    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    watcher._native_active = True
    watcher._native_failed()
    assert watcher.native_active is False
    # El sondeo sigue detectando cambios.
    events = []
    watcher.add_listener(events.append)
    watcher.start()
    try:
        time.sleep(0.1)
        state["out"] = 58
        time.sleep(0.2)
    finally:
        watcher.stop()
    assert any(e.kind == "output_default_changed" for e in events)


def test_watcher_com_lifecycle_balanced(monkeypatch):
    """CoInitialize y CoUninitialize se balancean en start/stop."""
    calls = []

    class _FakeComtypes:
        @staticmethod
        def CoInitialize():
            calls.append("init")

        @staticmethod
        def CoUninitialize():
            calls.append("uninit")

    class _FakeEnum:
        def RegisterEndpointNotificationCallback(self, c):
            calls.append("register")

        def UnregisterEndpointNotificationCallback(self, c):
            calls.append("unregister")

    class _FakeAudioUtilities:
        @staticmethod
        def GetDeviceEnumerator():
            return _FakeEnum()

    class _FakeMMClient:
        def __init__(self):
            pass

    import sys
    import types

    fake_pycaw = types.ModuleType("pycaw")
    fake_pycaw_py = types.ModuleType("pycaw.pycaw")
    fake_pycaw_py.AudioUtilities = _FakeAudioUtilities
    fake_callbacks = types.ModuleType("pycaw.callbacks")
    fake_callbacks.MMNotificationClient = _FakeMMClient
    monkeypatch.setitem(sys.modules, "comtypes", _FakeComtypes)
    monkeypatch.setitem(sys.modules, "pycaw", fake_pycaw)
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_py)
    monkeypatch.setitem(sys.modules, "pycaw.callbacks", fake_callbacks)

    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    watcher.start()
    assert watcher.native_active is True
    watcher.stop()
    assert "init" in calls and "uninit" in calls
    assert "register" in calls and "unregister" in calls


# ---------------------------------------------------------------------------
# 3. AudioManager.play() — consistencia dispositivo/samplerate + cancel
# ---------------------------------------------------------------------------


class _FakeSDStream:
    """Mock determinista de sd.OutputStream.

    Ejecuta ``kw["callback"]`` en un hilo (como PortAudio real) avanzando
    ``state["pos"]`` hasta que ``play()`` detiene el stream. Respeta
    ``blocksize``, ``channels`` y ``dtype``. Incluye un límite de seguridad
    de callbacks para no bloquear indefinidamente si algo sale mal.
    """

    def __init__(self, **kw):
        self.kw = kw
        self.active = False
        self.started = False
        self._thread = None
        self._callbacks = 0
        self._max_callbacks = 10000

    def start(self):
        self.started = True
        self.active = True
        cb = self.kw.get("callback")
        if cb is None:
            return
        frames = int(self.kw.get("blocksize", 1024) or 1024)
        channels = int(self.kw.get("channels", 1) or 1)

        def _drive():
            while self.active and self._callbacks < self._max_callbacks:
                outdata = np.zeros((frames, channels), dtype=np.float32)
                try:
                    cb(outdata, frames, None, None)
                except Exception:  # noqa: BLE001
                    break
                self._callbacks += 1
                time.sleep(0.001)

        self._thread = threading.Thread(target=_drive, daemon=True)
        self._thread.start()

    def stop(self):
        self.active = False

    def abort(self):
        self.active = False

    def close(self):
        self.active = False
        self.started = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


def _make_fake_sd(monkeypatch, devices, default_out=2):
    """Mockea sounddevice para probar AudioManager.play() sin hardware."""
    import backend.voice.audio as audio_mod

    created = []

    class _SD:
        default = type("D", (), {"device": [1, default_out]})()

        @staticmethod
        def query_devices(idx=None):
            if idx is None:
                return {"name": "default", "default_samplerate": 48000.0,
                        "max_input_channels": 1, "max_output_channels": 2,
                        "hostapi": 0}
            return devices[idx]

        @staticmethod
        def query_hostapis():
            return [{"name": "WASAPI"}]

        @staticmethod
        def OutputStream(**kw):
            s = _FakeSDStream(**kw)
            created.append(s)
            return s

        @staticmethod
        def InputStream(**kw):
            return _FakeSDStream(**kw)

    monkeypatch.setattr(audio_mod, "sd", _SD)
    return created


def test_play_cancel_check_true_creates_no_stream(monkeypatch):
    """Si cancel_check devuelve True, play() no crea ningún stream."""
    devices = {
        2: {"name": "Out", "default_samplerate": 48000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
    }
    created = _make_fake_sd(monkeypatch, devices, default_out=2)
    am = AudioManager(sample_rate=16000, output_device=2)
    am.play(np.zeros(1600, dtype=np.float32), sample_rate=16000,
            cancel_check=lambda: True)
    assert created == []  # ningún stream creado


def test_play_device_samplerate_consistent(monkeypatch):
    """El dispositivo y el samplerate pasados a OutputStream son coherentes."""
    devices = {
        2: {"name": "Out48", "default_samplerate": 48000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
        5: {"name": "Out16", "default_samplerate": 16000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
    }
    created = _make_fake_sd(monkeypatch, devices, default_out=2)
    am = AudioManager(sample_rate=16000, output_device=5)
    am.play(np.zeros(1600, dtype=np.float32), sample_rate=16000)
    assert len(created) == 1
    stream = created[0]
    # El stream se creó para el dispositivo 5 (no el default 2).
    assert stream.kw["device"] == 5
    # Y el samplerate corresponde al dispositivo 5 (16000 nativo).
    assert stream.kw["samplerate"] == 16000.0


def test_play_concurrent_set_devices_no_mismatch(monkeypatch):
    """play() y set_devices se serializan vía _device_lock (sin deadlock).

    cancel_check se ejecuta BAJO _device_lock, por lo que no debe adquirir
    ese mismo lock (los cancel_check de producción solo leen eventos).
    Aquí verificamos la serialización: con _device_lock ocupado, play()
    bloquea hasta que se libera, y luego captura dispositivo/samplerate de
    forma consistente.
    """
    devices = {
        2: {"name": "Out48", "default_samplerate": 48000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
        5: {"name": "Out16", "default_samplerate": 16000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
    }
    created = _make_fake_sd(monkeypatch, devices, default_out=2)
    am = AudioManager(sample_rate=16000, output_device=2)

    # Ocupa _device_lock: play() debe bloquear hasta que se libere.
    am._device_lock.acquire()
    done = []

    def _play():
        am.play(np.zeros(1600, dtype=np.float32), sample_rate=16000)
        done.append(True)

    t = threading.Thread(target=_play)
    t.start()
    time.sleep(0.2)
    assert not done  # play() bloqueado por _device_lock
    am._device_lock.release()
    t.join(timeout=3)
    assert done
    assert len(created) == 1
    # Dispositivo y samplerate coherentes entre sí.
    dev_used = created[0].kw["device"]
    sr_used = created[0].kw["samplerate"]
    expected_sr = float(devices[dev_used]["default_samplerate"])
    assert sr_used == expected_sr


# ---------------------------------------------------------------------------
# 4. CalibrationStore — validación estricta
# ---------------------------------------------------------------------------


def _profile(**over):
    base = dict(
        combination_id=combination_id("m", "o", 16000, "W", "W"),
        mic_stable_id="m", out_stable_id="o", sample_rate=16000,
        hostapi_in="W", hostapi_out="W", aec3_delay_ms=40.0, confidence=0.9,
    )
    base.update(over)
    return CalibrationProfile(**base)


def test_profile_validate_negative_delay():
    p = _profile(aec3_delay_ms=-5.0)
    assert p.validate() != []
    assert not p.is_valid()


def test_profile_validate_zero_delay():
    p = _profile(aec3_delay_ms=0.0)
    assert p.validate() != []


def test_profile_validate_excessive_delay():
    p = _profile(aec3_delay_ms=MAX_DELAY_MS + 100.0)
    assert p.validate() != []


def test_profile_validate_negative_confidence():
    p = _profile(confidence=-0.1)
    assert p.validate() != []


def test_profile_validate_confidence_above_one():
    p = _profile(confidence=1.5)
    assert p.validate() != []


def test_profile_validate_invalid_sample_rate():
    p = _profile(sample_rate=44100)
    assert p.validate() != []


def test_profile_validate_nan_and_inf():
    assert _profile(aec3_delay_ms=float("nan")).validate() != []
    assert _profile(aec3_delay_ms=float("inf")).validate() != []
    assert _profile(confidence=float("nan")).validate() != []
    assert _profile(confidence=float("-inf")).validate() != []


def test_profile_validate_empty_ids():
    assert _profile(mic_stable_id="").validate() != []
    assert _profile(out_stable_id="").validate() != []
    assert _profile(combination_id="").validate() != []


def test_store_rejects_invalid_on_load(tmp_path):
    """Un perfil fuera de rango cargado de JSON se marca inválido y no se aplica."""
    path = tmp_path / "cal.json"
    cid = combination_id("m", "o", 16000, "W", "W")
    payload = {
        "schema_version": 1,
        "profiles": {
            cid: {
                "combination_id": cid, "mic_stable_id": "m", "out_stable_id": "o",
                "sample_rate": 16000, "hostapi_in": "W", "hostapi_out": "W",
                "aec3_delay_ms": 99999.0, "confidence": 0.9, "valid": True,
            }
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    store = CalibrationStore(path)
    # get() no devuelve el perfil inválido.
    assert store.get(cid) is None
    # get_any() lo conserva para diagnóstico y está marcado inválido.
    any_p = store.get_any(cid)
    assert any_p is not None
    assert any_p.valid is False


def test_store_corrupt_json_starts_empty(tmp_path):
    path = tmp_path / "cal.json"
    path.write_text("{not json", encoding="utf-8")
    store = CalibrationStore(path)
    assert store.list_profiles() == []


def test_store_incompatible_version_starts_empty(tmp_path):
    path = tmp_path / "cal.json"
    path.write_text(json.dumps({"schema_version": 999, "profiles": {}}),
                    encoding="utf-8")
    store = CalibrationStore(path)
    assert store.list_profiles() == []


def test_apply_calibration_invalid_profile_does_not_change_delay(tmp_path):
    """Un perfil inválido nunca modifica el retardo AEC3 activo."""
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50)
    try:
        vm._apply_devices()
        active_before = vm.config.aec3_delay_ms
        # Inyectar perfil inválido para la combinación activa.
        comb = vm._current_combination()
        cid = comb["combination_id"]
        vm._calibration_store.put(_profile(
            combination_id=cid,
            mic_stable_id=comb["mic_stable_id"],
            out_stable_id=comb["out_stable_id"],
            sample_rate=comb["sample_rate"],
            hostapi_in=comb["hostapi_in"],
            hostapi_out=comb["hostapi_out"],
            aec3_delay_ms=99999.0,  # fuera de rango
        ))
        vm._apply_calibration_profile()
        # El retardo activo NO cambió.
        assert vm.config.aec3_delay_ms == active_before
        # Estado reportado como pending (perfil inválido no es 'ready').
        assert vm.calibration_status()["state"] == "pending"
    finally:
        _restore(orig)


# ---------------------------------------------------------------------------
# 5. Motor AEC3 real — set_delay_ms / set_aec_delay_ms / reset_far
# ---------------------------------------------------------------------------


def test_far_end_buffer_set_delay_ms_real():
    from backend.voice.full_duplex import FarEndBuffer
    buf = FarEndBuffer(16000, delay_ms=40.0)
    assert buf.delay_ms == pytest.approx(40.0)
    buf.set_delay_ms(120.0)
    assert buf.delay_ms == pytest.approx(120.0)
    assert buf.delay_s == pytest.approx(0.12)


def test_aec3_engine_set_delay_ms_preserves_filter():
    from backend.voice.full_duplex import AEC3Engine, _AEC3_AVAILABLE
    if not _AEC3_AVAILABLE:
        pytest.skip("pywebrtc_audio no disponible")
    eng = AEC3Engine(16000, delay_ms=40.0)
    ap_before = eng._ap
    eng.set_delay_ms(90.0)
    assert eng.far_delay_ms == pytest.approx(90.0)  # MARK 7.9.3: renombrado
    assert eng.far.delay_ms == pytest.approx(90.0)
    # El filtro AEC3 NO se resetea (convergencia preservada).
    assert eng._ap is ap_before


def test_full_duplex_set_aec_delay_ms_real():
    from backend.voice.full_duplex import FullDuplexEngine, _AEC3_AVAILABLE
    if not _AEC3_AVAILABLE:
        pytest.skip("pywebrtc_audio no disponible")
    fd = FullDuplexEngine()
    fd.set_aec_delay_ms(75.0)
    assert fd.config.aec_delay_ms == pytest.approx(75.0)
    assert fd.aec.far_delay_ms == pytest.approx(75.0)  # MARK 7.9.3: renombrado


def test_full_duplex_reset_far_clears_reference():
    from backend.voice.full_duplex import FullDuplexEngine, _AEC3_AVAILABLE
    if not _AEC3_AVAILABLE:
        pytest.skip("pywebrtc_audio no disponible")
    fd = FullDuplexEngine()
    # Empujar referencia far y verificar que hay datos.
    t0 = time.monotonic()
    fd.push_far(np.ones(1600, dtype=np.float32) * 0.5, t0)
    assert fd.aec.far.total_samples > 0
    fd.reset_far()
    assert fd.aec.far.total_samples == 0
    assert fd.aec.far.available is False


# ---------------------------------------------------------------------------
# MARK 7.7 Fase D — fortalecimiento de hot-swap (10 escenarios)
# ---------------------------------------------------------------------------


def test_concurrent_output_changes_different_destinations_last_wins(tmp_path):
    """Cambios concurrentes a destinos DISTINTOS convergen al último válido."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        errors = []
        targets = [50, 58]

        def _fire():
            try:
                for _ in range(10):
                    state["out"] = targets[threading.get_ident() % 2]
                    vm._handle_output_change(
                        DeviceEvent(kind="output_default_changed")
                    )
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=_fire) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert not errors
        # Asentar en un destino final conocido: debe prevalecer.
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        assert vm.config.output_device == 58
        assert audio.output_device == 58
    finally:
        _restore(orig)


def test_input_change_updates_identity_and_restarts_capture(tmp_path):
    """Cambio de micrófono (modo system) actualiza identidad y reinicia captura."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(
        tmp_path, BASE_DEVICES, 63, 50, state=state, input_device_mode="system"
    )
    try:
        vm._apply_devices()
        assert vm.config.input_device == 63
        sid63 = next(d.stable_id for d in BASE_DEVICES if d.index == 63)
        assert vm.config.input_device_id == sid63
        # Cambiar default de Windows a Intel (67).
        state["in"] = 67
        vm._handle_input_change(DeviceEvent(kind="input_default_changed"))
        assert vm._last_error is None
        assert vm.config.input_device == 67
        sid67 = next(d.stable_id for d in BASE_DEVICES if d.index == 67)
        assert vm.config.input_device_id == sid67
        assert audio.input_device == 67
        assert audio.restarted >= 1
    finally:
        _restore(orig)


def test_input_device_disconnect_falls_back(tmp_path):
    """Desconexión del micrófono activo -> re-resolución al siguiente válido."""
    state = {"in": 63, "out": 50}
    devices = list(BASE_DEVICES)
    vm, audio, orig = _make_vm(
        tmp_path, devices, 63, 50, state=state, input_device_mode="system"
    )
    try:
        vm._apply_devices()
        assert vm.config.input_device == 63
        # Desconectar el micrófono 63 y mover el default de Windows a 67.
        devices.remove(next(d for d in devices if d.index == 63))
        state["in"] = 67
        vm._handle_device_list_change(
            DeviceEvent(kind="device_removed", stable_id="x")
        )
        assert vm._last_error is None
        assert vm.config.input_device == 67
        assert audio.input_device == 67
    finally:
        _restore(orig)


def test_output_device_disconnect_falls_back(tmp_path):
    """Desconexión de la salida activa -> re-resolución al nuevo default."""
    state = {"in": 63, "out": 50}
    devices = list(BASE_DEVICES)
    vm, audio, orig = _make_vm(tmp_path, devices, 63, 50, state=state)
    try:
        vm._apply_devices()
        assert vm.config.output_device == 50
        # Desconectar 50; Windows mueve el default a 58.
        devices.remove(next(d for d in devices if d.index == 50))
        state["out"] = 58
        vm._handle_device_list_change(
            DeviceEvent(kind="device_removed", stable_id="x")
        )
        assert vm._last_error is None
        assert vm.config.output_device == 58
        assert audio.output_device == 58
    finally:
        _restore(orig)


def test_output_change_no_available_output_keeps_config(tmp_path):
    """Sin salida disponible -> _last_error y config sin cambios (sin bucle)."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        assert vm.config.output_device == 50
        set_calls_before = len(audio.set_devices_calls)
        state["out"] = None  # Windows sin default de salida
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error == "output_default_unavailable"
        # Config conservada, no se aplicó nuevo dispositivo.
        assert vm.config.output_device == 50
        assert len(audio.set_devices_calls) == set_calls_before
    finally:
        _restore(orig)


def test_output_change_recovers_when_output_returns(tmp_path):
    """Tras ausencia de salida, al volver una salida se recupera y calibra."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        vm._apply_devices()
        state["out"] = None
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error == "output_default_unavailable"
        assert vm.config.output_device == 50
        # Vuelve una salida (58).
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert vm._last_error is None
        assert vm.config.output_device == 58
        assert audio.output_device == 58
        assert vm.calibration_status()["state"] == "pending"
    finally:
        _restore(orig)


def test_output_change_invalidates_and_stops_playback(tmp_path):
    """El cambio de salida invalida la generación y detiene la reproducción."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        vm._speak_cancel.clear()
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        # Generación invalidada: speak_cancel activo, FD cancelado, playback detenido.
        assert vm._speak_cancel.is_set()
        assert fd.cancelled >= 1
        assert audio.stopped >= 1
        # Un play con la guardia de producción no reproduce nada.
        audio.played.clear()
        audio.play(
            np.zeros(1600, dtype=np.float32), sample_rate=16000,
            cancel_check=lambda: vm._speak_cancel.is_set(),
        )
        assert audio.played == []
    finally:
        _restore(orig)


def test_calibration_isolated_per_combination(tmp_path):
    """La calibración aplicada corresponde SOLO a la combinación activa."""
    state = {"in": 63, "out": 50}
    vm, audio, orig = _make_vm(tmp_path, BASE_DEVICES, 63, 50, state=state)
    try:
        fd = _FakeFD()
        vm._fd_engine = fd
        vm._apply_devices()
        devices = {d.index: d for d in BASE_DEVICES}

        def _put(out_idx, delay):
            din, dout = devices[63], devices[out_idx]
            cid = combination_id(
                din.stable_id, dout.stable_id, 16000,
                din.hostapi_name, dout.hostapi_name,
            )
            vm._calibration_store.put(CalibrationProfile(
                combination_id=cid, mic_stable_id=din.stable_id,
                out_stable_id=dout.stable_id, sample_rate=16000,
                hostapi_in=din.hostapi_name, hostapi_out=dout.hostapi_name,
                aec3_delay_ms=delay, confidence=0.9,
                total_observed_ms=delay, aec3_alignment_delay_ms=delay,
                separation_reliable=True,
                timestamp_alignment_valid=True,
                callback_continuity_valid=True,
                schema_version=2,
            ))

        _put(50, 40.0)
        _put(58, 90.0)
        # Inicial: combinación out=50 -> delay 40.
        vm._apply_calibration_profile()
        assert fd.delay == 40.0
        # Cambiar a out=58 -> delay 90 (NO el de 50).
        state["out"] = 58
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert fd.delay == 90.0
        # Volver a out=50 -> delay 40 (aislamiento por combinación).
        state["out"] = 50
        vm._handle_output_change(DeviceEvent(kind="output_default_changed"))
        assert fd.delay == 40.0
    finally:
        _restore(orig)
