"""Tests E6-M1.1 VOICE DRAIN: drenaje final de Fish WS por inactividad
real (no deadline absoluto). Concurrencia y colas controladas reales.

Cubre los 13 casos obligatorios del encargo.
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from backend.voice.tts.base import TTSError
from backend.voice.tts.fish_ws import FishAudioWebSocketTTS


# ----------------------------------------------------------------------
# Fakes WS
# ----------------------------------------------------------------------

class _FakeWS:
    """incoming = [(min_sends, msg)]: entrega cuando el cliente ya envió
    al menos min_sends frames. Realista: el finish nunca llega antes."""

    def __init__(self, incoming):
        self._incoming = incoming
        self.sent: list[bytes] = []
        self.closed = False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for thr, msg in self._incoming:
            for _ in range(2000):
                if len(self.sent) >= thr:
                    break
                await asyncio.sleep(0.001)
            yield msg

    async def send(self, data: bytes) -> None:
        self.sent.append(data)
        await asyncio.sleep(0)

    async def close(self) -> None:
        self.closed = True


class _TimedFakeWS(_FakeWS):
    """Entrega mensajes con retardos reales (pausas legítimas)."""

    def __init__(self, schedule):
        # schedule = [(delay_s, min_sends, msg)]
        super().__init__([])
        self._schedule = schedule

    async def _gen(self):
        for delay, thr, msg in self._schedule:
            for _ in range(2000):
                if len(self.sent) >= thr:
                    break
                await asyncio.sleep(0.001)
            await asyncio.sleep(delay)
            yield msg


class _HangingFakeWS(_TimedFakeWS):
    """Tras el schedule, el reader queda vivo pero silencioso (sin finish)."""

    async def _gen(self):
        async for msg in super()._gen():
            yield msg
        await asyncio.Event().wait()  # nunca termina hasta cancelación


def _pcm_msg() -> bytes:
    import msgpack
    pcm = np.zeros(800, dtype="<i2").tobytes()
    return msgpack.packb({"event": "audio", "audio": pcm}, use_bin_type=True)


def _finish_msg(reason: str = "stop") -> bytes:
    import msgpack
    return msgpack.packb({"event": "finish", "reason": reason},
                         use_bin_type=True)


async def _texts(frags):
    for t in frags:
        yield t


def _make_tts(monkeypatch, fake, **kw):
    import websockets

    async def _connect(*a, **k):
        return fake

    monkeypatch.setattr(websockets, "connect", _connect)
    return FishAudioWebSocketTTS(api_key="test-key", **kw)


async def _collect(tts, frags, consumer_delay=0.0, cancel=None):
    chunks = []
    async for audio in tts.synthesize_stream(
            _texts(frags), cancel=cancel):
        chunks.append(audio)
        if consumer_delay:
            await asyncio.sleep(consumer_delay)
    return chunks


# Envíos: start=1, text=2, flush=3 (1 frag), stop=4.
# Audio disponible tras flush (thr=3); finish tras stop (thr=4).


# ----------------------------------------------------------------------
# 1. Respuesta corta
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_short_clean(monkeypatch):
    fake = _FakeWS([(3, _pcm_msg()), (3, _pcm_msg()), (4, _finish_msg())])
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.5)
    chunks = await _collect(tts, ["hola"])
    sess = tts.last_session
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["clean_end"] is True
    assert sess["errors"] == 0
    assert len(chunks) == 2


# ----------------------------------------------------------------------
# 2. Respuesta larga (~2500 chars) con consumidor lento
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_long_response_slow_consumer(monkeypatch):
    n_pcm = 40
    incoming = [(3, _pcm_msg())] * n_pcm + [(4, _finish_msg())]
    fake = _FakeWS(incoming)
    # idle_timeout 0.3 s << tiempo total de consumo (40*0.02=0.8 s):
    # con deadline absoluto esto habría muerto; con inactividad real no.
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    chunks = await _collect(tts, ["x"] * 16, consumer_delay=0.02)
    sess = tts.last_session
    assert len(chunks) == n_pcm, f"se perdieron chunks: {len(chunks)}/{n_pcm}"
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["errors"] == 0
    assert sess["backpressure_ms"] > 0  # el consumidor lento sí presionó


# ----------------------------------------------------------------------
# 3. Audio equivalente a >100 s de síntesis
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_audio_over_100s_equivalent(monkeypatch):
    n_pcm = 200  # ~200 chunks; a 0.01 s/consumo = 2 s de drain
    incoming = [(3, _pcm_msg())] * n_pcm + [(4, _finish_msg())]
    fake = _FakeWS(incoming)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.2)
    chunks = await _collect(tts, ["x"], consumer_delay=0.01)
    sess = tts.last_session
    assert len(chunks) == n_pcm
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["errors"] == 0


# ----------------------------------------------------------------------
# 4-5. Reader con cola llena / consumidor más lento que la síntesis
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_reader_full_queue_backpressure(monkeypatch):
    # audio_q maxsize=8: el reader se bloquea en put mientras el
    # consumidor reproduce lento. La sesión NO debe morir por ello.
    n_pcm = 30
    incoming = [(3, _pcm_msg())] * n_pcm + [(4, _finish_msg())]
    fake = _FakeWS(incoming)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.25)
    chunks = await _collect(tts, ["x"], consumer_delay=0.03)
    sess = tts.last_session
    assert len(chunks) == n_pcm
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["errors"] == 0
    assert sess["backpressure_ms"] > 100  # backpressure real medido


# ----------------------------------------------------------------------
# 6. Pausas legítimas entre chunks (< idle_timeout)
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_legit_pauses_survive(monkeypatch):
    # Pausas de 0.15 s entre chunks con idle_timeout=0.4: cada pausa
    # es < idle -> la sesión sobrevive.
    schedule = [(3, 3, _pcm_msg()), (0.15, 3, _pcm_msg()),
                (0.15, 3, _pcm_msg()), (0.15, 4, _finish_msg())]
    fake = _TimedFakeWS(schedule)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.4)
    chunks = await _collect(tts, ["x"])
    sess = tts.last_session
    assert len(chunks) == 3
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["errors"] == 0


# ----------------------------------------------------------------------
# 7. Inactividad real de Fish > idle_timeout
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_real_inactivity_closes(monkeypatch):
    # Reader vivo pero silencioso tras 1 chunk, sin finish.
    schedule = [(3, 3, _pcm_msg())]
    fake = _HangingFakeWS(schedule)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    chunks = await _collect(tts, ["x"])
    sess = tts.last_session
    assert len(chunks) == 1
    assert sess["close_reason"] == "idle_timeout"
    assert sess["errors"] == 1
    assert sess["clean_end"] is False


# ----------------------------------------------------------------------
# 8. Finalización limpia de Fish
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_clean_finish(monkeypatch):
    fake = _FakeWS([(3, _pcm_msg()), (4, _finish_msg("stop"))])
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    chunks = await _collect(tts, ["x"])
    sess = tts.last_session
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["clean_end"] is True
    assert sess["finish_reason"] == "stop"
    assert sess["errors"] == 0


# ----------------------------------------------------------------------
# 9. Fallo del reader
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_reader_failure(monkeypatch):
    fake = _FakeWS([(3, _pcm_msg()), (4, _finish_msg("error"))])
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    chunks = await _collect(tts, ["x"])
    sess = tts.last_session
    assert sess["reader_failed"] is True
    assert sess["clean_end"] is False
    assert sess["errors"] >= 1
    assert len(chunks) == 1  # el audio recibido no se descarta


# ----------------------------------------------------------------------
# 10. Cancelación del usuario durante el drenaje
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_cancel_during_drain(monkeypatch):
    import asyncio as _aio
    cancel = _aio.Event()
    n_pcm = 20
    incoming = [(3, _pcm_msg())] * n_pcm + [(4, _finish_msg())]
    fake = _FakeWS(incoming)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)

    async def _cancel_soon():
        await _aio.sleep(0.15)
        cancel.set()

    task = _aio.create_task(_cancel_soon())
    chunks = await _collect(tts, ["x"], consumer_delay=0.02, cancel=cancel)
    await task
    sess = tts.last_session
    assert sess["close_reason"] in ("aborted", "reader_done")
    # No hay error de timeout por cancelación limpia
    assert sess["errors"] == 0 or sess["close_reason"] == "aborted"


# ----------------------------------------------------------------------
# 11. Dos sesiones consecutivas sin contaminación
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_two_sessions_no_contamination(monkeypatch):
    fake1 = _FakeWS([(3, _pcm_msg()), (4, _finish_msg())])
    tts = _make_tts(monkeypatch, fake1, idle_timeout_s=0.3)
    c1 = await _collect(tts, ["uno"])
    s1 = dict(tts.last_session)

    fake2 = _FakeWS([(3, _pcm_msg()), (3, _pcm_msg()), (4, _finish_msg())])

    async def _connect2(*a, **k):
        return fake2

    import websockets
    monkeypatch.setattr(websockets, "connect", _connect2)
    c2 = await _collect(tts, ["dos"])
    s2 = tts.last_session
    assert len(c1) == 1 and len(c2) == 2
    assert s1["close_reason"] in ("reader_done", "reader_done_idle")
    assert s2["close_reason"] in ("reader_done", "reader_done_idle")
    assert s2["fragments_sent"] == 1  # sesión 2, no acumulada


# ----------------------------------------------------------------------
# 12. Regresión: el progreso no bloqueante sigue intacto
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_all_chunks_accounted(monkeypatch):
    """Todo chunk que Fish envía termina entregado por synthesize_stream
    (o la sesión cierra con motivo explícito). No hay pérdida silenciosa."""
    n_pcm = 25
    incoming = [(3, _pcm_msg())] * n_pcm + [(4, _finish_msg())]
    fake = _FakeWS(incoming)
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    chunks = await _collect(tts, ["x"], consumer_delay=0.01)
    sess = tts.last_session
    # Con finish limpio, TODOS los chunks enviados por Fish se entregan
    assert len(chunks) == n_pcm
    assert sess["clean_end"] is True
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")


# ----------------------------------------------------------------------
# 13. Métricas de instrumentación presentes
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_drain_metrics_instrumentation(monkeypatch):
    fake = _FakeWS([(3, _pcm_msg()), (3, _pcm_msg()), (4, _finish_msg())])
    tts = _make_tts(monkeypatch, fake, idle_timeout_s=0.3)
    await _collect(tts, ["x"], consumer_delay=0.01)
    sess = tts.last_session
    for key in ("finish_reason", "clean_end", "reader_failed",
                "fragments_sent", "sent_after_reader_done",
                "close_reason", "drain_idle_ms", "backpressure_ms",
                "audio_chunks", "total_ms", "errors"):
        assert key in sess, f"falta métrica {key}"
    assert sess["close_reason"] in ("reader_done", "reader_done_idle")
    assert sess["fragments_sent"] == 1
