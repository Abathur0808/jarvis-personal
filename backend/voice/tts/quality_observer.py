"""Local, observation-only speech quality measurement.

A Spanish recognizer cannot prove that a foreign language was spoken.
WER measures disagreement, including ASR errors. No retry or playback gate.
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import numpy as np

_MAX_WORDS = 2000
_MAX_AUDIO_SECONDS = 180


def words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", folded, flags=re.UNICODE)


def edit_distance(a, b):
    """Exact word-level Levenshtein distance, O(len(b)) memory."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        curr = [i]
        for j, y in enumerate(b, 1):
            curr.append(min(prev[j] + 1, curr[-1] + 1,
                            prev[j - 1] + (x != y)))
        prev = curr
    return prev[-1]


def compare(expected: str, observed: str) -> dict:
    a, b = words(expected), words(observed)
    if not a or max(len(a), len(b)) > _MAX_WORDS:
        return {"status": "inconclusive", "reason": "word_count_limit"}
    errors = edit_distance(a, b)
    wer = errors / len(a)
    # Provisional threshold, deliberately conservative. Not a confidence
    # score, not a language identifier, and never triggers a retry.
    if len(a) < 20:
        status = "inconclusive_short"
    elif not b:
        status = "review_empty_transcript"
    elif errors >= 8 and wer >= 0.35:
        status = "review_mismatch"
    else:
        status = "no_large_mismatch"
    return {"status": status, "expected_words": len(a),
            "observed_words": len(b), "word_edits": errors,
            "wer": round(wer, 4)}


def trace_complete(meta):
    session = meta.get("fish_session") or {}
    return bool(not meta.get("cancelled") and not meta.get("truncated")
                and session.get("clean_end") and not session.get("errors")
                and not session.get("reader_failed")
                and session.get("fragments_sent") == len(meta.get("fragments", []))
                and session.get("sent_after_reader_done", 0) == 0)


def read_audio(path):
    import soundfile as sf
    info = sf.info(path)
    if info.channels != 1 or info.samplerate <= 0 or info.frames <= 0:
        raise ValueError("Expected nonempty mono audio")
    if info.frames / info.samplerate > _MAX_AUDIO_SECONDS + 0.01:
        raise ValueError("Audio duration limit")
    data, rate = sf.read(path, dtype="float32")
    if not np.isfinite(data).all():
        raise ValueError("Nonfinite audio")
    return data, rate


def observe(folder: Path, engine_factory=None):
    started = time.perf_counter()
    process_start = time.process_time()
    trace_path = folder / "trace.json"
    live = trace_path.is_file()
    if live:
        meta = json.loads(trace_path.read_text(encoding="utf-8"))
        if not trace_complete(meta):
            return {"status": "inconclusive", "reason": "incomplete_fish_session"}
        expected = " ".join(f["text"] for f in meta["fragments"])
        names = ["fish_received.wav"]
    else:
        expected = (folder / "texto.txt").read_text(encoding="utf-8")
        names = ["fish_http.wav", "fish_ws.wav"]
    if not words(expected) or len(words(expected)) > _MAX_WORDS:
        return {"status": "inconclusive", "reason": "expected_text_limit"}

    if engine_factory is None:
        from backend.voice.stt.moonshine import MoonshineSTT
        engine_factory = lambda: MoonshineSTT("tiny")
    from backend.voice.tts.fish import _resample

    engine = engine_factory()
    results = {}
    try:
        t = time.perf_counter()
        engine.load()
        load_ms = (time.perf_counter() - t) * 1000
        for name in names:
            if not (folder / name).is_file():
                results[name] = {"status": "inconclusive", "reason": "missing_audio"}
                continue
            audio, rate = read_audio(folder / name)
            mono16 = _resample(audio, rate, 16000)
            t = time.perf_counter()
            transcript = engine.transcribe(mono16, sample_rate=16000)
            elapsed = time.perf_counter() - t
            results[name] = {**compare(expected, transcript),
                             "transcript": transcript,
                             "audio_seconds": round(len(audio) / rate, 3),
                             "stt_ms": round(elapsed * 1000, 2),
                             "realtime_factor": round(elapsed / (len(audio) / rate), 4)}
            if live and (folder / "player_input.wav").is_file():
                player, pr = read_audio(folder / "player_input.wav")
                results[name]["player_input_matches"] = (
                    rate == pr and np.array_equal(audio, player))
        return {"status": "observed", "model": "moonshine-tiny-es",
                "mode": "shadow_after_playback", "expected": expected,
                "results": results, "model_load_ms": round(load_ms, 2),
                "wall_ms": round((time.perf_counter() - started) * 1000, 2),
                "cpu_ms": round((time.process_time() - process_start) * 1000, 2),
                "note": "Mismatch is a review signal, not proof of a TTS hallucination or language change."}
    finally:
        engine.close()


def main():
    if len(sys.argv) != 2:
        print("Usage: python -m backend.voice.tts.quality_observer <diagnostic-folder>")
        return 2
    folder = Path(sys.argv[1]).resolve()
    if not folder.is_dir():
        print("Diagnostic folder not found")
        return 2
    try:
        report = observe(folder)
    except Exception as exc:
        report = {"status": "observer_error", "error_type": type(exc).__name__,
                  "error": str(exc)[:300]}
    path = folder / "quality.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"QUALITY: {path} ({report['status']})", flush=True)
    return int(report["status"] == "observer_error")


if __name__ == "__main__":
    raise SystemExit(main())
