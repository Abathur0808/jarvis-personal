"""Experimental local Moonshine STT. No microphone ownership or runtime wiring."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import numpy as np

from backend.voice.stt.base import STTError


class MoonshineSTT:
    name = "moonshine"

    def __init__(self, model_size: str = "small", *, model_path: str | Path | None = None):
        if model_size not in ("tiny", "small"):
            raise ValueError("Choose tiny or small streaming")
        self.model_size = model_size
        self.model_path = model_path
        self.last_transcribe_ms = 0.0
        self._model = None

    def load(self):
        if self._model is not None:
            return
        try:
            from moonshine_voice import ModelArch, Transcriber, get_model_for_language
            arch = (ModelArch.SMALL_STREAMING if self.model_size == "small"
                    else ModelArch.TINY_STREAMING)
            if self.model_path is None:
                path, actual = get_model_for_language("es", arch)
                if actual != arch:
                    raise STTError("Unexpected architecture from model catalog")
            else:
                path = str(self.model_path)
            self._model = Transcriber(model_path=path, model_arch=arch)
        except Exception as exc:
            raise STTError(f"Moonshine load failed: {exc}") from exc

    def is_ready(self):
        return self._model is not None

    def close(self):
        if self._model is not None:
            self._model.close()
            self._model = None

    def session(self, *, sample_rate: int, on_partial: Callable[[str], None] | None = None):
        """Use on a worker, NOT inside the sounddevice callback."""
        self.load()
        return MoonshineSession(self._model, sample_rate, on_partial)

    def transcribe(self, audio: np.ndarray, *, sample_rate: int, initial_prompt=None) -> str:
        # Compatibility with existing STTEngine. No prompting or keyword injection.
        if not np.asarray(audio).size:
            return ""
        self.load()
        start = time.perf_counter()
        with self.session(sample_rate=sample_rate) as session:
            for i in range(0, len(audio), max(1, sample_rate // 10)):
                session.feed(audio[i:i + max(1, sample_rate // 10)])
            result = session.finish()
        self.last_transcribe_ms = (time.perf_counter() - start) * 1000
        return result


class MoonshineSession:
    """One independent utterance; all native calls belong to one worker."""
    def __init__(self, model, sample_rate, on_partial=None):
        if sample_rate <= 0:
            raise ValueError("Invalid sample rate")
        self.sample_rate = sample_rate
        self._stream = model.create_stream(update_interval=0.25)
        self._finished = False
        self._error = None
        self._lines = {}
        self._on_partial = on_partial
        try:
            self._stream.add_listener(self._event)
            self._stream.start()
        except Exception:
            self._stream.close()
            raise

    def _event(self, event):
        if getattr(event, "error", None) is not None:
            self._error = str(event.error)
            return
        line = getattr(event, "line", None)
        if line is not None and line.text.strip():
            self._lines[line.line_id] = (line.start_time, line.text.strip())
            if self._on_partial:
                self._on_partial(self._text())

    def _text(self):
        return " ".join(text for _, text in sorted(self._lines.values(), key=lambda x: x[0]))

    def feed(self, audio):
        if self._finished:
            raise STTError("Session already finished")
        a = np.asarray(audio, dtype=np.float32)
        if a.ndim != 1 or not np.isfinite(a).all():
            raise STTError("Expected finite mono float32 PCM")
        if a.size:
            self._stream.add_audio(np.clip(a, -1, 1).tolist(), self.sample_rate)
        if self._error:
            raise STTError(self._error)

    def finish(self):
        if self._finished:
            raise STTError("Session already finished")
        self._finished = True
        transcript = self._stream.stop()
        if self._error:
            raise STTError(self._error)
        if transcript is None:
            raise STTError("Moonshine did not return final transcript")
        # Use the final document, not a concatenation of changing partials.
        return " ".join(line.text.strip() for line in transcript.lines if line.text.strip())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._stream.close()
