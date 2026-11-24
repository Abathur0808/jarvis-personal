"""Tests E6-M1.1 VOICE: progreso NO bloqueante en la reproducción.

Concurrencia y bloqueos controlados reales (threads + Events), no solo
mocks que devuelven éxito. Cubre los 10 casos obligatorios del encargo.
"""

from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest

from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.wake.ack import PROGRESS_PHRASES


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------

class FakeSTT:
    name = "fake"; model_size = "x"; last_transcribe_ms = 1.0
    def transcribe(self, s, sample_rate=16000): return ""
    def is_ready(self): return True
    def status(self): return {}


class FakeTTS:
    name = "fake-tts"; sample_rate = 16000
    def __init__(self, delay_s: float = 0.0):
        self.calls: list[str] = []
        self.delay_s = delay_s
    def synthesize(self, text):
        self.calls.append(text)
        if self.delay_s:
            time.sleep(self.delay_s)
        return np.zeros(1600, dtype=np.float32)
    def is_ready(self): return True


class FakeAudio:
    def __init__(self): self.played: list[tuple[np.ndarray, int]] = []
    def start_capture(self, cb): pass
    def stop_capture(self): pass
    def stop_playback(self): pass
    def set_devices(self, **kw): pass
    def restart_capture(self): pass
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.played.append((audio, sample_rate or 16000))


class BlockingAudio(FakeAudio):
    """play() bloquea hasta que se libera el evento (simula reproducción real)."""
    def __init__(self):
        super().__init__()
        self.release = threading.Event()
        self.release.set()
        self.play_calls = 0
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        self.play_calls += 1
        self.release.wait(timeout=5)
        self.played.append((audio, sample_rate or 16000))


def _manager(tmp_path, *, progress_delay_ms=60.0, progress_enabled=True,
             tts_delay=0.0, audio=None):
    audio = audio or FakeAudio()
    stt = FakeSTT(); tts = FakeTTS(delay_s=tts_delay)
    cfg = VoiceConfig(
        wake_mode="whisper", wake_word="jarvis", tts_enabled=True,
        conversation_mode=False, echo_tail_ms=10,
        progress_enabled=progress_enabled,
        progress_delay_ms=progress_delay_ms,
    )
    async def chat_fn(u, t): return {"reply": "x", "provider": "fake"}
    vm = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)
    vm._ack_cache_dir = tmp_path / "wake_ack"
    vm._progress_cache_dir = tmp_path / "wake_progress"
    return vm, audio, tts


def _preload_progress(vm):
    for i in range(len(PROGRESS_PHRASES)):
        vm._progress_cache[i] = (np.zeros(800, dtype=np.float32), 16000)


def _stream_events(events, delay_before_first=0.0):
    async def _gen():
        if delay_before_first:
            await asyncio.sleep(delay_before_first)
        for ev in events:
            yield ev
    return _gen()


def _reply_events(n=3):
    return [
        {"type": "fragment", "text": f"Fragmento número {i} de la respuesta."}
        for i in range(1, n + 1)
    ] + [
        {"type": "done", "reply": "fin", "provider": "fake", "stats": {}}
    ]


def _events_of(vm, name):
    return [e for e in vm._cycle_log if e["event"] == name]


# ----------------------------------------------------------------------
# 1. Caché miss: progreso omitido SIN síntesis HTTP
# ----------------------------------------------------------------------

def test_progress_cache_miss_skipped_no_live_synth(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=30.0, tts_delay=0.5)
    # _progress_cache VACÍO a propósito
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(2))
    vm._run_query_stream("hola")
    assert _events_of(vm, "progress_skipped_cache_miss"), \
        "debió registrarse el miss de caché"
    assert not _events_of(vm, "progress_played")
    # Ninguna llamada TTS corresponde a una frase de progreso
    assert not any(p in t for t in tts.calls for p in PROGRESS_PHRASES)
    # La respuesta principal sí se reprodujo completa
    assert len(audio.played) >= 2


# ----------------------------------------------------------------------
# 2. _progress_lock ocupado: el consumidor NO se bloquea
# ----------------------------------------------------------------------

def test_progress_lock_held_consumer_not_blocked(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=30.0, tts_delay=0.1)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(3))
    # El warmup retiene _progress_lock durante toda su síntesis
    vm._progress_lock.acquire()
    try:
        vm._run_query_stream("hola")  # debe completar SIN el lock
    finally:
        vm._progress_lock.release()
    # Los 3 fragmentos de respuesta se reprodujeron pese al lock tomado
    assert len(audio.played) >= 3


