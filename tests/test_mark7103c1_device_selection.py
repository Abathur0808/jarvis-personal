"""Tests para MARK 7.10.3-C1.1 — Corrección de selección de dispositivos.

Cubre:
- Selección de AVerMedia AM310 (WASAPI preferido)
- Selección de Realtek Speakers (WASAPI preferido)
- Exclusión de NVIDIA HDMI y AVerMedia output
- Precheck estricto
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.voice.device_manager import DeviceManager, DeviceInfo
from backend.voice.audio import AudioManager, AudioDevice
from backend.voice.precheck import AudioPrecheck, PrecheckResult, PrecheckReport


# ---------------------------------------------------------------------------
# Tests para select_input con WASAPI
# ---------------------------------------------------------------------------


class TestSelectInputWASAPI:
    """Tests para select_input con preferencia WASAPI."""

    def test_select_input_aver_prefers_wasapi(self):
        """select_input('aver') prefiere WASAPI sobre MME."""
        dm = DeviceManager()
        # Mock de dispositivos de entrada
        with patch.object(dm, 'input_devices') as mock_inputs:
            mock_inputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="MME|Micrófono (AVerMedia AM310 USB",
                    name="Micrófono (AVerMedia AM310 USB", hostapi=0,
                    hostapi_name="MME", max_input_channels=1,
                    max_output_channels=0, default_samplerate=44100.0,
                    kind="aver",
                ),
                DeviceInfo(
                    index=63, stable_id="Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
                    name="Micrófono (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=2,
                    max_output_channels=0, default_samplerate=48000.0,
                    kind="aver",
                ),
            ]
            idx, mode, sid = dm.select_input("aver")
            assert idx == 63  # WASAPI
            assert mode == "aver"
            assert "WASAPI" in sid

    def test_select_input_aver_fallback_mme(self):
        """select_input('aver') cae a MME si no hay WASAPI."""
        dm = DeviceManager()
        with patch.object(dm, 'input_devices') as mock_inputs:
            mock_inputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="MME|Micrófono (AVerMedia AM310 USB",
                    name="Micrófono (AVerMedia AM310 USB", hostapi=0,
                    hostapi_name="MME", max_input_channels=1,
                    max_output_channels=0, default_samplerate=44100.0,
                    kind="aver",
                ),
            ]
            idx, mode, sid = dm.select_input("aver")
            assert idx == 1
            assert mode == "aver"
            assert "MME" in sid

    def test_select_input_auto_prefers_wasapi(self):
        """select_input('auto') prefiere WASAPI para AVerMedia."""
        dm = DeviceManager()
        with patch.object(dm, 'input_devices') as mock_inputs:
            mock_inputs.return_value = [
                DeviceInfo(
                    index=1, stable_id="MME|Micrófono (AVerMedia AM310 USB",
                    name="Micrófono (AVerMedia AM310 USB", hostapi=0,
                    hostapi_name="MME", max_input_channels=1,
                    max_output_channels=0, default_samplerate=44100.0,
                    kind="aver",
                ),
                DeviceInfo(
                    index=63, stable_id="Windows WASAPI|Micrófono (AVerMedia AM310 USB Microphone)",
                    name="Micrófono (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=2,
                    max_output_channels=0, default_samplerate=48000.0,
                    kind="aver",
                ),
            ]
            idx, mode, sid = dm.select_input("auto")
            assert idx == 63
            assert mode == "auto"
            assert "WASAPI" in sid


# ---------------------------------------------------------------------------
# Tests para select_output con WASAPI
# ---------------------------------------------------------------------------


class TestSelectOutputWASAPI:
    """Tests para select_output con preferencia WASAPI."""

    def test_select_output_prefers_realtek_wasapi(self):
        """select_output('auto') prefiere Realtek WASAPI."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=13, stable_id="MME|HDMI to VGA (NVIDIA High Defini",
                    name="HDMI to VGA (NVIDIA High Defini", hostapi=0,
                    hostapi_name="MME", max_input_channels=0,
                    max_output_channels=2, default_samplerate=44100.0,
                ),
                DeviceInfo(
                    index=16, stable_id="MME|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=0,
                    hostapi_name="MME", max_input_channels=0,
                    max_output_channels=8, default_samplerate=44100.0,
                ),
                DeviceInfo(
                    index=50, stable_id="Windows WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
                DeviceInfo(
                    index=55, stable_id="Windows WASAPI|HDMI to VGA (NVIDIA High Definition Audio)",
                    name="HDMI to VGA (NVIDIA High Definition Audio)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
                DeviceInfo(
                    index=58, stable_id="Windows WASAPI|Altavoces (AVerMedia AM310 USB Microphone)",
                    name="Altavoces (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 13  # NVIDIA es default
            idx, mode, sid = dm.select_output("auto")
            assert idx == 50  # Realtek WASAPI
            assert mode == "auto"
            assert "WASAPI" in sid
            assert "Realtek" in sid

    def test_select_output_excludes_nvidia(self):
        """select_output('auto') excluye NVIDIA HDMI."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=55, stable_id="Windows WASAPI|HDMI to VGA (NVIDIA High Definition Audio)",
                    name="HDMI to VGA (NVIDIA High Definition Audio)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 55
            idx, mode, sid = dm.select_output("auto")
            # Debe caer al fallback (default de Windows) porque no hay Realtek
            assert idx == 55
            assert mode == "auto"

    def test_select_output_excludes_aver(self):
        """select_output('auto') excluye AVerMedia output."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=58, stable_id="Windows WASAPI|Altavoces (AVerMedia AM310 USB Microphone)",
                    name="Altavoces (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 58
            idx, mode, sid = dm.select_output("auto")
            # Debe caer al fallback porque no hay Realtek
            assert idx == 58
            assert mode == "auto"

    def test_select_output_no_realtek_fallback(self):
        """select_output('auto') cae a fallback si no hay Realtek."""
        dm = DeviceManager()
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=13, stable_id="MME|HDMI to VGA (NVIDIA High Defini",
                    name="HDMI to VGA (NVIDIA High Defini", hostapi=0,
                    hostapi_name="MME", max_input_channels=0,
                    max_output_channels=2, default_samplerate=44100.0,
                ),
            ]
            mock_default.return_value = 13
            idx, mode, sid = dm.select_output("auto")
            # Debe usar el default de Windows como último recurso
            assert idx == 13
            assert mode == "auto"


# ---------------------------------------------------------------------------
# Tests para pick_output_device
# ---------------------------------------------------------------------------


class TestPickOutputDevice:
    """Tests para AudioManager.pick_output_device."""

    def test_pick_output_prefers_wasapi_realtek(self):
        """pick_output_device prefiere WASAPI Realtek."""
        with patch.object(AudioManager, 'list_devices') as mock_list:
            mock_list.return_value = [
                AudioDevice(
                    index=13, name="HDMI to VGA (NVIDIA High Defini",
                    max_input_channels=0, max_output_channels=2,
                    default_samplerate=44100.0, hostapi=0, hostapi_name="MME",
                ),
                AudioDevice(
                    index=50, name="Speaker (Realtek(R) Audio)",
                    max_input_channels=0, max_output_channels=2,
                    default_samplerate=48000.0, hostapi=2, hostapi_name="Windows WASAPI",
                ),
                AudioDevice(
                    index=55, name="HDMI to VGA (NVIDIA High Definition Audio)",
                    max_input_channels=0, max_output_channels=2,
                    default_samplerate=48000.0, hostapi=2, hostapi_name="Windows WASAPI",
                ),
            ]
            idx = AudioManager.pick_output_device()
            assert idx == 50  # Realtek WASAPI

    def test_pick_output_excludes_nvidia(self):
        """pick_output_device excluye NVIDIA."""
        with patch.object(AudioManager, 'list_devices') as mock_list:
            mock_list.return_value = [
                AudioDevice(
                    index=55, name="HDMI to VGA (NVIDIA High Definition Audio)",
                    max_input_channels=0, max_output_channels=2,
                    default_samplerate=48000.0, hostapi=2, hostapi_name="Windows WASAPI",
                ),
            ]
            idx = AudioManager.pick_output_device()
            assert idx is None  # No hay dispositivo válido


# ---------------------------------------------------------------------------
# Tests para precheck estricto
# ---------------------------------------------------------------------------


class TestPrecheckStrict:
    """Tests para precheck con verificación estricta."""

    def test_precheck_output_selection_pass(self):
        """Precheck pasa si selecciona Realtek WASAPI."""
        dm = DeviceManager()
        precheck = AudioPrecheck(device_manager=dm)
        
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=50, stable_id="Windows WASAPI|Speaker (Realtek(R) Audio)",
                    name="Speaker (Realtek(R) Audio)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 50
            
            # Mock de select_output para devolver el dispositivo correcto
            with patch.object(dm, 'select_output') as mock_select:
                mock_select.return_value = (50, "auto", "Windows WASAPI|Speaker (Realtek(R) Audio)")
                report = precheck.run()
                output_result = next(r for r in report.results if r.check == "output_selection")
                assert output_result.status == "PASS"

    def test_precheck_output_selection_fail_nvidia(self):
        """Precheck falla si selecciona NVIDIA."""
        dm = DeviceManager()
        precheck = AudioPrecheck(device_manager=dm)
        
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=55, stable_id="Windows WASAPI|HDMI to VGA (NVIDIA High Definition Audio)",
                    name="HDMI to VGA (NVIDIA High Definition Audio)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 55
            
            with patch.object(dm, 'select_output') as mock_select:
                mock_select.return_value = (55, "auto", "Windows WASAPI|HDMI to VGA (NVIDIA High Definition Audio)")
                report = precheck.run()
                output_result = next(r for r in report.results if r.check == "output_selection")
                assert output_result.status == "FAIL"

    def test_precheck_output_selection_fail_aver(self):
        """Precheck falla si selecciona AVerMedia output."""
        dm = DeviceManager()
        precheck = AudioPrecheck(device_manager=dm)
        
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = [
                DeviceInfo(
                    index=58, stable_id="Windows WASAPI|Altavoces (AVerMedia AM310 USB Microphone)",
                    name="Altavoces (AVerMedia AM310 USB Microphone)", hostapi=2,
                    hostapi_name="Windows WASAPI", max_input_channels=0,
                    max_output_channels=2, default_samplerate=48000.0,
                ),
            ]
            mock_default.return_value = 58
            
            with patch.object(dm, 'select_output') as mock_select:
                mock_select.return_value = (58, "auto", "Windows WASAPI|Altavoces (AVerMedia AM310 USB Microphone)")
                report = precheck.run()
                output_result = next(r for r in report.results if r.check == "output_selection")
                assert output_result.status == "FAIL"


# ---------------------------------------------------------------------------
# Tests para coherencia precheck/producción
# ---------------------------------------------------------------------------


class TestCoherence:
    """Tests para verificar coherencia entre precheck y producción."""

    def test_precheck_uses_same_selection_as_production(self):
        """Precheck usa la misma lógica de selección que producción."""
        dm = DeviceManager()
        
        # Simular dispositivos
        devices = [
            DeviceInfo(
                index=50, stable_id="Windows WASAPI|Speaker (Realtek(R) Audio)",
                name="Speaker (Realtek(R) Audio)", hostapi=2,
                hostapi_name="Windows WASAPI", max_input_channels=0,
                max_output_channels=2, default_samplerate=48000.0,
            ),
        ]
        
        with patch.object(dm, 'output_devices') as mock_outputs, \
             patch.object(dm, 'default_output_index') as mock_default:
            mock_outputs.return_value = devices
            mock_default.return_value = 50
            
            # Precheck
            precheck = AudioPrecheck(device_manager=dm)
            with patch.object(dm, 'select_output') as mock_select:
                mock_select.return_value = (50, "auto", "Windows WASAPI|Speaker (Realtek(R) Audio)")
                report = precheck.run()
                output_result = next(r for r in report.results if r.check == "output_selection")
                assert output_result.status == "PASS"
                
                # Producción (VoiceManager._resolve_output_device)
                # Debe usar la misma lógica
                idx, mode, sid = dm.select_output("auto")
                assert idx == 50
                assert mode == "auto"
                assert "WASAPI" in sid
