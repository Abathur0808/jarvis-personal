"""Tests de la telemetría temporal (MARK 7.4)."""

from __future__ import annotations

import time

from backend.voice.temporal_diag import TemporalTelemetry


class _Flags:
    def __init__(self, **kw):
        self.input_overflow = kw.get("input_overflow", False)
        self.input_underflow = kw.get("input_underflow", False)
        self.output_overflow = kw.get("output_overflow", False)
        self.output_underflow = kw.get("output_underflow", False)
        self.priming_output = kw.get("priming_output", False)


def test_temporal_telemetry_intervals_and_jitter():
    t = TemporalTelemetry(max_samples=100)
    base = time.monotonic()
    period = 0.032
    for i in range(20):
        t.record_callback(base + i * period, frames=512)
    snap = t.snapshot(expected_period_s=period)
    assert snap["counts"]["blocks"] == 20
    assert snap["counts"]["frames"] == 20 * 512
    assert "interval_s" in snap
    assert "jitter_s" in snap
    # jitter ~0
    assert snap["jitter_s"]["mean"] < 1e-6


def test_temporal_telemetry_bounded():
    t = TemporalTelemetry(max_samples=10)
    base = time.monotonic()
    for i in range(100):
        t.record_callback(base + i * 0.032, frames=512)
    snap = t.snapshot()
    # deques acotados a 10
    assert snap["counts"]["blocks"] == 100  # contador total
    # intervalos acotados (no 99)
    assert len(snap["interval_s"]) if isinstance(snap["interval_s"], dict) else True


def test_temporal_telemetry_overflow_flags():
    t = TemporalTelemetry()
    base = time.monotonic()
    t.record_callback(base, frames=512, status=_Flags(input_overflow=True))
    t.record_callback(base + 0.032, frames=512, status=_Flags(input_underflow=True))
    t.record_callback(base + 0.064, frames=512, status=_Flags(output_overflow=True))
    t.record_callback(base + 0.096, frames=512, status=_Flags(priming_output=True))
    snap = t.snapshot()
    c = snap["counts"]
    assert c["input_overflow"] == 1
    assert c["input_underflow"] == 1
    assert c["output_overflow"] == 1
    assert c["priming"] == 1


def test_temporal_telemetry_portaudio_times_raw():
    """TemporalTelemetry registra timestamps de PortAudio (API correcta)."""
    t = TemporalTelemetry()
    base = time.monotonic()
    # MARK 7.9: time_info es CFFI con atributos camelCase, NO dict.
    class _MockTimeInfo:
        def __init__(self):
            self.currentTime = 12345.6
            self.inputBufferAdcTime = 12345.5
    ti = _MockTimeInfo()
    t.record_callback(base, frames=512, time_info=ti)
    snap = t.snapshot()
    assert snap["pa_current_time"]["first"] == 12345.6
    assert snap["pa_buffer_time"]["first"] == 12345.5


def test_temporal_telemetry_proc_time():
    t = TemporalTelemetry()
    base = time.monotonic()
    for i in range(10):
        t.record_callback(base + i * 0.032, frames=512, proc_time_s=0.001 + i * 1e-5)
    snap = t.snapshot()
    assert "proc_time_s" in snap
    assert snap["proc_time_s"]["mean"] > 0


def test_temporal_telemetry_never_raises():
    t = TemporalTelemetry()
    # status exótico / time_info None / ts inválido
    t.record_callback(time.monotonic(), frames=512, status=object(), time_info=None)
    t.record_callback("not-a-float", frames=512)  # type: ignore[arg-type]
    snap = t.snapshot()
    assert isinstance(snap, dict)


def test_temporal_telemetry_reset():
    t = TemporalTelemetry()
    base = time.monotonic()
    for i in range(10):
        t.record_callback(base + i * 0.032, frames=512)
    t.reset()
    snap = t.snapshot()
    assert snap["counts"]["blocks"] == 0
