"""Tests MARK 7.7 Fase A — carrera start()/stop_playback() en AudioManager.

Verifican que la ventana entre la asignación de ``_play_stream`` y
``stream.start()`` está cerrada: un stream cancelado no puede comenzar a
reproducirse después, y un stream antiguo no sobrevive a una transición.

Sin hardware real: ``sounddevice`` se mockea con streams controlables que
registran el orden exacto de start/stop/abort/close.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from backend.voice.audio import AudioManager


class _ControlledStream:
    """Mock de sd.OutputStream con orden de llamadas registrado.

    - ``on_init``: hook invocado en ``__init__`` (permite simular que un
      stop concurrente gana la carrera antes de ``start()``).
    - Al hacer ``start()`` avanza el callback en un hilo (como PortAudio)
      para que ``play()`` pueda completar de forma determinista.
    """

    def __init__(self, registry, **kw):
        self.kw = kw
        self.active = False
        self.started = False
        self.stopped = False
        self.aborted = False
        self.closed = False
        self._registry = registry
        self._thread = None
        self._callbacks = 0
        self._max_callbacks = 10000
        registry.append(self)
        hook = kw.get("_on_init")
        if hook is not None:
            hook()

    def start(self):
        self.started = True
        self.active = True
        cb = self.kw.get("callback")
        if cb is None:
            return
        frames = int(self.kw.get("blocksize", 1024) or 1024)
        channels = int(self.kw.get("channels", 1) or 1)

        def _drive():
            while self.active and self._callbacks < self._max_callbacks:
                outdata = np.zeros((frames, channels), dtype=np.float32)
                try:
                    cb(outdata, frames, None, None)
                except Exception:  # noqa: BLE001
                    break
                self._callbacks += 1
                time.sleep(0.001)

        self._thread = threading.Thread(target=_drive, daemon=True)
        self._thread.start()

    def stop(self):
        self.stopped = True
        self.active = False

    def abort(self):
        self.aborted = True
        self.active = False

    def close(self):
        self.closed = True
        self.active = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


def _make_am(monkeypatch, streams):
    """AudioManager con sounddevice mockeado; devuelve (am, streams)."""
    import backend.voice.audio as audio_mod

    devices = {
        2: {"name": "Out", "default_samplerate": 16000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
    }

    class _SD:
        default = type("D", (), {"device": [1, 2]})()

        @staticmethod
        def query_devices(idx=None):
            if idx is None:
                return {"name": "default", "default_samplerate": 16000.0,
                        "max_input_channels": 1, "max_output_channels": 2,
                        "hostapi": 0}
            return devices[idx]

        @staticmethod
        def query_hostapis():
            return [{"name": "WASAPI"}]

        @staticmethod
        def OutputStream(**kw):
            return _ControlledStream(streams, **kw)

        @staticmethod
        def InputStream(**kw):
            return _ControlledStream(streams, **kw)

    monkeypatch.setattr(audio_mod, "sd", _SD)
    am = AudioManager(sample_rate=16000, output_device=2)
    return am, streams


def test_stop_playback_sets_abort_and_stops_active(monkeypatch):
    """stop_playback() activa _play_abort y detiene un stream en curso."""
    streams = []
    am, _ = _make_am(monkeypatch, streams)
    audio = np.zeros(16000, dtype=np.float32)  # 1 s @16 kHz

    done = []

    def _play():
        am.play(audio, sample_rate=16000)
        done.append(True)

    t = threading.Thread(target=_play, daemon=True)
    t.start()
    # Esperar a que el stream arranque y esté sonando.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if streams and streams[0].started and streams[0].active:
            break
        time.sleep(0.01)
    assert streams and streams[0].started

    am.stop_playback()
    assert am._play_abort.is_set()
    t.join(timeout=3.0)
    assert done, "play() no terminó tras stop_playback()"
    assert streams[0].stopped or streams[0].aborted
    assert not streams[0].active


def test_play_skips_start_when_aborted_before_start(monkeypatch):
    """Si _play_abort está activo al llegar a start(), no se inicia.

    El hook ``_on_init`` del stream simula que stop_playback() ganó la
    carrera (activó el aborto) entre la creación del stream y start().
    """
    streams = []
    am_holder = {}

    import backend.voice.audio as audio_mod

    devices = {
        2: {"name": "Out", "default_samplerate": 16000.0,
            "max_input_channels": 0, "max_output_channels": 2, "hostapi": 0},
    }

    def _on_init():
        # Simula stop_playback() concurrente: activa el aborto.
        am_holder["am"]._play_abort.set()

    class _SD:
        default = type("D", (), {"device": [1, 2]})()

        @staticmethod
        def query_devices(idx=None):
            if idx is None:
                return {"name": "default", "default_samplerate": 16000.0,
                        "max_input_channels": 1, "max_output_channels": 2,
                        "hostapi": 0}
            return devices[idx]

        @staticmethod
        def query_hostapis():
            return [{"name": "WASAPI"}]

        @staticmethod
        def OutputStream(**kw):
            kw["_on_init"] = _on_init
            return _ControlledStream(streams, **kw)

        @staticmethod
        def InputStream(**kw):
            return _ControlledStream(streams, **kw)

    monkeypatch.setattr(audio_mod, "sd", _SD)
    am = AudioManager(sample_rate=16000, output_device=2)
    am_holder["am"] = am

    am.play(np.zeros(1600, dtype=np.float32), sample_rate=16000)

    assert len(streams) == 1
    s = streams[0]
    # El stream se creó pero NUNCA se inició ni reprodujo.
    assert s.started is False
    assert s.active is False
    assert s.closed is True
    assert am._play_stream is None


def test_play_aborts_during_playback_via_flag(monkeypatch):
    """Un aborto durante la reproducción termina el bucle de play()."""
    streams = []
    am, _ = _make_am(monkeypatch, streams)
    audio = np.zeros(16000, dtype=np.float32)

    done = []

    def _play():
        am.play(audio, sample_rate=16000)
        done.append(True)

    t = threading.Thread(target=_play, daemon=True)
    t.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if streams and streams[0].started and streams[0].active:
            break
        time.sleep(0.01)
    assert streams and streams[0].started

    # Abortar a mitad de reproducción (equivale a stop_playback).
    am._play_abort.set()
    streams[0].abort()
    t.join(timeout=3.0)
    assert done
    assert not streams[0].active


def test_new_play_after_stop_is_not_blocked(monkeypatch):
    """Un stop previo no bloquea la siguiente reproducción (abort se limpia)."""
    streams = []
    am, _ = _make_am(monkeypatch, streams)
    audio = np.zeros(1600, dtype=np.float32)

    # Stop cuando no hay reproducción: deja _play_abort activo.
    am.stop_playback()
    assert am._play_abort.is_set()

    done = []

    def _play():
        am.play(audio, sample_rate=16000)
        done.append(True)

    t = threading.Thread(target=_play, daemon=True)
    t.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if streams and streams[0].started:
            break
        time.sleep(0.01)
    # La nueva play() limpió el aborto y SÍ inició el stream.
    assert streams and streams[0].started is True
    am.stop_playback()
    t.join(timeout=3.0)
    assert done


def test_no_deadlock_concurrent_play_and_stop(monkeypatch):
    """play() y stop_playback() concurrentes no producen deadlock."""
    streams = []
    am, _ = _make_am(monkeypatch, streams)
    audio = np.zeros(16000, dtype=np.float32)

    errors = []

    def _play():
        try:
            am.play(audio, sample_rate=16000)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def _stop():
        try:
            for _ in range(20):
                am.stop_playback()
                time.sleep(0.005)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    tp = threading.Thread(target=_play, daemon=True)
    ts = threading.Thread(target=_stop, daemon=True)
    tp.start()
    ts.start()
    tp.join(timeout=5.0)
    ts.join(timeout=5.0)
    assert not tp.is_alive(), "play() deadlock"
    assert not ts.is_alive(), "stop_playback() deadlock"
    assert not errors