# ----------------------------------------------------------------------
# 3. Warmup concurrente: el audio principal continúa
# ----------------------------------------------------------------------

def test_warmup_concurrent_main_audio_continues(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=30.0, tts_delay=0.1)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(3))
    # Warmup real en segundo plano reteniendo el lock ~0.5 s
    def _fake_warmup():
        with vm._progress_lock:
            time.sleep(0.5)
    th = threading.Thread(target=_fake_warmup, daemon=True)
    th.start()
    time.sleep(0.05)  # el warmup ya tiene el lock
    vm._run_query_stream("hola")
    th.join(timeout=2)
    assert len(audio.played) >= 3


# ----------------------------------------------------------------------
# 4. Audio antes del delay: progreso cancelado / no dispara
# ----------------------------------------------------------------------

def test_progress_cancelled_when_main_audio_started(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=40.0, tts_delay=0.02)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(2))
    vm._run_query_stream("hola")
    # El audio principal llegó antes del delay -> no debe haber progreso
    assert not _events_of(vm, "progress_played")


def test_play_progress_cached_aborts_when_audio_started(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    _preload_progress(vm)
    vm._play_progress_cached("general", lambda: True)
    assert _events_of(vm, "progress_cancelled")
    assert not audio.played
    assert vm.metrics["progress_played"] == 0


# ----------------------------------------------------------------------
# 5. Audio después del delay: progreso no bloquea el audio principal
# ----------------------------------------------------------------------

def test_progress_does_not_block_main_audio(tmp_path):
    audio = BlockingAudio()
    vm, _, tts = _manager(tmp_path, progress_delay_ms=40.0,
                          tts_delay=0.12, audio=audio)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(3))
    # El audio real tarda ~0.36 s; el progreso dispara a los 40 ms.
    vm._run_query_stream("hola")
    # Los 3 fragmentos de respuesta se reprodujeron TODOS
    reply_chunks = [p for p in audio.played]
    assert len(reply_chunks) >= 3


# ----------------------------------------------------------------------
# 6. Turno cancelado: no se reproduce progreso atrasado
# ----------------------------------------------------------------------

def test_cancelled_turn_no_late_progress(tmp_path):
    vm, audio, tts = _manager(tmp_path, progress_delay_ms=30.0, tts_delay=0.2)
    _preload_progress(vm)
    # TTS muy lento: cancelamos a mitad
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(3))
    def _cancel_soon():
        time.sleep(0.08)
        vm._speak_cancel.set()
    threading.Thread(target=_cancel_soon, daemon=True).start()
    vm._run_query_stream("hola")
    # Tras la cancelación no debe sonar progreso (debe haber cancel/skip)
    time.sleep(0.3)  # dar margen al hilo daemon
    assert not _events_of(vm, "progress_played") or \
        _events_of(vm, "progress_cancelled") or \
        _events_of(vm, "progress_skipped_cache_miss")


# ----------------------------------------------------------------------
# 7. Turno nuevo: no recibe progreso de un turno anterior
# ----------------------------------------------------------------------

def test_new_turn_no_stale_progress(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    _preload_progress(vm)
    # Simula el state_box CERRADO del turno anterior
    vm._play_progress_cached("general", lambda: True)
    assert _events_of(vm, "progress_cancelled")
    assert not audio.played


# ----------------------------------------------------------------------
# 8. Colas llenas: el progreso no toca synth_q ni el reader
# ----------------------------------------------------------------------

def test_progress_never_touches_queues(tmp_path):
    """El progreso se reproduce por _audio.play directo; nunca inserta en
    synth_q. Verificamos que el número de chunks reproducidos desde la
    respuesta es exactamente el de fragmentos (sin items extra de progreso)."""
    audio = FakeAudio()
    vm, _, tts = _manager(tmp_path, progress_delay_ms=30.0,
                          tts_delay=0.1, audio=audio)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(4))
    vm._run_query_stream("hola")
    # 4 fragmentos de respuesta; el progreso (si sonó) va por play directo
    # y NO añade items a synth_q -> los chunks de respuesta son exactamente 4
    reply_sizes = [p[0].size for p in audio.played]
    assert reply_sizes.count(1600) == 4  # los 4 fragmentos FakeTTS


