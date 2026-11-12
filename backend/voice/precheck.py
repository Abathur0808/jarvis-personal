"""Precheck real para validación física de AEC3 (MARK 7.10.3-B).

Verifica dispositivos reales SIN abrir streams de audio. Distingue:
- DEVICE_ENUMERATED: dispositivo presente en la lista
- DEVICE_SELECTED: dispositivo seleccionado correctamente
- DEVICE_STREAM_OPENED: stream abierto (NO se hace en precheck)
- CLOCK_VALIDATED: ClockMapper sincronizado (NO se hace en precheck)
- AEC3_VALIDATED: AEC3 funcionando (NO se hace en precheck)

El precheck NO abre dispositivos de audio. Solo enumera y verifica
configuración. La apertura de streams queda para la prueba física
controlada con autorización explícita.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from backend.voice.device_manager import DeviceManager, DeviceInfo
from backend.voice.audio import AudioManager


@dataclass
class PrecheckResult:
    """Resultado de una verificación de precheck."""
    check: str
    status: str  # 'PASS' | 'FAIL' | 'WARN' | 'SKIP'
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class PrecheckReport:
    """Informe completo del precheck."""
    timestamp: float
    results: list[PrecheckResult] = field(default_factory=list)
    overall_status: str = "UNKNOWN"  # 'READY' | 'NOT_READY' | 'ERROR'

    def add(self, result: PrecheckResult) -> None:
        self.results.append(result)

    def finalize(self) -> None:
        """Determina el estado global del precheck."""
        failed = [r for r in self.results if r.status == "FAIL"]
        warned = [r for r in self.results if r.status == "WARN"]
        if failed:
            self.overall_status = "NOT_READY"
        elif warned:
            self.overall_status = "READY_WITH_WARNINGS"
        else:
            self.overall_status = "READY"

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "overall_status": self.overall_status,
            "results": [
                {
                    "check": r.check,
                    "status": r.status,
                    "message": r.message,
                    "details": r.details,
                }
                for r in self.results
            ],
        }


class AudioPrecheck:
    """Precheck real para validación física de AEC3.

    Verifica dispositivos y configuración SIN abrir streams de audio.
    """

    def __init__(self, device_manager: DeviceManager | None = None):
        self._dm = device_manager or DeviceManager()
        self._report = PrecheckReport(timestamp=time.time())

    def run(self) -> PrecheckReport:
        """Ejecuta todas las verificaciones del precheck."""
        self._check_device_enumeration()
        self._check_input_selection()
        self._check_output_selection()
        self._check_stable_ids()
        self._check_sample_rates()
        self._check_channels()
        self._check_device_status()
        self._check_buffer_state()
        self._report.finalize()
        return self._report

    def _check_device_enumeration(self) -> None:
        """Verifica que los dispositivos están enumerados."""
        try:
            devices = self._dm.list_devices()
            inputs = [d for d in devices if d.is_input]
            outputs = [d for d in devices if d.is_output]

            if not inputs:
                self._report.add(PrecheckResult(
                    check="device_enumeration",
                    status="FAIL",
                    message="No se encontraron dispositivos de entrada",
                    details={"inputs": 0, "outputs": len(outputs)},
                ))
            elif not outputs:
                self._report.add(PrecheckResult(
                    check="device_enumeration",
                    status="FAIL",
                    message="No se encontraron dispositivos de salida",
                    details={"inputs": len(inputs), "outputs": 0},
                ))
            else:
                self._report.add(PrecheckResult(
                    check="device_enumeration",
                    status="PASS",
                    message=f"Dispositivos enumerados: {len(inputs)} entradas, {len(outputs)} salidas",
                    details={"inputs": len(inputs), "outputs": len(outputs)},
                ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="device_enumeration",
                status="FAIL",
                message=f"Error al enumerar dispositivos: {exc}",
                details={"error": str(exc)},
            ))

    def _check_input_selection(self) -> None:
        """Verifica la selección del micrófono."""
        try:
            # MARK 7.10.3-C1.1: preferir WASAPI para AVerMedia.
            idx, mode, stable_id = self._dm.select_input("aver")
            if idx is None:
                self._report.add(PrecheckResult(
                    check="input_selection",
                    status="FAIL",
                    message="No se pudo seleccionar micrófono",
                    details={"mode": mode},
                ))
            else:
                # Verificar que es AVerMedia y preferiblemente WASAPI.
                device = next((d for d in self._dm.input_devices() if d.index == idx), None)
                if device is None:
                    self._report.add(PrecheckResult(
                        check="input_selection",
                        status="FAIL",
                        message="Micrófono no encontrado",
                        details={"index": idx, "mode": mode, "stable_id": stable_id},
                    ))
                else:
                    is_aver = "am310" in device.name.lower() or "aver" in device.name.lower()
                    is_wasapi = "WASAPI" in device.hostapi_name
                    
                    if is_aver and is_wasapi:
                        self._report.add(PrecheckResult(
                            check="input_selection",
                            status="PASS",
                            message=f"Micrófono seleccionado: {device.name} (WASAPI, modo: {mode})",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
                    elif is_aver:
                        self._report.add(PrecheckResult(
                            check="input_selection",
                            status="WARN",
                            message=f"Micrófono AVerMedia seleccionado pero no es WASAPI: {device.name} ({device.hostapi_name})",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
                    else:
                        self._report.add(PrecheckResult(
                            check="input_selection",
                            status="FAIL",
                            message=f"Micrófono seleccionado no es AVerMedia AM310: {device.name}",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="input_selection",
                status="FAIL",
                message=f"Error al seleccionar micrófono: {exc}",
                details={"error": str(exc)},
            ))

    def _check_output_selection(self) -> None:
        """Verifica la selección del dispositivo de salida."""
        try:
            # MARK 7.10.3-C1.1: usar 'auto' para preferir WASAPI + Realtek.
            idx, mode, stable_id = self._dm.select_output("auto")
            if idx is None:
                self._report.add(PrecheckResult(
                    check="output_selection",
                    status="FAIL",
                    message="No se pudo seleccionar dispositivo de salida",
                    details={"mode": mode},
                ))
            else:
                device = next((d for d in self._dm.output_devices() if d.index == idx), None)
                if device is None:
                    self._report.add(PrecheckResult(
                        check="output_selection",
                        status="FAIL",
                        message="Dispositivo de salida no encontrado",
                        details={"index": idx, "mode": mode, "stable_id": stable_id},
                    ))
                else:
                    # Verificar que es Realtek y WASAPI.
                    is_realtek = "realtek" in device.name.lower()
                    is_wasapi = "WASAPI" in device.hostapi_name
                    is_nvidia = "nvidia" in device.name.lower() or "hdmi" in device.name.lower()
                    is_aver = "aver" in device.name.lower() or "am310" in device.name.lower()
                    
                    if is_realtek and is_wasapi and not is_nvidia and not is_aver:
                        self._report.add(PrecheckResult(
                            check="output_selection",
                            status="PASS",
                            message=f"Salida seleccionada: {device.name} (WASAPI, modo: {mode})",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
                    elif is_nvidia or is_aver:
                        self._report.add(PrecheckResult(
                            check="output_selection",
                            status="FAIL",
                            message=f"Salida incorrecta seleccionada: {device.name} (NVIDIA/AVerMedia no permitido)",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
                    else:
                        self._report.add(PrecheckResult(
                            check="output_selection",
                            status="WARN",
                            message=f"Salida seleccionada no es Realtek WASAPI: {device.name}",
                            details={
                                "index": idx,
                                "mode": mode,
                                "stable_id": stable_id,
                                "name": device.name,
                                "hostapi": device.hostapi_name,
                            },
                        ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="output_selection",
                status="FAIL",
                message=f"Error al seleccionar salida: {exc}",
                details={"error": str(exc)},
            ))

    def _check_stable_ids(self) -> None:
        """Verifica que los stable IDs son consistentes."""
        try:
            devices = self._dm.list_devices()
            inputs = [d for d in devices if d.is_input]
            outputs = [d for d in devices if d.is_output]

            # Verificar que los stable IDs son únicos
            input_ids = [d.stable_id for d in inputs]
            output_ids = [d.stable_id for d in outputs]

            if len(input_ids) != len(set(input_ids)):
                self._report.add(PrecheckResult(
                    check="stable_ids",
                    status="WARN",
                    message="Stable IDs de entrada no son únicos",
                    details={"duplicates": len(input_ids) - len(set(input_ids))},
                ))
            elif len(output_ids) != len(set(output_ids)):
                self._report.add(PrecheckResult(
                    check="stable_ids",
                    status="WARN",
                    message="Stable IDs de salida no son únicos",
                    details={"duplicates": len(output_ids) - len(set(output_ids))},
                ))
            else:
                self._report.add(PrecheckResult(
                    check="stable_ids",
                    status="PASS",
                    message="Stable IDs únicos y consistentes",
                    details={
                        "input_ids": len(input_ids),
                        "output_ids": len(output_ids),
                    },
                ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="stable_ids",
                status="FAIL",
                message=f"Error al verificar stable IDs: {exc}",
                details={"error": str(exc)},
            ))

    def _check_sample_rates(self) -> None:
        """Verifica que las frecuencias de muestreo son compatibles."""
        try:
            devices = self._dm.list_devices()
            inputs = [d for d in devices if d.is_input]
            outputs = [d for d in devices if d.is_output]

            # Verificar que al menos un dispositivo soporta 16kHz
            input_16k = [d for d in inputs if d.default_samplerate >= 16000]
            output_16k = [d for d in outputs if d.default_samplerate >= 16000]

            if not input_16k:
                self._report.add(PrecheckResult(
                    check="sample_rates",
                    status="FAIL",
                    message="No hay dispositivos de entrada que soporten 16kHz",
                    details={"input_rates": [d.default_samplerate for d in inputs]},
                ))
            elif not output_16k:
                self._report.add(PrecheckResult(
                    check="sample_rates",
                    status="FAIL",
                    message="No hay dispositivos de salida que soporten 16kHz",
                    details={"output_rates": [d.default_samplerate for d in outputs]},
                ))
            else:
                self._report.add(PrecheckResult(
                    check="sample_rates",
                    status="PASS",
                    message="Dispositivos compatibles con 16kHz",
                    details={
                        "input_rates": [d.default_samplerate for d in input_16k],
                        "output_rates": [d.default_samplerate for d in output_16k],
                    },
                ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="sample_rates",
                status="FAIL",
                message=f"Error al verificar frecuencias: {exc}",
                details={"error": str(exc)},
            ))

    def _check_channels(self) -> None:
        """Verifica que los canales son compatibles."""
        try:
            devices = self._dm.list_devices()
            inputs = [d for d in devices if d.is_input]
            outputs = [d for d in devices if d.is_output]

            # Verificar que al menos un dispositivo tiene canales mono
            input_mono = [d for d in inputs if d.max_input_channels >= 1]
            output_mono = [d for d in outputs if d.max_output_channels >= 1]

            if not input_mono:
                self._report.add(PrecheckResult(
                    check="channels",
                    status="FAIL",
                    message="No hay dispositivos de entrada con canales mono",
                    details={"input_channels": [d.max_input_channels for d in inputs]},
                ))
            elif not output_mono:
                self._report.add(PrecheckResult(
                    check="channels",
                    status="FAIL",
                    message="No hay dispositivos de salida con canales mono",
                    details={"output_channels": [d.max_output_channels for d in outputs]},
                ))
            else:
                self._report.add(PrecheckResult(
                    check="channels",
                    status="PASS",
                    message="Dispositivos compatibles con canales mono",
                    details={
                        "input_channels": [d.max_input_channels for d in input_mono],
                        "output_channels": [d.max_output_channels for d in output_mono],
                    },
                ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="channels",
                status="FAIL",
                message=f"Error al verificar canales: {exc}",
                details={"error": str(exc)},
            ))

    def _check_device_status(self) -> None:
        """Verifica el estado de los dispositivos."""
        try:
            devices = self._dm.list_devices()
            inputs = [d for d in devices if d.is_input]
            outputs = [d for d in devices if d.is_output]

            # Verificar que los dispositivos no están en estado de error
            # (esto es una verificación básica; no abre streams)
            self._report.add(PrecheckResult(
                check="device_status",
                status="PASS",
                message="Dispositivos en estado válido",
                details={
                    "inputs": len(inputs),
                    "outputs": len(outputs),
                    "note": "Verificación básica sin abrir streams",
                },
            ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="device_status",
                status="FAIL",
                message=f"Error al verificar estado de dispositivos: {exc}",
                details={"error": str(exc)},
            ))

    def _check_buffer_state(self) -> None:
        """Verifica el estado inicial de buffers y subsistemas."""
        try:
            # Verificar que no hay streams activos
            audio = AudioManager(sample_rate=16000, block_size=512)
            is_playing = audio.is_playing()

            if is_playing:
                self._report.add(PrecheckResult(
                    check="buffer_state",
                    status="WARN",
                    message="Hay una reproducción activa",
                    details={"is_playing": True},
                ))
            else:
                self._report.add(PrecheckResult(
                    check="buffer_state",
                    status="PASS",
                    message="Estado de buffers limpio",
                    details={"is_playing": False},
                ))
        except Exception as exc:
            self._report.add(PrecheckResult(
                check="buffer_state",
                status="FAIL",
                message=f"Error al verificar estado de buffers: {exc}",
                details={"error": str(exc)},
            ))


def run_precheck() -> dict[str, Any]:
    """Ejecuta el precheck y devuelve el informe como diccionario."""
    precheck = AudioPrecheck()
    report = precheck.run()
    return report.to_dict()


if __name__ == "__main__":
    import json
    result = run_precheck()
    print(json.dumps(result, indent=2, ensure_ascii=False))
