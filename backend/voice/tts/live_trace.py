"""Opt-in, bounded, local diagnostics for a live Fish streaming turn.

Capture decoded provider audio and audio submitted to play(), not the mic
or the hardware output. No new API calls. Disabled by default.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
import threading
import time
import uuid

import numpy as np

_ROOT = Path(__file__).resolve().parents[3]
_MAX_SECONDS = 180
_MAX_TURNS = 5
_MAX_FRAGMENTS = 200
_lock = threading.Lock()
_count = 0
_quality_slot = threading.Lock()


class FishLiveTrace:
    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._started = time.monotonic()
        self._audio = {"fish_received": [], "player_input": []}
        self._duration = {key: 0.0 for key in self._audio}
        self._events = []
        self._truncated = False
        self._observe = os.getenv("JARVIS_FISH_QUALITY_OBSERVE") == "1"

    @classmethod
    def maybe_start(cls, *, private: bool):
        global _count
        if private or not (os.getenv("JARVIS_FISH_LIVE_TRACE") == "1" or os.getenv("JARVIS_FISH_QUALITY_OBSERVE") == "1"):
            return None
        with _lock:
            if _count >= _MAX_TURNS:
                return None
            _count += 1
        return cls()

    def fragment(self, text):
        with self._lock:
            if self._closed:
                return
            if len(self._events) < _MAX_FRAGMENTS:
                self._events.append({"text": str(text)[:2000],
                                     "elapsed_s": time.monotonic() - self._started})
            else:
                self._truncated = True

    def audio(self, stage, data, rate):
        try:
            with self._lock:
                if self._closed:
                    return
                rate = int(rate)
                if rate <= 0:
                    return
                left = max(0, int((_MAX_SECONDS - self._duration[stage]) * rate))
                if not left:
                    self._truncated = True
                    return
                copied = np.asarray(data[:left], dtype=np.float32).copy()
                self._audio[stage].append((copied, rate))
                self._duration[stage] += copied.size / rate
                if copied.size < data.size:
                    self._truncated = True
        except Exception:
            # Diagnostics must not interfere with voice.
            self._truncated = True

    def finish(self, *, private, cancelled, session):
        with self._lock:
            self._closed = True
            audio, events = self._audio, self._events
            truncated = self._truncated
        if private:
            return
        if not any(audio.values()):
            return

        def write():
            try:
                import soundfile as sf
                folder = (_ROOT / "data" / "diagnostics" /
                          ("fish_live_" + time.strftime("%Y%m%d_%H%M%S") +
                           "_" + uuid.uuid4().hex[:6]))
                folder.mkdir(parents=True, exist_ok=False)
                for stage, blocks in audio.items():
                    if not blocks:
                        continue
                    # Preserve exact samples at native rate. Separate files
                    # for mixed-rate turns, rather than silently resampling.
                    rates = {rate for _, rate in blocks}
                    if len(rates) == 1:
                        sf.write(folder / (stage + ".wav"),
                                 np.concatenate([a for a, _ in blocks]),
                                 blocks[0][1], subtype="PCM_16")
                    else:
                        for i, (a, rate) in enumerate(blocks):
                            sf.write(folder / f"{stage}_{i:03d}.wav",
                                     a, rate, subtype="PCM_16")
                meta = {"fragments": events, "cancelled": cancelled,
                        "truncated": truncated, "fish_session": session,
                        "blocks": {key: [{"samples": int(a.size), "rate": sr}
                                         for a, sr in blocks]
                                   for key, blocks in audio.items()}}
                (folder / "trace.json").write_text(
                    json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"FISH LIVE TRACE: {folder}", flush=True)
                if self._observe and not cancelled and not truncated:
                    _run_quality_observer(folder)
            except Exception as exc:
                print(f"FISH LIVE TRACE ERROR: {type(exc).__name__}", flush=True)

        threading.Thread(target=write, name="fish-live-trace-writer",
                         daemon=True).start()

def _run_quality_observer(folder: Path) -> None:
    """Called only by the trace writer after playback; never queue jobs."""
    report = folder / "quality.json"
    if not _quality_slot.acquire(blocking=False):
        report.write_text(json.dumps({"status": "skipped_busy"}), encoding="utf-8")
        return
    try:
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        # Separate process: separate model instance and native handles.
        # No shell, no network synthesis, bounded wall-clock time.
        result = subprocess.run(
            [sys.executable, "-m", "backend.voice.tts.quality_observer", str(folder)],
            cwd=str(_ROOT), timeout=120, creationflags=flags,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
        if result.returncode and not report.exists():
            report.write_text(json.dumps({"status": "observer_error",
                                          "returncode": result.returncode}), encoding="utf-8")
    except subprocess.TimeoutExpired:
        report.write_text(json.dumps({"status": "observer_timeout"}), encoding="utf-8")
    except Exception as exc:
        report.write_text(json.dumps({"status": "observer_error",
                                      "error_type": type(exc).__name__}), encoding="utf-8")
    finally:
        _quality_slot.release()