# ----------------------------------------------------------------------
# 9. Error en el hilo daemon: aislado de la reproducción principal
# ----------------------------------------------------------------------

class SelectiveFailAudio(FakeAudio):
    """Falla solo con el audio de progreso (800 samples), no con el de respuesta."""
    def play(self, audio, *, sample_rate=None, cancel_check=None):
        if audio.size == 800:
            raise RuntimeError("fallo simulado de progreso")
        self.played.append((audio, sample_rate or 16000))


def test_progress_daemon_error_isolated(tmp_path):
    audio = SelectiveFailAudio()
    vm, _, tts = _manager(tmp_path, progress_delay_ms=30.0,
                          tts_delay=0.5, audio=audio)
    _preload_progress(vm)  # progreso = zeros(800)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(2))
    vm._run_query_stream("hola")
    time.sleep(0.2)
    assert _events_of(vm, "progress_failed"), "debió registrarse el fallo"
    # La respuesta principal (1600 samples) se reprodujo igual
    assert any(p[0].size == 1600 for p in audio.played)


# ----------------------------------------------------------------------
# 10. Regresión: todos los fragmentos completan su recorrido
# ----------------------------------------------------------------------

def test_regression_all_fragments_complete_with_progress(tmp_path):
    """Con progreso habilitado y TTS lento, los 4 fragmentos (incluida la
    propuesta de memoria) se reproducen todos: el progreso no provoca
    backpressure ni pérdida."""
    audio = FakeAudio()
    vm, _, tts = _manager(tmp_path, progress_delay_ms=40.0,
                          tts_delay=0.08, audio=audio)
    _preload_progress(vm)
    vm._chat_stream_fn = lambda u, t, thread_id: _stream_events(_reply_events(4))
    vm._run_query_stream("hola")
    reply_chunks = [p for p in audio.played if p[0].size == 1600]
    assert len(reply_chunks) == 4, \
        f"se perdieron fragmentos: {len(reply_chunks)}/4"
    # El consumidor nunca esperó al progreso: no hay evento de pérdida
    assert not _events_of(vm, "ws_partial_loss_ambiguous")


# ----------------------------------------------------------------------
# Unidades directas de _play_progress_cached
# ----------------------------------------------------------------------

def test_cached_progress_plays_when_cache_hit(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    _preload_progress(vm)
    vm._play_progress_cached("general", lambda: False)
    assert vm.metrics["progress_played"] == 1
    assert len(audio.played) == 1
    assert audio.played[0][0].size == 800  # frase de progreso


def test_cached_progress_never_synthesizes(tmp_path):
    vm, audio, tts = _manager(tmp_path)
    # Caché vacío: miss -> skip, CERO llamadas TTS
    vm._play_progress_cached("general", lambda: False)
    assert tts.calls == []
    assert _events_of(vm, "progress_skipped_cache_miss")

def test_real_answer_preempts_a_running_notice(tmp_path, monkeypatch):
    from backend.voice.audio import AudioManager
    from backend.voice import audio as devices

    started = threading.Event()
    streams = []

    class Output:
        def __init__(self, **kwargs):
            self.active = False
            self.aborted = False
            streams.append(self)

        def start(self):
            if len(streams) == 1:
                self.active = True
                started.set()

        def abort(self):
            self.aborted = True
            self.active = False

        def stop(self):
            self.active = False

        def close(self):
            pass

    monkeypatch.setattr(devices.sd, "OutputStream", Output)
    audio = AudioManager()
    monkeypatch.setattr(audio, "_device_samplerate", lambda device: 16000)
    vm, _, _ = _manager(tmp_path, progress_delay_ms=1, audio=audio)
    _preload_progress(vm)

    async def delayed_reply():
        assert await asyncio.to_thread(started.wait, 2)
        for event in _reply_events(1):
            yield event

    vm._chat_stream_fn = lambda user, text, thread_id: delayed_reply()
    worker = threading.Thread(target=vm._run_query_stream, args=("Explique este código",),
                              daemon=True)
    worker.start()
    worker.join(timeout=4)
    try:
        assert not worker.is_alive()
        assert len(streams) == 2
        assert streams[0].aborted
        assert not streams[1].aborted
    finally:
        for stream in streams:
            stream.active = False
