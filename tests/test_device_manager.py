"""Tests de device_manager (MARK 7.5) — sin hardware real."""

from __future__ import annotations

import time

import pytest

from backend.voice.audio import AudioDevice
from backend.voice.device_manager import (
    DeviceEvent,
    DeviceManager,
    DeviceWatcher,
    classify_mic,
)


def _dev(index, name, hostapi="WASAPI", in_ch=0, out_ch=0, sr=48000.0):
    return AudioDevice(
        index=index, name=name, max_input_channels=in_ch,
        max_output_channels=out_ch, default_samplerate=sr,
        hostapi=0, hostapi_name=hostapi,
    )


# Dispositivos de prueba (simulan el hardware del usuario).
FAKE_DEVICES = [
    _dev(50, "Speaker (Realtek(R) Audio)", out_ch=2),
    _dev(58, "Altavoces (AVerMedia AM310 USB Microphone)", out_ch=2),
    _dev(63, "Micrófono (AVerMedia AM310 USB Microphone)", in_ch=1),
    _dev(67, "Varios micrófonos (2- Intel Smart Sound Technology)", in_ch=2),
    _dev(95, "Output (NVIDIA High Definition Audio)", out_ch=2),
]


@pytest.fixture
def dm(monkeypatch):
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: FAKE_DEVICES),
    )
    # default input = 63 (aver), default output = 50 (realtek)
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_input_device",
        staticmethod(lambda: 63),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_output_device",
        staticmethod(lambda: 50),
    )
    return DeviceManager()


# ---------------------------------------------------------------------------
# classify_mic
# ---------------------------------------------------------------------------


def test_classify_aver():
    assert classify_mic("Micrófono (AVerMedia AM310 USB Microphone)") == "aver"
    assert classify_mic("AVerMedia AM310") == "aver"


def test_classify_intel():
    assert classify_mic("Varios micrófonos (2- Intel Smart Sound Technology)") == "intel"
    assert classify_mic("Microphone (Realtek(R) Audio)") == "intel"


def test_classify_other():
    assert classify_mic("USB Microphone") == "other"
    assert classify_mic("") == "other"


# ---------------------------------------------------------------------------
# list_devices / input_devices / output_devices
# ---------------------------------------------------------------------------


def test_list_devices_classifies_mics(dm):
    devices = dm.list_devices()
    inputs = [d for d in devices if d.is_input]
    kinds = {d.kind for d in inputs}
    assert "aver" in kinds
    assert "intel" in kinds


def test_input_output_separation(dm):
    assert len(dm.input_devices()) == 2
    assert len(dm.output_devices()) == 3


# ---------------------------------------------------------------------------
# select_input
# ---------------------------------------------------------------------------


def test_select_auto_prefers_aver(dm):
    idx, mode, sid = dm.select_input("auto")
    assert idx == 63
    assert "AM310" in (sid or "")


def test_select_aver_explicit(dm):
    idx, mode, sid = dm.select_input("aver")
    assert idx == 63


def test_select_intel_explicit(dm):
    idx, mode, sid = dm.select_input("intel")
    assert idx == 67


def test_select_manual(dm):
    sid = "WASAPI|Varios micrófonos (2- Intel Smart Sound Technology)"
    idx, mode, _ = dm.select_input("manual", manual_stable_id=sid)
    assert idx == 67
    assert mode == "manual"


def test_select_manual_missing_falls_back(dm):
    idx, mode, _ = dm.select_input("manual", manual_stable_id="NOEXISTE|x")
    # fallback a auto -> aver
    assert idx == 63


def test_select_system(dm):
    idx, mode, _ = dm.select_input("system")
    assert idx == 63  # default input
    assert mode == "system"


def test_select_aver_disconnected_falls_back_to_intel(monkeypatch):
    # Solo Intel disponible.
    devs = [d for d in FAKE_DEVICES if "AM310" not in d.name or d.max_input_channels == 0]
    devs = [d for d in FAKE_DEVICES if not (d.max_input_channels > 0 and "AM310" in d.name)]
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: devs),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_input_device",
        staticmethod(lambda: 67),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_output_device",
        staticmethod(lambda: 50),
    )
    dm2 = DeviceManager()
    idx, mode, _ = dm2.select_input("aver")
    # aver no está -> fallback auto -> intel
    assert idx == 67


