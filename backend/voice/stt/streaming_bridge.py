"""Bounded, opt-in streaming STT bridge. Native calls run on one worker."""
from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(eq=False)
class Ticket:
    sample_rate: int
    blocks: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=128))
    cancelled: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    samples: int = 0
    text: str = ""
    error: str | None = None

    def abort(self, reason: str):
        self.error = reason
        self.cancelled.set()
        self.done.set()

    def append(self, block):
        if self.cancelled.is_set():
            return
        try:
            self.blocks.put_nowait(block.copy())
            self.samples += len(block)
        except queue.Full:
            self.abort("stream_queue_overflow")

    def seal(self):
        if not self.cancelled.is_set():
            try:
                self.blocks.put_nowait(None)
            except queue.Full:
                self.abort("stream_queue_overflow")

    def resolve(self, timeout: float = 0.75):
        if not self.done.wait(timeout):
            self.abort("stream_finalization_timeout")
        if self.cancelled.is_set() or self.error:
            raise RuntimeError(self.error or "stream_cancelled")
        return self.text


class StreamingSTTBridge:
    def __init__(self, engine):
        self.engine = engine
        self._jobs: queue.Queue = queue.Queue(maxsize=1)
        self._shutdown = threading.Event()
        self._ready = threading.Event()
        self._thread = None
        self._capture: Ticket | None = None
        self._token = None
        self._active: Ticket | None = None
        self.error = None
        self.completed = 0
        self.fallbacks = 0
        self.last_engine = "whisper"

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="jarvis-moonshine", daemon=True)
            self._thread.start()

    def abort_capture(self):
        # Keep the old ticket isolated, even if the worker is still processing it.
        ticket = self._capture
        self._capture = None
        self._token = None
        if ticket is not None:
            ticket.abort("capture_reset")

    def observe(self, *, before, after, event, block, segment, allowed, sample_rate):
        """Only accept the exact VAD buffer identity; reset/mismatch falls back."""
        if not allowed:
            self.abort_capture()
            return None
        if event == "speech_start":
            self.abort_capture()
            if not self._ready.is_set() or self._shutdown.is_set() or after is None:
                return None
            ticket = Ticket(sample_rate)
            try:
                self._jobs.put_nowait(ticket)
            except queue.Full:
                return None
            self._capture, self._token = ticket, after
        ticket = self._capture
        if ticket is None:
            return None
        if event != "speech_start" and before is not self._token:
            self.abort_capture()
            return None
        if event != "speech_end" and after is not self._token:
            self.abort_capture()
            return None
        ticket.append(block)
        if event != "speech_end":
            return None
        self._capture = None
        self._token = None
        if segment is None or ticket.samples != len(segment):
            ticket.abort("segment_mismatch")
            return None
        ticket.seal()
        return ticket

    def _run(self):
        try:
            self.engine.load()
            self._ready.set()
            while not self._shutdown.is_set():
                try:
                    ticket = self._jobs.get(timeout=0.1)
                except queue.Empty:
                    continue
                self._active = ticket
                try:
                    if ticket.cancelled.is_set():
                        continue
                    with self.engine.session(sample_rate=ticket.sample_rate) as session:
                        while not ticket.cancelled.is_set() and not self._shutdown.is_set():
                            try:
                                block = ticket.blocks.get(timeout=2)
                            except queue.Empty:
                                ticket.abort("stream_input_timeout")
                                break
                            if block is None:
                                result = session.finish()
                                if not ticket.cancelled.is_set():
                                    ticket.text = result
                                    self.completed += 1
                                    ticket.done.set()
                                break
                            session.feed(block)
                except Exception as exc:
                    ticket.abort(str(exc)[:160])
                finally:
                    if not ticket.done.is_set():
                        ticket.abort("stream_stopped")
                    self._active = None
        except Exception as exc:
            self.error = str(exc)[:200]
        finally:
            self._ready.clear()
            try:
                self.engine.close()
            except Exception:
                pass

    def close(self):
        self._shutdown.set()
        self.abort_capture()
        if self._active is not None:
            self._active.abort("shutdown")
        # Never free native handles from another thread.
        if self._thread is not None:
            self._thread.join(timeout=1)

    def status(self):
        return {"requested": "moonshine", "model": self.engine.model_size,
                "ready": self._ready.is_set(), "error": self.error,
                "last_engine": self.last_engine, "completed": self.completed,
                "fallbacks": self.fallbacks}
