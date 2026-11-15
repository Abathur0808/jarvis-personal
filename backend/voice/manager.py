"""Orquestador del sistema de voz.

Flujo:
  Micrófono -> AudioManager -> VAD -> (wake check | query) -> STT ->
  ConversationManager (cerebro+memoria) -> TTS -> Altavoces.

Modos:
- 'whisper': escucha continua; cada segmento se transcribe para buscar
  la wake word «jarvis». 100% local.
- 'manual': push-to-talk (botón); no hay wake word.

Hilos:
- Callback de audio (real-time): solo alimenta el VAD y encola segmentos.
- Worker thread: STT, cerebro, TTS y reproducción (bloqueante OK).
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Awaitable

import numpy as np

from backend.voice.audio import AudioManager, AudioError
from backend.voice.aec import EchoCanceller
from backend.voice.calibration_store import CalibrationStore, combination_id
from backend.voice.device_manager import (
    DeviceEvent,
    DeviceManager,
    DeviceWatcher,
)
from backend.voice.full_duplex import (
    FullDuplexConfig,
    FullDuplexEngine,
    InterruptionEvent,
)
from backend.voice.state import VoiceState, VoiceStateManager
from backend.voice.stt.base import STTEngine, STTError
from backend.voice.tts.base import TTSEngine, TTSError
from backend.voice.tts.segmenter import split_for_tts
from backend.voice.vad.detector import VadConfig, VoiceActivityDetector
from backend.voice.wake.ack import (
    ACK_PHRASES,
    PROGRESS_CATEGORIES,
    PROGRESS_PHRASES,
    PROGRESS_WARMUP_COUNT,
    ack_cache_dir,
    classify_progress_category,
    load_ack_cache,
    save_ack_cache,
    voice_key_for,
)
from backend.voice.phrase_cache import get_phrase_cache
from backend.voice.phrases import (
    get_contextual_phrase,
    get_daily_template,
    get_random_phrase,
)
from backend.voice.wake.detector import WhisperWakeDetector, ManualWakeDetector


@dataclass
class VoiceConfig:
    wake_mode: str = "whisper"          # 'whisper' | 'manual'
    wake_word: str = "jarvis"
    user_id: str = "default"            # perfil activo
    sample_rate: int = 16000
    stt_model: str = "small"  # base no reconoce «Jarvis» fiable (ver Fase 3)
    stt_device: str = "auto"  # 'auto' -> cuda/float16 si hay GPU, si no cpu/int8
    tts_voice: str = "es_ES-davefx-medium"
    tts_provider: str = "edge"          # 'fish' | 'edge' (neural online) | 'piper' (local rápido)
    conversation_mode: bool = False     # True: sigue escuchando tras responder
    allow_barge_in: bool = True         # interrumpir a JARVIS hablando (con AEC anti-eco)
    aec_enabled: bool = True            # cancelación de eco acústico durante SPEAKING
    # MARK 7: motor full-duplex nuevo (AEC3 WebRTC + controlador de
    # interrupciones + generaciones). Si False se usa el NLMS legado.
    full_duplex_engine: bool = False
    aec3_delay_ms: float = 40.0         # retardo near/far estimado (salida+acústica)
    aec3_noise_suppression: bool = True
    aec3_high_pass: bool = True
    aec3_auto_gain: bool = False
    # MARK 7.9.3: pista de latencia de buffer para AudioProcessor (WebRTC AEC3).
    # Debe ser int (contrato pywebrtc-audio 0.2.0). None = no especificado
    # (WebRTC estima internamente). Solo se aplica al construir el motor;
    # cambios requieren reinicio. No confundir con aec3_delay_ms (FarEndBuffer).
    stream_delay_ms: int | None = None
    listen_timeout_s: float = 15.0      # límite de captura por turno (no cierra la conversación)
    echo_tail_ms: int = 2000            # E6-M1.1 ESCUCHA: ventana anti-eco post-TTS (bleed de parlantes)
    barge_in_min_ms: int = 300          # habla mínima para confirmar barge-in
    barge_in_warmup_ms: int = 1500      # calentamiento AEC: no interrumpir con el propio eco
    input_gain: float = 8.0             # ganancia digital del mic (AGC fijo)
    greeting_enabled: bool = True       # saludo TTS al iniciar la app
    tts_enabled: bool = True            # respuesta por voz activada
    tts_rate: str = "+0%"               # velocidad Edge TTS (ej. "+10%")
    private_mode: bool = False          # bloquea proveedores externos
    vad_start: float = 0.012             # umbral VAD inicio de voz (post-gain)
    vad_end: float = 0.006               # umbral VAD fin de voz
    vad_silence_ms: int = 700            # ms de silencio para cortar segmento
    input_device: int | None = None      # índice runtime (None = auto)
    output_device: int | None = None     # índice runtime (None = auto)
    input_device_id: str | None = None   # stable_id persistido (hostapi|nombre)
    output_device_id: str | None = None
    input_device_mode: str = "auto"      # 'auto'|'aver'|'intel'|'system'|'manual'
    output_device_mode: str = "auto"     # 'auto'(sigue Windows)|'system'|'manual'
    # MARK 7.5: preferencia de micrófono explícita. 'auto' prefiere
    # AVerMedia, luego Intel, luego cualquier entrada. 'aver'/'intel'
    # fuerzan esa clase (con fallback a auto si no está disponible).
    mic_preference: str = "auto"         # 'auto'|'aver'|'intel'
    # MARK 7.5: si True, la salida sigue el predeterminado de Windows con
    # recarga en caliente. Si False, la salida es fija (manual/system).
    output_follow_windows: bool = True
    progress_enabled: bool = True        # E5 5F: frase de progreso en turnos lentos
    progress_delay_ms: float = 800.0     # Progreso temprano desde audio cacheado
    vad: VadConfig = field(default_factory=VadConfig)


# ---------------------------------------------------------------------------
# E6-M1 VOICE FIX: recuperación de fragmentos perdidos en Fish WS
# ---------------------------------------------------------------------------

_WS_RECOVER_MAX = 4  # tope de fragmentos recuperados por turno (latencia)


def _plan_ws_recovery(
    offered: list[str], sess: dict, queued: list[str]
) -> tuple[list[str], int]:

    """Planifica la recuperación HTTP de fragmentos perdidos en Fish WS.

    El protocolo WS no etiqueta el audio por fragmento, así que la certeza
    solo cubre:
      - fragmentos "offered" (cedidos al stream) pero NO confirmados como
        enviados (``fragments_sent``): nunca llegaron a Fish;
      - fragmentos enviados DESPUÉS de que el lector murió
        (``sent_after_reader_done``): la sesión muerta no los sintetiza;
      - fragmentos aún en cola (``queued``): nunca se cedieron al stream.

    Los fragmentos enviados con sesión viva pero sin ``finish`` limpio son
    AMBIGUOS (su audio puede o no haber llegado): NO se repiten a ciegas;
    se devuelven como ``ambiguous_count`` para registro.

    Devuelve (certain_missing_in_order, ambiguous_count).
    """
    n = len(offered)
    sent = min(int(sess.get("fragments_sent", n)), n)
    sad = min(int(sess.get("sent_after_reader_done", 0)), sent)
    clean = bool(sess.get("clean_end"))
    # Cola: fragmentos posteriores a los offered (nunca cedidos al stream)
    certain = list(offered[sent - sad:]) + list(queued)
    ambiguous = 0 if clean else max(0, sent - sad)
    return certain, ambiguous


def _drain_frag_q(frag_q, state_box: dict) -> list[str]:
    """Drena fragmentos de texto aún en cola tras el fin del stream WS.

    Captura también ``done``/``error`` para que el turno complete aunque
    el generador de textos haya quedado abandonado a mitad.
    """
    texts: list[str] = []
    while True:
        try:
            ev = frag_q.get_nowait()
        except queue.Empty:
            break
        et = ev.get("type")
        if et == "fragment":
            t = (ev.get("text") or "").strip()
            if t:
                texts.append(t)
        elif et == "done" and state_box.get("done") is None:
            state_box["done"] = ev
        elif et == "error" and not state_box.get("stream_error"):
            state_box["stream_error"] = ev.get("error", "?")
        elif et == "eos":
            break
    return texts


async def _run_ws_recovery(
    frags: list[str],
    *,
    synth_fn,
    is_cancelled,
    put_fn,
    on_event=None,
) -> int:
    """Sintetiza por HTTP los fragmentos recuperados, en orden.

    - ``synth_fn(text) -> (audio, sample_rate)`` (camino HTTP existente).
    - ``is_cancelled() -> bool``: cancelación/cierre del turno.
    - ``put_fn((frag, audio, sr)) -> bool``: encola al FIFO de reproducción.
    - ``on_event(name, **kw)``: telemetría opcional.

    Devuelve el número de fragmentos recuperados. Se detiene ante el
    primer error HTTP (no reintenta a ciegas) o cancelación.
    """
    recovered = 0
    for frag in frags:
        if is_cancelled():
            break
        try:
            audio, sr = await asyncio.to_thread(synth_fn, frag)
        except Exception as exc:  # noqa: BLE001
            if on_event:
                on_event("ws_recovery_failed", error=str(exc)[:160])
            break
        if not audio.size:
            continue
        if not put_fn((frag, audio, sr)):
            break
        recovered += 1
        if on_event:
            on_event("ws_fragment_recovered", chars=len(frag))
    return recovered


def _concat_audio_parts(parts: list[np.ndarray]) -> np.ndarray:
    """Concatena todos los chunks retirados de la cola FIFO sin perder audio.

    Los consumidores TTS usan colas de tamaño 1 para controlar backpressure.
    Una vez que se extraen varios chunks, no deben reinsertarse uno a uno
    porque la cola no puede alojarlos todos.
    """
    if not parts:
        return np.zeros(0, dtype=np.float32)
    if len(parts) == 1:
        return parts[0]
    return np.concatenate(parts)


def _collect_short_audio_batch(
    first_item: tuple[str, np.ndarray, int],
    get_next: Callable[[float], Any],
    cancel_event: threading.Event,
    *,
    min_duration_ms: float = 100.0,
    wait_ms: float = 12.0,
    max_parts: int = 8,
) -> tuple[np.ndarray, int, bool, Any | None, int]:
    """Agrupa solo microfragmentos para evitar reinicios de salida innecesarios.

    Los fragmentos de 100 ms o más se devuelven inmediatamente. Para audio
    menor, se permite una ventana total máxima de 12 ms para reunir suficiente
    señal; nunca se espera por más audio una vez vencida esa ventana.
    Devuelve (audio, cantidad, consumió_eos, item_pendiente, caracteres).
    """
    first_text, audio, sample_rate = first_item
    first_chars = len(first_text or "")
    if not audio.size:
        return audio, 0, False, None, first_chars

    target_samples = max(1, int(int(sample_rate) * min_duration_ms / 1000.0))
    parts = [audio]
    total_samples = int(audio.size)
    total_chars = first_chars
    if total_samples >= target_samples:
        return audio, 1, False, None, total_chars

    deadline = time.monotonic() + max(0.0, wait_ms) / 1000.0
    end_after = False
    pending_item = None
    while (
        not cancel_event.is_set()
        and len(parts) < max_parts
        and total_samples < target_samples
    ):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            next_item = get_next(remaining)
        except queue.Empty:
            break
        if next_item is None:
            end_after = True
            break
        next_text, next_audio, next_rate = next_item
        if not next_audio.size or int(next_rate) != int(sample_rate):
            pending_item = next_item
            break
        parts.append(next_audio)
        total_samples += int(next_audio.size)
        total_chars += len(next_text or "")

    return (
        _concat_audio_parts(parts),
        len(parts),
        end_after,
        pending_item,
        total_chars,
    )


class VoiceManager:
    def __init__(
        self,
        *,
        audio: AudioManager,
        stt: STTEngine,
        tts: TTSEngine,
        chat_fn: Callable[..., Awaitable[dict[str, str]]],
        config: VoiceConfig | None = None,
        voices_dir: Path | None = None,
        tts_alt: Any | None = None,
        tts_engines: dict[str, Any] | None = None,
        chat_stream_fn: Callable[..., Any] | None = None,
        fish_ws: Any | None = None,
        config_path: Path | None = None,
    ) -> None:
        self._audio = audio
        self._stt = stt
        self._tts = tts
        self._tts_alt = tts_alt  # motor alternativo (piper si primario es edge)
        # Motores por proveedor ('fish' | 'edge' | 'piper') para selección
        # en caliente vía config.tts_provider. Opcional; si es None se
        # mantiene el comportamiento anterior (_tts / _tts_alt).
        self._tts_engines = tts_engines or {}
        self._last_tts_sample_rate = tts.sample_rate
        self._chat_fn = chat_fn
        # E1: generador async de eventos del turno (fragmentos + marcas).
        # Si es None se usa el camino bloqueante clásico (chat_fn).
        self._chat_stream_fn = chat_stream_fn
        self._conversation_manager = None  # Se asignará externamente si está disponible
        self._current_voice_thread_id = None  # Thread ID de la sesión de voz actual
        # E2: motor TTS WebSocket de Fish Audio (opcional). Si está
        # disponible y tts_provider=='fish', el turno streaming usa una
        # sesión WS por respuesta en lugar de HTTP por fragmento.
        self._fish_ws = fish_ws
        self._speech_end_ts = 0.0  # perf_counter del fin de habla del turno
        self.config = config or VoiceConfig()
        self._mic_level = 0.0  # RMS suavizado 0..1 para telemetría/UI
        self._cycle_seq = 0
        self._cycle_id: str | None = None
        self._cycle_t0 = 0.0
        self._cycle_last_ts = 0.0
        self._cycle_log: list[dict[str, Any]] = []
        # MARK 7.16: identificador de ciclo para aislamiento de audio.
        # Cada ciclo de voz (query) tiene un ID único que se propaga a
        # todos los chunks de audio. Solo el audio del ciclo actual se
        # reproduce; los chunks de ciclos anteriores se descartan.
        self._voice_cycle_id: int = 0
        self._voice_cycle_lock = threading.Lock()
        self._voices_dir = voices_dir
        self._config_path_override = config_path
        self.state = VoiceStateManager(VoiceState.DISABLED)
        self._sync_vad()
        self._vad = VoiceActivityDetector(self.config.vad)
        self._wake = (
            WhisperWakeDetector(self.config.wake_word)
            if self.config.wake_mode == "whisper"
            else ManualWakeDetector()
        )
        self._segment_queue: queue.Queue[tuple[np.ndarray, bool]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        # MARK 7.16: inicializar _last_error ANTES del bloque FD engine
        # para que el error de fallo del FD engine no sea sobrescrito por
        # la inicialización posterior (línea ~378).
        self._last_error: str | None = None
        # La biometría creada en onboarding debe participar en el runtime.
        # Se activa como requisito cuando el onboarding está completado.
        self._speaker_verifier: Any | None = None
        self._speaker_profile_manager: Any | None = None
        self._require_speaker_verification = False
        # E6-M1.2: gating real de push-to-talk. Mientras esté armado,
        # solo se acepta un segmento con speech_start POSTERIOR al clic.
        self._ptt_armed = False
        self._ptt_saw_start = False
        self._ptt_lock = threading.Lock()
        # Cancela la reproducción por streaming en curso (barge-in / stop)
        self._speak_cancel = threading.Event()
        # Los canceladores se configuran en un método común para poder
        # aplicar también la configuración persistida al arrancar. Antes,
        # load_persisted_config() restauraba full_duplex_engine DESPUÉS de
        # construir el VoiceManager y el motor quedaba en el estado anterior.
        self._aec: EchoCanceller | None = None
        self._fd_engine: FullDuplexEngine | None = None
        self._configure_audio_cancellation()
        # MARK 7.5: gestión de dispositivos (micrófono/ salida independientes)
        # y calibraciones AEC3 por combinación.
        self._device_manager = DeviceManager(audio)
        self._calibration_store = CalibrationStore()
        self._device_watcher = DeviceWatcher(self._device_manager)
        self._device_watcher.add_listener(self._on_device_event)
        # Estado de la combinación activa (para diagnóstico y calibración).
        self._current_combination_id: str | None = None
        self._active_combination: dict[str, Any] | None = None
        self._calibration_status: dict[str, Any] = {
            "state": "unknown",  # 'calibrated'|'pending'|'invalid'|'unknown'
            "combination_id": None,
            "aec3_delay_ms": None,
            "confidence": None,
            "calibrated_at": None,
        }
        self._last_device_change: dict[str, Any] | None = None
        self._device_watcher_started = False
        # MARK 7.6: serializa las transiciones de dispositivos (entrada,
        # salida y cambios de lista) para impedir reconfiguraciones
        # concurrentes, dobles stop_playback/set_devices y carreras entre
        # eventos COM y sondeo. No se mantiene durante la reproducción
        # bloqueante: solo durante la reconfiguración (operaciones rápidas).
        self._device_transition_lock = threading.Lock()
        # M6-2: gestión de turnos y eco
        self._turn_seq = 0
        self._turn_id: str | None = None
        self._listening_since: float | None = None
        self._last_speech_start_ts = 0.0   # monotonic del último speech_start
        self._barge_candidate_ts = 0.0     # speech_start durante SPEAKING (barge-in)
        self._speaking_since: float | None = None  # inicio del turno SPEAKING actual
        self._speaking_ended_ts = 0.0               # fin del último SPEAKING (monotonic)
        self._last_spoken_text = ""        # texto que JARVIS está/habló (guarda anti-eco)
        self._aec_blocks = 0               # bloques procesados por el AEC (instrumentación)
        self._aec_degraded = False         # True si el AEC no reduce el eco (salud)
        self._aec_residual: list[float] = []  # ratios err/mic recientes (ventana)
        self._aec_double_talk = False      # doble habla activa (usuario + eco)
        # MARK 7: diagnóstico de interrupciones. Ring buffer por bloque
        # durante SPEAKING + ID correlacionable por intento + contadores
        # de rechazo por motivo. Se expone vía /voice/diag.
        self._diag_log: list[dict[str, Any]] = []
        self._diag_lock = threading.Lock()
        self._diag_attempt_id = 0
        self._diag_reject_counts: dict[str, int] = {}
        # MARK 7.4 TAREA 4: traza de latencia de interrupción (timestamps
        # monotonic). Acotada, solo diagnóstico, NO cambia umbrales.
        self._latency_trace: deque[tuple[str, float]] = deque(maxlen=256)
        self._echo_reject_streak = 0       # rechazos anti-eco consecutivos (loop breaker)
        self._loop_guard_until = 0.0       # monotonic: hasta cuándo ignorar LISTENING
        self._echo_until = 0.0             # monotonic hasta el que se descarta eco
        # _last_error ya inicializado antes del bloque FD engine (MARK 7.16)
        # E5 5E: respuesta inmediata a la wake word (audio cacheado)
        self._ack_cache: dict[int, tuple[np.ndarray, int]] = {}
        self._ack_idx = 0
        self._ack_last = -1
        self._ack_lock = threading.Lock()
        self._ack_voice_key = ""
        self._ack_cache_dir = ack_cache_dir()
        # E5 5F: intervenciones de progreso (turnos con TTFT largo)
        self._progress_cache: dict[int, tuple[np.ndarray, int]] = {}
        self._progress_idx = 0
        self._progress_last = -1
        self._progress_lock = threading.Lock()
        self._progress_cache_dir = self._ack_cache_dir.parent / "wake_progress"
        self._progress_warm_lock = threading.Lock()
        self._progress_warming: set[int] = set()
        self._transcript_log: list[dict[str, str]] = []
        # Log de TODAS las transcripciones STT (incluido standby) para
        # diagnóstico de la wake word. Separado del log conversacional.
        self._stt_log: list[dict[str, str]] = []
        self.metrics = {
            "segments_processed": 0,
            "queries_answered": 0,
            "wake_detections": 0,
            "stt_ms_total": 0.0,
            "tts_ms_total": 0.0,
            "e2e_first_audio_ms": 0.0,
            "ttfa_ms": 0.0,
            "llm_ttft_ms": 0.0,
            "llm_tokens_per_s": 0.0,
            "fish_ws_connect_ms": 0.0,
            "fish_ws_first_audio_ms": 0.0,
            "fish_ws_audio_chunks": 0,
            "fish_ws_total_ms": 0.0,
            "fish_ws_errors": 0,
            "wake_ack_played": 0,
            "progress_played": 0,
            "stt_device": "",
            "stt_model": "",
            # Nuevas métricas de latencia
            "vad_ms": 0.0,
            "speaker_verification_ms": 0.0,
            "intent_classification_ms": 0.0,
            "brain_ms": 0.0,
            "llm_generation_ms": 0.0,
            "tts_synthesis_ms": 0.0,
            "audio_playback_ms": 0.0,
            "total_response_ms": 0.0,
            "fragment_gap_ms": 0.0,  # Tiempo entre fragmentos TTS
            "phrase_cache_hits": 0,
            "phrase_cache_misses": 0,
        }
        # Latencia por etapa de la última consulta (ms)
        self.last_stage_ms: dict[str, float] = {}

    def _configure_audio_cancellation(self) -> None:
        """Construye AEC3 si está habilitado; usa NLMS como fallback.

        Se invoca durante la construcción y después de restaurar la
        configuración persistida, antes de abrir el stream de captura.
        """
        set_listener = getattr(self._audio, "set_reference_listener", None)
        if callable(set_listener):
            try:
                set_listener(None)
            except Exception:  # noqa: BLE001
                pass

        self._fd_engine = None
        self._aec = None
        if self.config.full_duplex_engine:
            try:
                fd_cfg = FullDuplexConfig(
                    sample_rate=self.config.sample_rate,
                    block_size=getattr(self._audio, "block_size", 512),
                    aec_delay_ms=self.config.aec3_delay_ms,
                    noise_suppression=self.config.aec3_noise_suppression,
                    high_pass_filter=self.config.aec3_high_pass,
                    auto_gain_control=self.config.aec3_auto_gain,
                    stream_delay_ms=self.config.stream_delay_ms,
                )
                self._fd_engine = FullDuplexEngine(
                    fd_cfg,
                    on_interruption=self._on_fd_interruption,
                    on_block=self._on_fd_block,
                )
                # Referencia far desde el callback REAL del altavoz.
                if callable(set_listener):
                    set_listener(self._fd_engine.push_far)
                return
            except Exception as exc:  # noqa: BLE001
                self._fd_engine = None
                self._last_error = f"full_duplex_init_failed: {exc}"

        # Fallback deliberado si AEC3 está deshabilitado o no disponible.
        if self.config.aec_enabled:
            try:
                self._aec = EchoCanceller(
                    sample_rate=self.config.sample_rate,
                    mic_gain=self.config.input_gain,
                )
            except Exception as exc:  # noqa: BLE001
                self._aec = None
                self._last_error = f"aec_init_failed: {exc}"

    # ------------------------------------------------------------------
    # MARK 7.5: gestión de dispositivos y calibración AEC3 por combinación
    # ------------------------------------------------------------------

    def _ensure_device_watcher(self) -> None:
        """Inicia el watcher de dispositivos si no está activo."""
        if self._device_watcher_started:
            return
        try:
            self._device_watcher.start()
            self._device_watcher_started = True
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"device_watcher_start_failed: {exc}"

    def _stop_device_watcher(self) -> None:
        if not self._device_watcher_started:
            return
        try:
            self._device_watcher.stop()
        except Exception:  # noqa: BLE001
            pass
        self._device_watcher_started = False

    def _resolve_input_device(self) -> tuple[int | None, str, str | None]:
        """Resuelve el micrófono según la configuración.

        Devuelve (index, mode_used, stable_id). Nunca lanza.
        """
        try:
            pref = getattr(self.config, "mic_preference", "auto") or "auto"
            mode = getattr(self.config, "input_device_mode", "auto") or "auto"
            manual_id = getattr(self.config, "input_device_id", None)
            # Si hay preferencia explícita de micrófono, tiene prioridad
            # sobre el modo genérico (salvo 'manual' que usa el stable_id).
            if mode == "manual" and manual_id:
                return self._device_manager.select_input(
                    "manual", manual_stable_id=manual_id
                )
            if pref in ("aver", "intel"):
                return self._device_manager.select_input(pref)
            if mode in ("aver", "intel"):
                return self._device_manager.select_input(mode)
            if mode == "system":
                return self._device_manager.select_input("system")
            # 'auto' (default): preferencia de micrófono o auto inteligente.
            return self._device_manager.select_input(pref if pref != "auto" else "auto")
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"input_resolve_failed: {exc}"
            return None, "error", None

    def _resolve_output_device(self) -> tuple[int | None, str, str | None]:
        """Resuelve la salida. 'auto' sigue el predeterminado de Windows.

        Devuelve (index, mode_used, stable_id). Nunca lanza.
        """
        try:
            mode = getattr(self.config, "output_device_mode", "auto") or "auto"
            manual_id = getattr(self.config, "output_device_id", None)
            follow = getattr(self.config, "output_follow_windows", True)
            if mode == "manual" and manual_id:
                idx = self._device_manager.resolve(manual_id)
                if idx is not None:
                    return idx, "manual", manual_id
                # Manual no disponible -> fallback a Windows default.
                mode = "auto"
            if mode == "system" or (mode == "auto" and follow):
                idx = self._device_manager.default_output_index()
                sid = self._device_manager.default_output_stable_id()
                if idx is not None:
                    return idx, "system" if mode == "system" else "auto", sid
                # Sin default de Windows -> picker inteligente como respaldo.
                idx = AudioManager.pick_output_device()
                if idx is not None:
                    sid = next(
                        (d.stable_id for d in self._device_manager.output_devices()
                         if d.index == idx),
                        None,
                    )
                    return idx, "auto", sid
                return None, "none", None
            # mode == 'auto' sin follow -> picker inteligente (legado).
            idx = AudioManager.pick_output_device()
            if idx is not None:
                sid = next(
                    (d.stable_id for d in self._device_manager.output_devices()
                     if d.index == idx),
                    None,
                )
                return idx, "auto", sid
            return None, "none", None
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"output_resolve_failed: {exc}"
            return None, "error", None

    def _apply_devices(self) -> dict[str, Any]:
        """Resuelve y aplica micrófono y salida. Devuelve el estado.

        Defensivo: si el backend de audio no implementa ``set_devices``
        (p. ej. fakes de test), solo actualiza la config.
        """
        in_idx, in_mode, in_sid = self._resolve_input_device()
        out_idx, out_mode, out_sid = self._resolve_output_device()
        set_devices = getattr(self._audio, "set_devices", None)
        if callable(set_devices):
            set_devices(input_device=in_idx, output_device=out_idx)
        self.config.input_device = in_idx
        self.config.output_device = out_idx
        self.config.input_device_id = in_sid
        self.config.output_device_id = out_sid
        # Persistir stable_ids para restaurar en el próximo arranque.
        try:
            self._persist_config()
        except Exception:  # noqa: BLE001
            pass
        return {
            "input": {"index": in_idx, "mode": in_mode, "stable_id": in_sid},
            "output": {"index": out_idx, "mode": out_mode, "stable_id": out_sid},
        }

    def _current_combination(self) -> dict[str, Any] | None:
        """Construye la identidad de la combinación mic+salida activa."""
        try:
            in_idx = self.config.input_device
            out_idx = self.config.output_device
            if in_idx is None or out_idx is None:
                return None
            devices = {d.index: d for d in self._device_manager.list_devices()}
            din = devices.get(in_idx)
            dout = devices.get(out_idx)
            if din is None or dout is None:
                return None
            sr = self.config.sample_rate
            cid = combination_id(
                din.stable_id, dout.stable_id, sr,
                din.hostapi_name, dout.hostapi_name,
            )
            return {
                "combination_id": cid,
                "mic_stable_id": din.stable_id,
                "mic_name": din.name,
                "mic_kind": din.kind,
                "out_stable_id": dout.stable_id,
                "out_name": dout.name,
                "sample_rate": sr,
                "hostapi_in": din.hostapi_name,
                "hostapi_out": dout.hostapi_name,
            }
        except Exception:  # noqa: BLE001
            return None

    def _apply_calibration_profile(self) -> None:
        """Aplica la calibración AEC3 de la combinación activa.

        MARK 7.9: solo aplica perfiles con ``profile_state() == 'ready'``
        (separation_reliable=True y campos necesarios presentes).
        - ``aec3_alignment_delay_ms`` -> ``FarEndBuffer.delay_ms``
          (alineación temporal near/far).
        - ``stream_delay_ms`` -> ``AudioProcessor`` (solo al construir;
          se almacena en config para cuando se recree el motor).

        Si no hay perfil listo, deja el valor provisional y marca 'pending'.
        Nunca reutiliza silenciosamente la calibración de otra combinación.
        """
        comb = self._current_combination()
        self._active_combination = comb
        if comb is None:
            self._calibration_status = {
                "state": "unknown", "combination_id": None,
                "aec3_delay_ms": None, "confidence": None,
                "calibrated_at": None,
            }
            return
        cid = comb["combination_id"]
        self._current_combination_id = cid
        profile = self._calibration_store.find_for_devices(
            comb["mic_stable_id"], comb["out_stable_id"],
            comb["sample_rate"], comb["hostapi_in"], comb["hostapi_out"],
        )
        if profile is not None:
            # MARK 7.6/7.9: defensa en profundidad — revalidar antes de aplicar.
            errors = profile.validate()
            if errors:
                self._calibration_status = {
                    "state": "invalid",
                    "combination_id": cid,
                    "aec3_delay_ms": None,
                    "confidence": profile.confidence,
                    "calibrated_at": profile.calibrated_at,
                    "errors": errors,
                }
                return
            # MARK 7.9: usar aec3_alignment_delay_ms para FarEndBuffer.
            # Si no está presente (perfil antiguo), usar aec3_delay_ms
            # como fallback (legacy).
            align_delay = profile.aec3_alignment_delay_ms
            if align_delay is None:
                align_delay = profile.aec3_delay_ms
            # Aplicar alineación temporal al motor full-duplex.
            self.config.aec3_delay_ms = align_delay
            if self._fd_engine is not None:
                try:
                    self._fd_engine.set_aec_delay_ms(align_delay)
                except Exception:  # noqa: BLE001
                    pass
            # MARK 7.9: stream_delay_ms se almacena en config para cuando
            # se recree el motor (no se puede cambiar en caliente sin
            # recrear AudioProcessor).
            if profile.stream_delay_ms is not None:
                self.config.stream_delay_ms = profile.stream_delay_ms
            self._calibration_status = {
                "state": "calibrated",
                "combination_id": cid,
                "aec3_delay_ms": align_delay,
                "total_observed_ms": profile.total_observed_ms,
                "stream_delay_ms": profile.stream_delay_ms,
                "separation_reliable": profile.separation_reliable,
                "confidence": profile.confidence,
                "calibrated_at": profile.calibrated_at,
            }
        else:
            # Distinguir perfil no listo (existe pero no es 'ready')
            # de ausencia de perfil (pending).
            any_profile = self._calibration_store.get_any(cid)
            if any_profile is not None:
                state = any_profile.profile_state()
                if state == "structural":
                    self._calibration_status = {
                        "state": "structural",
                        "combination_id": cid,
                        "aec3_delay_ms": None,
                        "confidence": any_profile.confidence,
                        "calibrated_at": any_profile.calibrated_at,
                        "reason": "separation_reliable=False",
                    }
                elif state == "pending":
                    self._calibration_status = {
                        "state": "pending",
                        "combination_id": cid,
                        "aec3_delay_ms": self.config.aec3_delay_ms,
                        "confidence": any_profile.confidence,
                        "calibrated_at": any_profile.calibrated_at,
                        "reason": "schema_version<2 or invalid",
                    }
                else:
                    # No debería ocurrir (get() ya filtra), pero por seguridad.
                    self._calibration_status = {
                        "state": "invalid",
                        "combination_id": cid,
                        "aec3_delay_ms": None,
                        "confidence": any_profile.confidence,
                        "calibrated_at": any_profile.calibrated_at,
                        "errors": any_profile.validate(),
                    }
            else:
                # Sin calibración: valor provisional (config actual) + pending.
                self._calibration_status = {
                    "state": "pending",
                    "combination_id": cid,
                    "aec3_delay_ms": self.config.aec3_delay_ms,
                    "confidence": None,
                    "calibrated_at": None,
                }

    def _on_device_event(self, event: DeviceEvent) -> None:
        """Maneja eventos del watcher de dispositivos."""
        try:
            self._last_device_change = {
                "kind": event.kind,
                "stable_id": event.stable_id,
                "index": event.index,
                "name": event.name,
                "ts": event.ts,
            }
            if event.kind == "output_default_changed":
                self._handle_output_change(event)
            elif event.kind == "input_default_changed":
                self._handle_input_change(event)
            elif event.kind in ("device_added", "device_removed"):
                # La lista cambió: re-resolver por si el activo desapareció.
                self._handle_device_list_change(event)
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"device_event_failed: {exc}"

    def _invalidate_speaking_generation(self, reason: str) -> None:
        """Invalida la generación de audio en curso de forma atómica.

        MARK 7.6: usado al cambiar el dispositivo de salida (y como base
        para barge-in). Cancela la generación del motor full-duplex,
        activa ``_speak_cancel`` (propagado a la síntesis Fish en curso) y
        detiene la reproducción. NO destruye el contexto conversacional ni
        el mensaje del usuario: solo invalida el audio en curso. El bucle
        ``_speak_streaming`` detecta la cancelación y cierra el turno de
        forma ordenada (``_finish_speech`` lleva el estado a idle).
        """
        if self._fd_engine is not None:
            try:
                self._fd_engine.cancel()
            except Exception:  # noqa: BLE001
                pass
        self._speak_cancel.set()
        try:
            self._audio.stop_playback()
        except Exception:  # noqa: BLE001
            pass
        self._cycle_event("generation_invalidated", reason=reason)

    def _handle_output_change(self, event: DeviceEvent) -> None:
        """Cambio del predeterminado de Windows: transición segura.

        MARK 7.6: serializada con ``_device_transition_lock`` e invalida
        la generación de audio en curso ANTES de reconfigurar, garantizando
        que ningún fragmento de la respuesta anterior se reproduzca en la
        nueva salida. Si llegan varios cambios consecutivos, cada evento
        re-resuelve el predeterminado ACTUAL de Windows, por lo que el
        sistema termina configurado con el dispositivo más reciente.
        """
        if not getattr(self.config, "output_follow_windows", True):
            return
        if getattr(self.config, "output_device_mode", "auto") == "manual":
            return
        with self._device_transition_lock:
            # Re-resolver salida (ahora será el nuevo predeterminado).
            out_idx, out_mode, out_sid = self._resolve_output_device()
            if out_idx is None:
                # Sin salida utilizable: informar sin bucle de reinicios.
                self._last_error = "output_default_unavailable"
                return
            prev_idx = self.config.output_device
            if out_idx == prev_idx and out_sid == self.config.output_device_id:
                return  # sin cambio real
            # 1. Invalidar la generación de audio en curso (atómico):
            #    cancela FD + Fish + reproducción. Ningún fragmento
            #    posterior de esta generación podrá sonar en la nueva
            #    salida (el pump revalida _speak_cancel/_fd_is_current y
            #    play() revalida cancel_check bajo _device_lock).
            self._invalidate_speaking_generation("output_device_changed")
            # 2. Invalidar referencia far de la salida anterior.
            try:
                self._audio.clear_reference()
            except Exception:  # noqa: BLE001
                pass
            if self._fd_engine is not None:
                try:
                    self._fd_engine.reset_far()
                except Exception:  # noqa: BLE001
                    pass
            # 3. Aplicar nuevo dispositivo de salida.
            self.config.output_device = out_idx
            self.config.output_device_id = out_sid
            self._audio.set_devices(output_device=out_idx)
            self._persist_config()
            # 4. Actualizar calibración AEC3 para la nueva combinación.
            self._apply_calibration_profile()
            # MARK 7.7: limpiar error obsoleto tras recuperación exitosa.
            self._last_error = None
            self._cycle_event(
                "output_device_changed",
                from_index=prev_idx, to_index=out_idx,
                stable_id=out_sid, device_name=event.name,
            )

    def _handle_input_change(self, event: DeviceEvent) -> None:
        """Cambio del predeterminado de entrada de Windows.

        Solo actúa si el micrófono está en modo 'system' o 'auto' (no
        manual/aver/intel explícito). Re-resuelve y reinicia la captura.
        MARK 7.6: serializada con el lock de transición de dispositivos.
        """
        mode = getattr(self.config, "input_device_mode", "auto")
        pref = getattr(self.config, "mic_preference", "auto")
        if mode == "manual" or pref in ("aver", "intel"):
            return
        with self._device_transition_lock:
            in_idx, in_mode, in_sid = self._resolve_input_device()
            if in_idx is None:
                return
            prev_idx = self.config.input_device
            if in_idx == prev_idx and in_sid == self.config.input_device_id:
                return
            self.config.input_device = in_idx
            self.config.input_device_id = in_sid
            self._audio.set_devices(input_device=in_idx)
            # Reiniciar captura con el nuevo micrófono.
            try:
                self._audio.restart_capture()
            except Exception:  # noqa: BLE001
                pass
            self._persist_config()
            self._apply_calibration_profile()
            self._cycle_event(
                "input_device_changed",
                from_index=prev_idx, to_index=in_idx,
                stable_id=in_sid,
            )

    def _handle_device_list_change(self, event: DeviceEvent) -> None:
        """Dispositivo conectado/desconectado: re-resolver si el activo
        desapareció o si la preferencia ahora está disponible.

        MARK 7.6: serializada con el lock de transición para no conflictuar
        con un cambio de entrada/salida simultáneo.
        """
        with self._device_transition_lock:
            # Re-resolver ambos; si el activo ya no existe, cae al fallback.
            self._apply_devices()
            self._apply_calibration_profile()

    def device_status(self) -> dict[str, Any]:
        """Estado de dispositivos para UI/diagnóstico (sin audio privado)."""
        try:
            devices = self._device_manager.list_devices()
        except Exception:  # noqa: BLE001
            devices = []
        inputs = [d.to_dict() for d in devices if d.is_input]
        outputs = [d.to_dict() for d in devices if d.is_output]
        return {
            "mic_preference": getattr(self.config, "mic_preference", "auto"),
            "input_device_mode": getattr(self.config, "input_device_mode", "auto"),
            "output_device_mode": getattr(self.config, "output_device_mode", "auto"),
            "output_follow_windows": getattr(self.config, "output_follow_windows", True),
            "input_device": self.config.input_device,
            "output_device": self.config.output_device,
            "input_device_id": self.config.input_device_id,
            "output_device_id": self.config.output_device_id,
            "default_input_id": self._device_manager.default_input_stable_id(),
            "default_output_id": self._device_manager.default_output_stable_id(),
            "inputs": inputs,
            "outputs": outputs,
            "watcher_native": self._device_watcher.native_active,
            "last_device_change": self._last_device_change,
        }

    def calibration_status(self) -> dict[str, Any]:
        """Estado de calibración AEC3 para la combinación activa."""
        return dict(self._calibration_status)

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Activa la escucha. Requiere micrófono disponible."""
        if self.state.is_listening():
            return
        self._stop_event.clear()
        self._vad.reset()
        # MARK 7.5: iniciar watcher de dispositivos y aplicar la combinación
        # mic+salida activa (con su calibración AEC3 si existe).
        self._ensure_device_watcher()
        self._apply_devices()
        self._apply_calibration_profile()
        initial = (
            VoiceState.STANDBY
            if self.config.wake_mode == "whisper"
            else VoiceState.LISTENING
        )
        self.state.set(initial)
        try:
            self._audio.start_capture(self._on_audio_block)
        except AudioError as exc:
            self.state.set(VoiceState.ERROR)
            self._last_error = str(exc)
            raise
        self._worker = threading.Thread(
            target=self._worker_loop, name="jarvis-voice", daemon=True
        )
        self._worker.start()
        # Precargar el modelo STT en segundo plano (evita latencia inicial)
        threading.Thread(
            target=self._warmup_stt, name="jarvis-stt-warmup", daemon=True
        ).start()
        # E5 5E: precachear las frases de reconocimiento (wake ack)
        threading.Thread(
            target=self._warmup_ack, name="jarvis-ack-warmup", daemon=True
        ).start()
        # E5 5F: precachear frases de progreso (turnos lentos)
        threading.Thread(
            target=self._warmup_progress, name="jarvis-progress-warmup",
            daemon=True,
        ).start()
        # El banco general de frases se usa bajo demanda. No sintetizar
        # 50 frases al arrancar: ese trabajo TTS competía con Fish/Edge y
        # podía retrasar las primeras respuestas reales.

    def _warmup_stt(self) -> None:
        try:
            load = getattr(self._stt, "load", None)
            if callable(load):
                load()
        except Exception:  # noqa: BLE001 - la carga real se reintenta luego
            pass

    # ------------------------------------------------------------------
    # E5 5E: respuesta inmediata a la palabra de activación
    # ------------------------------------------------------------------

    def _compute_ack_voice_key(self) -> str:
        """Clave de voz para la caché de acks (cambia -> regenerar)."""
        engine = self._pick_tts()
        eng_name = getattr(engine, "name", getattr(engine, "__class__", type(engine)).__name__)
        return voice_key_for(
            self.config.tts_provider,
            self.config.tts_voice,
            eng_name,
        ) + f"|private={self.config.private_mode}"

    def _synth_phrase_set(
        self,
        cache_dir,
        phrases: tuple[str, ...],
        *,
        max_synthesize_index: int | None = None,
    ) -> dict[int, tuple[np.ndarray, int]]:
        """Carga la caché de frases desde disco o las sintetiza con el
        motor TTS configurado (misma voz). Devuelve {idx: (audio, sr)}.
        Best-effort: si el TTS no está listo, devuelve lo que haya.
        max_synthesize_index limita las nuevas síntesis (índice exclusivo),
        pero SIEMPRE carga también cualquier frase extra ya cacheada."""
        key = self._compute_ack_voice_key()
        cached, meta = load_ack_cache(cache_dir)
        # Reutilizar audios por texto, no por posición. Así, ampliar o
        # reordenar el banco no obliga a volver a sintetizar las frases
        # que ya están cacheadas con la misma voz.
        entries = (meta.get("entries") or {})
        cached_by_phrase: dict[str, tuple[np.ndarray, int]] = {}
        if meta.get("voice_key") == key:
            for raw_idx, info in entries.items():
                try:
                    phrase = str(info.get("phrase") or "")
                    cached_entry = cached.get(int(raw_idx))
                except (TypeError, ValueError):
                    continue
                if phrase and cached_entry is not None:
                    cached_by_phrase[phrase] = cached_entry

        out: dict[int, tuple[np.ndarray, int]] = {
            idx: cached_by_phrase[phrase]
            for idx, phrase in enumerate(phrases)
            if phrase in cached_by_phrase
        }
        if len(out) == len(phrases):
            return out

        for idx, phrase in enumerate(phrases):
            if idx in out:
                continue
            if max_synthesize_index is not None and idx >= max_synthesize_index:
                continue
            if self._stop_event.is_set():
                break
            try:
                audio, sr = self._synthesize_with_rate(phrase)
            except Exception:  # noqa: BLE001 - TTS no listo/offline
                break
            if audio is not None and audio.size:
                out[idx] = (audio, sr)
        if out:
            save_ack_cache(cache_dir, out, voice_key=key, phrases=phrases)
        return out

    def _warmup_ack(self) -> None:
        """Precachea las frases de reconocimiento (wake ack)."""
        try:
            with self._ack_lock:
                self._ack_cache = self._synth_phrase_set(
                    self._ack_cache_dir, ACK_PHRASES
                )
                self._ack_voice_key = self._compute_ack_voice_key()
        except Exception:  # noqa: BLE001 - el ack nunca rompe el arranque
            pass

    def _warmup_progress(self) -> None:
        """Precachea las frases de progreso (E5 5F)."""
        try:
            with self._progress_lock:
                self._progress_cache = self._synth_phrase_set(
                    self._progress_cache_dir,
                    PROGRESS_PHRASES,
                    max_synthesize_index=PROGRESS_WARMUP_COUNT,
                )
        except Exception:  # noqa: BLE001
            pass

    def _queue_progress_warmup(self, idx: int) -> None:
        """Programa una sola frase nueva para precachearla cuando haya reposo.

        Nunca sintetiza durante el turno activo: evita que una frase de
        espera compita por Fish Audio con la respuesta real.
        """
        if not 0 <= idx < len(PROGRESS_PHRASES):
            return
        with self._progress_warm_lock:
            # Una sola precarga pendiente: evita acumular hilos si llegan
            # varias consultas antes de que JARVIS vuelva al reposo.
            if self._progress_warming or self._stop_event.is_set():
                return
            with self._progress_lock:
                if idx in self._progress_cache:
                    return
            self._progress_warming.add(idx)
        threading.Thread(
            target=self._warm_progress_index,
            args=(idx,),
            name=f"jarvis-progress-cache-{idx}",
            daemon=True,
        ).start()

    def _warm_progress_index(self, idx: int) -> None:
        """Sintetiza una frase pendiente solo cuando la voz está en reposo."""
        phrase = PROGRESS_PHRASES[idx]
        try:
            # No competir con una respuesta LLM/TTS activa. STANDBY es
            # el reposo del modo wake-word; LISTENING es el reposo equivalente
            # del modo manual/push-to-talk. Ambos permiten precargar sin
            # interrumpir una respuesta ya en reproducción.
            deadline = time.monotonic() + 120.0
            while not self._stop_event.is_set():
                if self.state.state in (
                    VoiceState.STANDBY,
                    VoiceState.LISTENING,
                ):
                    break
                if time.monotonic() >= deadline:
                    return
                self._stop_event.wait(0.4)
            if self._stop_event.is_set():
                return
            audio, sr = self._synthesize_with_rate(phrase)
            if audio is None or not audio.size:
                return
            with self._progress_lock:
                self._progress_cache[idx] = (audio, sr)
                save_ack_cache(
                    self._progress_cache_dir,
                    dict(self._progress_cache),
                    voice_key=self._compute_ack_voice_key(),
                    phrases=PROGRESS_PHRASES,
                )
            self._cycle_event("progress_phrase_cached", idx=idx, phrase=phrase)
        except Exception as exc:  # noqa: BLE001 - precarga best-effort
            self._cycle_event(
                "progress_phrase_cache_failed", idx=idx, error=str(exc)[:120]
            )
        finally:
            with self._progress_warm_lock:
                self._progress_warming.discard(idx)

    def _play_progress(self, category: str = "general") -> None:
        """Reproduce una frase de progreso cacheada (sin LLM/red).

        Solo se llama cuando aún no ha sonado nada tras
        `progress_delay_ms`: JARVIS está procesando de verdad.
        E5 5F.1: selección contextual por categoría de consulta y
        round-robin sin repetir la última frase.
        """
        t0 = time.perf_counter()
        subset = PROGRESS_CATEGORIES.get(category) or PROGRESS_CATEGORIES["general"]
        with self._progress_lock:
            for _ in range(len(subset)):
                self._progress_idx = (self._progress_idx + 1) % len(PROGRESS_PHRASES)
                if self._progress_idx in subset and self._progress_idx != self._progress_last:
                    break
            idx = self._progress_idx
            entry = self._progress_cache.get(idx)
            phrase = PROGRESS_PHRASES[idx]
        if entry is None:
            try:
                audio, sr = self._synthesize_with_rate(phrase)
            except Exception as exc:  # noqa: BLE001
                self._cycle_event("progress_failed", error=str(exc)[:120])
                return
            with self._progress_lock:
                self._progress_cache[idx] = (audio, sr)
                entry = (audio, sr)
        audio, sr = entry
        if audio is None or not audio.size:
            return
        with self._progress_lock:
            self._progress_last = idx
        duration_s = audio.size / max(sr, 1)
        self._echo_until = time.monotonic() + duration_s + self.config.echo_tail_ms / 1000.0
        self.metrics["progress_played"] += 1
        self._cycle_event(
            "progress_played", phrase=phrase, idx=idx,
            wait_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        try:
            self._audio.play(audio, sample_rate=sr)
        except Exception as exc:  # noqa: BLE001
            self._cycle_event("progress_failed", error=str(exc)[:120])

    def _play_progress_cached(self, category: str, should_abort) -> None:
        """Progreso NO bloqueante para el hilo consumidor (E6-M1.1 VOICE).

        - Solo reproduce audio cacheado; si la categoría no tiene uno,
          usa otro cacheado y encola una frase nueva para precarga en STANDBY.
          NUNCA sintetiza en vivo ni compite con el TTS de la respuesta.
        - `should_abort()` se evalúa antes de sonar: si el audio
          principal ya empezó, el turno se canceló o cerró, o es un
          turno nuevo, el progreso se descarta (`progress_cancelled`).
        - No toca `synth_q` ni el FIFO: el audio principal nunca se
          retrasa por un mensaje de progreso.
        """
        t0 = time.perf_counter()
        subset = PROGRESS_CATEGORIES.get(category) or PROGRESS_CATEGORIES["general"]
        warm_idx = None
        with self._progress_lock:
            # Priorizar frases cacheadas de la categoría; si aún no hay
            # ninguna, usar una frase cacheada general en vez de quedar mudo.
            candidates = [i for i in subset if i in self._progress_cache]
            if not candidates:
                candidates = sorted(self._progress_cache)
            eligible = [i for i in candidates if i != self._progress_last]
            if not eligible:
                eligible = candidates
            if eligible:
                idx = next(
                    (i for i in eligible if i > self._progress_idx),
                    eligible[0],
                )
                entry = self._progress_cache.get(idx)
                audio, sr = entry
                phrase = PROGRESS_PHRASES[idx]
                self._progress_idx = idx
                self._progress_last = idx
            else:
                idx = None
                audio = None
                sr = 0
                phrase = ""

            # Preparar una frase adicional de esa categoría para la
            # próxima consulta. Solo se sintetizará cuando haya reposo.
            warm_idx = next(
                (i for i in subset if i not in self._progress_cache),
                None,
            )

        if warm_idx is not None:
            self._queue_progress_warmup(warm_idx)
        if idx is None:
            self._cycle_event("progress_skipped_cache_miss", category=category)
            return
        if should_abort():
            self._cycle_event("progress_cancelled", idx=idx, phrase=phrase)
            return
        if audio is None or not audio.size:
            return
        duration_s = audio.size / max(sr, 1)
        self._echo_until = time.monotonic() + duration_s + self.config.echo_tail_ms / 1000.0
        self.metrics["progress_played"] += 1
        self._cycle_event(
            "progress_played", phrase=phrase, idx=idx,
            wait_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        try:
            # La frase de progreso debe ceder inmediatamente al audio real.
            # AudioManager consulta esta guardia también durante playback.
            self._audio.play(
                audio, sample_rate=sr, cancel_check=should_abort
            )
        except Exception as exc:  # noqa: BLE001
            self._cycle_event("progress_failed", error=str(exc)[:120])

    def _play_cached_phrase(self, phrase: str) -> bool:
        """Reproduce una frase del banco de frases si está cacheada.
        
        Returns:
            True si la frase se reprodujo, False si no estaba cacheada.
        """
        try:
            cache = get_phrase_cache()
            cached = cache.get_cached_audio(phrase)
            
            if cached is None:
                return False
            
            audio, sample_rate = cached
            if audio is None or not audio.size:
                return False
            
            # Reproducir el audio cacheado
            self._audio.play(audio, sample_rate=sample_rate)
            return True
            
        except Exception as exc:  # noqa: BLE001
            self._cycle_event("cached_phrase_failed", error=str(exc)[:120])
            return False

    def _play_contextual_phrase(self, context: str, category: str | None = None) -> bool:
        """Reproduce una frase contextual del banco de frases.
        
        Args:
            context: Contexto de la frase (greeting, farewell, etc.)
            category: Categoría específica (opcional)
        
        Returns:
            True si la frase se reprodujo, False si no estaba cacheada.
        """
        phrase = get_contextual_phrase(context, category)
        if phrase is None:
            return False
        
        return self._play_cached_phrase(phrase)

    def _play_random_phrase(self, category: str, exclude: str | None = None) -> bool:
        """Reproduce una frase aleatoria de una categoría.
        
        Args:
            category: Categoría de la frase
            exclude: Frase a excluir (opcional)
        
        Returns:
            True si la frase se reprodujo, False si no estaba cacheada.
        """
        phrase = get_random_phrase(category, exclude)
        if phrase is None:
            return False
        
        return self._play_cached_phrase(phrase)

    def _play_wake_ack(self) -> None:
        """Reproduce la frase de reconocimiento cacheada (sin LLM/red).

        Se llama desde el worker tras detectar la wake word sin consulta.
        Mide: detección->inicio de reproducción y duración de reproducción.
        """
        t0 = time.perf_counter()
        with self._ack_lock:
            # Round-robin sin repetir la última frase
            n = len(ACK_PHRASES)
            for _ in range(n):
                self._ack_idx = (self._ack_idx + 1) % n
                if self._ack_idx != self._ack_last:
                    break
            idx = self._ack_idx
            entry = self._ack_cache.get(idx)
            phrase = ACK_PHRASES[idx]
        if entry is None:
            # Caché fría (warmup aún no terminó o TTS no disponible):
            # sintetizar bajo demanda una sola vez.
            try:
                audio, sr = self._synthesize_with_rate(phrase)
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"wake ack: {exc}"
                self._cycle_event("wake_ack_failed", error=str(exc)[:120])
                return
            with self._ack_lock:
                self._ack_cache[idx] = (audio, sr)
                entry = (audio, sr)
        audio, sr = entry
        if audio is None or not audio.size:
            return
        with self._ack_lock:
            self._ack_last = idx
        # Ventana anti-eco: la propia voz del ack no debe transcribirse
        # como nueva activación ni como consulta.
        duration_s = audio.size / max(sr, 1)
        self._echo_until = time.monotonic() + duration_s + self.config.echo_tail_ms / 1000.0
        play_t = time.perf_counter()
        self.metrics["wake_ack_played"] += 1
        self.last_stage_ms["ack_detect_to_play"] = round((play_t - t0) * 1000, 1)
        self._cycle_event(
            "wake_ack_played", phrase=phrase, idx=idx,
            detect_to_play_ms=self.last_stage_ms["ack_detect_to_play"],
        )
        try:
            self._audio.play(audio, sample_rate=sr)
        except Exception as exc:  # noqa: BLE001 - AudioError u otro
            self._last_error = f"wake ack playback: {exc}"
            self._cycle_event("wake_ack_failed", error=str(exc)[:120])
            return
        self.last_stage_ms["ack_play"] = round((time.perf_counter() - play_t) * 1000, 1)

    def stop(self) -> None:
        """Detiene la escucha y libera el micrófono."""
        self._stop_event.set()
        self._speak_cancel.set()
        self._stop_device_watcher()
        self._audio.stop_capture()
        self._audio.stop_playback()
        self.state.set(VoiceState.DISABLED)
        if self._worker is not None:
            self._worker.join(timeout=3)
            self._worker = None
        # Cada reinicio explícito de escucha inicia una sesión contextual
        # nueva. Evita que conversaciones antiguas reaparezcan al detener
        # y reactivar el micrófono sin reiniciar el backend.
        self._current_voice_thread_id = None

    def push_to_talk(self) -> None:
        """Activación manual: inicia una captura NUEVA (gating real).

        E6-M1.2: no basta con fijar LISTENING. Se registra el clic, se
        resetea el VAD, se descartan los segmentos capturados antes del
        clic y se arma `_ptt_armed`: solo se aceptará un segmento con
        speech_start posterior al armado.

        MARK 7.16: si JARVIS está hablando (SPEAKING), push-to-talk actúa
        como barge-in manual: cancela la reproducción TTS y detiene el
        playback ANTES de cambiar a LISTENING. Sin esto, el estado pasa a
        LISTENING pero el altavoz sigue emitiendo, y como el AEC solo se
        aplica en SPEAKING, el micrófono captura el eco de la propia voz
        de JARVIS junto con la del usuario, contaminando el STT.
        """
        if not self.state.is_listening():
            return
        # Barge-in manual: si está hablando, cancelar la respuesta en curso.
        if self.state.state == VoiceState.SPEAKING:
            if self._fd_engine is not None:
                try:
                    self._fd_engine.cancel()
                except Exception:  # noqa: BLE001
                    pass
            self._speak_cancel.set()
            try:
                self._audio.stop_playback()
            except Exception:  # noqa: BLE001
                pass
            self._speaking_since = None
            self._speaking_ended_ts = time.monotonic()
            self._fd_end_speaking()
        with self._ptt_lock:
            self._ptt_armed = True
            self._ptt_saw_start = False
        self._vad.reset()
        discarded = 0
        while True:
            try:
                self._segment_queue.get_nowait()
                discarded += 1
            except queue.Empty:
                break
        self._listening_since = None
        self.state.set(VoiceState.LISTENING)
        self._cycle_event("push_to_talk", discarded_segments=discarded)

    # ------------------------------------------------------------------
    # Instrumentación del ciclo de voz
    # ------------------------------------------------------------------

    def _cycle_event(self, name: str, **extra: Any) -> None:
        """Registra un evento del ciclo de voz con timestamp, delta desde
        el evento anterior, estado y cycle_id. Nunca lanza excepciones."""
        try:
            now = time.perf_counter()
            wall = time.time()
            dt = round((now - self._cycle_last_ts) * 1000, 1) if self._cycle_last_ts else 0.0
            self._cycle_last_ts = now
            entry = {
                "cycle": self._cycle_id,
                "event": name,
                "ts": wall,
                "dt_ms": dt,
                "state": self.state.state.value,
            }
            entry.update(extra)
            self._cycle_log.append(entry)
            if len(self._cycle_log) > 200:
                self._cycle_log = self._cycle_log[-200:]
        except Exception:  # noqa: BLE001 - la instrumentación no rompe voz
            pass

    def _cycle_begin(self) -> None:
        self._cycle_seq += 1
        self._cycle_id = f"vc{self._cycle_seq}"
        self._turn_seq += 1
        self._turn_id = f"turn{self._turn_seq}"
        self._cycle_t0 = time.perf_counter()
        self._cycle_last_ts = 0.0
        self._cycle_event("cycle_started", turn=self._turn_id)

    def _voice_cycle_begin(self) -> int:
        """Inicia un nuevo ciclo de voz y devuelve su ID.

        MARK 7.16: cada ciclo de voz (query) tiene un ID único que se
        propaga a todos los chunks de audio. Solo el audio del ciclo
        actual se reproduce; los chunks de ciclos anteriores se descartan.
        """
        with self._voice_cycle_lock:
            self._voice_cycle_id += 1
            return self._voice_cycle_id

    def _voice_cycle_is_current(self, cycle_id: int) -> bool:
        """Verifica si un ciclo de voz es el actual.

        MARK 7.16: usado para descartar chunks de audio de ciclos
        anteriores que aún estén en las colas de producción/reproducción.
        """
        with self._voice_cycle_lock:
            return cycle_id == self._voice_cycle_id

    def _cycle_end(self, ok: bool, error: str | None = None) -> None:
        total = round((time.perf_counter() - self._cycle_t0) * 1000, 1) if self._cycle_t0 else 0.0
        self._cycle_event(
            "voice_cycle_completed" if ok else "voice_cycle_failed",
            total_ms=total, error=error,
        )

    # ------------------------------------------------------------------
    # MARK 7: motor full-duplex (AEC3 + controlador de interrupciones)
    # ------------------------------------------------------------------

    def _on_fd_block(self, metrics: dict[str, Any]) -> None:
        """Métricas por bloque del motor full-duplex (telemetría)."""
        self._diag_record(engine="fd", **metrics)

    def _fd_begin_speaking(self) -> int:
        """Inicia una respuesta hablada en el motor full-duplex."""
        if self._fd_engine is None:
            return 0
        try:
            return int(self._fd_engine.begin_speaking())
        except Exception:  # noqa: BLE001
            return 0

    def _fd_end_speaking(self) -> None:
        if self._fd_engine is not None:
            try:
                self._fd_engine.end_speaking()
            except Exception:  # noqa: BLE001
                pass

    def _fd_is_current(self, generation: int) -> bool:
        if self._fd_engine is None or generation <= 0:
            return True
        try:
            return bool(self._fd_engine.generations.is_current(generation))
        except Exception:  # noqa: BLE001
            return True

    def _latency_mark(self, name: str) -> None:
        """Registra un timestamp monotonic en la traza de latencia.

        MARK 7.4 TAREA 4: solo diagnóstico, acotado, nunca lanza.
        """
        try:
            self._latency_trace.append((name, time.monotonic()))
        except Exception:  # noqa: BLE001
            pass

    def latency_trace(self) -> list[dict[str, Any]]:
        """Traza de latencia de interrupción con deltas respecto al primer
        evento de la traza actual. Solo diagnóstico."""
        try:
            items = list(self._latency_trace)
        except Exception:  # noqa: BLE001
            return []
        if not items:
            return []
        t0 = items[0][1]
        return [
            {"event": name, "ts": ts, "dt_ms": round((ts - t0) * 1000.0, 2)}
            for name, ts in items
        ]

    def _on_fd_interruption(self, ev: InterruptionEvent) -> None:
        """El controlador full-duplex confirma una interrupción humana.

        Ejecuta la cancelación real: invalida la generación, detiene la
        reproducción y transita a LISTENING. El segmento de voz del
        usuario se captura por el VAD normal (estado LISTENING).
        """
        # MARK 7.4: candidato = primera detección de actividad de voz.
        if ev.kind == "candidate":
            self._latency_mark("fd_voice_candidate")
            return
        if ev.kind != "interrupt":
            return
        if self.state.state != VoiceState.SPEAKING:
            return
        self._latency_mark("fd_interrupt_confirmed")
        self._cycle_event(
            "fd_interrupt",
            speech_ms=ev.speech_ms,
            speech_prob=ev.speech_prob,
            clean_rms=ev.clean_rms,
            double_talk=ev.double_talk,
            generation=ev.generation,
        )
        # Cancelación real (idempotente con el camino NLMS).
        if self._fd_engine is not None:
            try:
                self._fd_engine.cancel()
            except Exception:  # noqa: BLE001
                pass
        self._latency_mark("fd_generation_invalidated")
        self._speak_cancel.set()
        self._latency_mark("fd_stop_playback_requested")
        try:
            self._audio.stop_playback()
        except Exception:  # noqa: BLE001
            pass
        self._latency_mark("fd_stop_playback_done")
        self._speaking_since = None
        self._speaking_ended_ts = time.monotonic()
        self.state.set(VoiceState.LISTENING)

    # ------------------------------------------------------------------
    # MARK 7: diagnóstico de interrupciones (ring buffer por bloque)
    # ------------------------------------------------------------------

    def _diag_record(self, **fields: Any) -> None:
        """Añade una entrada al ring buffer de diagnóstico. Nunca lanza."""
        try:
            with self._diag_lock:
                self._diag_log.append(fields)
                if len(self._diag_log) > 6000:  # ~192 s @32 ms/bloque
                    self._diag_log = self._diag_log[-6000:]
        except Exception:  # noqa: BLE001
            pass

    def diag_snapshot(self, seconds: float = 60.0) -> dict[str, Any]:
        """Entradas de diagnóstico de los últimos `seconds` + resumen."""
        try:
            with self._diag_lock:
                entries = list(self._diag_log)
                reject_counts = dict(self._diag_reject_counts)
        except Exception:  # noqa: BLE001
            entries, reject_counts = [], {}
        if not entries:
            return {"entries": [], "summary": {}, "reject_counts": reject_counts}
        last_ts = entries[-1].get("ts", 0.0)
        cutoff = last_ts - seconds
        recent = [e for e in entries if e.get("ts", 0.0) >= cutoff]
        summary = {
            "blocks": len(recent),
            "speech_start": sum(1 for e in recent if e.get("vad") == "speech_start"),
            "speech_end": sum(1 for e in recent if e.get("vad") == "speech_end"),
            "double_talk_blocks": sum(1 for e in recent if e.get("dt")),
            "degraded_blocks": sum(1 for e in recent if e.get("degraded")),
            "not_playing_blocks": sum(1 for e in recent if not e.get("playing")),
            "vad_in_speech_blocks": sum(1 for e in recent if e.get("vad_in_speech")),
            "barge_candidate_blocks": sum(1 for e in recent if e.get("barge_cand")),
            "attempts": sum(1 for e in recent if e.get("event") == "barge_attempt_start"),
            "mic_rms_max": max((e.get("mic_rms", 0.0) for e in recent), default=0.0),
            "err_rms_max": max((e.get("err_rms", 0.0) for e in recent), default=0.0),
        }
        return {
            "entries": recent,
            "summary": summary,
            "reject_counts": reject_counts,
            "latency_trace": self.latency_trace(),
        }

    # ------------------------------------------------------------------
    # Callback de audio (tiempo real, no bloquear)
    # ------------------------------------------------------------------

    def _sync_vad(self) -> None:
        """Aplica los umbrales de voz configurados al VAD."""
        self.config.vad.threshold_start = self.config.vad_start
        self.config.vad.threshold_end = self.config.vad_end
        self.config.vad.silence_ms = self.config.vad_silence_ms

    @staticmethod
    def _input_discontinuity(status: Any) -> bool:
        """True si el callback de entrada informó overflow/xrun.

        sounddevice entrega un ``CallbackFlags`` con ``input_overflow``
        (y a veces ``priming_output``). Cualquier flag de entrada se trata
        como discontinuidad para realinear el reloj near del motor
        full-duplex. Status None/0 -> False.
        """
        if status is None:
            return False
        try:
            if getattr(status, "input_overflow", False):
                return True
            # Fallback: si el objeto es truthy y no tiene flags conocidos,
            # no asumir discontinuidad (evitar falsos positivos).
            return False
        except Exception:  # noqa: BLE001
            return False

    def _on_audio_block(
        self,
        block: np.ndarray,
        timestamp: float | None = None,
        status: Any = None,
    ) -> None:
        # MARK 7.2: timestamp del fin del bloque (time.monotonic() del
        # callback de entrada) y status de sounddevice (overflow/xrun).
        # Se usan para alinear el reloj near del motor full-duplex con el
        # far del altavoz y para detectar discontinuidades.
        block_end_ts = timestamp if timestamp is not None else time.monotonic()
        discontinuity = self._input_discontinuity(status)
        # Nivel de micrófono para la UI (RMS suavizado, antes de la ganancia)
        rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
        self._mic_level = 0.85 * self._mic_level + 0.15 * min(rms * 20.0, 1.0)
        # MARK 7: conservar el bloque RAW (pre-ganancia) para el motor
        # AEC3, que debe ver la señal del mic sin amplificación digital.
        raw_block = block
        # Ganancia digital: el mic del equipo captura muy bajo (~0.003 RMS
        # en habla normal vs umbral VAD 0.015). Sin esto el VAD nunca dispara.
        gain = self.config.input_gain
        if gain != 1.0:
            block = np.clip(block * gain, -1.0, 1.0).astype(np.float32)
        # E6-M1 barge-in: durante SPEAKING, cancelar el eco de la propia
        # voz de JARVIS (NLMS con la referencia real de reproducción)
        # ANTES del VAD. Así el VAD solo ve voz del usuario.
        now = time.monotonic()
        mic_rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
        fd_active = self._fd_engine is not None and self.state.state == VoiceState.SPEAKING
        if fd_active:
            # MARK 7: motor full-duplex AEC3. Procesa el bloque raw y
            # devuelve el audio limpio; el controlador de interrupciones
            # decide el barge-in (callback _on_fd_interruption).
            playing = getattr(self._audio, "is_playing", lambda: True)()
            clean, _fd_interrupt = self._fd_engine.process_block(
                raw_block,
                now=now,
                block_end_ts=block_end_ts,
                discontinuity=discontinuity,
                playing=playing,
            )
            # Aplicar ganancia digital DESPUÉS del AEC para el VAD/STT
            # (el mic es muy bajo; AEC3 ya trabajó con la señal normalizada).
            if gain != 1.0:
                clean = np.clip(clean * gain, -1.0, 1.0).astype(np.float32)
            block = clean
            mic_rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
        elif (
            self._aec is not None
            and self.state.state == VoiceState.SPEAKING
        ):
            ref_fn = getattr(self._audio, "playback_reference", None)
            if ref_fn is not None:
                ref = ref_fn(self._aec.filter_len + block.size + 64)
                if ref is not None:
                    block = self._aec.process(block, ref)
                    self._aec_blocks += 1
                    self._aec_double_talk = bool(
                        getattr(self._aec, "in_double_talk", False)
                    )
                    # Salud del AEC (acústica, no temporal): ratio
                    # residual/mic. Si tras el warmup sigue alto, el
                    # cancelador no está funcionando en este entorno.
                    err_rms = float(np.sqrt(np.mean(block.astype(np.float64) ** 2)))
                    if mic_rms > 1e-4:
                        self._aec_residual.append(err_rms / mic_rms)
                        if len(self._aec_residual) > 60:
                            self._aec_residual = self._aec_residual[-60:]
                        if (
                            not self._aec_degraded
                            and not self._aec_double_talk
                            and len(self._aec_residual) >= 40
                            and self._speaking_since is not None
                            and (now - self._speaking_since) * 1000
                            >= self.config.barge_in_warmup_ms
                            and float(np.median(self._aec_residual)) > 0.6
                        ):
                            self._aec_degraded = True
                            self._cycle_event(
                                "aec_degraded",
                                residual_ratio=round(float(np.median(self._aec_residual)), 3),
                                aec_blocks=self._aec_blocks,
                            )
        event, segment = self._vad.process(block)
        if self.state.state == VoiceState.SPEAKING and self._speaking_since is None:
            self._speaking_since = now
            # Salud AEC por turno: el cancelador se re-converge en cada
            # respuesta; el flag de degradado no debe arrastrarse.
            self._aec_degraded = False
            self._aec_residual = []
            self._aec_double_talk = False
        # MARK 7: una entrada por bloque durante SPEAKING.
        if self.state.state == VoiceState.SPEAKING:
            self._diag_record(
                ts=round(now, 3),
                mic_rms=round(mic_rms, 5),
                err_rms=round(
                    float(np.sqrt(np.mean(block.astype(np.float64) ** 2))), 5
                ),
                dt=self._aec_double_talk,
                degraded=self._aec_degraded,
                vad=event,
                vad_in_speech=bool(getattr(self._vad, "_in_speech", False)),
                playing=getattr(self._audio, "is_playing", lambda: True)(),
                barge_cand=bool(self._barge_candidate_ts),
                attempt=self._diag_attempt_id or None,
            )
        if event == "speech_start":
            self._last_speech_start_ts = now
            if self.state.state in (
                VoiceState.LISTENING, VoiceState.STANDBY,
            ):
                self._cycle_event("speech_detected")
                # E6-M1.2: con PTT armado, marcar que hubo inicio de voz
                # POSTERIOR al clic (único segmento aceptable).
                if self._ptt_armed:
                    with self._ptt_lock:
                        self._ptt_saw_start = True
        # Solo capturar voz del usuario en estados de escucha. Durante
        # SPEAKING/THINKING/PROCESSING el micrófono sigue abierto pero sus
        # segmentos se descartan: si no, JARVIS se transcribe a sí mismo.
        if self.state.state not in (VoiceState.LISTENING, VoiceState.STANDBY):
            # MARK 7: con el motor full-duplex activo, el controlador de
            # interrupciones (AEC3) es el ÚNICO detector de barge-in; el
            # camino legado NLMS/VAD se desactiva para no tener dos
            # motores de interrupción simultáneos.
            if self.state.state == VoiceState.SPEAKING and self._fd_engine is None:
                # Calentamiento AEC: durante los primeros
                # `barge_in_warmup_ms` de SPEAKING el filtro NLMS aún no
                # ha convergido y el eco residual de la propia voz de
                # JARVIS dispararía un barge-in falso (JARVIS se
                # interrumpe a sí mismo y su voz vuelve como consulta:
                # bucle infinito). No es un retardo arbitrario: es el
                # tiempo de convergencia medido del cancelador.
                warmup_ok = (
                    self._speaking_since is not None
                    and (now - self._speaking_since) * 1000
                    >= self.config.barge_in_warmup_ms
                )
                # Full-duplex real: el barge-in solo se acepta si el
                # altavoz está EMITIENDO audio (playback activo) o si
                # la habla se sostiene más que la cola de reverberación
                # (~1.2 s). Durante los huecos de síntesis TTS el VAD
                # solo ve la reverb del chunk anterior: no es el usuario.
                playing = getattr(self._audio, "is_playing", lambda: True)()
                sustained_ms = (
                    (now - self._barge_candidate_ts) * 1000
                    if self._barge_candidate_ts else 0.0
                )
                echo_only = (not playing) and sustained_ms < 1200
                if event == "speech_start":
                    # MARK 7: nuevo intento de interrupción (ID correlacionable)
                    # + motivo exacto de rechazo si no se acepta.
                    self._diag_attempt_id += 1
                    attempt = self._diag_attempt_id
                    reasons = []
                    if not self.config.allow_barge_in:
                        reasons.append("allow_barge_in=False")
                    if now < self._echo_until:
                        reasons.append("echo_until")
                    if not warmup_ok:
                        reasons.append("warmup")
                    if self._aec_degraded and not self._aec_double_talk:
                        reasons.append("aec_degraded_sin_doble_habla")
                    self._diag_record(
                        ts=round(now, 3), attempt=attempt,
                        event="barge_attempt_start",
                        playing=playing, warmup_ok=warmup_ok,
                        degraded=self._aec_degraded, dt=self._aec_double_talk,
                        mic_rms=round(mic_rms, 5),
                        err_rms=round(float(np.sqrt(np.mean(block.astype(np.float64) ** 2))), 5),
                        reasons=",".join(reasons) if reasons else "ok",
                    )
                    for r in reasons:
                        self._diag_reject_counts[r] = self._diag_reject_counts.get(r, 0) + 1
                    if reasons:
                        self._cycle_event(
                            "barge_in_rejected",
                            attempt=attempt,
                            reasons=",".join(reasons),
                            dt=self._aec_double_talk,
                            degraded=self._aec_degraded,
                        )
                if event == "speech_start" and self.config.allow_barge_in \
                        and now >= self._echo_until and warmup_ok \
                        and (not self._aec_degraded or self._aec_double_talk):
                    # Barge-in: solo si el usuario sostiene habla
                    # (>= barge_in_min_ms). La propia voz de JARVIS ya
                    # fue cancelada por el AEC; la duración mínima es
                    # la segunda barrera anti-falsos-positivos.
                    # Con AEC degradado el barge-in se bloquea SALVO
                    # que haya doble habla detectada (el usuario está
                    # hablando encima del eco: el residual alto es
                    # esperado y no indica AEC roto).
                    self._barge_candidate_ts = now
                elif event == "speech_end" and segment is not None:
                    duration_s = len(segment) / self.config.sample_rate
                    if (
                        self._barge_candidate_ts
                        and duration_s * 1000 >= self.config.barge_in_min_ms
                        and not echo_only
                        and (not self._aec_degraded or self._aec_double_talk)
                    ):
                        self._barge_candidate_ts = 0.0
                        self._speaking_since = None
                        self._speaking_ended_ts = time.monotonic()
                        self._speak_cancel.set()
                        self._audio.stop_playback()
                        self.state.set(VoiceState.LISTENING)
                        self._diag_record(
                            ts=round(now, 3), attempt=self._diag_attempt_id or None,
                            event="barge_in_fired", path="speech_end",
                            speech_ms=round(duration_s * 1000, 1),
                        )
                        self._cycle_event(
                            "barge_in", speech_ms=round(duration_s * 1000, 1),
                            aec_blocks=self._aec_blocks,
                        )
                        try:
                            # MARK 7.16: marcar como barge-in para usar
                            # initial_prompt diferente en STT.
                            self._segment_queue.put_nowait((segment, True))
                        except queue.Full:
                            pass
                    else:
                        # MARK 7: candidato descartado al speech_end
                        if self._barge_candidate_ts:
                            self._diag_reject_counts["speech_end_min_ms_o_echo"] = \
                                self._diag_reject_counts.get("speech_end_min_ms_o_echo", 0) + 1
                        self._barge_candidate_ts = 0.0
                # E6-M1 barge-in: disparo INMEDIATO al confirmar la
                # duración mínima, sin esperar speech_end -> el usuario
                # interrumpe de forma natural mientras JARVIS habla.
                # El segmento completo se encola al speech_end (estado
                # ya LISTENING) y se procesa como consulta normal.
                if (
                    self._barge_candidate_ts
                    and self.config.allow_barge_in
                    and now >= self._echo_until
                    and warmup_ok
                    and not echo_only
                    and (not self._aec_degraded or self._aec_double_talk)
                    and (now - self._barge_candidate_ts) * 1000
                    >= self.config.barge_in_min_ms
                ):
                    cand = self._barge_candidate_ts
                    self._barge_candidate_ts = 0.0
                    self._speaking_since = None
                    self._speaking_ended_ts = time.monotonic()
                    self._speak_cancel.set()
                    self._audio.stop_playback()
                    self.state.set(VoiceState.LISTENING)
                    self._diag_record(
                        ts=round(now, 3), attempt=self._diag_attempt_id or None,
                        event="barge_in_fired", path="immediate",
                        speech_ms=round((now - cand) * 1000, 1),
                    )
                    self._cycle_event(
                        "barge_in",
                        speech_ms=round((now - cand) * 1000, 1),
                        immediate=True,
                        aec_blocks=self._aec_blocks,
                    )
            return
        if event == "speech_end" and segment is not None:
            # E6-M1.2: gating PTT. Solo se acepta un segmento si hubo un
            # speech_start posterior al armado; el resto se descarta y el
            # armado se mantiene hasta una captura válida.
            if self._ptt_armed:
                with self._ptt_lock:
                    saw_start = self._ptt_saw_start
                    if saw_start:
                        self._ptt_armed = False
                        self._ptt_saw_start = False
                if not saw_start:
                    self._cycle_event("ptt_segment_discarded")
                    return
            # Guardia anti-eco: si el habla comenzó dentro de la ventana de
            # eco posterior al TTS, es probablemente la cola de la voz de
            # JARVIS reverberando en el mic -> descartar.
            if self._last_speech_start_ts < self._echo_until:
                self._cycle_event("echo_segment_discarded")
                return
            self._cycle_event("speech_ended")
            self._speech_end_ts = time.perf_counter()
            try:
                # MARK 7.16: marcar como no-barge-in (False) para usar
                # initial_prompt normal en STT.
                self._segment_queue.put_nowait((segment, False))
            except queue.Full:
                pass

    # ------------------------------------------------------------------
    # Worker: procesa segmentos y consultas
    # ------------------------------------------------------------------

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            # M6-2: límite de captura por turno. Si estamos en LISTENING
            # más de listen_timeout_s sin voz del usuario, el turno
            # expira y volvemos al estado idle (STANDBY o LISTENING según
            # conversation_mode). No cierra la conversación.
            now = time.monotonic()
            cur = self.state.state
            if cur == VoiceState.LISTENING:
                if self._listening_since is None:
                    self._listening_since = now
                elif (
                    now - self._listening_since > self.config.listen_timeout_s
                ):
                    self._listening_since = None
                    self._cycle_event("listen_timeout")
                    self.state.set(self._idle_state())
            else:
                self._listening_since = None
            try:
                segment, is_barge_in = self._segment_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._handle_segment(segment, is_barge_in=is_barge_in)
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                self.state.set(VoiceState.ERROR)
                time.sleep(0.5)
                if self.state.state == VoiceState.ERROR:
                    self.state.set(
                        VoiceState.STANDBY
                        if self.config.wake_mode == "whisper"
                        else VoiceState.LISTENING
                    )

    def configure_speaker_verification(
        self,
        verifier: Any | None,
        profile_manager: Any | None,
        *,
        required: bool,
    ) -> None:
        """Conecta la biometría del onboarding con la puerta de entrada de voz."""
        self._speaker_verifier = verifier
        self._speaker_profile_manager = profile_manager
        self._require_speaker_verification = bool(required)

    def _verify_active_speaker(self, segment: np.ndarray) -> bool:
        """Autoriza una consulta solo si coincide con el hablante del perfil activo."""
        if not self._require_speaker_verification:
            return True

        verifier = self._speaker_verifier
        profiles = self._speaker_profile_manager
        expected_id = f"speaker_{self.config.user_id}"
        if verifier is None or profiles is None:
            self._cycle_event(
                "speaker_verification_rejected",
                reason="verificador o perfiles no disponibles",
                expected_speaker=expected_id,
            )
            return False

        try:
            profile = profiles.get_profile(expected_id)
            if profile is None or not profile.is_authorized or not profile.is_primary:
                self._cycle_event(
                    "speaker_verification_rejected",
                    reason="perfil biométrico activo ausente o no autorizado",
                    expected_speaker=expected_id,
                )
                return False

            audio = np.asarray(segment, dtype=np.float32).reshape(-1)
            if audio.size < int(self.config.sample_rate * 0.8):
                self._cycle_event(
                    "speaker_verification_rejected",
                    reason="muestra demasiado corta",
                    duration_ms=round(audio.size / self.config.sample_rate * 1000, 1),
                )
                return False

            started = time.perf_counter()
            result = verifier.verify_speaker(
                audio,
                sample_rate=self.config.sample_rate,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            self.metrics["speaker_verification_ms"] = round(elapsed_ms, 1)
            matched_id = (
                getattr(result, "best_match_id", None)
                or getattr(result, "speaker_id", None)
            )
            accepted = bool(
                getattr(result, "is_verified", False)
                and matched_id == expected_id
            )
            self._cycle_event(
                "speaker_verification_completed",
                accepted=accepted,
                expected_speaker=expected_id,
                matched_speaker=matched_id,
                confidence=round(float(getattr(result, "confidence", 0.0)), 4),
                duration_ms=round(elapsed_ms, 1),
            )
            return accepted
        except Exception as exc:  # noqa: BLE001 - fallo biométrico = denegar
            self._cycle_event(
                "speaker_verification_rejected",
                reason=f"error biométrico: {str(exc)[:160]}",
                expected_speaker=expected_id,
            )
            return False

    def _handle_segment(self, segment: np.ndarray, *, is_barge_in: bool = False) -> None:
        segment_start = time.perf_counter()
        self.metrics["segments_processed"] += 1
        state = self.state.state

        # --- Modo whisper: buscar wake word en cada segmento ---
        if state == VoiceState.STANDBY:
            # Guardia anti-activación espontánea: la wake word exige
            # evidencia acústica mínima. Ruido/teclado/reverb genera
            # segmentos cortos que Whisper alucina como «JARVIS»; un
            # «JARVIS» humano dura ~0.5-1 s. Por debajo de 500 ms no
            # se transcribe ni se busca wake word.
            seg_ms = len(segment) / self.config.sample_rate * 1000
            if seg_ms < 500:
                self._cycle_event(
                    "standby_segment_too_short", ms=round(seg_ms, 1),
                )
                self.state.set(VoiceState.STANDBY)
                return
            self.state.set(VoiceState.PROCESSING)
            transcript = self._transcribe(segment)
            # E6-M1.5: instrumentación verificable de cada segmento STANDBY.
            self._cycle_event("standby_stt_completed", text=transcript[:120])
            if not transcript:
                self._cycle_event("wake_word_rejected", reason="transcripción vacía")
                self.state.set(VoiceState.STANDBY)
                return
            if not self._wake.check(transcript):
                self._cycle_event(
                    "wake_word_rejected", reason="sin wake word",
                    text=transcript[:120],
                )
                self.state.set(VoiceState.STANDBY)
                return
            self.metrics["wake_detections"] += 1
            self._cycle_event("wake_word_detected", text=transcript[:120])
            remainder = self._wake.strip_wake_word(transcript)
            if not remainder:
                # Solo la palabra: validar identidad antes de confirmar
                # audiblemente. Este camino inicial de STANDBY debe tener
                # la misma protección biométrica que las activaciones en
                # LISTENING; TV/podcasts no deben recibir un ack de JARVIS.
                self._cycle_begin()
                self._cycle_event("wake_query_empty_rejected", text=transcript[:120])
                if (
                    self._require_speaker_verification
                    and len(segment) < int(self.config.sample_rate * 0.8)
                ):
                    # La wake word aislada suele durar menos que la muestra
                    # mínima fiable de ECAPA. No inventar una verificación ni
                    # dar un ack audible: abrir LISTENING en silencio y exigir
                    # biometría sobre la consulta completa que venga después.
                    self._cycle_event(
                        "wake_word_only_deferred",
                        reason="insufficient_audio_for_biometric",
                        duration_ms=round(
                            len(segment) / self.config.sample_rate * 1000, 1
                        ),
                    )
                    self._cycle_end(ok=False, error="insufficient biometric sample")
                    self._listening_since = None
                    self.state.set(VoiceState.LISTENING)
                    return
                if not self._verify_active_speaker(segment):
                    self._cycle_event(
                        "wake_word_only_rejected",
                        text=transcript[:120],
                        reason="speaker verification failed",
                    )
                    self._cycle_end(ok=False, error="speaker verification failed")
                    self._listening_since = None
                    # Fail closed: una wake word no verificada no abre
                    # la ventana conversacional ni el micrófono de seguimiento.
                    self.state.set(VoiceState.STANDBY)
                    return
                self._cycle_event(
                    "wake_word_only_acknowledged", text=transcript[:120],
                )
                self._cycle_end(ok=True)
                self._play_wake_ack()
                self._listening_since = None
                self.state.set(VoiceState.LISTENING)
                return
            # E6-M1.5: el resto tras la wake word pasa por los MISMOS
            # filtros que una consulta en LISTENING. Nunca se envía
            # texto vacío, inválido, alucinado o interjección al LLM.
            if not self._valid_transcript(remainder):
                self._cycle_event(
                    "wake_query_rejected", reason="transcripción inválida",
                    text=remainder[:120],
                )
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
                return
            hallucination = self._is_stt_hallucination(remainder)
            if hallucination is not None:
                self._cycle_event(
                    "wake_query_rejected", reason="alucinación STT",
                    text=remainder[:120], matched=hallucination,
                )
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
                return
            # Alucinación en FRONTERA (igual que en LISTENING): el eco
            # del TTS puede alucinar «Transcripción en español. ...»
            # junto a una wake word fantasma; sin este filtro el resto
            # tras el strip se acepta como consulta humana.
            boundary = self._is_stt_hallucination_boundary(remainder)
            if boundary is not None:
                self._cycle_event(
                    "wake_query_rejected", reason="alucinación STT (frontera)",
                    text=remainder[:120], matched=boundary,
                )
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
                return
            if self._is_interjection_only(remainder):
                self._cycle_event(
                    "wake_query_rejected", reason="interjección",
                    text=remainder[:120],
                )
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
                return
            self._cycle_event("wake_query_accepted", text=remainder[:120])
            self._listening_since = None
            self._cycle_begin()
            if not self._verify_active_speaker(segment):
                self._cycle_end(ok=False, error="speaker verification failed")
                self.state.set(self._conversation_idle_state())
                return
            self._run_query(remainder)
            return

        # --- LISTENING: el segmento es la consulta ---
        if state == VoiceState.LISTENING:
            # Loop breaker: tras 2 rechazos anti-eco consecutivos se
            # ignoran segmentos durante 10 s. Garantiza que una falla
            # del AEC/Whisper no pueda encadenar respuestas infinitas;
            # el sistema queda disponible para una intervención humana
            # posterior (el guard se levanta solo).
            if time.monotonic() < self._loop_guard_until:
                self._cycle_event("loop_guard_drop")
                self._cycle_end(ok=False, error="loop guard activo")
                self.state.set(self._conversation_idle_state())
                return
            self.state.set(VoiceState.PROCESSING)
            self._cycle_begin()
            self._cycle_event("stt_started")
            # MARK 7.16: en LISTENING (comando del usuario) usar prompt
            # mínimo sin "JARVIS" para evitar alucinación STT en segmentos
            # cortos. El prompt completo con "JARVIS" se reserva para
            # STANDBY (detección de wake word).
            # MARK 7.16: para segmentos de barge-in (capturados durante
            # SPEAKING), usar un prompt aún más específico que enfatiza
            # que es una interrupción del usuario, no eco de JARVIS.
            if is_barge_in:
                base_prompt = (
                    "Transcripción en español. El usuario interrumpe a JARVIS."
                )
            else:
                base_prompt = "Transcripción en español."
            # Banco de vocabulario solo en comandos/interrupciones:
            # STANDBY conserva el prompt mínimo para no sesgar la wake word
            # con nombres de proyectos que podrían aparecer en TV/podcasts.
            # MARK 7.16: LISTENING usa únicamente el prompt mínimo.
            # El glosario de dominio sesga Whisper y puede provocar alucinaciones
            # (incluida la propia wake word) en audio corto o residual.
            initial_prompt = base_prompt
            transcript = self._transcribe(
                segment,
                initial_prompt=initial_prompt,
            )
            self._cycle_event("stt_completed", text=transcript[:120])
            # MARK 7.16: para segmentos de barge-in, validación anti-eco
            # más estricta. El segmento fue capturado durante SPEAKING y
            # puede contener eco residual de la respuesta cancelada.
            # Si el transcript coincide sustancialmente con lo que JARVIS
            # estaba diciendo, es probablemente eco, no una interrupción
            # real del usuario.
            if is_barge_in and self._is_self_echo(transcript, partial=True):
                self._cycle_event(
                    "barge_in_echo_rejected", text=transcript[:120],
                )
                self._cycle_end(ok=False, error="eco en barge-in")
                self.state.set(self._conversation_idle_state())
                return
            # Guarda anti-eco: la respuesta de JARVIS NUNCA puede volver
            # como consulta del usuario (bucle infinito). Si el transcript
            # coincide sustancialmente con lo que JARVIS acaba de decir,
            # es su propia voz re-capturada por el micrófono. En la
            # ventana sospechosa post-TTS se acepta coincidencia parcial.
            suspicious_window = (
                self._speaking_ended_ts > 0
                and (time.monotonic() - self._speaking_ended_ts) * 1000
                < (self.config.echo_tail_ms + 2500)
            )
            if self._is_self_echo(transcript, partial=suspicious_window):
                self._echo_reject_streak += 1
                if self._echo_reject_streak >= 2:
                    self._loop_guard_until = time.monotonic() + 10.0
                    self._cycle_event(
                        "loop_guard_armed", streak=self._echo_reject_streak,
                    )
                self._cycle_event(
                    "self_echo_rejected", text=transcript[:120],
                    streak=self._echo_reject_streak,
                )
                self._cycle_end(ok=False, error="eco de la propia voz")
                self.state.set(self._conversation_idle_state())
                return
            if not self._valid_transcript(transcript):
                self._cycle_event("transcript_rejected", text=transcript[:120])
                self._cycle_end(ok=False, error="transcripción inválida")
                self.state.set(self._conversation_idle_state())
                return
            # E6-M1.1 ESCUCHA: alucinaciones conocidas de Whisper sobre
            # audio no-voz (bleed de TTS). Frase completa tras
            # normalización; nunca parcial. No inicia ciclo.
            hallucination = self._is_stt_hallucination(transcript)
            if hallucination is not None:
                self._cycle_event(
                    "transcript_hallucination_rejected",
                    text=transcript[:120], matched=hallucination,
                )
                self._cycle_end(ok=False, error="alucinación STT")
                self.state.set(self._conversation_idle_state())
                return
            # Alucinación en FRONTERA: Whisper antepone/añade frases
            # conocidas («Transcripción en español. ...») cuando el
            # audio es eco/ruido. El filtro de frase completa no las
            # atrapa si hay texto adicional; el prefijo sí, sin
            # descartar oraciones que solo CONTENGAN la expresión.
            boundary = self._is_stt_hallucination_boundary(transcript)
            if boundary is not None:
                self._cycle_event(
                    "transcript_hallucination_boundary_rejected",
                    text=transcript[:120], matched=boundary,
                )
                self._cycle_end(ok=False, error="alucinación STT (frontera)")
                self.state.set(self._conversation_idle_state())
                return
            # E6-M1.2: wake word SIN consulta («JARVIS.» solo) no inicia
            # ciclo. No es alucinación STT: es activación sin solicitud.
            if self._is_wake_word_only(transcript):
                # La wake word también es una activación protegida: no
                # confirmar audiblemente a podcasts/TV/otras personas.
                if not self._verify_active_speaker(segment):
                    self._cycle_event(
                        "wake_word_only_rejected",
                        text=transcript[:120],
                        reason="speaker verification failed",
                    )
                    self._cycle_end(ok=False, error="speaker verification failed")
                    self.state.set(self._conversation_idle_state())
                    return
                self._cycle_event(
                    "wake_word_only_acknowledged", text=transcript[:120],
                )
                self._cycle_end(ok=True)
                # Incluso dentro del modo conversación, una activación
                # aislada debe recibir confirmación audible y dejar el
                # micrófono preparado para la consulta siguiente.
                self._play_wake_ack()
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
                return
            # E6-M1.3: interjección como turno COMPLETO («¡Eh!», «Mmm»)
            # no es consulta: no LLM, no memoria, no propuesta, no TTS.
            if self._is_interjection_only(transcript):
                self._cycle_event(
                    "non_query_rejected",
                    text=transcript[:120], reason="interjección",
                )
                self._cycle_end(ok=False, error="interjección sin consulta")
                self.state.set(self._conversation_idle_state())
                return
            self._echo_reject_streak = 0
            self._cycle_event("transcript_received", text=transcript[:120])
            if not self._verify_active_speaker(segment):
                self._cycle_end(ok=False, error="speaker verification failed")
                self.state.set(self._conversation_idle_state())
                return
            self._run_query(transcript)
            return

    _MIN_TRANSCRIPT = 2
    _SHORT_OK = {"si", "sí", "no", "ya", "ok", "vale"}

    # E6-M1.1 ESCUCHA: alucinaciones conocidas de Whisper sobre audio
    # no-voz (bleed de TTS, reverb, ruido). Comparación de frase
    # COMPLETA tras normalización; nunca parcial. Ampliable.
    _STT_HALLUCINATION_PHRASES: tuple[str, ...] = (
        "transcripción en español",
        "transcripcion en espanol",
        "subtítulos",
        "subtitulos",
        "gracias por ver",
        "thanks for watching",
        # Alucinación clásica de Whisper sobre silencio/ruido (evidencia:
        # turno real «¡Suscríbete!» que provocó una respuesta espontánea).
        "suscríbete",
        "suscribete",
    )

    @staticmethod
    def _normalize_for_match(text: str) -> str:
        """Normaliza para comparar frases completas: minúsculas, sin
        acentos, sin puntuación, espacios colapsados."""
        import unicodedata
        t = unicodedata.normalize("NFKD", text or "")
        t = "".join(c for c in t if not unicodedata.combining(c))
        t = t.lower()
        t = "".join(c if c.isalnum() else " " for c in t)
        return " ".join(t.split())

    @classmethod
    def _is_stt_hallucination(cls, text: str) -> str | None:
        """Devuelve la frase de alucinación que coincide (frase
        completa) o None. Nunca descarta oraciones que solo
        CONTENGAN la expresión."""
        norm = cls._normalize_for_match(text)
        if not norm:
            return None
        for phrase in cls._STT_HALLUCINATION_PHRASES:
            if norm == cls._normalize_for_match(phrase):
                return phrase
        return None

    @classmethod
    def _is_stt_hallucination_boundary(cls, text: str) -> str | None:
        """Alucinación en FRONTERA: el transcript COMIENZA con una
        frase alucinada conocida seguida de más texto (p. ej.
        «Transcripción en español. El asistente se llama»). Whisper
        antepone estas frases sobre eco/ruido; un usuario real casi
        nunca inicia una consulta así. No descarta frases que solo
        CONTENGAN la expresión en medio."""
        norm = cls._normalize_for_match(text)
        if not norm:
            return None
        for phrase in cls._STT_HALLUCINATION_PHRASES:
            p = cls._normalize_for_match(phrase)
            if norm == p:
                continue  # frase completa: ya la cubre _is_stt_hallucination
            if norm.startswith(p + " "):
                return phrase
        return None

    # Wake words reconocidas como activación sin consulta (E6-M1.2).
    # Incluye la configurada y el alias jarvis/yarvis.
    _WAKE_WORD_ONLY_ALIASES = {"jarvis", "yarvis"}

    # E6-M1.3: interjecciones que NO constituyen consulta cuando son el
    # turno completo. Normalizadas (sin acentos/puntuación). Nunca se
    # descartan dentro de una frase real («Ah, ¿cuál es mi plato...?»).
    _INTERJECTION_ONLY = {
        "eh", "ah", "oh", "mmm", "uy", "aja", "claro", "vale",
    }

    def _is_interjection_only(self, text: str) -> bool:
        """True si el transcript es SOLO una interjección (turno completo).

        «¡Eh!» / «Mmm» / «Ajá» -> True (no inicia ciclo).
        «Ah, ¿cuál es mi plato favorito?» -> False (consulta válida).
        """
        norm = self._normalize_for_match(text)
        return bool(norm) and norm in self._INTERJECTION_ONLY

    # Guarda anti-eco (bucle infinito): tokens mínimos y solape mínimo
    # para considerar que un transcript es la propia voz de JARVIS.
    _SELF_ECHO_MIN_TOKENS = 4
    _SELF_ECHO_MIN_OVERLAP = 0.6
    _SELF_ECHO_STOPWORDS = {
        "que", "como", "cual", "donde", "cuando", "porque", "para", "por",
        "con", "sin", "del", "los", "las", "una", "uno", "mis", "tus",
        "este", "esta", "eso", "hay", "tiene", "tienes", "puedes", "favor",
        "dime", "sabes", "sobre", "acerca", "habla", "cuentame", "quien",
        "cuanto", "muy", "mas", "menos", "tambien", "entonces", "asi",
        "aqui", "ahora", "hoy", "recuerdas", "recuerdo", "recuerdos",
        "memoria", "guardado", "jarvis", "yarvis",
    }

    @classmethod
    def _content_tokens(cls, text: str) -> set[str]:
        norm = cls._normalize_for_match(text)
        return {
            t for t in norm.split()
            if len(t) >= 3 and t not in cls._SELF_ECHO_STOPWORDS
        }

    def _is_self_echo(self, transcript: str, *, partial: bool = False) -> bool:
        """True si el transcript es (casi) la propia voz de JARVIS.

        Compara tokens de contenido del transcript con los del último
        texto hablado. Regla general: >=4 tokens y solape >=60%.
        Con `partial=True` (ventana sospechosa post-TTS) también se
        rechaza un fragmento de 2-3 tokens totalmente contenido en lo
        hablado: es un trozo de la propia respuesta, no una consulta.
        Una respuesta corta del usuario («sí», «ok») nunca se descarta.
        """
        spoken = self._last_spoken_text
        if not spoken:
            return False
        t_tokens = self._content_tokens(transcript)
        s_tokens = self._content_tokens(spoken)
        if len(s_tokens) < self._SELF_ECHO_MIN_TOKENS:
            return False
        if partial and 2 <= len(t_tokens) < self._SELF_ECHO_MIN_TOKENS:
            return t_tokens <= s_tokens
        if len(t_tokens) < self._SELF_ECHO_MIN_TOKENS:
            return False
        overlap = len(t_tokens & s_tokens) / len(t_tokens)
        return overlap >= self._SELF_ECHO_MIN_OVERLAP

    def _is_wake_word_only(self, text: str) -> bool:
        """True si el transcript es SOLO la wake word, sin consulta.

        «JARVIS.» / «YARVIS.» -> True (no inicia ciclo).
        «JARVIS, ¿qué puedes hacer?» -> False (consulta válida).
        """
        norm = self._normalize_for_match(text)
        if not norm:
            return False
        candidates = self._WAKE_WORD_ONLY_ALIASES | {
            self._normalize_for_match(self.config.wake_word)
        }
        return norm in candidates

    def _valid_transcript(self, text: str) -> bool:
        """Descarta ruido/silencio: vacío, solo puntuación o 1 carácter
        (salvo palabras cortas legítimas como «sí» o «no»)."""
        t = (text or "").strip()
        if not t:
            return False
        letters = [c for c in t if c.isalnum()]
        if not letters:
            return False
        if len(letters) < self._MIN_TRANSCRIPT and t.lower() not in self._SHORT_OK:
            self._last_error = f"transcripción descartada (ruido): {t!r}"
            return False
        return True

    def _idle_state(self) -> VoiceState:
        """Estado de ESPERA (idle-espera): STANDBY en modo wake word
        (WhisperWakeDetector activo), LISTENING en modo manual."""
        return (
            VoiceState.STANDBY
            if self.config.wake_mode == "whisper"
            else VoiceState.LISTENING
        )

    def _conversation_idle_state(self) -> VoiceState:
        """Estado de idle-conversación: LISTENING si conversation_mode
        (ventana de follow-ups), si no el idle-espera."""
        return (
            VoiceState.LISTENING
            if self.config.conversation_mode
            else self._idle_state()
        )

    def _get_voice_thread_id(self) -> str:
        """Devuelve el identificador estable de la sesión de voz actual."""
        if not self._current_voice_thread_id:
            import uuid
            self._current_voice_thread_id = f"voice_{uuid.uuid4().hex[:8]}"
        return self._current_voice_thread_id

    def _invoke_chat_callback(self, callback, text: str):
        """Invoca callbacks de chat nuevos y heredados sin romper su contrato.

        Los callbacks de la aplicación aceptan un tercer argumento opcional
        (thread_id) para conservar el historial de la sesión de voz. Algunos
        consumidores y tests implementan el contrato histórico de dos
        argumentos. Inspeccionar la firma permite dar compatibilidad sin
        capturar un TypeError lanzado dentro del propio callback.
        """
        import inspect

        user_id = self.config.user_id
        thread_id = self._get_voice_thread_id()
        try:
            signature = inspect.signature(callback)
        except (TypeError, ValueError):
            # Para callables no introspectables, usar el contrato extendido.
            return callback(user_id, text, thread_id)

        try:
            signature.bind(user_id, text, thread_id)
        except TypeError:
            try:
                signature.bind(user_id, text, thread_id=thread_id)
            except TypeError:
                # Verificar el contrato antiguo antes de invocar.
                signature.bind(user_id, text)
                return callback(user_id, text)
            return callback(user_id, text, thread_id=thread_id)
        return callback(user_id, text, thread_id)

    def _transcribe(
        self,
        segment: np.ndarray,
        *,
        initial_prompt: str | None = None,
    ) -> str:
        stt_start = time.perf_counter()
        try:
            # MARK 7.16: pasar initial_prompt opcional a STT. Permite
            # diferenciar entre STANDBY (wake word, prompt con JARVIS) y
            # LISTENING (comando, prompt mínimo o None para evitar alucinación).
            # Motores STT antiguos pueden implementar solo el contrato
            # base (audio + sample_rate). Pasar initial_prompt únicamente
            # cuando el motor declara soportarlo; conserva compatibilidad
            # sin perder el vocabulario con FasterWhisperSTT.
            import inspect
            transcribe = self._stt.transcribe
            try:
                params = inspect.signature(transcribe).parameters
                supports_prompt = (
                    "initial_prompt" in params
                    or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in params.values()
                    )
                )
            except (TypeError, ValueError):
                supports_prompt = False
            kwargs = {"sample_rate": self.config.sample_rate}
            if initial_prompt is not None and supports_prompt:
                kwargs["initial_prompt"] = initial_prompt
            text = transcribe(segment, **kwargs)
        except STTError as exc:
            self._last_error = str(exc)
            return ""
        stt_ms = (time.perf_counter() - stt_start) * 1000
        self.metrics["stt_ms_total"] += stt_ms
        self.last_stage_ms["stt"] = round(stt_ms, 1)
        if hasattr(self._stt, "last_transcribe_ms"):
            self.metrics["stt_ms_total"] += self._stt.last_transcribe_ms
            self.last_stage_ms["stt"] = round(
                self._stt.last_transcribe_ms, 1
            )
            st = self._stt.status() if hasattr(self._stt, "status") else {}
            self.metrics["stt_device"] = st.get("device", "")
            self.metrics["stt_model"] = st.get("model", "")
        text = text.strip()
        # Registrar siempre: es la única forma de diagnosticar la wake word
        self._stt_log.append(
            {
                "ts": time.time(),
                "text": text,
                "state": self.state.state.value,
                "ms": round(getattr(self._stt, "last_transcribe_ms", 0.0), 1),
            }
        )
        if len(self._stt_log) > 200:
            self._stt_log = self._stt_log[-200:]
        return text

    def _resume_after_speech(self) -> None:
        """Tras hablar: drenar segmentos capturados durante la reproducción
        (cola residual), abrir la ventana anti-eco y reanudar la escucha."""
        # M6-2: ventana de eco = margen base + cola de reverberación del
        # altavoz. Durante ella, los speech_start se marcan como eco y sus
        # segmentos se descartan (ver _on_audio_block).
        self._echo_until = time.monotonic() + self.config.echo_tail_ms / 1000.0
        self._cycle_event("echo_window_open", ms=self.config.echo_tail_ms)
        # Corrección 5F: NO drenar _segment_queue. Los segmentos en cola
        # ya pasaron el filtro anti-eco al capturarse; drenarlos perdía
        # preguntas legítimas del usuario (p.ej. habladas justo cuando
        # terminaba la respuesta anterior).
        time.sleep(self.config.echo_tail_ms / 1000.0)
        self._cycle_event("turn_ended")
        # E6-M1.4: tras TTS, LISTENING si hay conversación activa
        # (ventana de follow-ups); si no, idle-espera (STANDBY en whisper).
        # E6-M1.5: reiniciar el reloj de escucha para que la ventana
        # completa de listen_timeout_s comience AHORA, no desde una
        # marca antigua anterior al ciclo (causaba timeout inmediato).
        self._listening_since = None
        self._speaking_since = None
        self._speaking_ended_ts = time.monotonic()
        self.state.set(self._conversation_idle_state())

    def speak_text(self, text: str) -> None:
        """Sintetiza y reproduce un texto (prueba manual / respuesta del CHAT).

        Serializado con la reproducción de voz: nunca se mezclan dos
        respuestas. No requiere micrófono ni escucha activa.
        """
        text = (text or "").strip()
        if not text:
            return
        self._last_spoken_text = text
        self.state.set(VoiceState.SPEAKING)
        self._fd_begin_speaking()
        try:
            self._speak_streaming(text)
        except (TTSError, AudioError) as exc:
            self._last_error = str(exc)
        finally:
            self._finish_speech()

    def _handle_direct_query(self, text: str) -> str | None:
        """Maneja consultas directas que no requieren LLM.
        
        Args:
            text: Texto de la consulta del usuario
        
        Returns:
            Respuesta directa si se puede manejar localmente, None si requiere LLM.
        """
        import datetime
        
        text_lower = text.lower().strip()

        days = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        months = [
            "enero", "febrero", "marzo", "abril", "mayo", "junio",
            "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
        ]

        def _date_label(value: datetime.date) -> str:
            return (
                f"{days[value.weekday()]} {value.day} de "
                f"{months[value.month - 1]} de {value.year}"
            )

        def _daily_reply(kind: str, value: str) -> str:
            template = get_daily_template(kind)
            if template is None:
                return f"{value}, señor."
            prefix = template.removesuffix("...")
            if kind == "time":
                if value in ("medianoche", "mediodía"):
                    phrase = f"Es {value}" if prefix == "Son las" else f"{prefix}, es {value}"
                elif prefix == "Son las":
                    phrase = f"Son {value}"
                else:
                    phrase = f"{prefix}, son {value}"
            else:
                phrase = f"{prefix} {value}"
            return f"{phrase.rstrip(' .')}, señor."

        # Consultas de hora: usar una plantilla diaria rotativa, rellenada
        # exclusivamente con la hora real del reloj del equipo.
        if any(phrase in text_lower for phrase in ["qué hora", "que hora", "hora es", "dime la hora", "dime hora"]):
            now = datetime.datetime.now()
            hour = now.hour
            minute = now.minute

            if hour == 0:
                hour_str = "medianoche" if minute == 0 else "las 12 de la noche"
            elif hour < 12:
                hour_str = f"las {hour} de la mañana"
            elif hour == 12:
                hour_str = "mediodía" if minute == 0 else "las 12 del mediodía"
            elif hour < 18:
                hour_str = f"las {hour - 12} de la tarde"
            else:
                hour_str = f"las {hour - 12} de la noche"

            if minute == 0:
                time_value = hour_str
            elif minute == 1:
                time_value = f"{hour_str} y un minuto"
            elif minute < 30:
                time_value = f"{hour_str} y {minute} minutos"
            else:
                remaining = 60 - minute
                if remaining == 1:
                    time_value = f"{hour_str} y falta un minuto para la siguiente hora"
                else:
                    time_value = f"{hour_str} y faltan {remaining} minutos para la siguiente hora"
            return _daily_reply("time", time_value)

        # Fechas relativas: cada plantilla se rellena con calendario real.
        if (
            any(word in text_lower for word in ("mañana", "manana"))
            and any(word in text_lower for word in ("fecha", "día", "dia", "qué día", "que dia"))
        ):
            tomorrow = datetime.datetime.now().date() + datetime.timedelta(days=1)
            return _daily_reply("tomorrow", _date_label(tomorrow))

        if (
            "ayer" in text_lower
            and any(word in text_lower for word in ("fecha", "día", "dia", "qué día", "que dia"))
        ):
            yesterday = datetime.datetime.now().date() - datetime.timedelta(days=1)
            return _daily_reply("yesterday", _date_label(yesterday))

        if (
            any(word in text_lower for word in ("semana que viene", "próxima semana", "proxima semana"))
            and any(word in text_lower for word in ("fecha", "cuándo", "cuando", "empieza", "comienza", "qué día", "que dia"))
        ):
            today = datetime.datetime.now().date()
            next_monday = today + datetime.timedelta(days=7 - today.weekday())
            return _daily_reply(
                "next_week",
                f"comienza el {_date_label(next_monday)}",
            )

        if (
            any(word in text_lower for word in ("mes que viene", "mes próximo", "próximo mes", "proximo mes"))
            and any(word in text_lower for word in ("fecha", "cuándo", "cuando", "qué mes", "que mes", "comienza"))
        ):
            now = datetime.datetime.now()
            next_month = now.month + 1
            next_year = now.year
            if next_month == 13:
                next_month = 1
                next_year += 1
            return _daily_reply(
                "next_month",
                f"será {months[next_month - 1]} de {next_year}",
            )

        if (
            any(word in text_lower for word in ("año que viene", "año próximo", "próximo año", "proximo ano"))
            and any(word in text_lower for word in ("fecha", "cuándo", "cuando", "qué año", "que ano", "qué año", "que año"))
        ):
            next_year = datetime.datetime.now().year + 1
            return _daily_reply("next_year", f"será {next_year}")

        # Consultas de fecha actual.
        if any(phrase in text_lower for phrase in ["qué fecha", "que fecha", "fecha es", "dime la fecha", "dime fecha", "qué día", "que dia", "día es", "dia es"]):
            now = datetime.datetime.now().date()
            return _daily_reply("date", _date_label(now))

        if any(phrase in text_lower for phrase in ["qué mes", "que mes", "mes es", "dime el mes"]):
            now = datetime.datetime.now()
            return f"Estamos en {months[now.month - 1]}, señor."

        if any(phrase in text_lower for phrase in ["qué año", "que ano", "año es", "ano es", "dime el año", "dime el ano"]):
            now = datetime.datetime.now()
            return f"Estamos en el año {now.year}, señor."

        # Consultas de estado personal: expresiones de personalidad reales,
        # sin declarar que todos los componentes están operativos sin medirlos.
        if any(phrase in text_lower for phrase in ["cómo estás", "como estas", "cómo te sientes", "como te sientes", "estás bien", "estas bien"]):
            return get_random_phrase("personality") or "Estoy a su disposición, señor."
        
        # Consultas de identidad
        if any(phrase in text_lower for phrase in ["quién eres", "quien eres", "qué eres", "que eres", "dime quién eres", "dime quien eres"]):
            return "Soy Yarbis, su asistente personal. JARVIS es el nombre del proyecto, señor."
        
        # Consultas de nombre
        if any(phrase in text_lower for phrase in ["cómo te llamas", "como te llamas", "cuál es tu nombre", "cual es tu nombre", "dime tu nombre"]):
            return "Me llamo Yarbis, señor. JARVIS es el nombre del proyecto."
        
        return None

    def _run_query(self, text: str) -> None:
        """Envía la consulta al cerebro y reproduce la respuesta.

        Si hay `chat_stream_fn` (E1) y el TTS está activo, usa el camino
        streaming LLM→segmentador→TTS; si no, el camino bloqueante
        clásico (respuesta completa).
        """
        query_start = time.perf_counter()
        
        # Intentar manejar consultas directas primero
        direct_response = self._handle_direct_query(text)
        if direct_response is not None:
            # Las respuestas locales (hora/fecha/estado) también son un
            # turno conversacional; deben compartir la instrumentación del LLM.
            self._cycle_event("chat_started", mode="direct")
            self._transcript_log.append(
                {"ts": time.time(), "direction": "user", "text": text}
            )
            self._transcript_log.append(
                {"ts": time.time(), "direction": "assistant", "text": direct_response,
                 "provider": "direct"}
            )
            self.metrics["queries_answered"] += 1
            self._cycle_event(
                "response_received", provider="direct", chars=len(direct_response),
            )

            if self.config.tts_enabled:
                self.state.set(VoiceState.SPEAKING)
                self._fd_begin_speaking()
                self._cycle_event("tts_started")
                cycle_error: str | None = None
                try:
                    self._speak_streaming(direct_response)
                except TTSError as exc:
                    self._last_error = str(exc)
                    cycle_error = str(exc)
                    self._cycle_event("tts_failed", error=str(exc))
                except AudioError as exc:
                    self._last_error = str(exc)
                    cycle_error = str(exc)
                    self._cycle_event("playback_failed", error=str(exc))
                self._cycle_end(ok=cycle_error is None, error=cycle_error)
                self._finish_speech()
            else:
                self._cycle_end(ok=True)
                self._listening_since = None
                self.state.set(self._conversation_idle_state())
            
            # Medir tiempo total de respuesta directa
            total_ms = (time.perf_counter() - query_start) * 1000
            self.metrics["total_response_ms"] = total_ms
            self.last_stage_ms["total_response"] = round(total_ms, 1)
            return
        
        if self._chat_stream_fn is not None and self.config.tts_enabled:
            self._run_query_stream(text)
            return
        self._run_query_blocking(text)

    def _run_query_blocking(self, text: str) -> None:
        """Camino clásico: espera la respuesta completa del cerebro."""
        self._transcript_log.append(
            {"ts": time.time(), "direction": "user", "text": text}
        )
        self.state.set(VoiceState.THINKING)
        t0 = time.perf_counter()
        self._cycle_event("chat_started")
        try:
            # Mantener un hilo estable durante la sesión de voz. Crear uno
            # por turno aislaba el historial y hacía que JARVIS olvidara
            # lo dicho apenas respondía por primera vez.
            result = asyncio.run(self._invoke_chat_callback(self._chat_fn, text))
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"cerebro: {exc}"
            self._cycle_event("brain_failed", error=str(exc))
            self._cycle_end(ok=False, error=str(exc))
            self.state.set(VoiceState.ERROR)
            time.sleep(0.5)
            self.state.set(self._idle_state())
            return
        self.last_stage_ms["chat"] = round((time.perf_counter() - t0) * 1000, 1)
        self._cycle_event("brain_completed", ms=self.last_stage_ms["chat"])

        reply = result.get("reply", "")
        provider = result.get("provider", "?")
        self._last_spoken_text = reply
        self._transcript_log.append(
            {"ts": time.time(), "direction": "assistant", "text": reply,
             "provider": provider}
        )
        self.metrics["queries_answered"] += 1
        self._cycle_event("response_received", provider=provider, chars=len(reply))

        if reply and self.config.tts_enabled:
            self.state.set(VoiceState.SPEAKING)
            self._fd_begin_speaking()
            self._cycle_event("tts_started")
            cycle_error: str | None = None
            try:
                self._speak_streaming(reply)
            except TTSError as exc:
                self._last_error = str(exc)
                cycle_error = str(exc)
                self._cycle_event("tts_failed", error=str(exc))
            except AudioError as exc:
                self._last_error = str(exc)
                cycle_error = str(exc)
                self._cycle_event("playback_failed", error=str(exc))
            self._cycle_end(ok=cycle_error is None, error=cycle_error)
            self._finish_speech()
        else:
            self._cycle_end(ok=True)
            self._listening_since = None
            self.state.set(self._conversation_idle_state())

    # ------------------------------------------------------------------
    # E1: streaming LLM → segmentador → TTS
    # ------------------------------------------------------------------

    def _since_speech_ms(self) -> float:
        """ms desde el fin de habla del turno actual (0 si no aplica)."""
        if not self._speech_end_ts:
            return 0.0
        return round((time.perf_counter() - self._speech_end_ts) * 1000, 1)

    def _run_query_stream(self, text: str) -> None:
        """Turno streaming: el LLM genera mientras el TTS ya habla.

        Un hilo bomba consume el async generator del cerebro y vuelca
        eventos (marcas de instrumentación, fragmentos, done/error) a
        `frag_q`. El hilo actual sintetiza cada fragmento en cuanto
        llega (productor→cola FIFO→reproductor, igual que M6-1) y el
        LLM sigue generando en paralelo. Cancelación vía `_speak_cancel`
        (barge-in / stop) propagada a ambos lados.
        """
        stream_start = time.perf_counter()
        self._transcript_log.append(
            {"ts": time.time(), "direction": "user", "text": text}
        )
        self._last_spoken_text = ""
        self.state.set(VoiceState.THINKING)
        self._cycle_event("chat_started")

        try:
            # Un hilo persistente por sesión de voz, no uno nuevo por
            # intervención. Así el historial de turnos anteriores sigue
            # disponible para preguntas de seguimiento y datos personales.
            stream = self._invoke_chat_callback(self._chat_stream_fn, text)
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"cerebro(stream): {exc}"
            self._cycle_event("brain_failed", error=str(exc)[:200])
            self._cycle_end(ok=False, error=str(exc))
            self.state.set(VoiceState.ERROR)
            time.sleep(0.5)
            self.state.set(self._idle_state())
            return

        frag_q: queue.Queue = queue.Queue()
        pump_errors: list[str] = []

        def _pump() -> None:
            async def _run() -> None:
                try:
                    async for ev in stream:
                        if self._speak_cancel.is_set():
                            break
                        frag_q.put(ev)
                    frag_q.put({"type": "eos"})
                except Exception as exc:  # noqa: BLE001
                    pump_errors.append(str(exc))
                    frag_q.put({"type": "error", "error": str(exc)})
            try:
                asyncio.run(_run())
            except Exception as exc:  # noqa: BLE001
                pump_errors.append(str(exc))
                frag_q.put({"type": "error", "error": str(exc)})

        # MARK 7.16: limpiar _speak_cancel ANTES de iniciar el pump para
        # evitar que el pump vea un cancel stale de un turno anterior
        # (barge-in/stop) y rompa prematuramente si el generador del LLM
        # produce eventos inmediatamente.
        self._speak_cancel.clear()
        pump = threading.Thread(
            target=_pump, name="jarvis-llm-pump", daemon=True
        )
        pump.start()

        self.state.set(VoiceState.SPEAKING)
        fd_generation = self._fd_begin_speaking()
        # MARK 7.16: iniciar nuevo ciclo de voz para aislamiento de audio.
        # Solo los chunks de este ciclo se reproducirán; los del ciclo
        # anterior se descartan automáticamente.
        voice_cycle_id = self._voice_cycle_begin()
        self._cycle_event("tts_started", voice_cycle=voice_cycle_id)
        synth_q: queue.Queue = queue.Queue(maxsize=1)
        synth_errors: list[str] = []
        synth_total_ms = 0.0
        state_box: dict[str, Any] = {
            "fragments": 0, "played": 0, "done": None,
            "stream_error": None, "first_synth_t": None,
            "closed": False, "voice_cycle_id": voice_cycle_id,
        }

        def _put(item) -> bool:
            while (
                not self._speak_cancel.is_set()
                and not state_box["closed"]
                and self._fd_is_current(fd_generation)
                and self._voice_cycle_is_current(voice_cycle_id)
            ):
                try:
                    synth_q.put(item, timeout=0.2)
                    return True
                except queue.Full:
                    continue
            return False

        # E2: sesión WS de Fish Audio si está disponible y es el proveedor.
        # Corrección 5F: private_mode ya no bloquea Fish (proveedor
        # obligatorio); el WS se usa siempre que provider=='fish'.
        use_ws = (
            self._fish_ws is not None
            and self.config.tts_provider == "fish"
            and self._fish_ws.is_ready()
        )

        def _handle_mark(ev: dict) -> None:
            self._cycle_event(
                f"mark_{ev.get('name')}", ms=ev.get("ms"),
                since_speech_ms=self._since_speech_ms(),
            )
            if ev.get("name") == "llm_first_token":
                self.metrics["llm_ttft_ms"] = float(ev.get("ms") or 0)

        def _produce_http() -> None:
            """Síntesis HTTP por fragmento (camino E1 / fallback E2)."""
            nonlocal synth_total_ms
            try:
                while True:
                    if self._speak_cancel.is_set() or state_box["closed"]:
                        break
                    try:
                        ev = frag_q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    etype = ev.get("type")
                    if etype == "mark":
                        _handle_mark(ev)
                        continue
                    if etype == "fragment":
                        frag = (ev.get("text") or "").strip()
                        if not frag:
                            continue
                        state_box["fragments"] += 1
                        self._last_spoken_text = (
                            (self._last_spoken_text + " " + frag).strip()
                        )
                        n = state_box["fragments"]
                        self._cycle_event(
                            "fragment_to_tts", n=n, chars=len(frag),
                            since_speech_ms=self._since_speech_ms(),
                        )
                        t0 = time.perf_counter()
                        try:
                            audio, sr = self._synthesize_with_rate(frag)
                        except Exception as exc:  # noqa: BLE001
                            synth_errors.append(str(exc))
                            self._cycle_event(
                                "tts_chunk_failed", error=str(exc)[:120],
                                chars=len(frag),
                            )
                            continue
                        synth_total_ms += (time.perf_counter() - t0) * 1000
                        if state_box["first_synth_t"] is None:
                            state_box["first_synth_t"] = time.perf_counter()
                            self.metrics["ttfa_ms"] = round(
                                (state_box["first_synth_t"]
                                 - self._speech_end_ts) * 1000, 1
                            ) if self._speech_end_ts else 0.0
                            self._cycle_event(
                                "first_audio_synthesized",
                                since_speech_ms=self._since_speech_ms(),
                            )
                        self._cycle_event(
                            "tts_chunk_synthesized", n=n, chars=len(frag),
                            samples=int(audio.size), sr=sr,
                            synth_ms=round((time.perf_counter() - t0) * 1000, 1),
                        )
                        if not _put((frag, audio, sr)):
                            break
                        continue
                    if etype == "done":
                        state_box["done"] = ev
                        continue
                    if etype == "error":
                        state_box["stream_error"] = ev.get("error", "?")
                        break
                    if etype == "eos":
                        break
            finally:
                while True:
                    try:
                        synth_q.put(None, timeout=0.2)
                        break
                    except queue.Full:
                        if self._speak_cancel.is_set():
                            break
                        continue

        def _produce_ws() -> None:
            """E2: sesión WebSocket Fish Audio (texto progresivo → audio)."""
            sent_frags: list[str] = []
            first_audio_put = False

            async def _frag_texts():
                """frag_q (sync) -> async iterator de textos + eventos."""
                while True:
                    if self._speak_cancel.is_set() or state_box["closed"]:
                        return
                    try:
                        ev = await asyncio.to_thread(
                            frag_q.get, True, 0.2
                        )
                    except queue.Empty:
                        continue
                    etype = ev.get("type")
                    if etype == "mark":
                        _handle_mark(ev)
                        continue
                    if etype == "fragment":
                        frag = (ev.get("text") or "").strip()
                        if not frag:
                            continue
                        state_box["fragments"] += 1
                        self._last_spoken_text = (
                            (self._last_spoken_text + " " + frag).strip()
                        )
                        self._cycle_event(
                            "fragment_to_tts",
                            n=state_box["fragments"], chars=len(frag),
                            since_speech_ms=self._since_speech_ms(),
                        )
                        sent_frags.append(frag)
                        yield frag
                        continue
                    if etype == "done":
                        state_box["done"] = ev
                        continue
                    if etype == "error":
                        state_box["stream_error"] = ev.get("error", "?")
                        return
                    if etype == "eos":
                        return

            async def _run() -> None:
                nonlocal first_audio_put
                try:
                    async for audio in self._fish_ws.synthesize_stream(
                        _frag_texts(), cancel=self._speak_cancel
                    ):
                        if self._speak_cancel.is_set():
                            break
                        if state_box["first_synth_t"] is None:
                            state_box["first_synth_t"] = time.perf_counter()
                            self.metrics["ttfa_ms"] = round(
                                (state_box["first_synth_t"]
                                 - self._speech_end_ts) * 1000, 1
                            ) if self._speech_end_ts else 0.0
                            self._cycle_event(
                                "first_audio_synthesized",
                                since_speech_ms=self._since_speech_ms(),
                            )
                        first_audio_put = True
                        if not _put(("", audio, self._fish_ws.sample_rate)):
                            break
                    # E6-M1 VOICE FIX: recuperación selectiva de fragmentos
                    # perdidos por sesión WS degradada. Solo fragmentos con
                    # certeza de no entrega (nunca enviados / sesión muerta /
                    # aún en cola); los ambiguos se registran, no se repiten.
                    if first_audio_put and not state_box["closed"]:
                        sess = dict(self._fish_ws.last_session or {})
                        queued = _drain_frag_q(frag_q, state_box)
                        certain, ambiguous = _plan_ws_recovery(
                            sent_frags, sess, queued
                        )
                        if ambiguous:
                            self._cycle_event(
                                "ws_partial_loss_ambiguous", fragments=ambiguous
                            )
                        recover = certain[:_WS_RECOVER_MAX]
                        if len(certain) > len(recover):
                            self._cycle_event(
                                "ws_recovery_truncated",
                                missing=len(certain), recovered=len(recover),
                            )
                        await _run_ws_recovery(
                            recover,
                            synth_fn=self._synthesize_with_rate,
                            is_cancelled=lambda: (
                                self._speak_cancel.is_set()
                                or state_box["closed"]
                            ),
                            put_fn=_put,
                            on_event=self._cycle_event,
                        )
                except Exception as exc:  # noqa: BLE001
                    synth_errors.append(str(exc))
                    self._cycle_event(
                        "fish_ws_failed", error=str(exc)[:160]
                    )
                    if not first_audio_put:
                        # Fallback: ningún audio WS entregado -> sintetizar
                        # por HTTP los fragmentos ya enviados + los restantes.
                        for frag in sent_frags:
                            if self._speak_cancel.is_set():
                                break
                            try:
                                audio, sr = self._synthesize_with_rate(frag)
                            except Exception as exc2:  # noqa: BLE001
                                synth_errors.append(str(exc2))
                                continue
                            if not _put((frag, audio, sr)):
                                break
                        _produce_http()
                        return
                    # Fallo a mitad: no repetir la respuesta.

            try:
                asyncio.run(_run())
            except Exception as exc:  # noqa: BLE001
                synth_errors.append(str(exc))
                self._cycle_event("fish_ws_failed", error=str(exc)[:160])
                if not first_audio_put:
                    _produce_http()
                    return
            finally:
                sess = getattr(self._fish_ws, "last_session", {}) or {}
                if sess:
                    self.metrics["fish_ws_connect_ms"] = float(
                        sess.get("connect_ms") or 0
                    )
                    self.metrics["fish_ws_first_audio_ms"] = float(
                        sess.get("first_audio_ms") or 0
                    )
                    self.metrics["fish_ws_audio_chunks"] = int(
                        sess.get("audio_chunks") or 0
                    )
                    self.metrics["fish_ws_total_ms"] = float(
                        sess.get("total_ms") or 0
                    )
                    self.metrics["fish_ws_errors"] = int(
                        sess.get("errors") or 0
                    )
                    self._cycle_event(
                        "fish_ws_session",
                        connect_ms=sess.get("connect_ms"),
                        first_audio_ms=sess.get("first_audio_ms"),
                        chunks=sess.get("audio_chunks"),
                        total_ms=sess.get("total_ms"),
                        errors=sess.get("errors"),
                        finish_reason=sess.get("finish_reason"),
                        clean_end=sess.get("clean_end"),
                        reader_failed=sess.get("reader_failed"),
                        fragments_sent=sess.get("fragments_sent"),
                        sent_after_reader_done=sess.get("sent_after_reader_done"),
                        close_reason=sess.get("close_reason"),
                        drain_idle_ms=sess.get("drain_idle_ms"),
                        backpressure_ms=sess.get("backpressure_ms"),
                    )
                # Centinela siempre (incluso tras fallback HTTP, que ya
                # puso el suyo; un segundo None es inofensivo).
                while True:
                    try:
                        synth_q.put(None, timeout=0.2)
                        break
                    except queue.Full:
                        if self._speak_cancel.is_set():
                            break
                        continue

        def _produce() -> None:
            if use_ws:
                _produce_ws()
            else:
                _produce_http()

        producer = threading.Thread(
            target=_produce, name="jarvis-tts-producer", daemon=True
        )
        producer.start()

        stream_t0 = time.perf_counter()
        progress_done = False
        progress_category = classify_progress_category(text)
        last_play_end_t: float | None = None
        first_play_t: float | None = None
        last_fragment_t: float | None = None
        fragment_gaps: list[float] = []
        pending_item = None
        try:
            while True:
                if pending_item is not None:
                    item, pending_item = pending_item, None
                else:
                    try:
                        item = synth_q.get(timeout=0.2)
                    except queue.Empty:
                        if self._speak_cancel.is_set():
                            break
                        # E5 5F: si aún no ha sonado NADA (ni progreso ni
                        # respuesta) tras progress_delay_ms, intervenir con
                        # una frase breve y honesta. El silencio real casi
                        # siempre es la síntesis TTS (Fish 3-10 s), no el
                        # LLM: por eso NO se exige fragments==0 — un
                        # fragmento ya emitido pero sin audio también
                        # cuenta como espera. Una vez por turno.
                        if (
                            self.config.progress_enabled
                            and not progress_done
                            and first_play_t is None
                            and (time.perf_counter() - stream_t0) * 1000
                            >= self.config.progress_delay_ms
                        ):
                            progress_done = True
                            # E6-M1.1 VOICE: el progreso NUNCA bloquea el
                            # consumidor. Hilo daemon + solo caché +
                            # revalidación antes de sonar. `state_box` es de
                            # ESTE turno: si el turno cerró o empezó audio
                            # real, should_abort descarta el progreso.
                            threading.Thread(
                                target=self._play_progress_cached,
                                args=(
                                    progress_category,
                                    lambda: (
                                        first_play_t is not None
                                        or state_box["closed"]
                                        or self._speak_cancel.is_set()
                                    ),
                                ),
                                name="jarvis-progress",
                                daemon=True,
                            ).start()
                            self._cycle_event(
                                "progress_triggered", category=progress_category,
                            )
                        continue
                if item is None:
                    break
                if self._speak_cancel.is_set():
                    break
                _frag, audio, sr = item
                if not audio.size:
                    continue
                # Medir gap entre fragmentos
                current_t = time.perf_counter()
                if last_fragment_t is not None:
                    gap_ms = (current_t - last_fragment_t) * 1000
                    fragment_gaps.append(gap_ms)
                    self.metrics["fragment_gap_ms"] = gap_ms
                last_fragment_t = current_t
                # Reproducir cada fragmento normal inmediatamente. Solo se agrupan
                # microfragmentos (<100 ms) durante una ventana total máxima de 12 ms.
                audio, batch_count, end_after, pending_item, batch_chars = (
                    _collect_short_audio_batch(
                        (_frag, audio, sr),
                        lambda timeout: synth_q.get(timeout=timeout),
                        self._speak_cancel,
                    )
                )
                if first_play_t is None:
                    first_play_t = time.perf_counter()
                    self._cycle_event(
                        "playback_started",
                        since_speech_ms=self._since_speech_ms(),
                    )
                    if self._speech_end_ts:
                        self.metrics["e2e_first_audio_ms"] = round(
                            (first_play_t - self._speech_end_ts) * 1000, 1
                        )
                gap_ms = (
                    round((time.perf_counter() - last_play_end_t) * 1000, 1)
                    if last_play_end_t is not None else 0.0
                )
                # MARK 7: invalidación por generación. Si el usuario
                # interrumpió, la generación quedó cancelada y ningún
                # fragmento tardío de la respuesta anterior se reproduce.
                if not self._fd_is_current(fd_generation):
                    self._cycle_event(
                        "fd_generation_invalidated", generation=fd_generation,
                    )
                    break
                # MARK 7.16: invalidación por ciclo de voz. Si empezó
                # un nuevo ciclo (barge-in), los chunks de este ciclo
                # se descartan para evitar mezclar audio de respuestas
                # diferentes.
                if not self._voice_cycle_is_current(voice_cycle_id):
                    self._cycle_event(
                        "voice_cycle_invalidated", voice_cycle=voice_cycle_id,
                    )
                    break
                # MARK 7.6: guardia atómica — play() revalida cancelación
                # bajo _device_lock justo antes de crear el stream, cerrando
                # la carrera con un cambio de salida concurrente.
                self._audio.play(
                    audio, sample_rate=sr,
                    cancel_check=lambda: (
                        self._speak_cancel.is_set()
                        or not self._fd_is_current(fd_generation)
                        or not self._voice_cycle_is_current(voice_cycle_id)
                    ),
                )
                last_play_end_t = time.perf_counter()
                state_box["played"] += 1
                self._cycle_event(
                    "tts_chunk_played", idx=state_box["played"],
                    chars=batch_chars, samples=int(audio.size),
                    batch=batch_count, gap_ms=gap_ms,
                )
                if end_after:
                    break
        finally:
            # Cerrar el turno: los productores del turno anterior no
            # deben seguir sintetizando aunque `_speak_cancel` se
            # limpie al empezar el siguiente turno.
            state_box["closed"] = True
            producer.join(timeout=5)
            pump.join(timeout=5)

        done = state_box["done"]
        stream_error = state_box["stream_error"] or (
            pump_errors[0] if pump_errors else None
        )
        played = state_box["played"]
        self.last_stage_ms["tts_synth_total"] = round(synth_total_ms, 1)
        self._cycle_event(
            "tts_completed", chunks=played, synth_ms=round(synth_total_ms, 1),
        )

        if done is not None:
            reply = done.get("reply", "")
            provider = done.get("provider", "?")
            stats = done.get("stats") or {}
            self._transcript_log.append(
                {"ts": time.time(), "direction": "assistant",
                 "text": reply, "provider": provider}
            )
            self.metrics["queries_answered"] += 1
            if stats.get("tokens_per_s"):
                self.metrics["llm_tokens_per_s"] = float(stats["tokens_per_s"])
            if stats.get("llm_total_ms"):
                self.last_stage_ms["llm_total"] = float(stats["llm_total_ms"])
            self._cycle_event(
                "response_done", provider=provider,
                fragments=state_box["fragments"],
                tokens_per_s=stats.get("tokens_per_s"),
            )
            # Medir tiempo total de respuesta streaming
            total_ms = (time.perf_counter() - stream_start) * 1000
            self.metrics["total_response_ms"] = total_ms
            self.last_stage_ms["total_response"] = round(total_ms, 1)
            
            # Estadísticas de fragment gaps
            if fragment_gaps:
                avg_gap = sum(fragment_gaps) / len(fragment_gaps)
                max_gap = max(fragment_gaps)
                self.last_stage_ms["fragment_gap_avg"] = round(avg_gap, 1)
                self.last_stage_ms["fragment_gap_max"] = round(max_gap, 1)
                self._cycle_event(
                    "fragment_gaps_stats",
                    avg_ms=round(avg_gap, 1),
                    max_ms=round(max_gap, 1),
                    count=len(fragment_gaps),
                )
            
            self._cycle_end(ok=True)
            self._finish_speech()
            return

        # Sin done: error de stream o cancelación.
        if stream_error and played == 0 and state_box["fragments"] == 0:
            self._last_error = f"cerebro(stream): {stream_error}"
            self._cycle_event("brain_failed", error=str(stream_error)[:200])
            self._cycle_end(ok=False, error=str(stream_error))
            self.state.set(VoiceState.ERROR)
            time.sleep(0.5)
            self.state.set(self._idle_state())
            return
        if synth_errors and played == 0:
            self._last_error = "; ".join(synth_errors[:3])
            self._cycle_event("tts_failed", error=self._last_error[:200])
            self._cycle_end(ok=False, error=self._last_error)
            self.state.set(VoiceState.ERROR)
            time.sleep(0.5)
            self.state.set(self._idle_state())
            return
        # Cancelación (barge-in/stop) o stream cortado: cerrar turno.
        self._cycle_end(ok=False, error=stream_error or "cancelled")
        self._finish_speech()

    def _finish_speech(self) -> None:
        """Cierre tras reproducir (o intentar) audio.

        E6-M1 barge-in: si `_speak_cancel` está activo (interrupción del
        usuario o stop), NO reanudar la ventana anti-eco ni dormir 2 s:
        el barge-in ya puso LISTENING y encoló el segmento del usuario.
        Si el estado sigue SPEAKING (cancel sin cambio de estado, p.ej.
        tests o stop parcial), se lleva a idle-conversación. Con stop()
        el estado es DISABLED y no se toca.
        """
        if self._speak_cancel.is_set():
            if self.state.state == VoiceState.SPEAKING:
                self.state.set(self._conversation_idle_state())
            self._speaking_since = None
            self._speaking_ended_ts = time.monotonic()
            self._fd_end_speaking()
            return
        self._fd_end_speaking()
        self._resume_after_speech()

    def _pick_tts(self):
        """Motor TTS según `tts_provider`; si no hay alternativo, el primario.

        Corrección 5F: con provider 'fish' se prefiere `fish_strict`
        (FishAudioTTS sin fallback): Fish es el proveedor obligatorio y
        no se sustituye por Edge/Piper aunque private_mode esté activo.
        """
        if self.config.tts_provider == "fish":
            strict = self._tts_engines.get("fish_strict")
            if strict is not None:
                return strict
        eng = self._tts_engines.get(self.config.tts_provider)
        if eng is not None:
            return eng
        if self.config.tts_provider == "piper" and self._tts_alt is not None:
            return self._tts_alt
        return self._tts

    def _synthesize(self, text: str) -> np.ndarray:
        audio, _sr = self._synthesize_with_rate(text)
        return audio

    def _synthesize_with_rate(self, text: str) -> tuple[np.ndarray, int]:
        """Sintetiza un fragmento y devuelve (audio, sample_rate).

        Mantiene el fallback de motor (Edge -> Piper) y el modo privado.
        """
        # Modo privado: Edge TTS es un servicio externo -> usar el motor
        # local de respaldo (Piper) si el TTS activo es un FallbackTTS.
        # EXCEPCIÓN (corrección 5F): con provider 'fish', Fish es
        # obligatorio y private_mode NO lo sustituye por Piper.
        tts = self._pick_tts()
        fish_strict = self.config.tts_provider == "fish"
        if self.config.private_mode and not fish_strict:
            # Modo privado: ningún servicio externo (Edge/Fish). Preferir
            # Piper local si está registrado; si no, el secundario del
            # fallback activo (comportamiento anterior).
            piper_eng = self._tts_engines.get("piper")
            if piper_eng is not None:
                tts = piper_eng
            elif hasattr(tts, "secondary"):
                tts = tts.secondary
        start = time.perf_counter()
        try:
            audio = tts.synthesize(text)
        except TTSError:
            if fish_strict:
                # Fish obligatorio: registrar y NO sustituir la voz.
                raise
            # Fallback al otro motor si el elegido falla
            other = self._tts if tts is self._tts_alt else self._tts_alt
            if other is None or other is tts:
                raise
            audio = other.synthesize(text)
            tts = other
        sr = int(getattr(tts, "sample_rate", self._last_tts_sample_rate))
        self._last_tts_sample_rate = sr
        self.metrics["tts_ms_total"] += (time.perf_counter() - start) * 1000
        return audio, sr

    def _speak_streaming(self, text: str) -> None:
        """Sintetiza y reproduce por chunks (oraciones agrupadas).

        Un hilo productor sintetiza el chunk i+1 mientras el hilo actual
        reproduce el chunk i -> el primer audio llega tras sintetizar solo
        el primer chunk, no toda la respuesta. El orden se garantiza con
        una cola FIFO acotada. Cancelable vía `_speak_cancel` (barge-in /
        stop). Si un chunk falla, se registra y se continúa con el
        siguiente; solo se lanza TTSError si ningún chunk sonó.
        """
        chunks = split_for_tts(text)
        if not chunks:
            return
        speak_t0 = time.perf_counter()
        self._speak_cancel.clear()
        # MARK 7.1: generación full-duplex de este turno (0 si el motor
        # está desactivado). Se verifica antes de cada reproducción para
        # que una generación cancelada nunca emita audio.
        fd_gen = (
            self._fd_engine.generations.current
            if self._fd_engine is not None else 0
        )
        # MARK 7.16: iniciar nuevo ciclo de voz para aislamiento de audio.
        voice_cycle_id = self._voice_cycle_begin()
        chunk_q: queue.Queue = queue.Queue(maxsize=1)
        synth_errors: list[str] = []
        synth_total_ms = 0.0
        closed = False

        def _put(item) -> bool:
            """put con cancelación: nunca bloquea para siempre."""
            while (
                not self._speak_cancel.is_set()
                and not closed
                and self._fd_is_current(fd_gen)
                and self._voice_cycle_is_current(voice_cycle_id)
            ):
                try:
                    chunk_q.put(item, timeout=0.2)
                    return True
                except queue.Full:
                    continue
            return False

        def _produce() -> None:
            nonlocal synth_total_ms
            try:
                for chunk in chunks:
                    if self._speak_cancel.is_set() or closed:
                        break
                    t0 = time.perf_counter()
                    try:
                        audio, sr = self._synthesize_with_rate(chunk)
                    except Exception as exc:  # noqa: BLE001
                        synth_errors.append(str(exc))
                        self._cycle_event(
                            "tts_chunk_failed", error=str(exc)[:120],
                            chars=len(chunk),
                        )
                        continue
                    synth_total_ms += (time.perf_counter() - t0) * 1000
                    self._cycle_event(
                        "tts_chunk_synthesized", chars=len(chunk),
                        samples=int(audio.size), sr=sr,
                        synth_ms=round((time.perf_counter() - t0) * 1000, 1),
                    )
                    if not _put((chunk, audio, sr)):
                        break
            finally:
                # Centinela siempre encolado (incluso si hay cancelación):
                # el consumidor debe poder despertar y salir del bucle.
                while True:
                    try:
                        chunk_q.put(None, timeout=0.2)
                        break
                    except queue.Full:
                        if self._speak_cancel.is_set():
                            # El consumidor ya salió; no insistir.
                            break
                        continue

        producer = threading.Thread(
            target=_produce, name="jarvis-tts-producer", daemon=True
        )
        producer.start()
        played = 0
        first_play_t: float | None = None
        last_play_end_t: float | None = None
        pending_item = None
        try:
            while True:
                if pending_item is not None:
                    item, pending_item = pending_item, None
                else:
                    try:
                        item = chunk_q.get(timeout=0.2)
                    except queue.Empty:
                        if self._speak_cancel.is_set() or closed:
                            break
                        continue
                if item is None:
                    break
                if self._speak_cancel.is_set() or closed:
                    break
                if not self._fd_is_current(fd_gen):
                    self._cycle_event(
                        "fd_generation_invalidated", generation=fd_gen,
                    )
                    break
                # MARK 7.16: invalidación por ciclo de voz.
                if not self._voice_cycle_is_current(voice_cycle_id):
                    self._cycle_event(
                        "voice_cycle_invalidated", voice_cycle=voice_cycle_id,
                    )
                    break
                _chunk, audio, sr = item
                if not audio.size:
                    continue
                
                # Reproducir cada fragmento normal inmediatamente. Solo se agrupan
                # microfragmentos (<100 ms) durante una ventana total máxima de 12 ms.
                audio, batch_count, end_after, pending_item, batch_chars = (
                    _collect_short_audio_batch(
                        (_chunk, audio, sr),
                        lambda timeout: chunk_q.get(timeout=timeout),
                        self._speak_cancel,
                    )
                )
                if first_play_t is None:
                    first_play_t = time.perf_counter()
                    self._cycle_event("playback_started")
                # MARK 7.6: guardia atómica frente a cambio de salida.
                self._audio.play(
                    audio, sample_rate=sr,
                    cancel_check=lambda: (
                        self._speak_cancel.is_set()
                        or not self._fd_is_current(fd_gen)
                        or not self._voice_cycle_is_current(voice_cycle_id)
                    ),
                )
                last_play_end_t = time.perf_counter()
                played += 1
                self._cycle_event(
                    "tts_chunk_played", idx=played, chars=batch_chars,
                    samples=int(audio.size), batch=batch_count,
                )
                if end_after:
                    break
        finally:
            closed = True
            producer.join(timeout=5)
            if first_play_t is not None:
                self.last_stage_ms["tts_first_audio"] = round(
                    (first_play_t - speak_t0) * 1000, 1
                )
                self._cycle_event("playback_completed", chunks=played)
            self.last_stage_ms["tts_synth_total"] = round(synth_total_ms, 1)
            self._cycle_event(
                "tts_completed", chunks=played, synth_ms=round(synth_total_ms, 1),
            )
            if synth_errors and played == 0:
                raise TTSError("; ".join(synth_errors[:3]))

    # ------------------------------------------------------------------
    # Estado / configuración
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state.state.value,
            "wake_mode": self.config.wake_mode,
            "wake_word": self.config.wake_word,
            "user_id": self.config.user_id,
            "speaker_verification": {
                "required": self._require_speaker_verification,
                "available": (
                    self._speaker_verifier is not None
                    and self._speaker_profile_manager is not None
                ),
                "expected_speaker_id": (
                    f"speaker_{self.config.user_id}"
                    if self._require_speaker_verification else None
                ),
            },
            "conversation_mode": self.config.conversation_mode,
            "stt": (
                self._stt.status()
                if hasattr(self._stt, "status")
                else {
                    "engine": getattr(self._stt, "name", "?"),
                    "model": getattr(self._stt, "model_size", "?"),
                    "ready": self._stt.is_ready(),
                }
            ),
            "tts": {
                "engine": getattr(self._tts, "name", "?"),
                "provider": self.config.tts_provider,
                "voice": self.config.tts_voice,
                "ready": self._tts.is_ready(),
                # Motor que respondió la última síntesis (si hay fallback)
                "active": getattr(
                    getattr(self._pick_tts(), "active", self._pick_tts()),
                    "name", getattr(self._pick_tts(), "name", "?"),
                ),
                "last_error": getattr(self._pick_tts(), "last_error", None),
            },
            "last_error": self._last_error,
            "metrics": dict(self.metrics),
            "last_stage_ms": dict(self.last_stage_ms),
            "mic_level": round(self._mic_level, 4),
            "cycle_log": list(self._cycle_log[-50:]),
        }

    def recent_transcripts(self, limit: int = 20) -> list[dict[str, str]]:
        """Combina log conversacional y transcripciones STT, ordenado por ts."""
        combined = [
            {**e, "kind": "conversation"} for e in self._transcript_log
        ] + [
            {**e, "kind": "stt"} for e in self._stt_log
        ]
        combined.sort(key=lambda e: e.get("ts", 0))
        return combined[-limit:]

    # Campos persistidos en data/voice_config.json (preferencias del usuario)
    _PERSIST_KEYS = (
        "wake_mode", "wake_word", "user_id", "conversation_mode",
        "stt_model", "stt_device", "input_gain", "greeting_enabled", "tts_enabled",
        "tts_rate", "private_mode", "vad_start", "vad_end", "vad_silence_ms",
        "input_device", "output_device", "input_device_id", "output_device_id",
        "input_device_mode", "output_device_mode", "tts_provider",
        "mic_preference", "output_follow_windows",
        "listen_timeout_s", "echo_tail_ms", "barge_in_min_ms",
        "progress_enabled", "progress_delay_ms",
        "full_duplex_engine", "aec3_delay_ms", "aec3_noise_suppression",
        "aec3_high_pass", "aec3_auto_gain",
    )

    @property
    def _config_path(self) -> Path:
        if self._config_path_override is not None:
            return self._config_path_override
        return Path(__file__).resolve().parents[2] / "data" / "voice_config.json"

    def load_persisted_config(self) -> None:
        """Restaura preferencias guardadas (si existen)."""
        try:
            import json
            data = json.loads(self._config_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        audio_engine_keys = {
            "full_duplex_engine", "aec3_delay_ms",
            "aec3_noise_suppression", "aec3_high_pass", "aec3_auto_gain",
        }
        audio_engine_changed = False
        config_migrated = False

        # Versiones anteriores guardaron aquí el nombre de la API (WASAPI/MME),
        # aunque el contrato actual espera un modo de selección. Normalizarlo
        # evita que se ignore silenciosamente el stable_id persistido.
        valid_input_modes = {"auto", "aver", "intel", "system", "manual"}
        input_mode = data.get("input_device_mode")
        if input_mode is not None and input_mode not in valid_input_modes:
            data["input_device_mode"] = "manual" if data.get("input_device_id") else "auto"
            config_migrated = True

        valid_output_modes = {"auto", "system", "manual"}
        output_mode = data.get("output_device_mode")
        if output_mode is not None and output_mode not in valid_output_modes:
            if data.get("output_follow_windows", True):
                data["output_device_mode"] = "auto"
            else:
                data["output_device_mode"] = (
                    "manual" if data.get("output_device_id") else "auto"
                )
            config_migrated = True

        for key in self._PERSIST_KEYS:
            if key in data and hasattr(self.config, key):
                value = data[key]
                # Migrar los valores por defecto históricos (8 s y 1,2 s)
                # al nuevo umbral rápido. Mantener ajustes personalizados.
                if key == "progress_delay_ms" and value in (8000, 1200, 1200.0):
                    value = 800.0
                old_value = getattr(self.config, key)
                setattr(self.config, key, value)
                if key in audio_engine_keys and old_value != value:
                    audio_engine_changed = True
        if audio_engine_changed:
            self._configure_audio_cancellation()
        self._sync_vad()
        if "wake_mode" in data or "wake_word" in data:
            self._wake = (
                WhisperWakeDetector(self.config.wake_word)
                if self.config.wake_mode == "whisper"
                else ManualWakeDetector()
            )
        if config_migrated:
            self._persist_config()

    def _persist_config(self) -> None:
        import json
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            data = {k: getattr(self.config, k) for k in self._PERSIST_KEYS}
            self._config_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001 - persistencia best-effort
            pass

    def update_config(self, **kwargs) -> None:
        """Actualiza configuración en caliente."""
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)
        # MARK 7.5: cambios de preferencia de micrófono o seguimiento de
        # salida de Windows requieren re-resolver dispositivos.
        device_keys = (
            "input_device", "output_device", "input_device_id",
            "output_device_id", "input_device_mode", "output_device_mode",
            "mic_preference", "output_follow_windows",
        )
        if any(k in kwargs for k in device_keys):
            try:
                self._apply_devices()
                self._apply_calibration_profile()
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"device_reapply_failed: {exc}"
        # Dispositivos de audio: se aplican sin reiniciar
        if "input_device" in kwargs or "output_device" in kwargs:
            self._audio.set_devices(
                input_device=self.config.input_device,
                output_device=self.config.output_device,
            )
        # Cambio de micrófono en caliente: reiniciar el stream de captura
        if "input_device" in kwargs and self.state.is_listening():
            try:
                self._audio.restart_capture()
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"no se pudo cambiar el micrófono: {exc}"
        if any(k in kwargs for k in ("vad_start", "vad_end", "vad_silence_ms")):
            self._sync_vad()
            self._vad = VoiceActivityDetector(self.config.vad)
            self._vad.reset()
        if "wake_mode" in kwargs or "wake_word" in kwargs:
            self._wake = (
                WhisperWakeDetector(self.config.wake_word)
                if self.config.wake_mode == "whisper"
                else ManualWakeDetector()
            )
        # E5 5E/5F: si cambia la voz, las cachés de frases quedan obsoletas
        if any(k in kwargs for k in ("tts_provider", "tts_voice", "private_mode")):
            with self._ack_lock:
                self._ack_cache = {}
                self._ack_voice_key = ""
            with self._progress_lock:
                self._progress_cache = {}
            threading.Thread(
                target=self._warmup_ack, name="jarvis-ack-warmup", daemon=True
            ).start()
            threading.Thread(
                target=self._warmup_progress, name="jarvis-progress-warmup",
                daemon=True,
            ).start()
        self._persist_config()
