"""Pruebas E6-M1 VOICE FIX: recuperación de fragmentos perdidos en Fish WS.

Cubren el planner puro, el drenaje de cola, la recuperación HTTP y el
seguimiento de entrega en synthesize_stream (WS simulado, sin red real).
"""

from __future__ import annotations

import asyncio
import queue

import numpy as np
import pytest

from backend.voice.manager import (
    _WS_RECOVER_MAX,
    _drain_frag_q,
    _plan_ws_recovery,
    _run_ws_recovery,
)
from backend.voice.tts.fish_ws import FishAudioWebSocketTTS
from backend.voice.tts.base import TTSError


# ---------------------------------------------------------------------------
# Planner puro
# ---------------------------------------------------------------------------

def test_plan_clean_session_no_recovery():
    offered = ["a", "b", "c"]
    sess = {"fragments_sent": 3, "clean_end": True,
            "sent_after_reader_done": 0}
    certain, ambiguous = _plan_ws_recovery(offered, sess, [])
    assert certain == [] and ambiguous == 0


def test_plan_unsent_offered_recovered_in_order():
    # Fish solo confirmó 2 envíos de 4 ofrecidos -> cola [c, d] faltan
    offered = ["a", "b", "c", "d"]
    sess = {"fragments_sent": 2, "clean_end": False,
            "sent_after_reader_done": 0}
    certain, ambiguous = _plan_ws_recovery(offered, sess, [])
    assert certain == ["c", "d"]          # orden conservado
    assert ambiguous == 2                  # a,b ambiguos: NO se repiten


def test_plan_sent_after_reader_done():
    # 3 enviados, 1 después de la muerte del lector -> ese es seguro
    offered = ["a", "b", "c"]
    sess = {"fragments_sent": 3, "clean_end": False,
            "sent_after_reader_done": 1}
    certain, ambiguous = _plan_ws_recovery(offered, sess, [])
    assert certain == ["c"]
    assert ambiguous == 2                  # a,b ambiguos


def test_plan_queued_fragments_appended():
    offered = ["a", "b"]
    sess = {"fragments_sent": 2, "clean_end": True,
            "sent_after_reader_done": 0}
    certain, ambiguous = _plan_ws_recovery(offered, sess, ["c", "d"])
    assert certain == ["c", "d"]
    assert ambiguous == 0


def test_plan_unclean_all_sent_is_ambiguous_not_repeated():
    # Caso vc1: todos enviados, sesión sin finish limpio -> ambiguo
    offered = ["r1", "r2", "r3", "r4", "propuesta"]
    sess = {"fragments_sent": 5, "clean_end": False,
            "sent_after_reader_done": 0}
    certain, ambiguous = _plan_ws_recovery(offered, sess, [])
    assert certain == []                   # NO repetición a ciegas
    assert ambiguous == 5


def test_plan_caps_nothing_here_but_order():
    offered = ["x", "y", "z"]
    sess = {"fragments_sent": 1, "clean_end": False,
            "sent_after_reader_done": 0}
    certain, _ = _plan_ws_recovery(offered, sess, ["w"])
    assert certain == ["y", "z", "w"]


# ---------------------------------------------------------------------------
# Drenaje de cola
# ---------------------------------------------------------------------------

def test_drain_frag_q_collects_fragments_and_done():
    q = queue.Queue()
    q.put({"type": "fragment", "text": " frag1 "})
    q.put({"type": "mark", "name": "x"})
    q.put({"type": "fragment", "text": "frag2"})
    q.put({"type": "done", "reply": "ok", "provider": "p"})
    q.put({"type": "eos"})
    state = {"done": None, "stream_error": None}
    texts = _drain_frag_q(q, state)
    assert texts == ["frag1", "frag2"]
    assert state["done"]["reply"] == "ok"
    assert q.empty()


def test_drain_frag_q_empty():
    q = queue.Queue()
    state = {"done": None, "stream_error": None}
    assert _drain_frag_q(q, state) == []


# ---------------------------------------------------------------------------
# Recuperación HTTP (_run_ws_recovery)
# ---------------------------------------------------------------------------

