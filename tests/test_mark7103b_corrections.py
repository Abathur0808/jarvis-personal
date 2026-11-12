"""Tests para MARK 7.10.3-B — Correcciones y precheck real.

Cubre:
- select_output en DeviceManager
- Detección de clipping en AudioManager
- Precheck real (sin abrir hardware)
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.device_manager import DeviceManager, DeviceInfo
from backend.voice.audio import AudioManager
from backend.voice.precheck import AudioPrecheck, PrecheckResult, PrecheckReport


# ---------------------------------------------------------------------------
# Tests para select_output
# ---------------------------------------------------------------------------


class TestSelectOutput:
    """Tests para el nuevo método select_output."""

    def test_select_output_system(self):
        """select_output('system') devuelve el predeterminado de Windows."""
        dm = DeviceManager()
        # Mock de dispositivos de salida
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=0,
                    hostapi_name="WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                )
            ]
            mock_default.return_value = 1
            idx, mode, sid = dm.select_output("system")
            assert idx == 1
            assert mode == "system"
            assert sid == "WASAPI|Speaker (Realtek(R) Audio)"

    def test_select_output_auto(self):
        """select_output('auto') usa el predeterminado de Windows."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=0,
                    hostapi_name="WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                )
            ]
            mock_default.return_value = 1
            idx, mode, sid = dm.select_output("auto")
            assert idx == 1
            assert mode == "auto"
            assert sid == "WASAPI|Speaker (Realtek(R) Audio)"

    def test_select_output_manual(self):
        """select_output('manual') usa el stable_id proporcionado."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'resolve') as mock_resolve:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=0,
                    hostapi_name="WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                )
            ]
            mock_resolve.return_value = 1
            idx, mode, sid = dm.select_output(
                "manual", "WASAPI|Speaker (Realtek(R) Audio)"
            )
            assert idx == 1
            assert mode == "manual"
            assert sid == "WASAPI|Speaker (Realtek(R) Audio)"

    def test_select_output_no_devices(self):
        """select_output sin dispositivos devuelve None."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs:
            mock_outputs.return_value = []
            idx, mode, sid = dm.select_output("auto")
            assert idx is None
            assert mode == "none"
            assert sid is None


# ---------------------------------------------------------------------------
# Tests para detección de clipping
# ---------------------------------------------------------------------------


class TestClippingDetection:
    """Tests para la detección de clipping en AudioManager."""

    def test_clipping_detection_normal(self):
        """Audio normal no detecta clipping."""
        am = AudioManager(sample_rate=16000, block_size=512)
        # Simular callback con audio normal
        block = np.random.randn(512).astype(np.float32) * 0.1
        am._on_audio(block.reshape(-1, 1), 512, None, None)
        status = am.get_clipping_status()
        assert status["detected"] is False
        assert status["count"] == 0

    def test_clipping_detection_clipped(self):
        """Audio con clipping se detecta."""
        am = AudioManager(sample_rate=16000, block_size=512)
        # Establecer callback mock
        am._callback = MagicMock()
        # Simular callback con audio clipping
        block = np.array([0.0, 1.5, -1.5, 0.0] * 128, dtype=np.float32)
        am._on_audio(block.reshape(-1, 1), 512, None, None)
        status = am.get_clipping_status()
        assert status["detected"] is True
        assert status["count"] == 1
        assert status["peak"] > 1.0

    def test_clipping_detection_multiple(self):
        """Múltiples bloques con clipping se cuentan."""
        am = AudioManager(sample_rate=16000, block_size=512)
        # Establecer callback mock
        am._callback = MagicMock()
        # Simular múltiples callbacks con clipping
        for _ in range(3):
            block = np.array([0.0, 1.5, -1.5, 0.0] * 128, dtype=np.float32)
            am._on_audio(block.reshape(-1, 1), 512, None, None)
        status = am.get_clipping_status()
        assert status["detected"] is True
        assert status["count"] == 3

    def test_clipping_reset(self):
        """reset_clipping_status limpia el estado."""
        am = AudioManager(sample_rate=16000, block_size=512)
        # Establecer callback mock
        am._callback = MagicMock()
        # Simular clipping
        block = np.array([0.0, 1.5, -1.5, 0.0] * 128, dtype=np.float32)
        am._on_audio(block.reshape(-1, 1), 512, None, None)
        status = am.get_clipping_status()
        assert status["detected"] is True
        # Reset
        am.reset_clipping_status()
        status = am.get_clipping_status()
        assert status["detected"] is False
        assert status["count"] == 0
        assert status["peak"] == 0.0