def test_select_no_devices(monkeypatch):
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: []),
    )
    dm2 = DeviceManager()
    idx, mode, _ = dm2.select_input("auto")
    assert idx is None
    assert mode == "none"


# ---------------------------------------------------------------------------
# resolve / default stable ids
# ---------------------------------------------------------------------------


def test_resolve_stable_id(dm):
    sid = "WASAPI|Micrófono (AVerMedia AM310 USB Microphone)"
    assert dm.resolve(sid) == 63
    assert dm.resolve("NOEXISTE|x") is None


def test_default_output_stable_id(dm):
    sid = dm.default_output_stable_id()
    assert sid is not None
    assert "Realtek" in sid


# ---------------------------------------------------------------------------
# DeviceWatcher (polling, sin hardware)
# ---------------------------------------------------------------------------


def test_watcher_emits_output_change(monkeypatch):
    # Simular cambio de default output entre polls.
    state = {"out": 50}
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: FAKE_DEVICES),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_input_device",
        staticmethod(lambda: 63),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_output_device",
        staticmethod(lambda: state["out"]),
    )
    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    events = []
    watcher.add_listener(events.append)
    watcher.start()
    try:
        time.sleep(0.12)
        # Cambiar default output a audífonos (índice 58).
        state["out"] = 58
        time.sleep(0.2)
    finally:
        watcher.stop()
    kinds = [e.kind for e in events]
    assert "output_default_changed" in kinds
    ev = next(e for e in events if e.kind == "output_default_changed")
    assert ev.index == 58


def test_watcher_native_flag_false_without_pycaw(monkeypatch):
    # Forzar fallo de pycaw para verificar fallback a sondeo.
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name in ("pycaw", "pycaw.pycaw", "pycaw.callbacks", "comtypes"):
            raise ImportError("no pycaw")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: FAKE_DEVICES),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_input_device",
        staticmethod(lambda: 63),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_output_device",
        staticmethod(lambda: 50),
    )
    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    watcher.start()
    try:
        time.sleep(0.1)
        assert watcher.native_active is False
    finally:
        watcher.stop()


# ---------------------------------------------------------------------------
# MARK 7.7 Fase B — ciclo COM y dedup de eventos de lista
# ---------------------------------------------------------------------------


def _mock_comtypes_pycaw(monkeypatch, *, com_init_ok=True, pycaw_ok=True):
    """Mockea comtypes/pycaw registrando CoInitialize/CoUninitialize."""
    import sys
    import types

    calls = []

    class _FakeComtypes:
        @staticmethod
        def CoInitialize():
            calls.append("init")
            if not com_init_ok:
                raise RuntimeError("CoInitialize failed")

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
            if not pycaw_ok:
                raise RuntimeError("pycaw enumerator failed")
            return _FakeEnum()

    class _FakeMMClient:
        def __init__(self):
            pass

    fake_pycaw = types.ModuleType("pycaw")
    fake_pycaw_py = types.ModuleType("pycaw.pycaw")
    fake_pycaw_py.AudioUtilities = _FakeAudioUtilities
    fake_callbacks = types.ModuleType("pycaw.callbacks")
    fake_callbacks.MMNotificationClient = _FakeMMClient
    monkeypatch.setitem(sys.modules, "comtypes", _FakeComtypes)
    monkeypatch.setitem(sys.modules, "pycaw", fake_pycaw)
    monkeypatch.setitem(sys.modules, "pycaw.pycaw", fake_pycaw_py)
    monkeypatch.setitem(sys.modules, "pycaw.callbacks", fake_callbacks)
    return calls


def test_com_uninitialize_on_pycaw_failure(monkeypatch):
    """CoInitialize OK + fallo pycaw -> CoUninitialize balanceado (sin fuga)."""
    calls = _mock_comtypes_pycaw(monkeypatch, com_init_ok=True, pycaw_ok=False)
    watcher = DeviceWatcher(DeviceManager(), poll_interval_s=0.05)
    watcher._try_start_native()
    assert watcher.native_active is False
    assert watcher._com_initialized is False
    assert "init" in calls
    assert "uninit" in calls  # fuga COM corregida