def _audio():
    return np.zeros(160, dtype=np.float32), 16000


@pytest.mark.asyncio
async def test_recovery_order_and_no_duplication():
    put = []
    events = []
    n = await _run_ws_recovery(
        ["f1", "f2", "f3"],
        synth_fn=lambda t: _audio(),
        is_cancelled=lambda: False,
        put_fn=lambda item: put.append(item) or True,
        on_event=lambda name, **kw: events.append(name),
    )
    assert n == 3
    assert [p[0] for p in put] == ["f1", "f2", "f3"]  # orden, sin duplicados
    assert events.count("ws_fragment_recovered") == 3


@pytest.mark.asyncio
async def test_recovery_http_error_stops():
    calls = []

    def synth(t):
        calls.append(t)
        if t == "f2":
            raise RuntimeError("http fail")
        return _audio()

    put = []
    n = await _run_ws_recovery(
        ["f1", "f2", "f3"], synth_fn=synth,
        is_cancelled=lambda: False,
        put_fn=lambda item: put.append(item) or True,
    )
    assert n == 1                       # f1 ok, f2 falla -> se detiene
    assert [p[0] for p in put] == ["f1"]
    assert calls == ["f1", "f2"]        # f3 nunca intentado


@pytest.mark.asyncio
async def test_recovery_cancel_stops():
    put = []
    state = {"cancel": False}

    def synth(t):
        state["cancel"] = True           # cancelación tras el primer audio
        return _audio()

    n = await _run_ws_recovery(
        ["f1", "f2"], synth_fn=synth,
        is_cancelled=lambda: state["cancel"],
        put_fn=lambda item: put.append(item) or True,
    )
    assert n == 1                       # f1 recuperado, f2 cancelado
    assert [p[0] for p in put] == ["f1"]


@pytest.mark.asyncio
async def test_recovery_put_false_stops():
    calls = []

    def put_fn(item):
        calls.append(item)
        return False  # FIFO cerrado/rechaza

    n = await _run_ws_recovery(
        ["f1", "f2"], synth_fn=lambda t: _audio(),
        is_cancelled=lambda: False, put_fn=put_fn,
    )
    assert n == 0
    assert len(calls) == 1  # solo f1 intentado; f2 no se sintetiza


@pytest.mark.asyncio
async def test_recovery_empty_list():
    n = await _run_ws_recovery(
        [], synth_fn=lambda t: _audio(),
        is_cancelled=lambda: False, put_fn=lambda i: True,
    )
    assert n == 0


# ---------------------------------------------------------------------------
# synthesize_stream: seguimiento de entrega (WS simulado)
# ---------------------------------------------------------------------------

class _FakeWS:
    """WebSocket simulado y realista.

    ``incoming`` = lista de (min_sends, mensaje_bytes): el mensaje solo se
    entrega cuando el cliente ya envió al menos ``min_sends`` frames
    (text/flush/stop). Así el ``finish`` nunca llega antes de tiempo.
    """

    def __init__(self, incoming: list[tuple[int, bytes]]):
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


def _pcm_msg() -> bytes:
    import msgpack
    pcm = np.zeros(800, dtype="<i2").tobytes()
    return msgpack.packb({"event": "audio", "audio": pcm}, use_bin_type=True)


def _finish_msg(reason: str = "stop") -> bytes:
    import msgpack
    return msgpack.packb({"event": "finish", "reason": reason},
                         use_bin_type=True)


async def _texts(frags, delay=0.0):
    for t in frags:
        yield t
        if delay:
            await asyncio.sleep(delay)


def _make_tts(monkeypatch, incoming, **kw):
    import msgpack  # noqa: F401
    import websockets
    fake = _FakeWS(incoming)

    async def _connect(*a, **k):
        return fake

    monkeypatch.setattr(websockets, "connect", _connect)
    tts = FishAudioWebSocketTTS(api_key="test-key", **kw)
    return tts, fake


# Cada fragmento = 2 envíos (text+flush); stop = 1 envío final.
# Umbrales: tras frag1=2, frag2=4, frag3=6, stop=7.

