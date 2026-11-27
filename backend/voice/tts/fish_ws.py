"""TTS Fish Audio vía WebSocket en tiempo real (E2).

Protocolo (docs.fish.audio/api-reference/endpoint/websocket/tts-live):
- Endpoint: ``wss://api.fish.audio/v1/tts/live``
- Headers: ``Authorization: Bearer <FISH_API_KEY>`` y ``model: <modelo>``.
- Serialización MessagePack en ambos sentidos (binario).
- Cliente -> servidor:
    {"event": "start", "request": {...}}   # una vez, parámetros TTS
    {"event": "text",  "text": "..."}      # fragmentos progresivos
    {"event": "flush"}                     # fuerza síntesis de lo bufferizado
    {"event": "stop"}                      # cierre de sesión
- Servidor -> cliente:
    {"event": "audio", "audio": <bytes>}   # chunks de audio incrementales
    {"event": "finish", "reason": "stop"|"error"}
    {"event": "log", ...}

El ``request`` usa los mismos campos que la API HTTP ``POST /v1/tts``
(text vacío, reference_id, format, sample_rate, normalize, latency).
Con ``format="pcm"`` el audio llega como PCM 16-bit mono a
``sample_rate``; si el servidor devolviera WAV se decodifica con
soundfile (detección por cabecera RIFF).

Seguridad: la clave solo se lee de ``FISH_API_KEY``; nunca se registra.
"""

from __future__ import annotations

import asyncio
import io
import os
import time
from typing import Any, AsyncIterator

import numpy as np

from backend.voice.tts.base import TTSError
from backend.voice.tts.fish_speech_text import FISH_LANGUAGE, FISH_TEMPERATURE, FISH_TOP_P, fish_speech_text
from backend.voice.tts.fish import (
    FISH_DEFAULT_MODEL,
    FISH_SAMPLE_RATE,
    JARVIS_FISH_REFERENCE_ID,
    _resample,
)

FISH_WS_URL = "wss://api.fish.audio/v1/tts/live"