def test_com_no_uninitialize_when_init_fails(monkeypatch):
    """CoInitialize falla -> no se llama CoUninitialize."""
    calls = _mock_comtypes_pycaw(monkeypatch, com_init_ok=False, pycaw_ok=True)
    watcher = DeviceWatcher(DeviceManager(), poll_interval_s=0.05)
    watcher._try_start_native()
    assert watcher.native_active is False
    assert watcher._com_initialized is False
    assert "init" in calls
    assert "uninit" not in calls


def test_com_lifecycle_success_balanced(monkeypatch):
    """Inicio nativo OK + stop -> CoInitialize/CoUninitialize balanceados."""
    calls = _mock_comtypes_pycaw(monkeypatch, com_init_ok=True, pycaw_ok=True)
    watcher = DeviceWatcher(DeviceManager(), poll_interval_s=0.05)
    watcher._try_start_native()
    assert watcher.native_active is True
    watcher._try_stop_native()
    assert watcher.native_active is False
    assert calls.count("init") == 1
    assert calls.count("uninit") == 1


def _drain_events(watcher):
    """Procesa la cola de eventos del watcher de forma determinista."""
    import queue as _queue

    while True:
        try:
            ev = watcher._event_queue.get_nowait()
        except _queue.Empty:
            break
        watcher._emit_to_listeners(ev)


def _setup_list_watcher(monkeypatch, devices):
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.list_devices",
        staticmethod(lambda: devices),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_input_device",
        staticmethod(lambda: 63),
    )
    monkeypatch.setattr(
        "backend.voice.audio.AudioManager.default_output_device",
        staticmethod(lambda: 50),
    )
    dm = DeviceManager()
    watcher = DeviceWatcher(dm, poll_interval_s=0.05)
    events = []
    watcher.add_listener(events.append)
    watcher._init_state()
    return watcher, events


def test_native_and_poll_device_added_dedup(monkeypatch):
    """Alta de dispositivo detectada por nativo Y sondeo -> un solo evento."""
    devices = list(FAKE_DEVICES)
    watcher, events = _setup_list_watcher(monkeypatch, devices)
    new_dev = _dev(200, "Mic Extra", in_ch=1)
    devices.append(new_dev)
    # Nativo notifica y el sondeo detecta el mismo alta.
    watcher._on_native_list_change("added", "dev_id_200")
    watcher._poll_once()
    _drain_events(watcher)
    added = [e for e in events if e.kind == "device_added"]
    assert len(added) == 1
    assert added[0].stable_id == new_dev.stable_id


def test_successive_list_changes_both_emitted(monkeypatch):
    """Dos altas sucesivas legítimas -> dos eventos (no se pierde ninguna)."""
    devices = list(FAKE_DEVICES)
    watcher, events = _setup_list_watcher(monkeypatch, devices)
    d1 = _dev(200, "Mic A", in_ch=1)
    devices.append(d1)
    watcher._on_native_list_change("added", "dev_id_200")
    d2 = _dev(201, "Mic B", in_ch=1)
    devices.append(d2)
    watcher._poll_once()
    _drain_events(watcher)
    added = [e for e in events if e.kind == "device_added"]
    sids = {e.stable_id for e in added}
    assert d1.stable_id in sids
    assert d2.stable_id in sids
    assert len(added) == 2


def test_native_and_poll_device_removed_dedup(monkeypatch):
    """Baja de dispositivo detectada por nativo Y sondeo -> un solo evento."""
    devices = list(FAKE_DEVICES)
    watcher, events = _setup_list_watcher(monkeypatch, devices)
    removed = devices.pop()  # quitar el último
    watcher._on_native_list_change("removed", "dev_id_x")
    watcher._poll_once()
    _drain_events(watcher)
    removed_ev = [e for e in events if e.kind == "device_removed"]
    assert len(removed_ev) == 1
    assert removed_ev[0].stable_id == removed.stable_id
