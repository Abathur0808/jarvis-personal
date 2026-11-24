"""Contrato de selección universal: nunca elegir por marca en modo auto.

Estas pruebas no abren dispositivos reales ni requieren acceso al micrófono.
"""
from __future__ import annotations

from types import SimpleNamespace

from backend.voice.audio import AudioDevice
from backend.voice.device_manager import DeviceManager
from backend.voice.manager import VoiceManager


def _device(index, name, api="Windows WASAPI", input_channels=1):
    return AudioDevice(
        index=index, name=name, hostapi=0, hostapi_name=api,
        max_input_channels=input_channels, max_output_channels=0,
        default_samplerate=48000.0,
    )


def _manager(monkeypatch, devices, default):
    from backend.voice.audio import AudioManager
    monkeypatch.setattr(AudioManager, "list_devices", staticmethod(lambda: devices))
    monkeypatch.setattr(AudioManager, "default_input_device", staticmethod(lambda: default))
    return DeviceManager()


def test_auto_honors_windows_default_even_if_other_device_is_known_brand(monkeypatch):
    devices = [
        _device(77, "AVerMedia AM310"),
        _device(19, "Generic USB Microphone"),
    ]
    dm = _manager(monkeypatch, devices, 19)
    idx, mode, sid = dm.select_input("auto")
    assert (idx, mode, sid) == (19, "auto", devices[1].stable_id)
    assert dm.input_candidates()[0].index == 19


def test_auto_fallback_without_system_default_is_brand_agnostic(monkeypatch):
    devices = [
        _device(1, "Micrófono X", api="MME"),
        _device(83, "Unknown Headset Mic", api="Windows WASAPI"),
    ]
    dm = _manager(monkeypatch, devices, None)
    idx, mode, sid = dm.select_input("auto")
    assert (idx, mode, sid) == (83, "auto", devices[1].stable_id)


def test_manual_input_still_honored_when_valid(monkeypatch):
    devices = [
        _device(3, "Office Webcam"),
        _device(8, "USB Conference Mic"),
    ]
    dm = _manager(monkeypatch, devices, 3)
    assert dm.select_input("manual", devices[1].stable_id)[0] == 8


def test_missing_manual_input_falls_back_without_rewriting_saved_choice(monkeypatch):
    devices = [_device(1, "Default Laptop Microphone")]
    dm = _manager(monkeypatch, devices, 1)
    requested = "Windows WASAPI|USB Headset No Longer Connected"

    manager = VoiceManager.__new__(VoiceManager)
    manager.config = SimpleNamespace(
        input_device_mode="manual", input_device_id=requested,
        input_device=None, output_device=None, output_device_id=None,
    )
    manager._device_manager = dm
    configured = []
    manager._audio = SimpleNamespace(set_devices=lambda **kw: configured.append(kw))
    manager._resolve_input_device = lambda: dm.select_input(
        "manual", manual_stable_id=requested
    )
    manager._resolve_output_device = lambda: (None, "none", None)
    manager._persist_config = lambda: None

    result = manager._apply_devices()
    assert result["input"]["index"] == 1
    assert manager.config.input_device == 1
    assert manager.config.input_device_id == requested
    assert configured[-1]["input_device"] == 1


def test_auto_change_is_not_overridden_by_remembered_id(monkeypatch):
    devices = [_device(6, "Windows Default Microphone"), _device(8, "Old Microphone")]
    dm = _manager(monkeypatch, devices, 6)
    manager = VoiceManager.__new__(VoiceManager)
    manager.config = SimpleNamespace(
        mic_preference="auto", input_device_mode="auto",
        input_device_id=devices[1].stable_id,
    )
    manager._device_manager = dm
    assert manager._resolve_input_device()[0] == 6
