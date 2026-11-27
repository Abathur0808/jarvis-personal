"""Motor full-duplex de JARVIS PERSONAL (MARK 7).

Arquitectura nueva que reemplaza al NLMS + heurísticas de barge-in:

- **AEC3** (WebRTC, vía ``pywebrtc_audio.AudioProcessor``) como cancelador
  acústico principal, con supresión de ruido, high-pass y probabilidad de
  voz espectral.
- **Referencia far sincronizada**: búfer circular alimentado desde el
  callback REAL de salida del altavoz (no desde la cola de síntesis), con
  línea de retardo configurable para alinear near/far en el tiempo.
- **Controlador de interrupciones único**: confirma una intervención humana
  durante SPEAKING usando probabilidad de voz + doble habla + energía
  residual, sin ventanas de calentamiento arbitrarias.
- **Generaciones de audio**: cada respuesta hablada tiene un ID; al
  interrumpir se invalida la generación y ningún fragmento tardío puede
  volver a reproducirse.
- **Telemetría**: métricas por bloque y eventos correlacionables.

El motor NO sustituye a Fish/Whisper/BrainManager: se integra en el
``VoiceManager`` existente detrás de ``VoiceConfig.full_duplex_engine``.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

try:  # WebRTC AEC3 (opcional pero requerido para el motor nuevo)
    from pywebrtc_audio import AudioProcessor

    _AEC3_AVAILABLE = True
except Exception:  # noqa: BLE001
    AudioProcessor = None  # type: ignore[assignment]
    _AEC3_AVAILABLE = False


# ---------------------------------------------------------------------------
# Referencia far (altavoz) sincronizada
# ---------------------------------------------------------------------------


class FarEndBuffer:
    """Referencia far (altavoz) indexada por RELOJ de pared (monotonic).

    A diferencia de un búfer circular por eventos de escritura, este búfer
    almacena los trozos de audio far junto con su timestamp de emisión
    (``time.monotonic()`` en el callback de salida). La lectura se hace por
    ventana temporal: ``get_block(n, end_ts)`` devuelve las ``n`` muestras
    far que corresponden al intervalo ``[end_ts - delay - n/sr, end_ts -
    delay]``. Los huecos sin reproducción (silencios, pausas Fish, stop)
    devuelven CEROS en la posición temporal correcta, nunca un bloque
    antiguo repetido. Esto mantiene la alineación near/far aunque el
    altavoz deje de emitir.

    Relación de timestamps: tanto la captura (mic) como la emisión
    (altavoz) usan ``time.monotonic()`` del mismo proceso, por lo que son
    comparables. El ``delay_ms`` debe cubrir la latencia de salida
    (buffer del dispositivo) + retardo acústico altavoz→micrófono.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        capacity_s: float = 2.0,
        delay_ms: float = 40.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.delay_s = delay_ms / 1000.0
        self.capacity_s = capacity_s
        # (start_ts, samples) ordenados por start_ts.
        self._chunks: deque[tuple[float, np.ndarray]] = deque()
        self._lock = threading.Lock()
        self._total_samples = 0
        self._first_ts: float | None = None
        self._last_end_ts: float | None = None

    def push(self, samples: np.ndarray, timestamp: float) -> None:
        """Registra muestras far emitidas por el altavoz en `timestamp`
        (time.monotonic() del callback de salida)."""
        samples = np.asarray(samples, dtype=np.float32).ravel()
        n = int(samples.size)
        if n == 0:
            return
        ts = float(timestamp)
        with self._lock:
            self._chunks.append((ts, samples))
            self._total_samples += n
            if self._first_ts is None:
                self._first_ts = ts
            end = ts + n / self.sample_rate
            if self._last_end_ts is None or end > self._last_end_ts:
                self._last_end_ts = end
            self._prune()

    def _prune(self) -> None:
        """Descarta trozos más viejos que `capacity_s` respecto al último."""
        if self._last_end_ts is None:
            return
        cutoff = self._last_end_ts - self.capacity_s
        while self._chunks:
            start_ts, samples = self._chunks[0]
            chunk_end = start_ts + samples.size / self.sample_rate
            if chunk_end < cutoff:
                self._chunks.popleft()
            else:
                break

    def get_block(self, n: int, end_ts: float) -> np.ndarray:
        """Devuelve ``n`` muestras far para la ventana temporal que termina
        en ``end_ts - delay_s``. Huecos sin reproducción -> ceros."""
        n = int(n)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        target_end = float(end_ts) - self.delay_s
        target_start = target_end - n / self.sample_rate
        out = np.zeros(n, dtype=np.float32)
        with self._lock:
            for start_ts, samples in self._chunks:
                chunk_end = start_ts + samples.size / self.sample_rate
                ov_start = max(target_start, start_ts)
                ov_end = min(target_end, chunk_end)
                if ov_end <= ov_start:
                    continue
                i0 = int(round((ov_start - start_ts) * self.sample_rate))
                i1 = int(round((ov_end - start_ts) * self.sample_rate))
                o0 = int(round((ov_start - target_start) * self.sample_rate))
                o1 = int(round((ov_end - target_start) * self.sample_rate))
                i0 = max(0, min(i0, samples.size))
                i1 = max(0, min(i1, samples.size))
                o0 = max(0, min(o0, n))
                o1 = max(0, min(o1, n))
                m = min(i1 - i0, o1 - o0)
                if m > 0:
                    out[o0:o0 + m] = samples[i0:i0 + m]
        return out

    def reset(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0
            self._first_ts = None
            self._last_end_ts = None

    def set_delay_ms(self, delay_ms: float) -> None:
        """Actualiza el retardo near/far en caliente (MARK 7.5).

        Preserva los chunks de referencia ya almacenados; solo cambia la
        ventana temporal de lectura. Thread-safe.
        """
        with self._lock:
            self.delay_s = float(delay_ms) / 1000.0

    @property
    def delay_ms(self) -> float:
        return self.delay_s * 1000.0

    @property
    def available(self) -> bool:
        with self._lock:
            return self._total_samples >= self.sample_rate * self.delay_s

    @property
    def total_samples(self) -> int:
        with self._lock:
            return self._total_samples

    @property
    def chunk_count(self) -> int:
        with self._lock:
            return len(self._chunks)


# ---------------------------------------------------------------------------
# Motor AEC3
# ---------------------------------------------------------------------------


class AEC3Engine:
    """Cancelador acústico WebRTC AEC3 con framing de 10 ms.

    WebRTC AEC3 opera en frames de 10 ms (160 muestras @16 kHz). El motor
    bufferiza near/far en frames de 160 muestras antes de llamar a
    ``AudioProcessor.process``.

    Continuidad sample-exacta: la salida tiene EXACTAMENTE el mismo número
    de muestras que la entrada en cada llamada, sin pérdidas, duplicados
    ni ceros artificiales. Se garantiza con un "colchón" de frames de
    silencio procesados en ``reset()`` que absorbe el redondeo del framing
    (512 no es múltiplo de 160). El sobrante se conserva entre llamadas.

    Sincronización temporal: cada frame near recibe su ``end_ts``
    (time.monotonic) y la referencia far se lee por ventana temporal
    (ver ``FarEndBuffer``), de modo que los silencios/pausas no congelan
    la referencia.
    """

    FRAME = 160  # 10 ms @16 kHz
    PRIME_FRAMES = 4  # colchón de continuidad (640 muestras = 40 ms)

    @staticmethod
    def _validate_stream_delay_ms(value: int | None) -> int | None:
        """Valida stream_delay_ms para AudioProcessor (pywebrtc-audio 0.2.0).

        Contrato verificado:
        - Tipo: int (no float, no bool).
        - Rango: >= 0 (WebRTC acepta 0 = auto).
        - No se trunca silenciosamente: si es float, se rechaza.

        Devuelve el int validado o None. Lanza ValueError si inválido.
        """
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(f"stream_delay_ms debe ser int, no bool: {value!r}")
        if not isinstance(value, int):
            raise ValueError(
                f"stream_delay_ms debe ser int, no {type(value).__name__}: {value!r}. "
                "AudioProcessor requiere int (contrato pywebrtc-audio 0.2.0)."
            )
        if value < 0:
            raise ValueError(f"stream_delay_ms no puede ser negativo: {value}")
        return value

    def __init__(
        self,
        sample_rate: int = 16000,
        delay_ms: float = 40.0,
        noise_suppression: bool = True,
        high_pass_filter: bool = True,
        auto_gain_control: bool = False,
        ns_level: int = 1,
        stream_delay_ms: int | None = None,
    ) -> None:
        if not _AEC3_AVAILABLE:
            raise RuntimeError("pywebrtc_audio no está disponible")
        self.sample_rate = sample_rate
        # delay_ms: retardo near/far para FarEndBuffer (alineación temporal).
        # MARK 7.9.3: renombrado a far_delay_ms para evitar confusión con
        # AudioProcessor.stream_delay_ms (parámetro distinto del procesador).
        self.far_delay_ms = delay_ms
        # stream_delay_ms: pista de latencia de buffer para AudioProcessor
        # (WebRTC AEC3). Debe ser int (contrato de pywebrtc-audio 0.2.0).
        # None = no especificado (WebRTC estima internamente).
        self._ap_stream_delay_ms = self._validate_stream_delay_ms(stream_delay_ms)
        self.far = FarEndBuffer(sample_rate, delay_ms=delay_ms)
        # Construir AudioProcessor con stream_delay_ms si está disponible.
        ap_kwargs: dict[str, Any] = {
            "sample_rate": sample_rate,
            "num_channels": 1,
            "echo_cancellation": True,
            "noise_suppression": noise_suppression,
            "high_pass_filter": high_pass_filter,
            "auto_gain_control": auto_gain_control,
            "ns_level": ns_level,
        }
        if self._ap_stream_delay_ms is not None:
            ap_kwargs["stream_delay_ms"] = self._ap_stream_delay_ms
        self._ap = AudioProcessor(**ap_kwargs)
        self._lock = threading.Lock()
        # Buffer de entrada near (se consume en frames de 160).
        self._near_buf = np.zeros(0, dtype=np.float32)
        # Segmentos temporales del near: [n_restantes, front_ts] donde
        # front_ts es el time.monotonic() de la PRIMERA muestra restante
        # del segmento. Las muestras son contiguas a 16 kHz dentro del
        # segmento. Permite asignar a cada frame un end_ts real sin
        # depender de un reloj open-loop por conteo de muestras.
        self._near_segs: deque[list[float]] = deque()
        # Salida procesada pendiente de consumo (FIFO, memoria acotada).
        self._out_buf = np.zeros(0, dtype=np.float32)
        # Fin del último bloque near recibido (para detectar huecos).
        self._prev_block_end_ts: float | None = None
        # Tolerancia para considerar dos bloques contiguos (s).
        self.gap_tolerance_s = 0.004
        # Métricas (lectura sin lock; son floats).
        self.speech_probability = 0.5
        self.gain_db = 0.0
        self.process_count = 0
        self.error_count = 0
        self.last_error: str | None = None
        self.underflow_count = 0
        self.gap_count = 0
        self.discontinuity_count = 0
        self._prime()

    # -- referencia far -------------------------------------------------

    def push_far(self, samples: np.ndarray, timestamp: float) -> None:
        """Alimenta la referencia desde el callback de salida."""
        self.far.push(samples, timestamp)

    # -- procesamiento near --------------------------------------------

    def _process_frame(self, frame: np.ndarray, far_frame: np.ndarray) -> np.ndarray:
        try:
            cleaned = self._ap.process(frame, far_frame)
        except Exception as exc:  # noqa: BLE001
            self.error_count += 1
            self.last_error = str(exc)[:160]
            cleaned = frame
        self.process_count += 1
        try:
            self.speech_probability = float(
                getattr(self._ap, "speech_probability", 0.5)
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            self.gain_db = float(getattr(self._ap, "gain_db", 0.0))
        except Exception:  # noqa: BLE001
            pass
        return np.asarray(cleaned, dtype=np.float32).ravel()

    def _prime(self) -> None:
        """Procesa frames de silencio para crear el colchón de continuidad.

        No toca ``_near_buf``/``_near_segs``/``_prev_block_end_ts``: solo
        llena ``_out_buf`` con salida real de AEC3 (silencio) que se
        consumirá antes que el audio real, absorbiendo el redondeo del
        framing.
        """
        now = time.monotonic()
        silent = np.zeros(self.FRAME, dtype=np.float32)
        for _ in range(self.PRIME_FRAMES):
            far_frame = self.far.get_block(self.FRAME, now)
            cleaned = self._process_frame(silent, far_frame)
            self._out_buf = np.concatenate([self._out_buf, cleaned])

    def _pop_frame(self) -> tuple[np.ndarray, float]:
        """Extrae un frame de 160 muestras de ``_near_buf`` y devuelve
        (frame, end_ts) donde end_ts es el time.monotonic() de la última
        muestra del frame, interpolado desde los segmentos temporales."""
        frame = self._near_buf[:self.FRAME].copy()
        self._near_buf = self._near_buf[self.FRAME:]
        remaining = self.FRAME
        end_ts: float | None = None
        while remaining > 0 and self._near_segs:
            seg = self._near_segs[0]
            n_rem = int(seg[0])
            front_ts = float(seg[1])
            take = min(n_rem, remaining)
            # Última muestra tomada de este segmento:
            # índice (take-1) desde front_ts.
            end_ts = front_ts + (take - 1) / self.sample_rate
            seg[0] = n_rem - take
            seg[1] = front_ts + take / self.sample_rate
            remaining -= take
            if seg[0] <= 0:
                self._near_segs.popleft()
        if end_ts is None:
            # No debería ocurrir (invariante sum(seg.n)==near_buf.size),
            # pero por seguridad usamos el reloj actual.
            end_ts = time.monotonic()
        return frame, end_ts

    def process(
        self,
        near: np.ndarray,
        *,
        block_end_ts: float | None = None,
        now: float | None = None,
        discontinuity: bool = False,
    ) -> np.ndarray:
        """Procesa un bloque near y devuelve EXACTAMENTE tantas muestras
        limpias como de entrada, sin pérdidas ni duplicados.

        ``block_end_ts`` es el time.monotonic() de la ÚLTIMA muestra del
        bloque (callback de entrada). Si es None se usa ``now`` o el
        reloj actual. ``discontinuity`` fuerza la realineación temporal
        (overflow de entrada informado por sounddevice).
        """
        near = np.asarray(near, dtype=np.float32).ravel()
        if near.size == 0:
            return near.copy()
        if block_end_ts is None:
            block_end_ts = now if now is not None else time.monotonic()
        block_end_ts = float(block_end_ts)
        n = int(near.size)
        # block_end_ts = tiempo de la última muestra; la primera está
        # (n-1) samples antes.
        block_start_ts = block_end_ts - (n - 1) / self.sample_rate
        with self._lock:
            # Detección de hueco/solape/discontinuidad respecto al bloque
            # anterior. En régimen estable, el primer sample del bloque
            # nuevo está a 1/sr del último sample del bloque previo.
            realign = bool(discontinuity)
            if self._prev_block_end_ts is not None and not realign:
                prev_end = self._prev_block_end_ts
                dt = block_start_ts - prev_end
                expected = 1.0 / self.sample_rate
                tol = self.gap_tolerance_s
                if dt > expected + tol or dt < expected - tol:
                    realign = True
                    self.gap_count += 1
            if realign and (self._near_buf.size or self._near_segs):
                # Realinear la línea de tiempo near/far SIN reiniciar el
                # filtro AEC3 (se preserva la convergencia). Se descarta
                # el resto parcial (< FRAME muestras, <10 ms) que precede
                # a la discontinuidad: no se pueden formar frames que
                # crucen un hueco temporal sin asociar far de otro
                # instante. Pérdida acotada y justificada.
                self._near_buf = np.zeros(0, dtype=np.float32)
                self._near_segs.clear()
                self.discontinuity_count += 1
            # Añadir el bloque como un nuevo segmento temporal.
            self._near_buf = np.concatenate([self._near_buf, near])
            self._near_segs.append([float(n), block_start_ts])
            self._prev_block_end_ts = block_end_ts
            # Formar frames de 160 y procesarlos con su far alineado.
            while self._near_buf.size >= self.FRAME:
                frame, frame_end_ts = self._pop_frame()
                far_frame = self.far.get_block(self.FRAME, frame_end_ts)
                cleaned = self._process_frame(frame, far_frame)
                self._out_buf = np.concatenate([self._out_buf, cleaned])
            # Consumir exactamente n muestras del FIFO.
            if self._out_buf.size >= n:
                result = self._out_buf[:n]
                self._out_buf = self._out_buf[n:]
                return result.copy()
            # Underflow (no debería ocurrir con el colchón): registrar y
            # devolver lo disponible + ceros como último recurso.
            self.underflow_count += 1
            pad = n - self._out_buf.size
            result = np.concatenate(
                [self._out_buf, np.zeros(pad, dtype=np.float32)]
            )
            self._out_buf = np.zeros(0, dtype=np.float32)
            return result

    @property
    def out_buf_samples(self) -> int:
        with self._lock:
            return int(self._out_buf.size)

    @property
    def near_buf_samples(self) -> int:
        with self._lock:
            return int(self._near_buf.size)

    def flush(self) -> np.ndarray:
        """Devuelve y limpia el audio procesado pendiente."""
        with self._lock:
            out = self._out_buf.copy()
            self._out_buf = np.zeros(0, dtype=np.float32)
            self._near_buf = np.zeros(0, dtype=np.float32)
            self._near_segs.clear()
            self._prev_block_end_ts = None
            return out

    def reset(self) -> None:
        """Reinicia AEC3, el búfer far y el reloj near (nuevo turno)."""
        with self._lock:
            try:
                self._ap.reset()
            except Exception:  # noqa: BLE001
                pass
            self._near_buf = np.zeros(0, dtype=np.float32)
            self._near_segs.clear()
            self._out_buf = np.zeros(0, dtype=np.float32)
            self._prev_block_end_ts = None
            self.underflow_count = 0
            self.gap_count = 0
            self.discontinuity_count = 0
        self.far.reset()
        self._prime()

    def set_delay_ms(self, delay_ms: float) -> None:
        """Actualiza el retardo near/far en caliente (MARK 7.5).

        Preserva el estado del filtro AEC3 (convergencia) y los chunks far
        ya almacenados; solo cambia la ventana temporal de lectura.
        MARK 7.9.3: actualiza far_delay_ms (antes stream_delay_ms, nombre
        confuso con AudioProcessor.stream_delay_ms).
        """
        self.far_delay_ms = float(delay_ms)
        self.far.set_delay_ms(delay_ms)


# ---------------------------------------------------------------------------
# Generaciones de audio (invalidación estilo Amadeus)
# ---------------------------------------------------------------------------


class AudioGeneration:
    """Identificador de generación de una respuesta hablada.

    Cada respuesta incrementa el ID. Al interrumpir, la generación activa
    se cancela y cualquier fragmento/resultado tardío que porte un ID
    antiguo se descarta. Seguro frente a carreras (el ID se captura por
    valor al encolar).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current = 0
        self._cancelled: set[int] = set()

    def _purge_cancelled_locked(self) -> None:
        """Descarta cancelaciones de generaciones ya no actuales.

        MARK 7.7: los IDs son monótonos y nunca se reutilizan, y
        ``is_current()`` solo depende de si la generación ACTUAL está
        cancelada (``generation == _current``). Las cancelaciones de IDs
        menores que la actual son irrelevantes (esas generaciones ya no
        pueden volver a ser actuales) y se purgan para acotar la memoria.
        Debe llamarse con ``self._lock`` tomado.
        """
        cur = self._current
        self._cancelled = {g for g in self._cancelled if g >= cur}

    def begin(self) -> int:
        """Inicia una nueva generación y devuelve su ID."""
        with self._lock:
            self._current += 1
            self._purge_cancelled_locked()
            return self._current

    @property
    def current(self) -> int:
        with self._lock:
            return self._current

    def cancel(self, generation: int | None = None) -> None:
        """Invalida una generación (por defecto la actual)."""
        with self._lock:
            gid = self._current if generation is None else generation
            self._cancelled.add(gid)
            # PURGAR también aquí: cancelar una generación antigua (ID <
            # actual) no debe acumular entradas; solo la actual es relevante.
            self._purge_cancelled_locked()

    def is_cancelled(self, generation: int) -> bool:
        with self._lock:
            return generation in self._cancelled

    def is_current(self, generation: int) -> bool:
        with self._lock:
            return generation == self._current and generation not in self._cancelled


# ---------------------------------------------------------------------------
# Controlador de interrupciones (barge-in) full-duplex
# ---------------------------------------------------------------------------


@dataclass
class InterruptionConfig:
    """Umbrales del controlador de interrupciones.

    No son ventanas arbitrarias de calentamiento: son tiempos de
    CONFIRMACIÓN de voz humana sostenida, necesarios para distinguir una
    interrupción real de un golpe de voz / ruido / eco residual.
    """

    # Probabilidad de voz espectral (WebRTC) mínima para considerar voz.
    speech_prob_threshold: float = 0.5
    # Energía RMS mínima de la señal LIMPIA (post-AEC3) para considerar voz.
    clean_rms_threshold: float = 0.008
    # Tiempo de confirmación de interrupción (ms). La voz debe sostenerse
    # este tiempo con speech_prob alto para disparar el barge-in.
    confirm_ms: int = 180
    # Doble habla: si la energía del mic crudo supera claramente la
    # referencia far, hay voz humana además del eco -> confirmar antes.
    double_talk_ratio: float = 1.8
    # Si el AEC3 reporta error, no bloquear el barge-in (degradación
    # controlada): basta con la confirmación de voz.
    allow_when_aec_error: bool = True


@dataclass
class InterruptionEvent:
    """Evento emitido por el controlador."""

    kind: str  # 'interrupt' | 'candidate' | 'rejected' | 'reset'
    ts: float
    reason: str = ""
    speech_ms: float = 0.0
    speech_prob: float = 0.0
    clean_rms: float = 0.0
    double_talk: bool = False
    generation: int = 0


class InterruptionController:
    """Único controlador de interrupciones full-duplex.

    Opera por bloque de audio durante SPEAKING. Confirma una intervención
    humana cuando la señal LIMPIA (post-AEC3) mantiene voz sostenida con
    probabilidad espectral alta. No depende de la palabra «JARVIS» ni de
    ventanas de calentamiento arbitrarias.
    """

    def __init__(
        self,
        config: InterruptionConfig | None = None,
        on_event: Callable[[InterruptionEvent], None] | None = None,
    ) -> None:
        self.config = config or InterruptionConfig()
        self._on_event = on_event
        self._lock = threading.Lock()
        self._candidate_since: float | None = None
        self._candidate_speech_ms = 0.0
        self._last_speech_prob = 0.0
        self._last_clean_rms = 0.0
        self._last_double_talk = False
        self._interrupt_count = 0
        self._false_alarm_count = 0
        self._reset()

    def _reset(self) -> None:
        self._candidate_since = None
        self._candidate_speech_ms = 0.0

    def _emit(self, kind: str, reason: str = "", **kw: Any) -> None:
        ev = InterruptionEvent(
            kind=kind,
            ts=time.monotonic(),
            reason=reason,
            speech_prob=self._last_speech_prob,
            clean_rms=self._last_clean_rms,
            double_talk=self._last_double_talk,
            **kw,
        )
        if self._on_event is not None:
            try:
                self._on_event(ev)
            except Exception:  # noqa: BLE001
                pass

    def process_block(
        self,
        *,
        now: float,
        near_rms: float,
        clean_rms: float,
        speech_prob: float,
        far_rms: float,
        playing: bool,
        aec_ok: bool = True,
        generation: int = 0,
        block_ms: float = 32.0,
    ) -> bool:
        """Procesa un bloque durante SPEAKING.

        Devuelve True si se debe interrumpir (barge-in confirmado).
        """
        self._last_speech_prob = speech_prob
        self._last_clean_rms = clean_rms
        # Doble habla: energía del mic crudo claramente superior a la far.
        # Solo tiene sentido cuando hay reproducción activa (far != 0);
        # en huecos TTS la referencia far es silencio y near>far siempre.
        double_talk = (
            playing
            and far_rms > 1e-6
            and near_rms > self.config.double_talk_ratio * far_rms
        )
        self._last_double_talk = double_talk

        # Voz humana confirmada: probabilidad espectral alta + energía
        # limpia suficiente. El AEC3 ya eliminó el eco, así que la voz
        # residual es del usuario.
        voice_active = (
            speech_prob >= self.config.speech_prob_threshold
            and clean_rms >= self.config.clean_rms_threshold
        )

        if not voice_active:
            if self._candidate_since is not None:
                self._emit("rejected", reason="voz_ceso")
            self._reset()
            return False

        # Reforzar con doble habla si el AEC3 está degradado.
        if not aec_ok and not double_talk and not self.config.allow_when_aec_error:
            self._reset()
            return False

        if self._candidate_since is None:
            self._candidate_since = now
            self._candidate_speech_ms = 0.0
            self._emit("candidate", reason="inicio_voz")
            return False

        elapsed_ms = (now - self._candidate_since) * 1000.0
        self._candidate_speech_ms += block_ms
        if elapsed_ms >= self.config.confirm_ms:
            self._interrupt_count += 1
            self._emit(
                "interrupt",
                reason="voz_confirmada",
                speech_ms=round(self._candidate_speech_ms, 1),
                generation=generation,
            )
            self._reset()
            return True
        return False

    def reset(self) -> None:
        self._reset()

    @property
    def stats(self) -> dict[str, int]:
        return {
            "interrupts": self._interrupt_count,
            "false_alarms": self._false_alarm_count,
        }


# ---------------------------------------------------------------------------
# Motor full-duplex (orquestador)
# ---------------------------------------------------------------------------


@dataclass
class FullDuplexConfig:
    sample_rate: int = 16000
    block_size: int = 512
    aec_delay_ms: float = 40.0
    noise_suppression: bool = True
    high_pass_filter: bool = True
    auto_gain_control: bool = False
    interruption: InterruptionConfig = field(default_factory=InterruptionConfig)
    # MARK 7.9.3: pista de latencia de buffer para AudioProcessor (WebRTC AEC3).
    # Debe ser int (contrato pywebrtc-audio 0.2.0). None = no especificado
    # (WebRTC estima internamente). No confundir con aec_delay_ms (FarEndBuffer).
    stream_delay_ms: int | None = None


class FullDuplexEngine:
    """Orquestador del motor full-duplex.

    Recibe bloques de micrófono (near) y referencia far (desde el
    altavoz), produce audio limpio y decide interrupciones. No conoce
    Fish/Whisper/BrainManager: el ``VoiceManager`` los coordina.
    """

    def __init__(
        self,
        config: FullDuplexConfig | None = None,
        on_interruption: Callable[[InterruptionEvent], None] | None = None,
        on_block: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.config = config or FullDuplexConfig()
        self.aec = AEC3Engine(
            sample_rate=self.config.sample_rate,
            delay_ms=self.config.aec_delay_ms,
            noise_suppression=self.config.noise_suppression,
            high_pass_filter=self.config.high_pass_filter,
            auto_gain_control=self.config.auto_gain_control,
            stream_delay_ms=self.config.stream_delay_ms,
        )
        self.generations = AudioGeneration()
        # Controller emits synchronously while process_block owns _lock.
        # Deliver external callbacks only AFTER releasing that lock: the
        # manager cancels this same engine in its interruption callback.
        self._on_interruption = on_interruption
        self._pending_events: list[InterruptionEvent] = []
        self.controller = InterruptionController(
            self.config.interruption, on_event=self._pending_events.append
        )
        self._on_block = on_block
        self._lock = threading.Lock()
        self._speaking = False
        self._generation = 0
        self._block_count = 0
        self._interrupt_latency_ms: list[float] = []

    # -- referencia far -------------------------------------------------

    def push_far(self, samples: np.ndarray, timestamp: float) -> None:
        self.aec.push_far(samples, timestamp)

    # -- ciclo de vida --------------------------------------------------

    def begin_speaking(self) -> int:
        """Inicia una respuesta hablada: nueva generación + reset AEC."""
        with self._lock:
            self._generation = self.generations.begin()
            self._speaking = True
            self.controller.reset()
            self.aec.reset()
            return self._generation

    def end_speaking(self) -> None:
        with self._lock:
            self._speaking = False
            self.controller.reset()

    def cancel(self) -> None:
        """Interrupción: invalida la generación actual."""
        with self._lock:
            self.generations.cancel(self._generation)
            self._speaking = False
            self.controller.reset()

    # -- procesamiento por bloque --------------------------------------

    def process_block(
        self,
        near: np.ndarray,
        *,
        now: float | None = None,
        block_end_ts: float | None = None,
        discontinuity: bool = False,
        playing: bool = True,
    ) -> tuple[np.ndarray, bool]:
        """Procesa un bloque near. Devuelve (audio_limpio, interrupt).

        ``block_end_ts`` es el time.monotonic() de la última muestra del
        bloque de entrada; ``discontinuity`` indica overflow/gap informado
        por el callback de captura.
        """
        now = now if now is not None else time.monotonic()
        near = np.asarray(near, dtype=np.float32).ravel()
        near_rms = float(np.sqrt(np.mean(near.astype(np.float64) ** 2))) if near.size else 0.0
        clean = self.aec.process(
            near, block_end_ts=block_end_ts, now=now, discontinuity=discontinuity
        )
        clean_rms = float(np.sqrt(np.mean(clean.astype(np.float64) ** 2))) if clean.size else 0.0
        far_block = self.aec.far.get_block(near.size, now)
        far_rms = float(np.sqrt(np.mean(far_block.astype(np.float64) ** 2))) if far_block.size else 0.0
        speech_prob = float(self.aec.speech_probability)
        aec_ok = self.aec.error_count == 0
        block_ms = (near.size / self.config.sample_rate) * 1000.0

        interrupt = False
        with self._lock:
            # No interruption while the response is still being generated
            # or between playback chunks. Keep processing AEC reference,
            # but require real playback for an automatic cancellation.
            if self._speaking and playing:
                interrupt = self.controller.process_block(
                    now=now,
                    near_rms=near_rms,
                    clean_rms=clean_rms,
                    speech_prob=speech_prob,
                    far_rms=far_rms,
                    playing=playing,
                    aec_ok=aec_ok,
                    generation=self._generation,
                    block_ms=block_ms,
                )
            else:
                self.controller.reset()
            events = self._pending_events[:]
            self._pending_events.clear()
        if self._on_interruption is not None:
            for event in events:
                try:
                    self._on_interruption(event)
                except Exception:  # noqa: BLE001
                    pass
        self._block_count += 1
        if self._on_block is not None:
            try:
                self._on_block(
                    {
                        "ts": round(now, 3),
                        "near_rms": round(near_rms, 5),
                        "clean_rms": round(clean_rms, 5),
                        "far_rms": round(far_rms, 5),
                        "speech_prob": round(speech_prob, 3),
                        "double_talk": self.controller._last_double_talk,
                        "interrupt": interrupt,
                        "generation": self._generation,
                        "playing": playing,
                    }
                )
            except Exception:  # noqa: BLE001
                pass
        return clean, interrupt

    # -- telemetría -----------------------------------------------------

    def telemetry(self) -> dict[str, Any]:
        return {
            "aec_process_count": self.aec.process_count,
            "aec_error_count": self.aec.error_count,
            "aec_last_error": self.aec.last_error,
            "aec_underflow_count": self.aec.underflow_count,
            "aec_gap_count": self.aec.gap_count,
            "aec_discontinuity_count": self.aec.discontinuity_count,
            "out_buf_samples": self.aec.out_buf_samples,
            "near_buf_samples": self.aec.near_buf_samples,
            "speech_probability": round(self.aec.speech_probability, 3),
            "gain_db": round(self.aec.gain_db, 2),
            "far_available": self.aec.far.available,
            "far_total_samples": self.aec.far.total_samples,
            "far_chunks": self.aec.far.chunk_count,
            "generation": self._generation,
            "speaking": self._speaking,
            "controller": self.controller.stats,
            "block_count": self._block_count,
        }

    def reset(self) -> None:
        self.aec.reset()
        self.controller.reset()

    def set_aec_delay_ms(self, delay_ms: float) -> None:
        """Actualiza el retardo AEC3 en caliente (MARK 7.5).

        Preserva la convergencia del filtro; solo cambia la ventana
        temporal near/far. Usado al cambiar la combinación de dispositivos
        con una calibración válida.
        """
        self.config.aec_delay_ms = float(delay_ms)
        self.aec.set_delay_ms(delay_ms)

    def reset_far(self) -> None:
        """Limpia la referencia far (cambio de dispositivo de salida).

        Descarta bloques de la salida anterior para que no contaminen la
        referencia AEC3. No reinicia el filtro AEC3 (conserva convergencia).
        """
        self.aec.far.reset()