# ---------------------------------------------------------------------------
# Tests para precheck real
# ---------------------------------------------------------------------------


class TestAudioPrecheck:
    """Tests para el precheck real."""

    def test_precheck_report_structure(self):
        """PrecheckReport tiene la estructura correcta."""
        report = PrecheckReport(timestamp=time.time())
        report.add(PrecheckResult(
            check="test",
            status="PASS",
            message="Test message",
            details={"key": "value"},
        ))
        report.finalize()
        assert report.overall_status == "READY"
        assert len(report.results) == 1
        assert report.results[0].check == "test"

    def test_precheck_report_fail(self):
        """PrecheckReport con FAIL da NOT_READY."""
        report = PrecheckReport(timestamp=time.time())
        report.add(PrecheckResult(
            check="test",
            status="FAIL",
            message="Test failed",
        ))
        report.finalize()
        assert report.overall_status == "NOT_READY"

    def test_precheck_report_warn(self):
        """PrecheckReport con WARN da READY_WITH_WARNINGS."""
        report = PrecheckReport(timestamp=time.time())
        report.add(PrecheckResult(
            check="test",
            status="WARN",
            message="Test warning",
        ))
        report.finalize()
        assert report.overall_status == "READY_WITH_WARNINGS"

    def test_precheck_to_dict(self):
        """PrecheckReport.to_dict() devuelve estructura correcta."""
        report = PrecheckReport(timestamp=time.time())
        report.add(PrecheckResult(
            check="test",
            status="PASS",
            message="Test message",
            details={"key": "value"},
        ))
        report.finalize()
        d = report.to_dict()
        assert "timestamp" in d
        assert "overall_status" in d
        assert "results" in d
        assert len(d["results"]) == 1
        assert d["results"][0]["check"] == "test"

    def test_precheck_device_enumeration(self):
        """Precheck verifica enumeración de dispositivos."""
        dm = DeviceManager()
        precheck = AudioPrecheck(device_manager=dm)
        # Mock de list_devices
        with patch.object(dm, 'list_devices') as mock_list:
            mock_list.return_value = [
                DeviceInfo(
                    index=0, stable_id="WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
                    name="Micrófono (AVerMedia AM310 USB Microphone)", hostapi=0,
                    hostapi_name="WASAPI", max_input_channels=1,
                    max_output_channels=0, default_samplerate=48000.0,
                ),
                DeviceInfo(
                    index=1, stable_id="WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=0,
                    hostapi_name="WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            report = precheck.run()
            # Verificar que hay resultados
            assert len(report.results) > 0
            # Verificar que device_enumeration pasó
            enum_result = next(r for r in report.results if r.check == "device_enumeration")
            assert enum_result.status == "PASS"

    def test_precheck_no_devices(self):
        """Precheck con sin dispositivos da FAIL."""
        dm = DeviceManager()
        precheck = AudioPrecheck(device_manager=dm)
        with patch.object(dm, 'list_devices') as mock_list:
            mock_list.return_value = []
            report = precheck.run()
            enum_result = next(r for r in report.results if r.check == "device_enumeration")
            assert enum_result.status == "FAIL"


# ---------------------------------------------------------------------------
# Tests para corrección de ClockMapper
# ---------------------------------------------------------------------------


class TestClockMapperConsistency:
    """Tests para verificar consistencia de ClockMapper."""

    def test_clock_mapper_default_params(self):
        """ClockMapper usa parámetros de producción por defecto."""
        from backend.voice.clock_sync import ClockMapper
        m = ClockMapper()
        stats = m.stats()
        assert stats["min_samples"] == 32
        assert stats["max_residual_s"] == 0.001

    def test_calibrate_uses_production_params(self):
        """calibrate_aec3.py usa parámetros de producción."""
        # Verificar que el script usa los mismos parámetros que producción
        # Esto es una verificación de código, no de ejecución
        import inspect
        import scripts.calibrate_aec3 as cal
        source = inspect.getsource(cal._run_measurement)
        assert "min_samples=32" in source
        assert "max_residual_s=0.001" in source