@pytest.mark.asyncio
async def test_ws_success_clean_end(monkeypatch):
    incoming = [(2, _pcm_msg()), (4, _pcm_msg()), (5, _finish_msg("stop"))]
    tts, fake = _make_tts(monkeypatch, incoming)
    chunks = []
    async for audio in tts.synthesize_stream(_texts(["uno", "dos"])):
        chunks.append(audio)
    sess = tts.last_session
    assert sess["clean_end"] is True
    assert sess["finish_reason"] == "stop"
    assert sess["fragments_sent"] == 2
    assert sess["sent_after_reader_done"] == 0
    assert sess["errors"] == 0
    assert chunks  # audio entregado


@pytest.mark.asyncio
async def test_ws_error_before_first_audio_raises(monkeypatch):
    incoming = [(0, _finish_msg("error"))]
    tts, _ = _make_tts(monkeypatch, incoming, first_audio_timeout_s=0.2)
    with pytest.raises(TTSError):
        async for _ in tts.synthesize_stream(_texts(["uno"])):
            pass
    sess = tts.last_session
    assert sess["clean_end"] is False
    assert sess["finish_reason"] == "error"


@pytest.mark.asyncio
async def test_ws_error_after_chunks_unclean(monkeypatch):
    # Audio para frag1 y frag2; finish:error tras el text de frag3 (envío
    # 6) pero antes de su flush (envío 7) -> frag3 enviado tras la muerte.
    # Envíos: start=1, f1=2-3, f2=4-5, f3=6-7, stop=8.
    incoming = [(2, _pcm_msg()), (4, _pcm_msg()), (6, _finish_msg("error"))]
    tts, _ = _make_tts(monkeypatch, incoming)
    chunks = []
    async for audio in tts.synthesize_stream(_texts(["uno", "dos", "tres"])):
        chunks.append(audio)
    sess = tts.last_session
    assert sess["clean_end"] is False
    assert sess["finish_reason"] == "error"
    assert sess["fragments_sent"] == 3
    assert sess["sent_after_reader_done"] >= 1
    # Planner: el fragmento enviado tras la muerte es CERTEZA de pérdida;
    # los 2 anteriores quedan ambiguos (no se repiten a ciegas).
    certain, ambiguous = _plan_ws_recovery(
        ["uno", "dos", "tres"], sess, [])
    assert certain == ["tres"]
    assert ambiguous == 2


@pytest.mark.asyncio
async def test_ws_reader_death_marks_sent_after_done(monkeypatch):
    # Lector muere al instante (sin mensajes); textos lentos -> los envíos
    # posteriores a la muerte del lector se contabilizan como ciertos.
    incoming = []  # el lector termina inmediatamente
    tts, _ = _make_tts(
        monkeypatch, incoming, first_audio_timeout_s=0.05, idle_timeout_s=0.1)
    try:
        async for _ in tts.synthesize_stream(_texts(["a", "b"], delay=0.05)):
            pass
    except TTSError:
        pass
    sess = tts.last_session
    assert sess["sent_after_reader_done"] >= 1
    assert sess["fragments_sent"] >= 1


@pytest.mark.asyncio
async def test_ws_cancel_stops_session(monkeypatch):
    import asyncio as _aio
    cancel = _aio.Event()
    incoming = [(2, _pcm_msg())] * 50 + [(101, _finish_msg("stop"))]
    tts, fake = _make_tts(monkeypatch, incoming)

    async def _texts_cancel():
        yield "uno"
        cancel.set()
        yield "dos"

    chunks = []
    async for audio in tts.synthesize_stream(
            _texts_cancel(), cancel=cancel):
        chunks.append(audio)
    assert fake.closed


def test_delivery_outcome_distinguishes_text_and_audio():
    from backend.voice.manager import _stream_delivery_error
    assert _stream_delivery_error(cancelled=False, partial=False, finish_reason="stop") is None
    assert _stream_delivery_error(cancelled=False, partial=True, finish_reason="stop") == "tts_partial_delivery"
    assert _stream_delivery_error(cancelled=False, partial=False, finish_reason="length") == "llm_output_limit"
    assert _stream_delivery_error(cancelled=True, partial=True, finish_reason="length") == "cancelled"