class FishAudioWebSocketTTS:
    """Motor TTS streaming sobre WebSocket (una sesión por turno)."""

    name = "fish-audio-ws"
    sample_rate = FISH_SAMPLE_RATE

    def __init__(
        self,
        reference_id: str = JARVIS_FISH_REFERENCE_ID,
        *,
        model: str = FISH_DEFAULT_MODEL,
        api_key: str | None = None,
        connect_timeout_s: float = 10.0,
        first_audio_timeout_s: float = 15.0,
        idle_timeout_s: float = 20.0,
        max_drain_s: float = 300.0,
        chunk_length: int = 120,
        latency: str = "normal",
        ws_url: str = FISH_WS_URL,
    ) -> None:
        self.reference_id = reference_id
        self.model = model
        self._api_key = api_key if api_key is not None else os.environ.get(
            "FISH_API_KEY", ""
        )
        self.connect_timeout_s = connect_timeout_s
        self.first_audio_timeout_s = first_audio_timeout_s
        self.idle_timeout_s = idle_timeout_s
        self.max_drain_s = max_drain_s
        self.chunk_length = chunk_length
        self.latency = latency
        self.ws_url = ws_url
        self._available: bool | None = None
        # Métricas del último turno (las lee VoiceManager para E4)
        self.last_session: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------

    def is_ready(self) -> bool:
        if self._available is None:
            try:
                import msgpack  # noqa: F401
                import websockets  # noqa: F401
            except ImportError:
                self._available = False
                return False
            self._available = bool(self._api_key)
        return self._available

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.name,
            "ready": self.is_ready(),
            "model": self.model,
            "reference_id": self.reference_id,
            "has_api_key": bool(self._api_key),
            "sample_rate": self.sample_rate,
            "transport": "websocket",
            "normalization_language": FISH_LANGUAGE,
            "temperature": FISH_TEMPERATURE,
            "top_p": FISH_TOP_P,
        }

    # ------------------------------------------------------------------
    # Sesión streaming
    # ------------------------------------------------------------------

    async def synthesize_stream(
        self,
        texts: AsyncIterator[str],
        *,
        cancel: asyncio.Event | None = None,
    ) -> AsyncIterator[np.ndarray]:
        """Consume fragmentos de texto y produce chunks de audio FIFO.

        - Abre una sesión WS, envía ``start`` y luego ``text``+``flush``
          por cada fragmento (los fragmentos ya son unidades semánticas
          del segmentador: no se cortan palabras ni números).
        - Un lector concurrente decodifica mensajes ``audio`` y los
          entrega en orden; ``finish`` cierra la sesión.
        - ``cancel`` (asyncio.Event) aborta la sesión y limpia recursos.
        - Lanza ``TTSError`` si falla antes del primer audio; si falla a
          mitad, deja de emitir y propaga el error al final del generador.
        """
        if not self.is_ready():
            raise TTSError(
                "Fish Audio WS no configurado: falta FISH_API_KEY "
                "o msgpack/websockets no están instalados"
            )
        import msgpack
        import websockets

        metrics: dict[str, Any] = {
            "connect_ms": 0.0, "first_audio_ms": 0.0,
            "audio_chunks": 0, "total_ms": 0.0, "errors": 0,
        }
        t_session = time.perf_counter()
        audio_q: asyncio.Queue = asyncio.Queue(maxsize=8)
        reader_done = asyncio.Event()
        reader_failed = asyncio.Event()
        session_error: list[str] = []
        first_audio_t: float | None = None
        # E6-M1 VOICE FIX: seguimiento de entrega por fragmento.
        # El protocolo Fish WS no etiqueta el audio por fragmento, así que
        # la certeza solo cubre: (a) fragmentos nunca enviados, (b) fragmentos
        # enviados después de que el lector murió (sesión muerta no sintetiza).
        sent_count = 0
        sent_after_reader_done = 0
        finish_reason: str | None = None
        clean_end = False
        # E6-M1.1 VOICE DRAIN: motivo de cierre e instrumentación de
        # drenaje (se rellenan en el bucle de drenaje; inicializados
        # aquí para que el finally siempre los tenga).
        close_reason = "eof"
        drain_idle_ms = 0.0
        backpressure_ms = 0.0

        def _elapsed() -> float:
            return (time.perf_counter() - t_session) * 1000

        async def _reader(ws) -> None:
            nonlocal first_audio_t, finish_reason, clean_end
            try:
                async for raw in ws:
                    if cancel is not None and cancel.is_set():
                        break
                    if isinstance(raw, str):
                        continue  # frames de texto inesperados: ignorar
                    try:
                        msg = msgpack.unpackb(raw, raw=False)
                    except Exception as exc:  # noqa: BLE001
                        session_error.append(f"msgpack: {exc}")
                        metrics["errors"] += 1
                        continue
                    if not isinstance(msg, dict):
                        continue
                    ev = msg.get("event")
                    if ev == "audio":
                        payload = msg.get("audio")
                        if not payload:
                            continue
                        if first_audio_t is None:
                            first_audio_t = time.perf_counter()
                            metrics["first_audio_ms"] = round(_elapsed(), 1)
                        metrics["audio_chunks"] += 1
                        try:
                            audio = self._decode_audio(bytes(payload))
                        except TTSError as exc:
                            session_error.append(str(exc))
                            metrics["errors"] += 1
                            continue
                        if audio.size:
                            # Backpressure: si la cola está llena esperar
                            # (el consumidor reproduce al ritmo del audio).
                            try:
                                audio_q.put_nowait(audio)
                            except asyncio.QueueFull:
                                await audio_q.put(audio)
                    elif ev == "finish":
                        reason = msg.get("reason", "")
                        finish_reason = reason or "finish"
                        if reason == "error":
                            session_error.append("finish: error")
                            metrics["errors"] += 1
                        else:
                            clean_end = True
                        break
                    # "log" y otros eventos: ignorar
            except Exception as exc:  # noqa: BLE001
                session_error.append(f"reader: {exc}")
                metrics["errors"] += 1
            finally:
                # Fallo = el lector terminó SIN finish limpio (error,
                # excepción o cierre sin finish). Un finish "stop" normal
                # NO es fallo: los envíos previos sí se sintetizaron.
                if not clean_end:
                    reader_failed.set()
                reader_done.set()

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "model": self.model,
        }
        t_connect = time.perf_counter()
        try:
            ws = await asyncio.wait_for(
                websockets.connect(
                    self.ws_url, additional_headers=headers,
                    max_size=8 * 1024 * 1024,
                ),
                timeout=self.connect_timeout_s,
            )
        except Exception as exc:  # noqa: BLE001
            metrics["total_ms"] = round(_elapsed(), 1)
            self.last_session = dict(metrics)
            raise TTSError(f"fish-ws: conexión falló: {exc}") from exc
        metrics["connect_ms"] = round(
            (time.perf_counter() - t_connect) * 1000, 1
        )

        async def _send(obj: dict) -> None:
            await ws.send(msgpack.packb(obj, use_bin_type=True))

        try:
            request = {
                "text": "",
                "reference_id": self.reference_id,
                "format": "pcm",
                "sample_rate": self.sample_rate,
                "normalize": True,
                "language": FISH_LANGUAGE,
                "temperature": FISH_TEMPERATURE,
                "top_p": FISH_TOP_P,
                "latency": self.latency,
                "chunk_length": self.chunk_length,
            }
            await _send({"event": "start", "request": request})
        except Exception as exc:  # noqa: BLE001
            await ws.close()
            metrics["total_ms"] = round(_elapsed(), 1)
            self.last_session = dict(metrics)
            raise TTSError(f"fish-ws: start falló: {exc}") from exc

        reader_task = asyncio.create_task(_reader(ws))
        first_audio_seen = False
        stream_failed = False

        try:
            async for text in texts:
                if cancel is not None and cancel.is_set():
                    break
                frag = fish_speech_text(text)
                if not frag:
                    continue
                try:
                    await _send({"event": "text", "text": frag})
                    await _send({"event": "flush"})
                except Exception as exc:  # noqa: BLE001
                    session_error.append(f"send: {exc}")
                    metrics["errors"] += 1
                    stream_failed = True
                    break
                sent_count += 1
                if reader_failed.is_set():
                    sent_after_reader_done += 1
                # Entregar audio recibido mientras llega más texto
                while True:
                    try:
                        audio = audio_q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    first_audio_seen = True
                    t_yield = time.perf_counter()
                    yield audio
                    backpressure_ms += (
                        time.perf_counter() - t_yield) * 1000.0
                # Timeout esperando el primer audio tras enviar texto
                if not first_audio_seen and metrics["audio_chunks"] == 0:
                    try:
                        audio = await asyncio.wait_for(
                            audio_q.get(),
                            timeout=self.first_audio_timeout_s,
                        )
                        first_audio_seen = True
                        t_yield = time.perf_counter()
                        yield audio
                        backpressure_ms += (
                            time.perf_counter() - t_yield) * 1000.0
                    except asyncio.TimeoutError:
                        session_error.append("timeout primer audio")
                        metrics["errors"] += 1
                        stream_failed = True
                        break
                    except asyncio.CancelledError:
                        raise
            # Fin de texto: cerrar sesión y drenar audio restante
            if not stream_failed and not (cancel is not None and cancel.is_set()):
                try:
                    await _send({"event": "stop"})
                except Exception:  # noqa: BLE001
                    pass
            # Drenar la cola. E6-M1.1 VOICE DRAIN: el timeout mide
            # INACTIVIDAD REAL de síntesis (tiempo sin audio nuevo del
            # reader), NO tiempo absoluto desde el fin de textos. La
            # reproducción a tiempo real (synth_q maxsize=1 -> play
            # bloqueante) hace que este generador avanza a velocidad de
            # playback; un deadline absoluto mataba sesiones largas con
            # audio aún en camino. El backpressure propio NUNCA cuenta
            # como inactividad: mientras audio_q entregue, el reloj se
            # reinicia. Límite de seguridad: max_drain_s absoluto.
            last_audio_t = time.perf_counter()
            hard_deadline = last_audio_t + self.max_drain_s
            drain_idle_ms = 0.0
            # backpressure_ms ya acumula la fase de textos; se sigue
            # acumulando en el drenaje (no se reinicia).
            close_reason = "eof"
            aborted = stream_failed or (
                cancel is not None and cancel.is_set()
            )
            while True:
                if reader_done.is_set() and audio_q.empty():
                    close_reason = "reader_done"
                    break
                if aborted and audio_q.empty():
                    close_reason = "aborted"
                    break
                if time.perf_counter() > hard_deadline:
                    session_error.append("timeout máximo drenaje")
                    metrics["errors"] += 1
                    close_reason = "max_drain_timeout"
                    break
                try:
                    audio = await asyncio.wait_for(
                        audio_q.get(), timeout=0.25
                    )
                except asyncio.TimeoutError:
                    if reader_done.is_set():
                        close_reason = "reader_done_idle"
                        break
                    # Inactividad real: solo si NO llega audio nuevo
                    # durante idle_timeout_s. El tiempo de espera aquí
                    # es inactividad genuina de Fish (el reader no está
                    # bloqueado por backpressure: audio_q está vacío).
                    idle_for = time.perf_counter() - last_audio_t
                    drain_idle_ms += 250.0
                    if idle_for > self.idle_timeout_s:
                        session_error.append("timeout inactividad")
                        metrics["errors"] += 1
                        close_reason = "idle_timeout"
                        break
                    continue
                except asyncio.CancelledError:
                    raise
                last_audio_t = time.perf_counter()
                t_yield = time.perf_counter()
                yield audio
                # Tiempo suspendido en yield = consumidor reproduciendo
                # (backpressure propio). Se mide, no cuenta como
                # inactividad.
                backpressure_ms += (time.perf_counter() - t_yield) * 1000.0
        finally:
            metrics["total_ms"] = round(_elapsed(), 1)
            # E6-M1 VOICE FIX: evidencia de entrega para recuperación.
            metrics["fragments_sent"] = sent_count
            metrics["sent_after_reader_done"] = sent_after_reader_done
            metrics["reader_failed"] = reader_failed.is_set()
            metrics["finish_reason"] = finish_reason
            metrics["clean_end"] = clean_end
            metrics["close_reason"] = close_reason
            metrics["drain_idle_ms"] = round(drain_idle_ms, 1)
            metrics["backpressure_ms"] = round(backpressure_ms, 1)
            self.last_session = dict(metrics)
            if not reader_done.is_set():
                reader_task.cancel()
                try:
                    await reader_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

        if session_error and not first_audio_seen:
            raise TTSError(
                "fish-ws: " + "; ".join(session_error[:3])
            )
        # Fallo a mitad (tras primer audio): el consumidor ya tiene
        # audio; el turno termina sin duplicar la respuesta.

    # ------------------------------------------------------------------
    # Decodificación de audio
    # ------------------------------------------------------------------

    def _decode_audio(self, payload: bytes) -> np.ndarray:
        """PCM s16 mono o WAV (detección por RIFF) -> float32 mono."""
        if not payload:
            return np.zeros(0, dtype=np.float32)
        if payload[:4] == b"RIFF":
            return self._decode_wav(payload)
        # PCM 16-bit little-endian mono
        try:
            pcm = np.frombuffer(payload, dtype="<i2")
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"fish-ws: pcm inválido: {exc}") from exc
        audio = pcm.astype(np.float32) / 32768.0
        if self.sample_rate != FISH_SAMPLE_RATE:
            audio = _resample(audio, self.sample_rate, FISH_SAMPLE_RATE)
        return audio

    @staticmethod
    def _decode_wav(wav_bytes: bytes) -> np.ndarray:
        try:
            import soundfile as sf
        except ImportError as exc:
            raise TTSError("soundfile no está instalado") from exc
        try:
            data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"fish-ws: wav inválido: {exc}") from exc
        if data.ndim > 1:
            data = data.mean(axis=1)
        audio = np.asarray(data, dtype=np.float32)
        if sr != FISH_SAMPLE_RATE:
            audio = _resample(audio, sr, FISH_SAMPLE_RATE)
        return audio
