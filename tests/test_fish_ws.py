"""Tests E2: Fish Audio WebSocket TTS (mocks del servidor WS).

Los tests de protocolo usan un FakeWS que habla MessagePack real;
los tests de integración usan un FakeFishWS a nivel de sesión.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time

import msgpack
import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager, VoiceState
from backend.voice.tts.base import TTSError
from backend.voice.tts.fish_ws import FishAudioWebSocketTTS


def _run(coro):
    return asyncio.run(coro)


def _pcm_bytes(n_samples=1600, value=0.1):
    return (np.full(n_samples, int(value * 32767), dtype="<i2")).tobytes()


# ----------------------------------------------------------------------
# Fake WebSocket server (protocolo MessagePack real)
# ----------------------------------------------------------------------

class FakeWS:
    """Servidor WS simulado: recibe msgpack, responde audio/finish."""

    def __init__(self, script=None):
        self.sent: list[dict] = []
        self.closed = False
        self._inbox: asyncio.Queue = asyncio.Queue()
        self._script = script or {}
        self._reader_task: asyncio.Task | None = None

    async def send(self, data: bytes) -> None:
        msg = msgpack.unpackb(data, raw=False)
        self.sent.append(msg)
        ev = msg.get("event")
        # Respuestas automáticas según guion
        if ev == "start":
            await self._inbox.put(msgpack.packb({"event": "log", "msg": "ok"}))
        elif ev == "flush":
            chunks = self._script.get("audio_per_flush", 1)
            for i in range(chunks):
                await self._inbox.put(msgpack.packb({
                    "event": "audio", "audio": _pcm_bytes(800 + i),
                }))
        elif ev == "stop":
            reason = self._script.get("finish_reason", "stop")
            await self._inbox.put(msgpack.packb({
                "event": "finish", "reason": reason,
            }))
        elif ev == "text":
            if self._script.get("fail_on_text"):
                await self._inbox.put(msgpack.packb({
                    "event": "finish", "reason": "error",
                }))

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        while True:
            item = await self._inbox.get()
            if item is None:
                return
            yield item

    def push(self, msg: dict) -> None:
        self._inbox.put_nowait(msgpack.packb(msg))


@pytest.fixture()
def ws_server(monkeypatch):
    """Instala un FakeWS como `websockets.connect` y devuelve el servidor."""
    holder = {}

    async def fake_connect(url, **kwargs):
        holder["url"] = url
        holder["kwargs"] = kwargs
        ws = FakeWS(script=holder.get("script", {}))
        holder["ws"] = ws
        return ws

    import websockets
    monkeypatch.setattr(websockets, "connect", fake_connect)
    return holder


def _engine(**kw):
    kw.setdefault("api_key", "test-key")
    return FishAudioWebSocketTTS(**kw)


async def _texts(items):
    for t in items:
        yield t


# ----------------------------------------------------------------------
# 1-3. Conexión, autenticación, msgpack
# ----------------------------------------------------------------------

def test_ws_connect_url_and_auth(ws_server):
    eng = _engine()

    async def main():
        async for _ in eng.synthesize_stream(_texts(["hola"])):
            pass

    _run(main())
    assert ws_server["url"] == "wss://api.fish.audio/v1/tts/live"
    headers = ws_server["kwargs"]["additional_headers"]
    assert headers["Authorization"] == "Bearer test-key"
    assert headers["model"] == "s2.1-pro-free"


def test_msgpack_roundtrip_events():
    start = {"event": "start", "request": {"text": "", "reference_id": "r"}}
    data = msgpack.packb(start, use_bin_type=True)
    back = msgpack.unpackb(data, raw=False)
    assert back["event"] == "start"
    assert back["request"]["reference_id"] == "r"


def test_start_request_fields(ws_server):
    eng = _engine()

    async def main():
        async for _ in eng.synthesize_stream(_texts(["hola"])):
            pass

    _run(main())
    ws = ws_server["ws"]
    start = ws.sent[0]
    assert start["event"] == "start"
    req = start["request"]
    assert req["reference_id"] == eng.reference_id
    assert req["format"] == "pcm"
    assert req["sample_rate"] == 44100
    assert "latency" in req
    assert req["language"] == "es-MX"
    assert req["temperature"] == 0.5
    assert req["top_p"] == 0.6


# ----------------------------------------------------------------------
# 4-5. Envío progresivo y recepción incremental
# ----------------------------------------------------------------------

def test_progressive_text_and_flush(ws_server):
    ws_server["script"] = {"audio_per_flush": 1}
    eng = _engine()

    async def main():
        async for _ in eng.synthesize_stream(
            _texts(["Primera frase.", "Segunda frase.", "Tercera."])
        ):
            pass

    _run(main())
    ws = ws_server["ws"]
    events = [m["event"] for m in ws.sent]
    # start + (text+flush)*3 + stop
    assert events[0] == "start"
    assert events[-1] == "stop"
    texts = [m for m in ws.sent if m["event"] == "text"]
    assert [t["text"] for t in texts] == [
        "Primera frase.", "Segunda frase.", "Tercera."
    ]
    assert events.count("flush") == 3


def test_incremental_audio_order(ws_server):
    ws_server["script"] = {"audio_per_flush": 2}
    eng = _engine()
    sizes = []

    async def main():
        async for audio in eng.synthesize_stream(
            _texts(["uno", "dos"])
        ):
            sizes.append(audio.size)

    _run(main())
    # 2 flushes x 2 chunks = 4 audios, tamaños crecientes 800..803
    assert sizes == [800, 801, 800, 801]
    assert eng.last_session["audio_chunks"] == 4
    assert eng.last_session["connect_ms"] >= 0
    assert eng.last_session["first_audio_ms"] > 0


def test_decode_pcm_and_wav():
    eng = _engine()
    pcm = eng._decode_audio(_pcm_bytes(100))
    assert pcm.dtype == np.float32 and pcm.size == 100
    # WAV real vía soundfile
    import io
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, np.zeros(100, dtype=np.float32), 44100, format="WAV")
    wav = eng._decode_audio(buf.getvalue())
    assert wav.size == 100


# ----------------------------------------------------------------------
# 9-10. Cancelación
# ----------------------------------------------------------------------

def test_cancel_during_generation(ws_server):
    ws_server["script"] = {"audio_per_flush": 1}
    eng = _engine()
    cancel = asyncio.Event()

    async def texts():
        yield "uno"
        cancel.set()
        yield "dos"

    async def main():
        out = []
        async for audio in eng.synthesize_stream(texts(), cancel=cancel):
            out.append(audio)
        return out

    out = _run(main())
    assert len(out) <= 2  # no cuelga; sesión cerrada


def test_cancel_before_start(ws_server):
    eng = _engine()
    cancel = asyncio.Event()
    cancel.set()

    async def main():
        out = []
        async for audio in eng.synthesize_stream(_texts(["x"]), cancel=cancel):
            out.append(audio)
        return out

    out = _run(main())
    assert out == []


# ----------------------------------------------------------------------
# 11-13. Desconexión, timeout, auth
# ----------------------------------------------------------------------

def test_unexpected_disconnect(ws_server, monkeypatch):
    async def fake_connect(url, **kwargs):
        ws = FakeWS()
        # Cerrar el inbox inmediatamente -> el reader termina sin audio
        ws._inbox.put_nowait(None)
        return ws

    import websockets
    monkeypatch.setattr(websockets, "connect", fake_connect)
    eng = _engine(first_audio_timeout_s=0.3)

    async def main():
        with pytest.raises(TTSError):
            async for _ in eng.synthesize_stream(_texts(["hola"])):
                pass

    _run(main())


def test_first_audio_timeout(ws_server):
    # audio_per_flush=0 -> flush no produce audio; timeout debe saltar
    ws_server["script"] = {"audio_per_flush": 0}
    eng = _engine(first_audio_timeout_s=0.3)

    async def main():
        with pytest.raises(TTSError):
            async for _ in eng.synthesize_stream(_texts(["hola"])):
                pass

    _run(main())


def test_auth_error_connect_fails(ws_server, monkeypatch):
    async def fake_connect(url, **kwargs):
        raise OSError("401 unauthorized")

    import websockets
    monkeypatch.setattr(websockets, "connect", fake_connect)
    eng = _engine()

    async def main():
        with pytest.raises(TTSError):
            async for _ in eng.synthesize_stream(_texts(["hola"])):
                pass

    _run(main())
    assert eng.last_session["errors"] >= 0


def test_finish_error_reason(ws_server):
    # Sin audio y finish=error -> TTSError (fallo antes del primer audio)
    ws_server["script"] = {"audio_per_flush": 0, "finish_reason": "error"}
    eng = _engine()

    async def main():
        with pytest.raises(TTSError):
            async for _ in eng.synthesize_stream(_texts(["hola"])):
                pass

    _run(main())


def test_finish_error_after_audio_no_raise(ws_server):
    # finish=error tras audio -> no lanza; métrica de errores registrada
    ws_server["script"] = {"audio_per_flush": 1, "finish_reason": "error"}
    eng = _engine()
    got = 0

    async def main():
        nonlocal got
        async for _ in eng.synthesize_stream(_texts(["hola"])):
            got += 1

    _run(main())
    assert got >= 1
    assert eng.last_session["errors"] >= 1


# ----------------------------------------------------------------------
# Integración VoiceManager (E1 + E2)
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"
    model_size = "fake"

    def is_ready(self):
        return True

    def transcribe(self, audio, *, sample_rate):
        return "hola"


class FakeTTS:
    name = "fake-tts"
    sample_rate = 16000

    def __init__(self):
        self.texts = []

    def is_ready(self):
        return True

    def synthesize(self, text):
        self.texts.append(text)
        return np.full(1600, 0.75, dtype=np.float32)


class FakeAudio:
    sample_rate = 16000

    def __init__(self):
        self.played = []
        self.played_audio = []

    def start_capture(self, cb):
        pass

    def stop_capture(self):
        pass

    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append(len(audio))
        self.played_audio.append(audio.copy())

    def stop_playback(self):
        pass


class FakeFishWS:
    """Motor WS simulado a nivel de sesión (sin red)."""

    name = "fish-audio-ws"
    sample_rate = 16000

    def __init__(self, chunks_per_frag=2, fail=None):
        self.chunks_per_frag = chunks_per_frag
        self.fail = fail  # None | 'before' | 'after'
        self.last_session = {}
        self.sent_texts = []
        self._audio_sent = 0

    def is_ready(self):
        return True

    async def synthesize_stream(self, texts, *, cancel=None):
        metrics = {"connect_ms": 5.0, "first_audio_ms": 50.0,
                   "audio_chunks": 0, "total_ms": 100.0, "errors": 0,
                   "fragments_sent": 0, "sent_after_reader_done": 0,
                   "clean_end": False}
        self.last_session = metrics
        first = True
        async for text in texts:
            if cancel is not None and cancel.is_set():
                break
            self.sent_texts.append(text)
            if self.fail == "before" and first:
                metrics["errors"] = 1
                raise TTSError("fish-ws caído")
            metrics["fragments_sent"] += 1
            for _ in range(self.chunks_per_frag):
                self._audio_sent += 1
                metrics["audio_chunks"] += 1
                if first:
                    metrics["first_audio_ms"] = 50.0
                    first = False
                # Marca distinta por bloque: detecta pérdidas, duplicados
                # y reordenación incluso cuando play() agrupa bloques.
                yield np.full(800, self._audio_sent / 10, dtype=np.float32)
                if self.fail == "after" and self._audio_sent == 2:
                    metrics["errors"] = 1
                    return  # fallo a mitad: no repetir
        metrics["total_ms"] = 120.0
        metrics["clean_end"] = not (cancel is not None and cancel.is_set())


def _stream_events(frags):
    async def gen(user_id, text):
        yield {"type": "mark", "name": "llm_first_token", "ms": 500.0}
        for f in frags:
            yield {"type": "fragment", "text": f}
        yield {"type": "done", "reply": " ".join(frags),
               "provider": "fake", "stats": {"tokens_per_s": 60.0}}
    return gen


def _mgr(fish_ws, tts):
    async def chat_fn(user_id, text):
        return {"reply": "x", "provider": "x"}

    return VoiceManager(
        audio=FakeAudio(), stt=FakeSTT(), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1,
                           tts_provider="fish"),
        chat_stream_fn=_stream_events(["Uno.", "Dos."]),
        fish_ws=fish_ws,
    )


def test_voice_uses_ws_session():
    tts = FakeTTS()
    ws = FakeFishWS(chunks_per_frag=2)
    mgr = _mgr(ws, tts)
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    # El WS recibió los fragmentos progresivamente
    assert ws.sent_texts == ["Uno.", "Dos."]
    # No se usó síntesis HTTP por fragmento
    assert tts.texts == []
    # 4 bloques de 800 muestras, con o sin agrupación en play().
    expected = np.repeat(np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32), 800)
    assert sum(mgr._audio.played) == 3200
    np.testing.assert_array_equal(np.concatenate(mgr._audio.played_audio), expected)
    assert not any(e["event"] == "response_incomplete" for e in mgr._cycle_log)
    assert mgr.metrics["fish_ws_audio_chunks"] == 4
    assert mgr.metrics["fish_ws_connect_ms"] == 5.0
    names = [e["event"] for e in mgr._cycle_log]
    assert "fish_ws_session" in names
    assert mgr.state.state == VoiceState.LISTENING


def test_voice_ws_fallback_before_audio():
    tts = FakeTTS()
    ws = FakeFishWS(fail="before")
    mgr = _mgr(ws, tts)
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    # Fallback HTTP: los fragmentos se sintetizaron por el motor clásico
    assert tts.texts == ["Uno.", "Dos."]
    assert len(mgr._audio.played) == 2
    assert mgr.state.state == VoiceState.LISTENING


def test_voice_ws_error_after_audio_no_duplicate():
    tts = FakeTTS()
    ws = FakeFishWS(fail="after")
    mgr = _mgr(ws, tts)
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    # WS entregó 2 chunks de "Uno." y murió antes de "Dos.".
    # E6-M1 VOICE FIX: "Dos." nunca se sintetizó -> se recupera por HTTP.
    # NO se repite "Uno.": 1600 muestras WS + 1600 HTTP.
    # La cantidad de llamadas play() depende del batching, no de la entrega.
    expected = np.repeat(np.array([0.1, 0.2, 0.75, 0.75], dtype=np.float32), 800)
    assert sum(mgr._audio.played) == 3200
    np.testing.assert_array_equal(np.concatenate(mgr._audio.played_audio), expected)
    assert tts.texts == ["Dos."]  # solo el fragmento faltante, por HTTP
    assert any(e["event"] == "response_incomplete" and
               e.get("reason") == "tts_partial_delivery" for e in mgr._cycle_log)
    assert mgr.state.state == VoiceState.LISTENING


def test_voice_ws_not_used_for_edge_provider():
    tts = FakeTTS()
    ws = FakeFishWS()

    async def chat_fn(user_id, text):
        return {"reply": "x", "provider": "x"}

    mgr = VoiceManager(
        audio=FakeAudio(), stt=FakeSTT(), tts=tts, chat_fn=chat_fn,
        config=VoiceConfig(wake_mode="manual", echo_tail_ms=1,
                           tts_provider="edge"),
        chat_stream_fn=_stream_events(["Uno."]),
        fish_ws=ws,
    )
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()
    mgr._run_query("hola")
    assert ws.sent_texts == []  # WS no usado con provider edge
    assert tts.texts == ["Uno."]


def test_voice_ws_cancel_during_playback():
    tts = FakeTTS()

    class SlowWS(FakeFishWS):
        async def synthesize_stream(self, texts, *, cancel=None):
            self.last_session = {"connect_ms": 1, "first_audio_ms": 1,
                                 "audio_chunks": 0, "total_ms": 1,
                                 "errors": 0}
            async for text in texts:
                for _ in range(3):
                    if cancel is not None and cancel.is_set():
                        return
                    self.last_session["audio_chunks"] += 1
                    yield np.zeros(800, dtype=np.float32)

    ws = SlowWS()
    mgr = _mgr(ws, tts)
    mgr.state.set(VoiceState.LISTENING)
    mgr._cycle_begin()

    def _cancel_soon():
        time.sleep(0.05)
        mgr._speak_cancel.set()

    threading.Thread(target=_cancel_soon, daemon=True).start()
    mgr._run_query("hola")
    # Turno cerrado sin colgar
    assert mgr.state.state == VoiceState.LISTENING
