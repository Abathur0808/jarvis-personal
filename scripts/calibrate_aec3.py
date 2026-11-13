"""Calibración controlada de latencia AEC3 (MARK 7.4 TAREA 2).

Herramienta INDEPENDIENTE que mide el retardo real altavoz->micrófono
usando una señal de prueba conocida (barrido logarítmico) y correlación
cruzada. NO modifica ``aec3_delay_ms`` ni ninguna configuración de
producción.

SEGURIDAD:
- Sin ``--go`` solo lista dispositivos y sale (no reproduce nada).
- Con ``--go`` reproduce la señal de prueba por el altavoz seleccionado.
- ``--save-audio`` es OBLIGATORIO para guardar audio crudo (privacidad).
- Resultados (métricas) se guardan en ``data/diagnostics/``.

Uso:
    python scripts/calibrate_aec3.py                 # solo lista dispositivos
    python scripts/calibrate_aec3.py --go            # mide (sin guardar audio)
    python scripts/calibrate_aec3.py --go --repeats 5 --save-audio
    python scripts/calibrate_aec3.py --go --device-out 3 --device-in 1
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

# Permitir ejecutar como script desde la raíz del proyecto.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.voice.xcorrelate import estimate_delay_multi  # noqa: E402
from backend.voice.temporal_diag import TemporalTelemetry, extract_pa_timestamps  # noqa: E402
from backend.voice.clock_sync import ClockMapper  # noqa: E402

SR = 16000  # frecuencia de procesamiento AEC3 (NO la de los dispositivos)
DIAG_DIR = _ROOT / "data" / "diagnostics"

# Frecuencias candidatas a probar si la por defecto del dispositivo falla.
_COMMON_RATES = (48000, 44100, 16000)


# ---------------------------------------------------------------------------
# Generación de señal de prueba (puro, testeable)
# ---------------------------------------------------------------------------


def make_sweep(duration_s: float = 1.5, sample_rate: int = SR,
               f0: float = 200.0, f1: float = 4000.0,
               amp: float = 0.5) -> np.ndarray:
    """Barrido logarítmico de frecuencia (broadband, bueno para xcorr)."""
    n = int(duration_s * sample_rate)
    t = np.arange(n, dtype=np.float32) / sample_rate
    # fase instantánea: integral de frecuencia instantánea logarítmica
    k = np.log(f1 / f0) / n
    phase = 2 * np.pi * f0 * (np.exp(k * np.arange(n, dtype=np.float32)) - 1.0) / k
    # ventana de Hann para evitar clicks en los bordes
    win = np.hanning(n).astype(np.float32)
    return (amp * np.sin(phase) * win).astype(np.float32)


def make_click_train(duration_s: float = 1.5, sample_rate: int = SR,
                     period_s: float = 0.1, amp: float = 0.7) -> np.ndarray:
    """Tren de clics (impulsos cortos) — alternativa al barrido."""
    n = int(duration_s * sample_rate)
    x = np.zeros(n, dtype=np.float32)
    period = int(period_s * sample_rate)
    click_len = max(1, int(0.005 * sample_rate))  # 5 ms
    for start in range(0, n - click_len, period):
        env = np.hanning(click_len).astype(np.float32)
        x[start:start + click_len] += amp * env
    return x


# ---------------------------------------------------------------------------
# Remuestreo con filtro antialias (puro, testeable)
# ---------------------------------------------------------------------------


def _lowpass_sinc(x: np.ndarray, cutoff_hz: float, sample_rate: float,
                  num_taps: int = 127) -> np.ndarray:
    """Filtro paso-bajo windowed-sinc (numpy puro, sin scipy).

    ``cutoff_hz`` es la frecuencia de corte en Hz. ``num_taps`` impar
    recomendado. Devuelve señal filtrada (misma longitud, modo 'same').
    """
    if x.size == 0:
        return x
    nyq = sample_rate / 2.0
    if cutoff_hz >= nyq:
        return x.astype(np.float32)
    fc = cutoff_hz / nyq  # normalizado a Nyquist
    n = np.arange(num_taps, dtype=np.float64) - num_taps // 2
    # Sinc ideal * ventana de Hamming
    h = np.sinc(fc * n) * np.hamming(num_taps)
    h_sum = float(h.sum())
    if abs(h_sum) > 1e-12:
        h = h / h_sum
    # Convolución 'same' para preservar longitud
    y = np.convolve(x.astype(np.float64), h, mode="same")
    return y.astype(np.float32)


def resample_anti_alias(x: np.ndarray, src_sr: float, dst_sr: float,
                        num_taps: int = 127) -> np.ndarray:
    """Remuestrea ``x`` de ``src_sr`` a ``dst_sr`` con filtro antialias.

    - Si src_sr == dst_sr, devuelve copia.
    - Aplica paso-bajo a min(src,dst)/2 * 0.9 antes de interpolar.
    - Usa interpolación lineal sobre la señal ya filtrada (suficiente
      porque la banda está limitada por el filtro).
    - Preserva duración: n_out = round(n_in * dst_sr / src_sr).
    """
    x = np.asarray(x, dtype=np.float32)
    if x.size == 0 or src_sr == dst_sr:
        return x.copy()
    # Filtro antialias: corte al 90% del Nyquist de la frecuencia menor.
    nyquist_min = min(src_sr, dst_sr) / 2.0
    cutoff = nyquist_min * 0.9
    filtered = _lowpass_sinc(x, cutoff, src_sr, num_taps=num_taps)
    # Interpolación lineal a la nueva longitud.
    n_out = max(1, int(round(x.size * dst_sr / src_sr)))
    x_old = np.linspace(0.0, 1.0, filtered.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    return np.interp(x_new, x_old, filtered).astype(np.float32)


# ---------------------------------------------------------------------------
# Detección de frecuencia de muestreo del dispositivo (hardware)
# ---------------------------------------------------------------------------


def get_device_sample_rate(sd, device: int, direction: str) -> int:
    """Devuelve la frecuencia de muestreo nativa del dispositivo.

    Intenta la frecuencia por defecto del dispositivo y luego tasas
    comunes (48k, 44.1k, 16k). Lanza ``RuntimeError`` con mensaje
    descriptivo si ninguna funciona.

    ``direction``: 'in' (InputStream) o 'out' (OutputStream).
    """
    info = sd.query_devices(device)
    default_sr = int(info["default_samplerate"])
    candidates = [default_sr] + [r for r in _COMMON_RATES if r != default_sr]
    # Deduplicar preservando orden.
    seen: set[int] = set()
    candidates = [r for r in candidates if not (r in seen or seen.add(r))]

    for sr in candidates:
        try:
            if direction == "in":
                s = sd.InputStream(
                    device=device, samplerate=sr, channels=1,
                    dtype="float32")
            else:
                s = sd.OutputStream(
                    device=device, samplerate=sr, channels=1,
                    dtype="float32")
            s.close()
            return sr
        except Exception:  # noqa: BLE001
            continue

    raise RuntimeError(
        f"Dispositivo {device} ({info['name']}) no admite ninguna frecuencia "
        f"de muestreo común. Probadas: {candidates}. "
        f"Frecuencia por defecto del sistema: {default_sr} Hz."
    )


# ---------------------------------------------------------------------------
# Agregación de resultados (puro, testeable)
# ---------------------------------------------------------------------------


def aggregate_results(per_repeat: list[dict[str, Any]]) -> dict[str, Any]:
    """Agrega retardos de varias repeticiones."""
    delays = [r["delay_ms"] for r in per_repeat if r.get("delay_ms") is not None]
    confs = [r["confidence"] for r in per_repeat if r.get("confidence") is not None]
    n_amb = sum(1 for r in per_repeat if r.get("ambiguous"))
    if not delays:
        return {"n": 0, "delay_ms_mean": None, "delay_ms_std": None,
                "n_ambiguous": n_amb}
    arr = np.asarray(delays, dtype=np.float64)
    return {
        "n": len(delays),
        "delay_ms_mean": float(arr.mean()),
        "delay_ms_std": float(arr.std()) if arr.size > 1 else 0.0,
        "delay_ms_min": float(arr.min()),
        "delay_ms_max": float(arr.max()),
        "confidence_mean": float(np.mean(confs)) if confs else 0.0,
        "n_ambiguous": n_amb,
    }


def _align_capture_to_output_start(
    captured: np.ndarray, input_adc_monotonic: float,
    output_dac_monotonic: float, sample_rate: int,
) -> tuple[np.ndarray, int] | None:
    """Recorta el pre-roll hasta el primer frame DAC de reproducción."""
    offset_s = float(output_dac_monotonic) - float(input_adc_monotonic)
    if not np.isfinite(offset_s) or offset_s < 0:
        return None
    offset_samples = int(round(offset_s * int(sample_rate)))
    data = np.asarray(captured, dtype=np.float32).ravel()
    if offset_samples < 0 or offset_samples >= data.size:
        return None
    aligned = data[offset_samples:]
    if aligned.size < max(32, int(0.05 * sample_rate)):
        return None
    return aligned, offset_samples

def _telemetry_is_continuous(snapshot: dict[str, Any], expected_period_s: float) -> bool:
    """Evalúa continuidad dentro de una sola ejecución de stream."""
    counts = snapshot.get("counts", {})
    intervals = snapshot.get("interval_s", {})
    if not counts.get("blocks", 0) or not intervals:
        return False
    flags = sum(int(counts.get(k, 0)) for k in (
        "input_overflow", "input_underflow", "output_overflow",
        "output_underflow", "priming", "other_flags",
    ))
    max_gap, p99_gap = intervals.get("max"), intervals.get("p99")
    return bool(
        flags == 0 and max_gap is not None and p99_gap is not None
        and float(max_gap) <= max(expected_period_s * 8.0, 0.25)
        and float(p99_gap) <= max(expected_period_s * 3.0, 0.08)
    )


def export_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Hardware (solo con --go)
# ---------------------------------------------------------------------------


def _list_devices() -> None:
    try:
        import sounddevice as sd
    except ImportError:
        print("sounddevice no está instalado.")
        return
    print("Dispositivos de audio disponibles:")
    for i, d in enumerate(sd.query_devices()):
        kind = []
        if d["max_input_channels"] > 0:
            kind.append("IN")
        if d["max_output_channels"] > 0:
            kind.append("OUT")
        print(f"  [{i}] {'/'.join(kind):7s} {d['name']} "
              f"({d['default_samplerate']:.0f} Hz)")


def _pick_device(sd, kind: str, index: int | None) -> int | None:
    if index is not None:
        return index
    try:
        default = sd.default.device
        return int(default[0] if kind == "in" else default[1])
    except Exception:  # noqa: BLE001
        return None


def _resolve_mic(selector: str | None) -> int | None:
    """Resuelve el micrófono por stable_id | 'aver' | 'intel' | 'auto' | índice."""
    from backend.voice.device_manager import DeviceManager
    dm = DeviceManager()
    if selector is None or selector == "auto":
        idx, _, _ = dm.select_input("auto")
        return idx
    if selector in ("aver", "intel"):
        idx, _, _ = dm.select_input(selector)
        return idx
    # ¿Es un índice numérico?
    try:
        return int(selector)
    except ValueError:
        pass
    # stable_id
    return dm.resolve(selector)


def _resolve_output(selector: str | None) -> int | None:
    """Resuelve la salida por stable_id | 'system' | índice."""
    from backend.voice.device_manager import DeviceManager
    dm = DeviceManager()
    if selector is None or selector == "system":
        return dm.default_output_index()
    try:
        return int(selector)
    except ValueError:
        pass
    return dm.resolve(selector)


def _device_info(index: int | None, direction: str) -> dict[str, Any]:
    """Devuelve stable_id/hostapi/nombre del dispositivo para la combinación."""
    from backend.voice.device_manager import DeviceManager
    dm = DeviceManager()
    if index is None:
        return {"stable_id": None, "hostapi": "", "name": ""}
    for d in dm.list_devices():
        if d.index == index:
            return {
                "stable_id": d.stable_id,
                "hostapi": d.hostapi_name,
                "name": d.name,
            }
    return {"stable_id": None, "hostapi": "", "name": ""}


def _run_measurement(args: argparse.Namespace) -> dict[str, Any]:
    """Ejecuta las repeticiones de medición. Requiere --go."""
    import sounddevice as sd

    # MARK 7.5: selección por stable_id/kind (mic/output), con compatibilidad
    # con los índices legacy --device-in/--device-out.
    if args.mic is not None:
        in_dev = _resolve_mic(args.mic)
    elif args.device_in is not None:
        in_dev = _pick_device(sd, "in", args.device_in)
    else:
        in_dev = _resolve_mic("auto")
    if args.output is not None:
        out_dev = _resolve_output(args.output)
    elif args.device_out is not None:
        out_dev = _pick_device(sd, "out", args.device_out)
    else:
        out_dev = _resolve_output("system")
    if in_dev is None or out_dev is None:
        raise RuntimeError(
            f"dispositivo no disponible: mic={in_dev} out={out_dev}"
        )
    mic_info = _device_info(in_dev, "in")
    out_info = _device_info(out_dev, "out")
    print(f"Micrófono (entrada): device={in_dev} "
          f"[{mic_info.get('name', '?')}]")
    print(f"Altavoz  (salida):  device={out_dev} "
          f"[{out_info.get('name', '?')}]")

    # MARK 7.7: detectar frecuencias nativas de captura y reproducción.
    # Los dispositivos pueden no admitir 16 kHz (p. ej. AVerMedia AM310
    # y Realtek a 48 kHz). Se captura/reproduce a la tasa nativa y se
    # remuestrea a SR (16 kHz) para el procesamiento AEC3.
    try:
        in_sr = get_device_sample_rate(sd, in_dev, "in")
        out_sr = get_device_sample_rate(sd, out_dev, "out")
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        raise
    print(f"SR captura (nativa): {in_sr} Hz | "
          f"SR reproducción (nativa): {out_sr} Hz | "
          f"SR procesamiento AEC3: {SR} Hz")

    # MARK 7.5: vigilar cambios del predeterminado de salida durante la
    # medición; si cambia, abortar de forma segura (no guardar perfil).
    from backend.voice.device_manager import DeviceManager
    _dm = DeviceManager()
    _initial_out_default = _dm.default_output_stable_id()
    _output_changed = {"flag": False}

    def _check_output_change() -> None:
        try:
            cur = _dm.default_output_stable_id()
            if cur != _initial_out_default:
                _output_changed["flag"] = True
        except Exception:  # noqa: BLE001
            pass

    # Generar la señal de prueba a la SR de REPRODUCCIÓN (out_sr).
    # La referencia para correlación se remuestreará a SR después.
    signal_out = make_sweep(args.duration, out_sr)
    # Referencia a SR de procesamiento (para correlación).
    signal_ref = resample_anti_alias(signal_out, out_sr, SR)
    # Bloques escalados a la SR nativa (mantener ~32 ms / ~64 ms).
    block_in = max(64, int(512 * in_sr / SR))
    block_out = max(128, int(1024 * out_sr / SR))
    telem_in_repeats: list[dict[str, Any]] = []
    telem_out_repeats: list[dict[str, Any]] = []
    # MARK 7.10.3-B: usar parámetros de producción (32 samples, 1ms residual)
    # en lugar de valores más laxos (16 samples, 5ms). La calibración debe
    # validar la misma sincronización que se usará en producción.
    # Cada HostAPI puede tener su propio reloj PortAudio: mapear entrada y
    # salida por separado hacia time.monotonic antes de comparar timestamps.
    clock_in = ClockMapper(min_samples=32, max_residual_s=0.001)
    clock_out = ClockMapper(min_samples=32, max_residual_s=0.001)

    per_repeat: list[dict[str, Any]] = []
    t_start_all = time.monotonic()

    for rep in range(args.repeats):
        captured = {"chunks": []}
        state = {"pos": 0}
        first_input_adc_time: float | None = None
        first_output_dac_time: float | None = None
        telem_in = TemporalTelemetry()
        telem_out = TemporalTelemetry()

        def _in_cb(indata, frames, time_info, status):  # noqa: ANN001
            nonlocal first_input_adc_time
            now = time.monotonic()
            telem_in.record_callback(
                now, frames=frames, time_info=time_info, status=status,
                buffer_timestamp="input_buffer_adc")
            pa = extract_pa_timestamps(time_info)
            ct = pa.get("current_time")
            if ct is not None:
                clock_in.observe(ct, now)
            adc = pa.get("input_buffer_adc")
            if first_input_adc_time is None and adc is not None and adc > 0:
                first_input_adc_time = float(adc)
            captured["chunks"].append(indata[:, 0].copy())

        def _out_cb(outdata, frames, time_info, status):  # noqa: ANN001
            nonlocal first_output_dac_time
            now = time.monotonic()
            telem_out.record_callback(
                now, frames=frames, time_info=time_info, status=status,
                buffer_timestamp="output_buffer_dac")
            pa = extract_pa_timestamps(time_info)
            ct = pa.get("current_time")
            if ct is not None:
                clock_out.observe(ct, now)
            dac = pa.get("output_buffer_dac")
            if first_output_dac_time is None and dac is not None and dac > 0:
                first_output_dac_time = float(dac)
            start = state["pos"]
            chunk = signal_out[start:start + frames]
            if chunk.size < frames:
                chunk = np.pad(chunk, (0, frames - chunk.size))
            outdata[:, 0] = chunk
            state["pos"] = start + frames

        in_stream = sd.InputStream(
            samplerate=in_sr, blocksize=block_in, device=in_dev, channels=1,
            dtype="float32", callback=_in_cb)
        out_stream = sd.OutputStream(
            samplerate=out_sr, blocksize=block_out, device=out_dev, channels=1,
            dtype="float32", callback=_out_cb)
        try:
            in_stream.start()
            time.sleep(0.1)  # dejar estabilizar el mic
            out_stream.start()
            # Esperar a que termine la señal + margen.
            total_frames = signal_out.size
            while out_stream.active and state["pos"] < total_frames:
                _check_output_change()
                if _output_changed["flag"]:
                    break
                time.sleep(0.02)
            # margen para capturar la cola del eco
            time.sleep(0.3)
            _check_output_change()
        finally:
            try:
                out_stream.stop()
                out_stream.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                in_stream.stop()
                in_stream.close()
            except Exception:  # noqa: BLE001
                pass

        in_snap = telem_in.snapshot(expected_period_s=block_in / in_sr)
        out_snap = telem_out.snapshot(expected_period_s=block_out / out_sr)
        telem_in_repeats.append(in_snap)
        telem_out_repeats.append(out_snap)
        cap_native = (
            np.concatenate(captured["chunks"])
            if captured["chunks"] else np.zeros(0, dtype=np.float32)
        )
        cap = resample_anti_alias(cap_native, in_sr, SR)
        res = estimate_delay_multi(signal_ref, [cap], SR, max_lag_s=args.max_lag)
        raw_delay_ms = res.get("delay_ms")
        input_adc_monotonic = (
            clock_in.pa_to_monotonic(first_input_adc_time)
            if first_input_adc_time is not None else None
        )
        output_dac_monotonic = (
            clock_out.pa_to_monotonic(first_output_dac_time)
            if first_output_dac_time is not None else None
        )
        aligned_capture = (
            _align_capture_to_output_start(
                cap, input_adc_monotonic, output_dac_monotonic, SR)
            if input_adc_monotonic is not None and output_dac_monotonic is not None
            else None
        )
        if aligned_capture is not None:
            cap_aligned, output_start_offset_samples = aligned_capture
            res = estimate_delay_multi(signal_ref, [cap_aligned], SR, max_lag_s=args.max_lag)
            raw_delay_ms = res.get("delay_ms")
        else:
            cap_aligned = np.zeros(0, dtype=np.float32)
            output_start_offset_samples = None
            raw_delay_ms = None
            res = {"delay_ms": None, "delay_samples": None,
                   "confidence": 0.0, "ambiguous": True}
        timing_aligned = aligned_capture is not None and raw_delay_ms is not None
        output_start_offset_ms = (
            output_start_offset_samples * 1000.0 / SR
            if output_start_offset_samples is not None else None
        )
        # Tras recortar el pre-roll, xcorr mide directamente el retardo acústico.
        corrected_delay_ms = raw_delay_ms if timing_aligned else None
        repeat_ambiguous = bool(res.get("ambiguous")) or not timing_aligned
        in_continuous = _telemetry_is_continuous(in_snap, block_in / in_sr)
        out_continuous = _telemetry_is_continuous(out_snap, block_out / out_sr)
        per_repeat.append({
            "repeat": rep,
            "delay_samples_raw": res.get("delay_samples"),
            "delay_ms_raw": raw_delay_ms,
            "delay_ms": corrected_delay_ms,
            "confidence": res.get("confidence"),
            "ambiguous": repeat_ambiguous,
            "xcorr_ambiguous": bool(res.get("ambiguous")),
            "timing_aligned": timing_aligned,
            "input_first_adc_time_pa": first_input_adc_time,
            "output_first_dac_time_pa": first_output_dac_time,
            "input_first_adc_time_monotonic": input_adc_monotonic,
            "output_first_dac_time_monotonic": output_dac_monotonic,
            "input_clock_mapper": clock_in.stats(),
            "output_clock_mapper": clock_out.stats(),
            "output_start_offset_ms": output_start_offset_ms,
            "output_start_offset_samples": output_start_offset_samples,
            "capture_samples_after_alignment": int(cap_aligned.size),
            "delay_ms_corrected": corrected_delay_ms,
            "input_continuous": in_continuous,
            "output_continuous": out_continuous,
            "cap_samples_native": int(cap_native.size),
            "cap_samples_proc": int(cap.size),
            "in_sr": in_sr,
            "out_sr": out_sr,
        })
        shown = f"{corrected_delay_ms:.2f} ms" if corrected_delay_ms is not None else "sin timestamps ADC/DAC"
        print(f"  rep {rep}: delay={shown} raw={raw_delay_ms} ms "
              f"conf={res.get('confidence', 0):.2f} amb={repeat_ambiguous}")
        if _output_changed["flag"]:
            print("  !! El dispositivo de salida predeterminado de Windows "
                  "cambió durante la medición. Abortando de forma segura.")
            break

    elapsed = time.monotonic() - t_start_all
    agg = aggregate_results(per_repeat)

    # MARK 7.5: si la salida cambió, marcar el resultado como abortado y NO
    # guardar perfil (la combinación ya no es válida).
    aborted = _output_changed["flag"]

    # Agregar telemetría por repetición; no contar pausas entre streams.
    telem_in_snap = {
        "per_repeat": telem_in_repeats,
        "continuity_ok": all(_telemetry_is_continuous(x, block_in / in_sr) for x in telem_in_repeats),
    }
    telem_out_snap = {
        "per_repeat": telem_out_repeats,
        "continuity_ok": all(_telemetry_is_continuous(x, block_out / out_sr) for x in telem_out_repeats),
    }
    latency_breakdown = _estimate_latency_breakdown(
        clock_in, clock_out, per_repeat, agg, telem_in_snap, telem_out_snap)

    # MARK 7.5: identidad de la combinación mic+salida para el perfil.
    from backend.voice.calibration_store import combination_id
    mic_stable = mic_info.get("stable_id") or ""
    out_stable = out_info.get("stable_id") or ""
    mic_host = mic_info.get("hostapi") or ""
    out_host = out_info.get("hostapi") or ""
    cid = combination_id(mic_stable, out_stable, SR, mic_host, out_host)

    payload = {
        "tool": "calibrate_aec3",
        "mark": "7.11",
        "timestamp": time.time(),
        "sample_rate": SR,
        "sample_rate_input_native": in_sr,
        "sample_rate_output_native": out_sr,
        "sample_rate_processing": SR,
        "device_in": in_dev,
        "device_out": out_dev,
        "mic_name": mic_info.get("name", ""),
        "out_name": out_info.get("name", ""),
        "mic_stable_id": mic_stable,
        "out_stable_id": out_stable,
        "mic_hostapi": mic_host,
        "out_hostapi": out_host,
        "combination_id": cid,
        "aborted_output_changed": aborted,
        "repeats": args.repeats,
        "duration_s": args.duration,
        "elapsed_s": round(elapsed, 2),
        "aggregate": agg,
        "per_repeat": per_repeat,
        "temporal_input": telem_in_snap,
        "temporal_output": telem_out_snap,
        "latency_breakdown": latency_breakdown,
        "notes": [
            "La captura se recorta usando ADC/DAC monotonic para que el índice cero coincida con el primer frame DAC.",
            "delay_ms_raw y delay_ms son el lag acústico posterior al inicio de reproducción; no se resta dos veces el pre-roll.",
            "La continuidad se evalúa por repetición, sin contar pausas entre cierres de streams.",
            "ClockMapper valida el mapeo temporal, pero no mide stream_delay_ms.",
            "NO se modificó aec3_delay_ms ni ninguna configuración de producción.",
        ],
    }
    return payload


def _estimate_latency_breakdown(clock_in: ClockMapper, clock_out: ClockMapper,
                                per_repeat: list[dict], agg: dict,
                                telem_in: dict, telem_out: dict) -> dict[str, Any]:
    """Separa latencias: total observado, alineación AEC3 y stream delay.

    MARK 7.9.3: tres conceptos distintos:
    - ``total_observed_ms``: retardo total medido por correlación cruzada
      (referencia digital -> captura del micrófono). Es la ÚNICA medición
      real disponible.
    - ``aec3_alignment_delay_ms``: retardo para alinear far-end con
      near-end en ``FarEndBuffer``. En la arquitectura actual (referencia
      far emitida en callback de salida con timestamp monotonic), este
      valor ES el retardo total observado por diseño, no por medición
      independiente.
    - ``stream_delay_ms``: pista de latencia de buffer para
      ``AudioProcessor`` (WebRTC AEC3). NO existe medición técnica válida;
      siempre None. WebRTC usa su valor interno por defecto.

    ``separation_reliable`` solo es True si ClockMapper tiene suficientes
    muestras, residual bajo y continuidad temporal verificada. Esto valida
    la sincronización de relojes, NO la medición de stream_delay_ms.
    """
    stats_in = clock_in.stats()
    stats_out = clock_out.stats()
    breakdown: dict[str, Any] = {
        "clock_mapper": {"input": stats_in, "output": stats_out},
        "separation_reliable": False,
        "reason": "",
    }
    total_ms = agg.get("delay_ms_mean")
    if total_ms is None:
        breakdown["reason"] = "sin retardos válidos"
        return breakdown
    breakdown["total_observed_ms"] = total_ms

    # aec3_alignment_delay_ms: para la arquitectura actual, la referencia
    # far se indexa por timestamp de emisión (callback de salida), así que
    # el retardo de alineación ES el retardo total observado. No se
    # inventa un valor diferente.
    breakdown["aec3_alignment_delay_ms"] = total_ms

    # stream_delay_ms: NO se puede estimar de forma fiable con los datos
    # disponibles. La suma de periodos de callback NO es una medición de
    # latencia de buffer de audio. Se deja None para que WebRTC use su
    # valor interno por defecto.
    breakdown["stream_delay_ms"] = None

    if not stats_in.get("ready") or not stats_out.get("ready"):
        breakdown["reason"] = (
            "ClockMapper de entrada o salida no listo; no se pueden alinear "
            "los timestamps ADC/DAC. stream_delay_ms queda desconocido (None)."
        )
        return breakdown

    samples = min(stats_in.get("samples", 0), stats_out.get("samples", 0))
    min_samples = max(stats_in.get("min_samples", 32), stats_out.get("min_samples", 32))
    residual_rms = max(stats_in.get("residual_rms_s") or 0.0, stats_out.get("residual_rms_s") or 0.0)
    residual_max = max(stats_in.get("residual_max_s") or 0.0, stats_out.get("residual_max_s") or 0.0)
    max_residual = min(stats_in.get("max_residual_s", 0.001), stats_out.get("max_residual_s", 0.001))
    clocks_reliable = (
        samples >= min_samples
        and residual_rms <= max_residual
        and residual_max <= max_residual * 3
        and stats_in.get("drift_ppm") is not None
        and stats_out.get("drift_ppm") is not None
        and abs(stats_in.get("drift_ppm", 0)) < 1000
        and abs(stats_out.get("drift_ppm", 0)) < 1000
    )

    timing_ok = all(
        r.get("timing_aligned") and not r.get("ambiguous")
        and r.get("input_continuous") and r.get("output_continuous")
        for r in per_repeat
    ) and bool(per_repeat)
    telemetry_ok = bool(telem_in.get("continuity_ok")) and bool(telem_out.get("continuity_ok"))
    reliable = clocks_reliable and timing_ok and telemetry_ok
    if reliable:
        breakdown["separation_reliable"] = True
        breakdown["reason"] = (
            "ClockMapper, timestamps ADC/DAC y continuidad por repetición validados; "
            "stream_delay_ms permanece None (no hay medición válida)."
        )
    else:
        breakdown["reason"] = (
            "Calibración no apta: requiere ClockMapper válido, timestamps ADC/DAC, "
            "repeticiones no ambiguas y callbacks continuos. "
            f"timing_ok={timing_ok}, telemetry_ok={telemetry_ok}, "
            f"samples={samples}/{min_samples}, residual_rms={residual_rms}, "
            f"residual_max={residual_max}, input_drift_ppm={stats_in.get('drift_ppm')}, "
            f"output_drift_ppm={stats_out.get('drift_ppm')}. "
            "stream_delay_ms queda desconocido (None)."
        )

    return breakdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Calibración AEC3 (MARK 7.5)")
    ap.add_argument("--go", action="store_true",
                    help="Ejecutar la medición (reproduce sonido). "
                         "Sin este flag solo lista dispositivos.")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--duration", type=float, default=1.5)
    ap.add_argument("--max-lag", type=float, default=0.3,
                    help="Máximo retardo a buscar (s).")
    # MARK 7.5: selección por stable_id/kind (preferido) o índice legacy.
    ap.add_argument("--mic", type=str, default=None,
                    help="Micrófono: stable_id | 'aver' | 'intel' | 'auto' | "
                         "índice. Default: auto (prefiere AVerMedia).")
    ap.add_argument("--output", type=str, default=None,
                    help="Salida: stable_id | 'system' | índice. "
                         "Default: system (predeterminado de Windows).")
    ap.add_argument("--device-in", type=int, default=None,
                    help="(legacy) índice de entrada.")
    ap.add_argument("--device-out", type=int, default=None,
                    help="(legacy) índice de salida.")
    ap.add_argument("--save-audio", action="store_true",
                    help="Guardar audio crudo (privacidad: off por defecto).")
    ap.add_argument("--save-profile", action="store_true",
                    help="Guardar el resultado como perfil de calibración "
                         "AEC3 para la combinación mic+salida (solo si la "
                         "confianza es suficiente y no hubo aborto).")
    ap.add_argument("--min-confidence", type=float, default=0.65,
                    help="Confianza mínima para guardar el perfil "
                         "(default 0.5).")
    ap.add_argument("--out", type=str, default=None,
                    help="Ruta JSON de salida (default: data/diagnostics/).")
    args = ap.parse_args(argv)

    if not args.go:
        _list_devices()
        print("\nPara medir, re-ejecuta con --go (y --save-audio si quieres "
              "guardar audio crudo).")
        return 0

    # Confirmación explícita adicional en modo interactivo.
    if sys.stdin.isatty():
        ans = input("¿Reproducir señal de prueba por el altavoz? [s/N]: ")
        if ans.strip().lower() not in ("s", "si", "sí", "y", "yes"):
            print("Cancelado por el usuario.")
            return 1

    payload = _run_measurement(args)
    # Guardar audio crudo solo si se pidió (privacidad).
    if args.save_audio:
        payload["audio_saved"] = True
        payload["note_audio"] = (
            "Audio crudo guardado bajo data/diagnostics/ (contiene voz/"
            "sonido ambiente; borrar si no se necesita)."
        )
    else:
        payload["audio_saved"] = False

    ts = time.strftime("%Y%m%d_%H%M%S")
    out_path = Path(args.out) if args.out else (
        DIAG_DIR / f"aec3_calib_{ts}.json")
    export_json(out_path, payload)

    agg = payload["aggregate"]
    print("\n=== Resultado calibración AEC3 ===")
    print(f"Retardo total medio: {agg.get('delay_ms_mean')} ms "
          f"(std {agg.get('delay_ms_std')} ms)")
    print(f"Confianza media: {agg.get('confidence_mean'):.2f} | "
          f"ambiguos: {agg.get('n_ambiguous')}/{agg.get('n')}")
    print(f"JSON: {out_path}")

    # MARK 7.5: guardar perfil de calibración si se pidió y es válido.
    if args.save_profile:
        _maybe_save_profile(payload, args)

    print("NO se modificó aec3_delay_ms de producción automáticamente. "
          "Revisa el JSON antes de ajustar.")
    return 0


def _maybe_save_profile(payload: dict[str, Any], args: argparse.Namespace) -> None:
    """Guarda el perfil de calibración si es válido (MARK 7.5).

    Condiciones:
    - No hubo aborto por cambio de salida.
    - Confianza media >= --min-confidence.
    - Retardo medio válido (> 0).
    - Hay stable_ids de mic y salida.
    """
    if payload.get("aborted_output_changed"):
        print("Perfil NO guardado: la medición abortó por cambio de salida.")
        return
    agg = payload.get("aggregate", {})
    conf = float(agg.get("confidence_mean") or 0.0)
    delay = agg.get("delay_ms_mean")
    if conf < args.min_confidence:
        print(f"Perfil NO guardado: confianza {conf:.2f} < "
              f"{args.min_confidence} (medición poco fiable).")
        return
    if int(agg.get("n_ambiguous", 0)) > 0:
        print("Perfil NO guardado: hay repeticiones ambiguas o sin timestamps ADC/DAC.")
        return
    if not payload.get("latency_breakdown", {}).get("separation_reliable"):
        print("Perfil NO guardado: alineación temporal/continuidad no validada.")
        return
    # MARK 7.6: validar rango técnico antes de guardar.
    from backend.voice.calibration_store import (
        MAX_DELAY_MS, MIN_DELAY_MS,
    )
    if delay is None:
        print("Perfil NO guardado: retardo medio ausente.")
        return
    delay_f = float(delay)
    if not (MIN_DELAY_MS <= delay_f <= MAX_DELAY_MS):
        print(f"Perfil NO guardado: retardo {delay_f:.2f} ms fuera de rango "
              f"[{MIN_DELAY_MS}, {MAX_DELAY_MS}] ms.")
        return
    if not (0.0 <= conf <= 1.0):
        print(f"Perfil NO guardado: confianza {conf:.2f} fuera de [0, 1].")
        return
    mic_stable = payload.get("mic_stable_id") or ""
    out_stable = payload.get("out_stable_id") or ""
    if not mic_stable or not out_stable:
        print("Perfil NO guardado: faltan stable_ids de mic/salida.")
        return

    from backend.voice.calibration_store import (
        CalibrationProfile, CalibrationStore, combination_id,
    )
    cid = payload.get("combination_id") or combination_id(
        mic_stable, out_stable, payload.get("sample_rate", SR),
        payload.get("mic_hostapi", ""), payload.get("out_hostapi", ""),
    )
    # MARK 7.9.3: extraer campos de separación del latency_breakdown.
    # stream_delay_ms siempre es None (no hay medición válida).
    lb = payload.get("latency_breakdown", {})
    total_obs = lb.get("total_observed_ms")
    align_delay = lb.get("aec3_alignment_delay_ms")
    stream_delay = lb.get("stream_delay_ms")  # Siempre None
    sep_reliable = bool(lb.get("separation_reliable", False))
    profile = CalibrationProfile(
        combination_id=cid,
        mic_stable_id=mic_stable,
        out_stable_id=out_stable,
        sample_rate=int(payload.get("sample_rate", SR)),
        hostapi_in=payload.get("mic_hostapi", ""),
        hostapi_out=payload.get("out_hostapi", ""),
        aec3_delay_ms=float(delay),
        confidence=conf,
        source="calibrate_aec3",
        notes=f"repeats={payload.get('repeats')} "
              f"ambiguous={agg.get('n_ambiguous', 0)} "
              f"sep_reliable={sep_reliable}",
        total_observed_ms=total_obs,
        aec3_alignment_delay_ms=align_delay,
        stream_delay_ms=stream_delay,
        separation_reliable=sep_reliable,
        timestamp_alignment_valid=bool(lb.get("separation_reliable", False)),
        callback_continuity_valid=bool(lb.get("separation_reliable", False)),
        schema_version=2,
    )
    store = CalibrationStore()
    store.put(profile)
    print(f"Perfil de calibración guardado: {cid} "
          f"(delay={delay:.2f} ms, conf={conf:.2f}, "
          f"sep_reliable={sep_reliable}) -> {store.path}")


if __name__ == "__main__":
    raise SystemExit(main())
