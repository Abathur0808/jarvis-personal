"""Tests de calibration_store (MARK 7.5)."""

from __future__ import annotations

import json

import pytest

from backend.voice.calibration_store import (
    CalibrationProfile,
    CalibrationStore,
    combination_id,
    SCHEMA_VERSION,
)


def test_combination_id_deterministic():
    a = combination_id("m1", "o1", 16000, "WASAPI", "WASAPI")
    b = combination_id("m1", "o1", 16000, "WASAPI", "WASAPI")
    assert a == b
    assert len(a) == 16


def test_combination_id_differs_by_device():
    a = combination_id("m1", "o1", 16000)
    b = combination_id("m2", "o1", 16000)
    c = combination_id("m1", "o2", 16000)
    d = combination_id("m1", "o1", 48000)
    assert len({a, b, c, d}) == 4


def test_store_put_get(tmp_path):
    store = CalibrationStore(tmp_path / "cal.json")
    cid = combination_id("m", "o", 16000)
    p = CalibrationProfile(
        combination_id=cid, mic_stable_id="m", out_stable_id="o",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=42.5, confidence=0.9,
        total_observed_ms=42.5, aec3_alignment_delay_ms=42.5,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    )
    store.put(p)
    got = store.get(cid)
    assert got is not None
    assert got.aec3_delay_ms == 42.5
    assert got.confidence == 0.9


def test_store_persistence_across_instances(tmp_path):
    path = tmp_path / "cal.json"
    s1 = CalibrationStore(path)
    cid = combination_id("m", "o", 16000)
    s1.put(CalibrationProfile(
        combination_id=cid, mic_stable_id="m", out_stable_id="o",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=55.0, confidence=0.8,
        total_observed_ms=55.0, aec3_alignment_delay_ms=55.0,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    ))
    # Nueva instancia lee del disco.
    s2 = CalibrationStore(path)
    got = s2.get(cid)
    assert got is not None
    assert got.aec3_delay_ms == 55.0


def test_store_invalidated_not_returned(tmp_path):
    store = CalibrationStore(tmp_path / "cal.json")
    cid = combination_id("m", "o", 16000)
    store.put(CalibrationProfile(
        combination_id=cid, mic_stable_id="m", out_stable_id="o",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=40.0,
        total_observed_ms=40.0, aec3_alignment_delay_ms=40.0,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    ))
    store.invalidate(cid, "device replaced")
    assert store.get(cid) is None
    # get_any sí lo devuelve (inválido).
    assert store.get_any(cid) is not None
    assert store.get_any(cid).valid is False


def test_store_find_for_devices(tmp_path):
    store = CalibrationStore(tmp_path / "cal.json")
    store.put(CalibrationProfile(
        combination_id=combination_id("m1", "o1", 16000, "W", "W"),
        mic_stable_id="m1", out_stable_id="o1", sample_rate=16000,
        hostapi_in="W", hostapi_out="W", aec3_delay_ms=48.0,
        total_observed_ms=48.0, aec3_alignment_delay_ms=48.0,
        separation_reliable=True,
        timestamp_alignment_valid=True,
        callback_continuity_valid=True,
        schema_version=2,
    ))
    # Misma combinación -> encontrado.
    p = store.find_for_devices("m1", "o1", 16000, "W", "W")
    assert p is not None and p.aec3_delay_ms == 48.0
    # Combinación distinta -> no encontrado (no reutiliza).
    assert store.find_for_devices("m2", "o1", 16000, "W", "W") is None
    assert store.find_for_devices("m1", "o2", 16000, "W", "W") is None


def test_store_corrupt_file_starts_empty(tmp_path):
    path = tmp_path / "cal.json"
    path.write_text("{not json", encoding="utf-8")
    store = CalibrationStore(path)
    assert store.list_profiles() == []


def test_store_schema_version(tmp_path):
    path = tmp_path / "cal.json"
    store = CalibrationStore(path)
    store.put(CalibrationProfile(
        combination_id="x", mic_stable_id="m", out_stable_id="o",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=40.0,
    ))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == SCHEMA_VERSION


def test_store_remove(tmp_path):
    store = CalibrationStore(tmp_path / "cal.json")
    cid = "abc"
    store.put(CalibrationProfile(
        combination_id=cid, mic_stable_id="m", out_stable_id="o",
        sample_rate=16000, hostapi_in="W", hostapi_out="W",
        aec3_delay_ms=40.0,
    ))
    store.remove(cid)
    assert store.get(cid) is None
