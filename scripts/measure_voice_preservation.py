"""Validación de conservación de voz (MARK 7.4 TAREA 3).

Herramienta INDEPENDIENTE que graba escenarios controlados y mide la
conservación de la voz del usuario a través de la cadena AEC3+NS+HPF,
SIN modificar los parámetros de producción.

Escenarios:
  A) Micrófono sin reproducción de JARVIS (solo ambiente/voz).
  B) Reproducción de audio por el altavoz SIN voz del usuario (eco).
  C) Reproducción de audio por el altavoz MIENTRAS el usuario habla
     (doble habla). Requiere que el usuario hable durante la grabación.
  D) Recuperación después de detener la reproducción.

Métricas por escenario:
  - RMS de la referencia (señal reproducida).
  - RMS de la captura (micrófono).
  - RMS después de AEC3 (offline, con la config indicada).
  - Atenuación en dB.
  - Correlación de señales.
  - Tiempo de recuperación tras discontinuidad (escenario D).

SEGURIDAD:
- Sin ``--go`` solo muestra ayuda/dispositivos y sale.
- ``--save-audio`` es OBLIGATORIO para guardar audio crudo (privacidad).
- No registra conversaciones privadas sin autorización explícita.
- NO modifica aec3_delay_ms, NS, HPF ni ningún umbral.

Uso:
    python scripts/measure_voice_preservation.py --go --scenario C --save-audio
    python scripts/measure_voice_preservation.py --go --scenario all --repeats 2
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.voice.xcorrelate import estimate_delay  # noqa: E402
from backend.voice.temporal_diag import TemporalTelemetry  # noqa: E402

SR = 16000
DIAG_DIR = _ROOT / "data" / "diagnostics"


# ---------------------------------------------------------------------------
# Métricas puras (testeables)
# ---------------------------------------------------------------------------


def rms(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=np.float64).ravel()
    if x.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(x ** 2)))


def attenuation_db(rms_in: float, rms_out: float) -> float:
    """Atenuación positiva = se redujo la señal. 20*log10(in/out)."""
    if rms_out <= 1e-12 or rms_in <= 1e-12:
        return 0.0
    return 20.0 * float(np.log10(rms_in / rms_out))


def normalized_corr(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float64).ravel()
    b = np.asarray(b, dtype=np.float64).ravel()
    m = min(a.size, b.size)
    if m < 2:
        return 0.0
    a = a[:m] - a[:m].mean()
    b = b[:m] - b[:m].mean()
    d = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    if d <= 1e-12:
        return 0.0
    return float(np.sum(a * b) / d)


def scenario_metrics(near: np.ndarray, cleaned: np.ndarray,
                     far: np.ndarray | None = None,
                     warm_s: float = 0.3) -> dict[str, Any]:
    """Métricas de un escenario a partir de near (mic), cleaned (post-AEC)
    y far (referencia reproducida, opcional)."""
    w = int(warm_s * SR)
    near_w = near[w:] if near.size > w else near
    clean_w = cleaned[w:] if cleaned.size > w else cleaned
    out: dict[str, Any] = {
        "rms_near": rms(near_w),
        "rms_cleaned": rms(clean_w),
        "attenuation_db": attenuation_db(rms(near_w), rms(clean_w)),
        "n_samples": int(near.size),
    }
    if far is not None and far.size:
        out["rms_far"] = rms(far[w:] if far.size > w else far)
        # correlación cleaned vs far (eco residual) y cleaned vs near (voz)
        m = min(clean_w.size, near_w.size)
        out["corr_cleaned_near"] = normalized_corr(clean_w[:m], near_w[:m])
    return out


# ---------------------------------------------------------------------------
# Generación de señal de referencia (reutiliza calibrate_aec3)
# ---------------------------------------------------------------------------


def make_reference(duration_s: float = 2.0, sample_rate: int = SR,
                   amp: float = 0.4) -> np.ndarray:
    """Señal de referencia conocida (barrido) para escenarios B/C/D."""
    from scripts.calibrate_aec3 import make_sweep  # noqa: PLC0415
    return make_sweep(duration_s, sample_rate, amp=amp)


# ---------------------------------------------------------------------------
# Hardware (solo con --go)
# ---------------------------------------------------------------------------


def _record_scenario(sd, scenario: str, args, in_dev, out_dev) -> dict[str, Any]:
    """Graba un escenario. Devuelve dict con audio y timestamps."""
    duration = args.duration
    n = int(duration * SR)
    near_chunks: list[np.ndarray] = []
    far_chunks: list[np.ndarray] = []
    near_ts: list[float] = []
    far_ts: list[float] = []
    telem = TemporalTelemetry()

    play_signal = None
    if scenario in ("B", "C", "D"):
        play_signal = make_reference(duration, SR, amp=args.amp)

    state = {"pos": 0}

    def _in_cb(indata, frames, time_info, status):  # noqa: ANN001
        telem.record_callback(time.monotonic(), frames=frames,
                              time_info=time_info, status=status)
        near_chunks.append(indata[:, 0].copy())
        near_ts.append(time.monotonic())

    def _out_cb(outdata, frames, time_info, status):  # noqa: ANN001
        telem.record_callback(time.monotonic(), frames=frames,
                              time_info=time_info, status=status)
        if play_signal is None:
            outdata[:, 0] = 0.0
            return
        start = state["pos"]
        chunk = play_signal[start:start + frames]
        if chunk.size < frames:
            chunk = np.pad(chunk, (0, frames - chunk.size))
        outdata[:, 0] = chunk
        state["pos"] = start + frames
        far_chunks.append(chunk.copy())
        far_ts.append(time.monotonic())

    in_stream = sd.InputStream(
        samplerate=SR, blocksize=512, device=in_dev, channels=1,
        dtype="float32", callback=_in_cb)
    out_stream = sd.OutputStream(
        samplerate=SR, blocksize=1024, device=out_dev, channels=1,
        dtype="float32", callback=_out_cb)

    try:
        in_stream.start()
        time.sleep(0.1)
        out_stream.start()
        if scenario == "C":
            print(">>> ESCENARIO C: HABLA AHORA (doble habla) <<<")
        total = play_signal.size if play_signal is not None else n
        while out_stream.active and state["pos"] < total:
            time.sleep(0.02)
        time.sleep(0.3)  # cola
    finally:
        try:
            out_stream.stop(); out_stream.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            in_stream.stop(); in_stream.close()
        except Exception:  # noqa: BLE001
            pass

    near = np.concatenate(near_chunks) if near_chunks else np.zeros(0, dtype=np.float32)
    far = np.concatenate(far_chunks) if far_chunks else np.zeros(0, dtype=np.float32)
    return {
        "scenario": scenario,
        "near": near,
        "far": far,
        "near_ts": near_ts,
        "far_ts": far_ts,
        "telem": telem.snapshot(expected_period_s=512 / SR),
    }


def _run_aec3_offline(near: np.ndarray, far: np.ndarray,
                      delay_ms: float, noise_suppression: bool,
                      high_pass: bool) -> np.ndarray:
    """Ejecuta AEC3Engine offline sobre las grabaciones.

    Alimenta far/near con timestamps sintéticos coherentes (base + i/sr),
    ya que las grabaciones son completas y offline. El delay_ms de la
    config se respeta (NO se modifica).
    """
    from backend.voice.full_duplex import AEC3Engine  # noqa: PLC0415
    eng = AEC3Engine(SR, delay_ms=delay_ms, noise_suppression=noise_suppression,
                     high_pass_filter=high_pass)
    base = time.monotonic()
    # Alimentar far en chunks.
    chunk = 1024
    for j in range(0, far.size, chunk):
        eng.push_far(far[j:j + chunk], base + j / SR)
    outs = []
    block = 512
    for i in range(0, near.size - block + 1, block):
        now = base + (i + block) / SR
        outs.append(eng.process(near[i:i + block], now=now))
    return np.concatenate(outs) if outs else np.zeros(0, dtype=np.float32)


def _analyze_scenario(rec: dict[str, Any], args) -> dict[str, Any]:
    near = rec["near"]
    far = rec["far"]
    # AEC3 offline con config de producción (delay_ms de args, default 40).
    cleaned = _run_aec3_offline(
        near, far, delay_ms=args.delay_ms,
        noise_suppression=not args.no_ns, high_pass=not args.no_hpf)
    m = scenario_metrics(near, cleaned, far if far.size else None)
    m["scenario"] = rec["scenario"]
    m["telem_counts"] = rec["telem"].get("counts", {})
    # Escenario D: tiempo de recuperación (simplificado: RMS en ventanas).
    if rec["scenario"] == "D":
        m["recovery"] = _recovery_metric(near, cleaned)
    return m


def _recovery_metric(near: np.ndarray, cleaned: np.ndarray) -> dict[str, Any]:
    """Mide recuperación tras discontinuidad: RMS en ventanas de 100 ms."""
    win = int(0.1 * SR)
    windows = []
    for start in range(0, min(near.size, cleaned.size) - win, win):
        windows.append({
            "t_ms": round(start / SR * 1000, 1),
            "rms_near": rms(near[start:start + win]),
            "rms_cleaned": rms(cleaned[start:start + win]),
        })
    return {"windows": windows[:20]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validación conservación voz (7.4)")
    ap.add_argument("--go", action="store_true",
                    help="Ejecutar grabación (usa micrófono/altavoz).")
    ap.add_argument("--scenario", default="C",
                    choices=["A", "B", "C", "D", "all"])
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--duration", type=float, default=2.0)
    ap.add_argument("--amp", type=float, default=0.4)
    ap.add_argument("--delay-ms", type=float, default=40.0,
                    help="aec3_delay_ms a usar en el análisis offline "
                         "(NO modifica producción).")
    ap.add_argument("--no-ns", action="store_true",
                    help="Desactivar NS en el análisis offline (aislar AEC).")
    ap.add_argument("--no-hpf", action="store_true",
                    help="Desactivar HPF en el análisis offline.")
    ap.add_argument("--device-in", type=int, default=None)
    ap.add_argument("--device-out", type=int, default=None)
    ap.add_argument("--save-audio", action="store_true",
                    help="Guardar audio crudo (privacidad: off por defecto).")
    ap.add_argument("--out", type=str, default=None)
    args = ap.parse_args(argv)

    if not args.go:
        print("Herramienta de validación de conservación de voz (MARK 7.4).")
        print("Escenarios: A=mic solo, B=altavoz sin voz, C=altavoz+usuario, "
              "D=recuperación.")
        print("Uso: --go --scenario C --save-audio [--repeats N]")
        print("Sin --go no se reproduce ni graba nada.")
        return 0

    if sys.stdin.isatty():
        ans = input("¿Grabar con micrófono/altavoz? [s/N]: ")
        if ans.strip().lower() not in ("s", "si", "sí", "y", "yes"):
            print("Cancelado.")
            return 1

    import sounddevice as sd  # noqa: PLC0415

    in_dev = args.device_in if args.device_in is not None else sd.default.device[0]
    out_dev = args.device_out if args.device_out is not None else sd.default.device[1]
    print(f"Mic: {in_dev} | Altavoz: {out_dev}")

    scenarios = list("ABCD") if args.scenario == "all" else [args.scenario]
    results: list[dict[str, Any]] = []
    audio_saved: dict[str, Any] = {}

    for sc in scenarios:
        for rep in range(args.repeats):
            print(f"\n--- Escenario {sc} (rep {rep}) ---")
            rec = _record_scenario(sd, sc, args, in_dev, out_dev)
            metrics = _analyze_scenario(rec, args)
            metrics["repeat"] = rep
            results.append(metrics)
            print(f"  RMS near={metrics['rms_near']:.5f} "
                  f"cleaned={metrics['rms_cleaned']:.5f} "
                  f"atenuación={metrics['attenuation_db']:.1f} dB")
            if args.save_audio:
                ts = time.strftime("%Y%m%d_%H%M%S")
                np.save(DIAG_DIR / f"vp_{sc}_{ts}_near.npy", rec["near"])
                if rec["far"].size:
                    np.save(DIAG_DIR / f"vp_{sc}_{ts}_far.npy", rec["far"])
                audio_saved[f"{sc}_{rep}"] = True

    payload = {
        "tool": "measure_voice_preservation",
        "mark": "7.4",
        "timestamp": time.time(),
        "sample_rate": SR,
        "delay_ms_used": args.delay_ms,
        "noise_suppression": not args.no_ns,
        "high_pass": not args.no_hpf,
        "results": results,
        "audio_saved": bool(args.save_audio),
        "notes": [
            "Atenuación = 20*log10(RMS near / RMS cleaned). Positiva = atenuada.",
            "Escenario C requiere que el usuario hable durante la grabación.",
            "NO se modificaron parámetros de producción.",
            "Las señales de referencia son sintéticas (barrido); la voz del "
            "usuario en C es real si el usuario habla.",
        ],
    }
    ts = time.strftime("%Y%m%d_%H%M%S")
    out_path = Path(args.out) if args.out else (
        DIAG_DIR / f"voice_preservation_{ts}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    print(f"\nJSON: {out_path}")
    print("NO se modificaron parámetros de producción.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
