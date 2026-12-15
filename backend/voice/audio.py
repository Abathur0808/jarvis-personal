"""Administrador central de audio: captura y reproducción.

Gestiona dispositivos de entrada/salida, frecuencia de muestreo,
tamaño de fragmentos, inicio/detención y liberación de recursos.
Usa `sounddevice` (PortAudio) — sin dependencias de hardware extra.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from backend.voice.resampler import Resampler, StreamingResampler, StereoToMonoConverter

try:
    import sounddevice as sd
except ImportError:  # pragma: no cover - sounddevice es dependencia del proyecto
    sd = None  # type: ignore[assignment]


@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: float
    hostapi: int = -1
    hostapi_name: str = ""

    @property
    def stable_id(self) -> str:
        """Identificador estable: los índices de sounddevice cambian al
        reiniciar o conectar hardware; hostapi+nombre es estable."""
        return f"{self.hostapi_name}|{self.name}"

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "hostapi": self.hostapi,
            "hostapi_name": self.hostapi_name,
            "stable_id": self.stable_id,
            "max_input_channels": self.max_input_channels,
            "max_output_channels": self.max_output_channels,
            "default_samplerate": self.default_samplerate,
        }


class AudioError(RuntimeError):
    pass


class AudioManager:
    """Captura de micrófono y reproducción de altavoces."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        block_size: int = 512,
        input_device: int | None = None,
        output_device: int | None = None,
        playback_gain: float = 1.0,
    ) -> None:
        if sd is None:
            raise AudioError("sounddevice no está instalado")
        self.sample_rate = sample_rate  # Frecuencia de procesamiento (16kHz)
        self.block_size = block_size
        self.input_device = input_device
        self.output_device = output_device
        self.playback_gain = playback_gain
        # MARK 7.10.4: frecuencia de captura nativa del dispositivo.
        # Se detecta al abrir el stream; puede diferir de sample_rate.
        self.capture_sample_rate: int | None = None
        # Remuestreador continuo de captura nativa -> sample_rate.
        # StreamingResampler garantiza bloques de salida de tamaño fijo.
        self._capture_resampler: StreamingResampler | None = None
        # MARK 7.10.4.2: conversor estéreo→mono robusto sin cancelación.
        self._stereo_converter = StereoToMonoConverter()
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()
        self._play_lock = threading.Lock()
        # MARK 7.6: serializa set_devices con la captura consistente de
        # dispositivo+samplerate en play(). Orden de locks: _play_lock ->
        # _device_lock (nunca al revés) para evitar deadlocks.
        self._device_lock = threading.Lock()
        self._callback: Callable[[np.ndarray, float, Any], None] | None = None
        # Read-only tap: onboarding listens to existing mic capture without
        # opening a conflicting PortAudio/WASAPI stream or changing devices.
        self._sample_tap: queue.Queue[np.ndarray] | None = None
        self._sample_tap_lock = threading.Lock()
        # El callback PortAudio no debe ocultar sus fallos a las
        # comprobaciones físicas; se guarda solo el error, jamás PCM.
        self._last_capture_callback_error: str | None = None
        # E6-M1 barge-in: referencia de reproducción para AEC.
        # Búfer circular con el audio EXACTO que sale por el altavoz,
        # escrito desde el callback de salida (alineación real, no
        # encolado). 6 s @16 kHz.
        self._ref = np.zeros(16000 * 6, dtype=np.float32)
        self._ref_w = 0          # posición de escritura (muestras)
        self._ref_n = 0          # muestras válidas en el búfer
        self._ref_lock = threading.Lock()
        # MARK 7: listener de referencia far (16 kHz) para el motor
        # full-duplex AEC3. Se invoca con las muestras recién emitidas.
        self._ref_listener: Callable[[np.ndarray], None] | None = None
        self._play_stream: sd.OutputStream | None = None
        # MARK 7.7: bandera de aborto de la reproducción en curso. La
        # activa stop_playback() y la consulta play() bajo _device_lock
        # justo antes de stream.start(), cerrando la carrera entre la
        # asignación de _play_stream y el inicio efectivo del stream.
        self._play_abort = threading.Event()
        # Telemetría visual MARK VIII: amplitud del PCM realmente emitido.
        # Solo datos escalares, sin audio ni cambio de ruta del hardware.
        self._output_level = 0.0
        self._output_last_ts = 0.0
        # MARK 7.10.3-B: detección de clipping para monitoreo.
        self._clipping_detected = False
        self._clipping_count = 0
        self._clipping_peak = 0.0

    # ------------------------------------------------------------------
    # Dispositivos
    # ------------------------------------------------------------------

    @staticmethod
    def list_devices() -> list[AudioDevice]:
        try:
            hostapis = sd.query_hostapis()
        except Exception:  # noqa: BLE001
            hostapis = []
        devices: list[AudioDevice] = []
        for i, dev in enumerate(sd.query_devices()):
            hapi = int(dev.get("hostapi", -1))
            hname = ""
            if 0 <= hapi < len(hostapis):
                hname = hostapis[hapi].get("name", "")
            devices.append(
                AudioDevice(
                    index=i,
                    name=dev["name"],
                    max_input_channels=dev["max_input_channels"],
                    max_output_channels=dev["max_output_channels"],
                    default_samplerate=dev["default_samplerate"],
                    hostapi=hapi,
                    hostapi_name=hname,
                )
            )
        return devices

    @staticmethod
    def resolve_device(stable_id: str) -> int | None:
        """Resuelve un stable_id ('hostapi|nombre') al índice actual.
        Devuelve None si el dispositivo ya no existe."""
        for d in AudioManager.list_devices():
            if d.stable_id == stable_id:
                return d.index
        return None

    @staticmethod
    def default_input_device() -> int | None:
        try:
            return sd.default.device[0]
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def default_output_device() -> int | None:
        try:
            return sd.default.device[1]
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def pick_output_device() -> int | None:
        """Elige el dispositivo de salida más probable para voz.

        MARK 7.10.3-C1.1: prefiere WASAPI + Realtek/Speaker, excluye
        NVIDIA/AVerMedia. Devuelve None si no hay criterio claro.
        """
        try:
            devices = AudioManager.list_devices()
        except Exception:  # noqa: BLE001
            return None
        outputs = [d for d in devices if d.max_output_channels > 0]
        if not outputs:
            return None
        
        # Preferir WASAPI.
        wasapi_outputs = [d for d in outputs if "WASAPI" in d.hostapi_name]
        if not wasapi_outputs:
            wasapi_outputs = outputs
        
        # Excluir dispositivos no deseados.
        bad = ("hdmi", "nvidia", "digital", "spdif", "monitor", "aver", "am310")
        good = ("speaker", "realtek", "headphone", "auricular", "altavoz")
        
        candidates = [
            d for d in wasapi_outputs
            if not any(b in d.name.lower() for b in bad)
        ]
        preferred = [
            d for d in candidates
            if any(g in d.name.lower() for g in good)
        ]
        pool = preferred or candidates
        if not pool:
            return None
        # Preferir el de mayor frecuencia de muestreo nativa (WASAPI suele
        # ir último en la lista y coincide con el dispositivo real).
        return max(pool, key=lambda d: d.default_samplerate).index

    def set_devices(
        self,
        *,
        input_device: int | None = None,
        output_device: int | None = None,
    ) -> None:
        """Cambia dispositivos en caliente (la reproducción lee
        `output_device` en cada `play`).

        MARK 7.6: las actualizaciones se hacen bajo `_device_lock` para que
        `play()` capture un dispositivo+samplerate consistentes de forma
        atómica respecto a este cambio.
        """
        with self._device_lock:
            if input_device is not None:
                self.input_device = input_device
            if output_device is not None:
                self.output_device = output_device

    # ------------------------------------------------------------------
    # Captura
    # ------------------------------------------------------------------

    def start_capture(
        self, callback: Callable[[np.ndarray, float, Any], None]
    ) -> None:
        """Inicia la captura continua. `callback` recibe
        (bloque float32 a sample_rate, timestamp time.monotonic() del fin
        del bloque, status del callback de sounddevice).

        MARK 7.10.4: captura a frecuencia nativa del dispositivo y
        remuestreo continuo a self.sample_rate (16 kHz) antes de entregar
        al consumidor. Esto garantiza compatibilidad con dispositivos
        como el AVerMedia AM310 (48 kHz nativo)."""
        with self._lock:
            if self._stream is not None:
                if bool(getattr(self._stream, "active", False)):
                    return
                # Un stream detenido NO equivale a captura activa:
                # limpiar el handle antiguo antes de abrir de nuevo.
                try:
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._callback = callback
            try:
                # Detectar frecuencia nativa del dispositivo de entrada.
                native_sr = self._input_device_samplerate(self.input_device)
                if native_sr is None:
                    native_sr = float(self.sample_rate)
                self.capture_sample_rate = int(native_sr)
                
                # Configurar remuestreador si es necesario.
                if self.capture_sample_rate != self.sample_rate:
                    self._capture_resampler = StreamingResampler(
                        src_sr=self.capture_sample_rate,
                        dst_sr=self.sample_rate,
                        output_block_size=self.block_size,
                    )
                else:
                    self._capture_resampler = None
                
                # No todos los micrófonos admiten 2 canales: WASAPI y
                # AVerMedia AM310 pueden exponer únicamente uno. El antiguo
                # onboarding grababa mono; no debemos romper el stream de
                # JARVIS por solicitar estéreo de forma incondicional.
                try:
                    input_info = sd.query_devices(self.input_device, "input")
                    supported = int(input_info.get("max_input_channels", 1))
                except Exception:
                    supported = 1
                channels = 2 if supported >= 2 else 1
                try:
                    self._stream = sd.InputStream(
                        samplerate=self.capture_sample_rate,
                        blocksize=self.block_size,
                        device=self.input_device,
                        channels=channels,
                        dtype="float32",
                        callback=self._on_audio,
                    )
                    self._stream.start()
                except Exception:
                    # Único fallback controlado a mono: no bucles ni
                    # cambios de dispositivo, samplerate o calibración.
                    if self._stream is not None:
                        try:
                            self._stream.close()
                        except Exception:
                            pass
                        self._stream = None
                    if channels == 1:
                        raise
                    self._stream = sd.InputStream(
                        samplerate=self.capture_sample_rate,
                        blocksize=self.block_size,
                        device=self.input_device,
                        channels=1,
                        dtype="float32",
                        callback=self._on_audio,
                    )
                    self._stream.start()
            except Exception as exc:  # noqa: BLE001
                # Puede haberse construido un InputStream pero fallar start().
                # No perder su referencia sin cerrar el recurso PortAudio.
                failed_stream = self._stream
                self._stream = None
                if failed_stream is not None:
                    try:
                        failed_stream.close()
                    except Exception:
                        pass
                self._callback = None
                self._capture_resampler = None
                self.capture_sample_rate = None
                raise AudioError(f"no se pudo abrir el micrófono: {exc}") from exc

    def restart_capture(self) -> None:
        """Reinicia el stream de entrada con el dispositivo actual
        (cambio de micrófono en caliente). No hace nada si no hay captura."""
        cb = self._callback
        if cb is None:
            return
        self.stop_capture()
        self.start_capture(cb)

    def stop_capture(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            cb = self._callback
            self._callback = None
            # MARK 7.10.4: flush del remuestreador para no perder muestras.
            if self._capture_resampler is not None and cb is not None:
                try:
                    remaining_blocks = self._capture_resampler.flush()
                    for block in remaining_blocks:
                        cb(block, time.monotonic(), None)
                except Exception:  # noqa: BLE001
                    pass
                self._capture_resampler.reset()
                self._capture_resampler = None
            # MARK 7.10.4.2: reiniciar conversor estéreo→mono.
            self._stereo_converter.reset()
            self.capture_sample_rate = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001 - ya puede estar cerrado
                pass

    def _on_audio(self, indata, frames, time_info, status) -> None:
        # MARK 7.2: NO descartar bloques con status. El overflow/xrun es una
        # discontinuidad que el motor full-duplex debe conocer para
        # realinear el reloj near/far; descartar el bloque silenciosamente
        # perdería muestras y desalinearía near respecto a far. Se entrega
        # el bloque con su timestamp (time.monotonic() al inicio del
        # callback ≈ fin de la captura del bloque) y el status para que el
        # consumidor decida.
        cb = self._callback
        if cb is not None or self._sample_tap is not None:
            try:
                # MARK 7.10.4.2: convertir estéreo a mono con detección de fase.
                # indata shape: (frames, channels). Canales=2 capturado.
                if indata.ndim > 1 and indata.shape[1] > 1:
                    # Usar conversor robusto que evita cancelación de fase.
                    block_native = self._stereo_converter.convert(indata)
                elif indata.ndim > 1:
                    block_native = indata[:, 0].copy()
                else:
                    block_native = indata.copy()
                
                # MARK 7.10.3-B: detectar clipping (valores fuera de [-1, 1])
                # para monitoreo. No se descarta el bloque, solo se marca.
                if block_native.size > 0:
                    peak = float(np.max(np.abs(block_native)))
                    if peak > 1.0:
                        self._clipping_detected = True
                        self._clipping_count += 1
                        self._clipping_peak = max(self._clipping_peak, peak)
                
                # MARK 7.10.4: remuestrear a sample_rate si es necesario.
                if self._capture_resampler is not None:
                    # StreamingResampler devuelve lista de bloques de tamaño fijo.
                    blocks = self._capture_resampler.process(block_native)
                    # Entregar cada bloque al consumidor.
                    for block in blocks:
                        self._send_capture_tap(block)
                        if cb is not None:
                            cb(block, time.monotonic(), status)
                else:
                    # Sin remuestreo: entregar bloque directo.
                    self._send_capture_tap(block_native)
                    if cb is not None:
                        cb(block_native, time.monotonic(), status)
            except Exception as exc:  # noqa: BLE001 - callback no mata el stream
                self._last_capture_callback_error = (
                    f"{type(exc).__name__}: {str(exc)[:200]}"
                )

    def _send_capture_tap(self, block: np.ndarray) -> None:
        """Entrega bloques a una prueba explícita sin bloquear PortAudio."""
        tap = self._sample_tap
        if tap is not None:
            try:
                tap.put_nowait(block.copy())
            except queue.Full:
                pass

    def record_from_active_capture(self, duration: float) -> np.ndarray:
        """Recoge audio NUEVO del micrófono que JARVIS ya está usando.

        Solo lectura: no cambia el callback habitual, dispositivos, AEC,
        remuestreo ni el estado de la conversación. Se llama fuera del
        hilo de PortAudio (por ejemplo con asyncio.to_thread).
        """
        stream = self._stream
        if stream is None or not bool(getattr(stream, "active", False)):
            raise AudioError("la captura continua no está activa")
        if not self._sample_tap_lock.acquire(blocking=False):
            raise AudioError("otra prueba de micrófono está en curso")
        tap: queue.Queue[np.ndarray] = queue.Queue(maxsize=300)
        try:
            self._last_capture_callback_error = None
            self._sample_tap = tap
            required = max(1, int(duration * self.sample_rate))
            chunks: list[np.ndarray] = []
            total = 0
            deadline = time.monotonic() + duration + 3.0
            while total < required:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    detail = self._last_capture_callback_error
                    if detail:
                        raise AudioError(
                            "No llegaron muestras desde el stream activo. "
                            f"El callback de captura falló: {detail}"
                        )
                    raise AudioError(
                        "No llegaron suficientes muestras del micrófono "
                        "aunque el stream figura activo. Revise la entrada "
                        "seleccionada y cualquier aplicación que use el dispositivo."
                    )
                try:
                    chunk = tap.get(timeout=min(remaining, 0.5))
                except queue.Empty:
                    continue
                chunks.append(chunk)
                total += int(chunk.size)
            return np.concatenate(chunks)[:required].astype(np.float32)
        finally:
            self._sample_tap = None
            self._sample_tap_lock.release()

    # ------------------------------------------------------------------
    # Reproducción
    # ------------------------------------------------------------------

    def _device_samplerate(self, device: int | None) -> float | None:
        """Frecuencia nativa del dispositivo de salida (None = default)."""
        try:
            idx = device if device is not None else sd.default.device[1]
            return float(sd.query_devices(idx)["default_samplerate"])
        except Exception:  # noqa: BLE001
            return None

    def _input_device_samplerate(self, device: int | None) -> float | None:
        """Frecuencia nativa del dispositivo de entrada (None = default)."""
        try:
            idx = device if device is not None else sd.default.device[0]
            return float(sd.query_devices(idx)["default_samplerate"])
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _resample(audio: np.ndarray, src_sr: float, dst_sr: float) -> np.ndarray:
        if src_sr == dst_sr or audio.size == 0:
            return audio
        n_out = max(1, int(round(len(audio) * dst_sr / src_sr)))
        x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        return np.interp(x_new, x_old, audio).astype(np.float32)

    # ------------------------------------------------------------------
    # Referencia de reproducción (AEC)
    # ------------------------------------------------------------------

    def _ref_append(self, samples: np.ndarray) -> None:
        """Añade muestras al búfer de referencia (wraparound)."""
        if samples.size == 0:
            return
        n = samples.size
        with self._ref_lock:
            first = min(n, self._ref.size - self._ref_w)
            self._ref[self._ref_w:self._ref_w + first] = samples[:first]
            if first < n:
                self._ref[:n - first] = samples[first:]
            self._ref_w = (self._ref_w + n) % self._ref.size
            self._ref_n = min(self._ref_n + n, self._ref.size)
        listener = self._ref_listener
        if listener is not None:
            try:
                # MARK 7.1: timestamp de emisión (reloj común con el mic)
                # para alinear la referencia far por tiempo, no por eventos.
                listener(samples, time.monotonic())
            except Exception:  # noqa: BLE001 - no matar el callback de audio
                pass

    def set_reference_listener(
        self, listener: Callable[[np.ndarray, float], None] | None
    ) -> None:
        """Registra un callback que recibe (muestras far 16 kHz, timestamp
        time.monotonic) en tiempo real según se emiten por el altavoz.
        Usado por el motor full-duplex AEC3."""
        self._ref_listener = listener

    def clear_reference(self) -> None:
        """Limpia el búfer de referencia de reproducción (MARK 7.5).

        Se usa al cambiar el dispositivo de salida para descartar bloques
        de la salida anterior y evitar referencias obsoletas en AEC3.
        """
        with self._ref_lock:
            self._ref.fill(0.0)
            self._ref_w = 0
            self._ref_n = 0

    def playback_reference(self, n: int) -> np.ndarray | None:
        """Últimas `n` muestras reproducidas (16 kHz), o None si no hay
        suficientes. Terminan en la posición de escritura actual."""
        with self._ref_lock:
            if self._ref_n < n:
                return None
            end = self._ref_w
            start = (end - n) % self._ref.size
            if start < end:
                return self._ref[start:end].copy()
            return np.concatenate(
                [self._ref[start:], self._ref[:end]]
            ).copy()

    def play(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        """Reproduce audio float32 mono. Bloquea hasta terminar.

        Serializado: dos reproducciones simultáneas se mezclarían o la
        segunda cortaría a la primera. El audio se remuestrea a la
        frecuencia nativa del dispositivo (WASAPI/Realtek rechaza
        24 kHz con 'Invalid sample rate').

        E6-M1 barge-in: la reproducción usa un OutputStream propio cuyo
        callback (a) emite el audio y (b) alimenta el búfer de
        referencia AEC al MISMO ritmo real -> la referencia queda
        alineada con la salida acústica (no con el encolado).

        MARK 7.6:
        - ``cancel_check``: guardia opcional invocada bajo ``_device_lock``
          justo antes de crear el stream. Si devuelve True, no se reproduce
          nada (la generación fue invalidada por un cambio de salida o
          barge-in). Cierra la carrera entre la decisión de reproducir y el
          cambio de dispositivo.
        - El dispositivo de salida y su samplerate se capturan de forma
          consistente bajo ``_device_lock``, de modo que un ``set_devices``
          concurrente no puede producir una combinación dispositivo/
          samplerate incorrecta.
        """
        sr = float(sample_rate or self.sample_rate)
        with self._play_lock:
            # MARK 7.7: nueva reproducción -> limpiar aborto de la anterior.
            self._play_abort.clear()
            stream: sd.OutputStream | None = None
            try:
                # Captura consistente de dispositivo + samplerate + guardia
                # de cancelación, atómica respecto a set_devices.
                with self._device_lock:
                    dev = self.output_device
                    dev_sr = self._device_samplerate(dev)
                    if cancel_check is not None and cancel_check():
                        return
                    out_sr = dev_sr if dev_sr else sr
                    data = audio.astype(np.float32)
                    if out_sr != sr:
                        data = self._resample(data, sr, out_sr)
                    if self.playback_gain != 1.0:
                        data *= self.playback_gain
                        # Comprimir suavemente los picos por encima de 0.8
                        # para mantener la voz dentro del rango de salida.
                        peaks = np.abs(data) > 0.8
                        loud = data[peaks]
                        data[peaks] = np.sign(loud) * (
                            0.8 + 0.2 * np.tanh((np.abs(loud) - 0.8) / 0.2)
                        )
                    # Referencia AEC a 16 kHz, consumida por el callback al
                    # ritmo real de reproducción.
                    if out_sr != 16000.0:
                        ref16 = self._resample(data, out_sr, 16000.0)
                    else:
                        ref16 = data.copy()
                    state = {"pos": 0, "ref_pos": 0.0}
                    ratio = 16000.0 / out_sr

                    def _cb(outdata, frames, time_info, status):  # noqa: ANN001
                        start = state["pos"]
                        chunk = data[start:start + frames]
                        if chunk.size < frames:
                            chunk = np.pad(
                                chunk, (0, frames - chunk.size)
                            )
                        outdata[:, 0] = chunk
                        # Suavizado a ritmo del callback físico de salida.
                        # 1024 muestras @48k -> ~21 ms; coste pequeño y constante.
                        rms = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2))) if chunk.size else 0.0
                        self._output_level = 0.48 * self._output_level + 0.52 * min(1.0, rms * 12.0)
                        self._output_last_ts = time.monotonic()
                        state["pos"] = start + frames
                        # Avanzar la referencia al mismo ritmo que la salida.
                        end = state["pos"] * ratio
                        prev = state["ref_pos"]
                        i0, i1 = int(prev), int(end)
                        if i1 > i0 and i1 <= ref16.size:
                            self._ref_append(ref16[i0:i1])
                        state["ref_pos"] = end

                    stream = sd.OutputStream(
                        samplerate=out_sr,
                        device=dev,
                        channels=1,
                        dtype="float32",
                        blocksize=1024,
                        callback=_cb,
                    )
                    self._play_stream = stream
                    # MARK 7.7: inicio atómico respecto a stop_playback().
                    # stop_playback() activa _play_abort bajo _device_lock;
                    # si ya está activo, no iniciar el stream (evita que un
                    # stream cancelado empiece a sonar tras la transición).
                    if self._play_abort.is_set():
                        try:
                            stream.close()
                        except Exception:  # noqa: BLE001
                            pass
                        if self._play_stream is stream:
                            self._play_stream = None
                        return
                    stream.start()
                # Reproducir fuera del lock de dispositivo (bloqueante).
                try:
                    while (
                        stream.active
                        and not self._play_abort.is_set()
                        and state["pos"] < data.size
                    ):
                        if cancel_check is not None and cancel_check():
                            stream.abort()
                            break
                        time.sleep(0.02)
                finally:
                    try:
                        stream.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    if self._play_stream is stream:
                        self._play_stream = None
            except Exception as exc:  # noqa: BLE001
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    if self._play_stream is stream:
                        self._play_stream = None
                raise AudioError(f"error al reproducir audio: {exc}") from exc

    @property
    def output_level(self) -> float:
        """Nivel visual normalizado del audio realmente emitido (0..1).

        Silencio y pausas entre chunks devuelven 0; no exponer PCM.
        """
        if time.monotonic() - self._output_last_ts > 0.16:
            return 0.0
        return max(0.0, min(1.0, self._output_level))

    def is_playing(self) -> bool:
        """True si hay un OutputStream de reproducción activo.

        El VoiceManager lo usa para no aceptar barge-in durante los
        huecos de síntesis TTS (estado SPEAKING pero altavoz en
        silencio): ahí el VAD solo puede ver la cola de reverberación
        del chunk anterior, no una intervención humana.
        """
        stream = self._play_stream
        if stream is None:
            return False
        try:
            return bool(stream.active)
        except Exception:  # noqa: BLE001
            return False

    def get_clipping_status(self) -> dict:
        """Estado de clipping detectado en la captura (MARK 7.10.3-B)."""
        return {
            "detected": self._clipping_detected,
            "count": self._clipping_count,
            "peak": self._clipping_peak,
        }

    def reset_clipping_status(self) -> None:
        """Reinicia el estado de clipping."""
        self._clipping_detected = False
        self._clipping_count = 0
        self._clipping_peak = 0.0

    def stop_playback(self) -> None:
        """Detiene SOLO la reproducción activa (no el stream de captura).

        E6-M1 barge-in: antes se usaba `sd.stop()` global, que podía
        afectar al stream de entrada. Ahora se detiene el OutputStream
        concreto de la reproducción en curso.
        """
        # MARK 7.7: activar el aborto y detener bajo _device_lock para que
        # play() no pueda iniciar un stream cancelado (carrera start/stop).
        # El orden de locks se mantiene: stop_playback nunca se llama con
        # _device_lock ya tomado por el mismo hilo.
        with self._device_lock:
            self._play_abort.set()
            stream = self._play_stream
            if stream is not None:
                try:
                    stream.stop()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    stream.abort()
                except Exception:  # noqa: BLE001
                    pass

    def close(self) -> None:
        self.stop_capture()
        self.stop_playback()
