"""Tests: selección de dispositivos de audio (entrada/salida)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import Settings, BrainConfig


@pytest.fixture()
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, port=0, brain=BrainConfig(provider="echo"))
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def test_devices_enumeration(client):
    r = client.get("/voice/devices")
    assert r.status_code == 200
    body = r.json()
    assert "inputs" in body and "outputs" in body
    for d in body["outputs"]:
        assert d["stable_id"]
        assert d["max_output_channels"] > 0
        assert d["default_samplerate"] > 0


def test_config_exposes_device_fields(client):
    r = client.get("/voice/config")
    assert r.status_code == 200
    cfg = r.json()
    for k in ("input_device_mode", "output_device_mode", "input_device_id", "output_device_id"):
        assert k in cfg


def test_select_output_device_manual(client):
    devs = client.get("/voice/devices").json()["outputs"]
    if not devs:
        pytest.skip("sin salidas de audio")
    target = devs[0]["stable_id"]
    r = client.post("/voice/config", json={"output_device": target})
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["output_device_mode"] == "manual"
    assert cfg["output_device_id"] == target
    assert cfg["output_device"] == devs[0]["index"]


def test_select_output_device_auto(client):
    r = client.post("/voice/config", json={"output_device": "auto"})
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["output_device_mode"] == "auto"


def test_invalid_device_rejected(client):
    r = client.post("/voice/config", json={"output_device": "hostapi|no-existe-123"})
    assert r.status_code == 400


def test_stable_id_resolution_roundtrip():
    from backend.voice.audio import AudioManager
    devices = AudioManager.list_devices()
    if not devices:
        pytest.skip("sin dispositivos")
    d = devices[0]
    assert AudioManager.resolve_device(d.stable_id) == d.index
    assert AudioManager.resolve_device("inexistente|xyz") is None
