"""Offline A/B lab. Records locally; never calls JARVIS or modifies its config."""
from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
from pathlib import Path

import numpy as np
import sounddevice as sd

from backend.voice.stt.moonshine import MoonshineSTT
from backend.voice.stt.whisper import FasterWhisperSTT

CASES = [
    ("wake", 4, "Yarbis"),
    ("short", 7, "Yarbis, háblame del club deportivo Cobreloa de Chile."),
    ("long", 25, "Yarbis, quiero que me expliques con palabras sencillas cómo funciona la inteligencia artificial, cuáles son sus ventajas y sus riesgos, y cómo podríamos utilizarla para mejorar mi asistente personal sin consumir demasiados recursos del computador."),
    ("silence", 5, ""),
]


def words(s):
    return re.findall(r"\w+", unicodedata.normalize("NFC", s).lower())


def wer(expected, result):
    a, b = words(expected), words(result)
    if not a:
        return None
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j-1] + (x != y)))
        row = nxt
    return round(row[-1] / len(a), 4)


def capture(device):
    info = sd.query_devices(device, "input")
    rate = int(info["default_samplerate"])
    print(f"Entrada: {info['name']} ({rate} Hz). No cambia ajustes de Windows.")
    clips = []
    for name, duration, expected in CASES:
        input(f"\n{name}: {expected or 'Permanece en silencio'}\nENTER para grabar {duration}s; habla después de GRABANDO.")
        print("GRABANDO", flush=True)
        audio = sd.rec(duration * rate, samplerate=rate, channels=1,
                       dtype="float32", device=device, blocking=True).ravel()
        print("FIN", flush=True)
        clips.append((name, expected, audio.copy(), rate))
    return clips


def measure(engine, name, expected, audio, rate, streaming):
    duration = len(audio) / rate
    cpu_start = time.process_time()
    start = time.perf_counter()
    first_partial = None
    if streaming:
        def partial(text):
            nonlocal first_partial
            if text and first_partial is None:
                first_partial = time.perf_counter() - start
        with engine.session(sample_rate=rate, on_partial=partial) as session:
            chunk = max(1, rate // 10)
            # Real-time replay, same PCM for every engine. Any processing
            # backlog remains included in post-input latency.
            for i in range(0, len(audio), chunk):
                end = min(len(audio), i + chunk)
                time.sleep(max(0, start + end / rate - time.perf_counter()))
                session.feed(audio[i:end])
            result = session.finish()
        elapsed = time.perf_counter() - start
        post_ms = max(0, elapsed - duration) * 1000
    else:
        result = engine.transcribe(audio, sample_rate=rate)
        elapsed = time.perf_counter() - start
        post_ms = elapsed * 1000
    return dict(case=name, reference=expected, transcript=result,
                audio_s=duration, post_input_ms=round(post_ms, 1),
                first_partial_ms=None if first_partial is None else round(first_partial * 1000, 1),
                process_cpu_ms=round((time.process_time() - cpu_start) * 1000, 1),
                wer=wer(expected, result), false_text=bool(result.strip()) if not expected else None)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--device", type=int, default=None, help="Optional sounddevice index")
    p.add_argument("--whisper-model-dir", type=Path, required=True)
    p.add_argument("--engine", choices=["all", "whisper", "tiny", "small"], default="all")
    args = p.parse_args()
    clips = capture(args.device)
    names = ["whisper", "tiny", "small"] if args.engine == "all" else [args.engine]
    for name in names:
        print(f"\nLoading {name} (first run may download the model)", flush=True)
        engine = (FasterWhisperSTT("small", device="cpu", compute_type="int8",
                                  download_root=args.whisper_model_dir)
                  if name == "whisper" else MoonshineSTT(name))
        try:
            start = time.perf_counter()
            engine.load()
            print(f"Model load: {time.perf_counter() - start:.2f}s", flush=True)
            # Warmup is excluded from measured clips.
            engine.transcribe(np.zeros(16000, dtype=np.float32), sample_rate=16000)
            for clip in clips:
                row = measure(engine, *clip, streaming=name != "whisper")
                print(json.dumps({"engine": name, **row}, ensure_ascii=False), flush=True)
        except Exception as exc:
            print(json.dumps({"engine": name, "error": str(exc)}, ensure_ascii=False), flush=True)
        finally:
            if hasattr(engine, "close"):
                engine.close()
            del engine


if __name__ == "__main__":
    main()
