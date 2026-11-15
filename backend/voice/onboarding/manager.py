"""Gestor principal del onboarding de voz."""

from __future__ import annotations

import asyncio
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from backend.voice.onboarding.state import (
    OnboardingState,
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)
from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfileManager
from backend.voice.vad.silero import SileroVAD
from backend.voice.audio import AudioManager
from backend.voice.state import VoiceState
from backend.voice.phrases import get_phrase_by_index


class OnboardingCancelled(Exception):
    """Cancelación explícita solicitada desde la interfaz."""


def _evaluate_resistance_results(
    results: dict[str, dict[str, Any]],
) -> tuple[bool, int, float]:
    """Valida cuatro resultados esperados y falla cerrado ante capturas ausentes."""
    expectations = {
        "user_only": True,
        "user_with_noise": True,
        "different_voice": False,
        "jarvis_speaking": False,
    }
    passed = 0
    all_captured = True
    for name, expected_verified in expectations.items():
        result = results.get(name)
        if not result or not result.get("captured", False):
            all_captured = False
            continue
        if bool(result.get("is_verified", False)) is expected_verified:
            passed += 1
    return all_captured and passed == len(expectations), passed, passed / len(expectations)


@dataclass
class OnboardingResult:
    """Resultado de una operación de onboarding."""
    
    success: bool
    message: str
    data: dict[str, Any] | None = None
    error: str | None = None


class OnboardingManager:
    """Gestiona el proceso completo de onboarding de voz."""
    
    def __init__(
        self,
        *,
        audio_manager: AudioManager | None = None,
        speaker_verifier: SpeakerVerifier | None = None,
        speaker_profile_manager: SpeakerProfileManager | None = None,
        vad: SileroVAD | None = None,
        state_manager: OnboardingStateManager | None = None,
        profile_store: Any | None = None,
        voice_manager: Any | None = None,  # VoiceManager para TTS
        stt_engine: Any | None = None,  # STT para captura de voz
    ) -> None:
        self._audio_manager = audio_manager
        self._speaker_verifier = speaker_verifier
        self._speaker_profile_manager = speaker_profile_manager
        self._vad = vad
        self._state_manager = state_manager or OnboardingStateManager()
        self._profile_store = profile_store
        self._voice_manager = voice_manager
        self._stt_engine = stt_engine
        self._conversation_manager = None  # Se asignará externamente si está disponible
        
        # Callbacks para UI
        self._progress_callback: Callable[[float, str], None] | None = None
        self._instruction_callback: Callable[[str], None] | None = None
        self._error_callback: Callable[[str], None] | None = None
        
        # Estado interno
        self._is_running = False
        self._current_task: asyncio.Task | None = None
        self._user_response_received = False
        self._waiting_for_user = False
        self._capture_device_index: int | None = None
        self._current_instruction = ""
        self._current_error: str | None = None
        self._cancel_event = threading.Event()
        self._async_cancel_event = asyncio.Event()
        # Los futures de executor no se pueden detener a la fuerza. Estos
        # locks impiden que un timeout/reintento solape inferencias en GPU.
        self._stt_execution_lock = threading.Lock()
        self._speaker_execution_lock = threading.Lock()
        self._active_tts_future: asyncio.Future | None = None
        self._active_stt_future: asyncio.Future | None = None
        self._active_speaker_future: asyncio.Future | None = None
        self._active_capture_wakeup: threading.Event | None = None
        self._voice_was_active = False
        self._voice_initial_state: Any | None = None
        self._voice_paused_for_onboarding = False
        self._onboarding_capture_stream_started = False
        self._capture_active = False
        self._capture_progress = 0.0
        self._capture_level = 0.0
    
    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise OnboardingCancelled("onboarding_cancelled")

    async def _await_operation(self, future: Any, timeout: float, label: str) -> Any:
        """Espera una operación de worker sin bloquear el loop y admite cancelación."""
        cancel_waiter = asyncio.create_task(self._async_cancel_event.wait())
        try:
            done, _pending = await asyncio.wait(
                {future, cancel_waiter},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_waiter in done and self._async_cancel_event.is_set():
                raise OnboardingCancelled("onboarding_cancelled")
            if future in done:
                return future.result()
            raise asyncio.TimeoutError(f"{label} excedió {timeout:.0f} segundos")
        finally:
            if not cancel_waiter.done():
                cancel_waiter.cancel()

    async def _speak(self, text: str) -> None:
        """Reproduce TTS con límite; evita dejar un paso esperando indefinidamente."""
        self._check_cancelled()
        if not self._voice_manager or not hasattr(self._voice_manager, "speak_text"):
            return

        if self._active_tts_future is not None:
            if not self._active_tts_future.done():
                self._show_error(
                    "La reproducción anterior sigue activa; no iniciaré otro audio en paralelo."
                )
                raise TimeoutError("onboarding_tts_still_running")
            self._active_tts_future = None

        voice_state = getattr(self._voice_manager, "state", None)
        previous_state = getattr(voice_state, "state", None)
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(None, self._voice_manager.speak_text, text)
        self._active_tts_future = future
        try:
            await self._await_operation(future, timeout=35.0, label="TTS")
            self._current_error = None
        except asyncio.TimeoutError as exc:
            self._show_error("La reproducción de voz no respondió en 35 segundos.")
            cancel_speech = getattr(self._voice_manager, "_speak_cancel", None)
            if cancel_speech is not None:
                cancel_speech.set()
            audio = getattr(self._voice_manager, "_audio", None)
            if audio is not None and callable(getattr(audio, "stop_playback", None)):
                audio.stop_playback()
            try:
                await asyncio.wait_for(asyncio.shield(future), timeout=5.0)
            except Exception:  # noqa: BLE001 - el TTS ya fue cancelado
                pass
            raise TimeoutError("onboarding_tts_timeout") from exc
        except OnboardingCancelled:
            try:
                await asyncio.wait_for(asyncio.shield(future), timeout=5.0)
            except Exception:  # noqa: BLE001 - cancelación del TTS solicitada
                pass
            raise
        except Exception as exc:
            # Un error puntual del TTS se registra; no debe bloquear captura.
            self._show_error(f"No se pudo reproducir la instrucción de voz: {exc}")
        finally:
            # speak_text() cambia el estado global a SPEAKING y luego a idle.
            # Durante el onboarding el worker conversacional está pausado;
            # conservar el estado previo evita mostrar una escucha ficticia.
            if future.done():
                self._active_tts_future = None
                if previous_state is not None and voice_state is not None:
                    voice_state.set(previous_state)
        self._check_cancelled()

    async def _transcribe_audio(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe audio con timeout para que STT no congele el onboarding."""
        self._check_cancelled()
        if self._stt_engine is None:
            return ""
        if self._active_stt_future is not None:
            if not self._active_stt_future.done():
                self._show_error(
                    "El reconocimiento anterior sigue ejecutándose; no iniciaré otra inferencia en paralelo."
                )
                return ""
            self._active_stt_future = None

        loop = asyncio.get_running_loop()
        def _run_stt():
            with self._stt_execution_lock:
                if self._cancel_event.is_set():
                    raise OnboardingCancelled("onboarding_cancelled")
                return self._stt_engine.transcribe(audio, sample_rate=sample_rate)

        future = loop.run_in_executor(None, _run_stt)
        self._active_stt_future = future
        try:
            text = await self._await_operation(future, timeout=30.0, label="STT")
            if isinstance(text, dict):
                text = text.get("text", "")
            self._check_cancelled()
            transcript = str(text or "").strip()
            if transcript:
                self._current_error = None
            return transcript
        except asyncio.TimeoutError:
            self._show_error("El reconocimiento de voz tardó más de 30 segundos.")
            return ""
        except OnboardingCancelled:
            raise
        except Exception as exc:
            self._show_error(f"Falló el reconocimiento de voz: {exc}")
            return ""
        finally:
            if future.done():
                self._active_stt_future = None
    
    async def _wait_for_user_response(self, timeout: float = 30.0) -> bool:
        """Espera a que el usuario responda con voz."""
        self._waiting_for_user = True
        self._user_response_received = False
        
        # Esperar hasta que se reciba respuesta o timeout
        start_time = time.time()
        while time.time() - start_time < timeout:
            if self._user_response_received:
                self._waiting_for_user = False
                return True
            await asyncio.sleep(0.1)
        
        self._waiting_for_user = False
        return False
    
    def notify_user_response(self) -> None:
        """Notifica que el usuario ha respondido."""
        self._user_response_received = True
    
    @property
    def state(self) -> OnboardingState:
        """Obtiene el estado actual del onboarding."""
        return self._state_manager.state
    
    def set_progress_callback(self, callback: Callable[[float, str], None]) -> None:
        """Establece callback para actualizaciones de progreso."""
        self._progress_callback = callback
    
    def set_instruction_callback(self, callback: Callable[[str], None]) -> None:
        """Establece callback para instrucciones."""
        self._instruction_callback = callback
    
    def set_error_callback(self, callback: Callable[[str], None]) -> None:
        """Establece callback para errores."""
        self._error_callback = callback
    
    def _update_progress(self, progress: float, message: str = "") -> None:
        """Actualiza el progreso y notifica a la UI."""
        self._state_manager.update_step_progress(progress)
        if self._progress_callback:
            self._progress_callback(progress, message)
    
    def _show_instruction(self, instruction: str) -> None:
        """Actualiza la instrucción visible y notifica a la UI."""
        self._current_instruction = instruction
        if self._instruction_callback:
            self._instruction_callback(instruction)
    
    def _show_error(self, error: str) -> None:
        """Conserva el último error para que el polling lo muestre en pantalla."""
        self._current_error = str(error)
        if self._error_callback:
            self._error_callback(error)

    async def _suspend_voice_runtime(self) -> None:
        """Aísla el onboarding del VAD/worker conversacional.

        VoiceManager y onboarding no deben consumir simultáneamente la misma
        voz. Se detiene el worker normal y se mantiene un único stream de
        AudioManager con callback neutro para que el onboarding tome muestras.
        """
        if self._voice_paused_for_onboarding:
            return

        self._show_instruction("Preparando el micrófono para la configuración...")
        voice = self._voice_manager
        state = getattr(voice, "state", None) if voice is not None else None
        self._voice_initial_state = getattr(state, "state", None)
        # No interrumpir una consulta/TTS que ya esté en curso. Darle una
        # ventana acotada para cerrar antes de tomar el control exclusivo del mic.
        busy_states = {
            VoiceState.PROCESSING,
            VoiceState.THINKING,
            VoiceState.SPEAKING,
        }
        current_voice_state = getattr(state, "state", None)
        if current_voice_state in busy_states:
            self._show_instruction(
                "Esperando a que termine la interacción de voz actual..."
            )
            deadline = time.monotonic() + 20.0
            while current_voice_state in busy_states and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
                self._check_cancelled()
                current_voice_state = getattr(state, "state", None)
            if current_voice_state in busy_states:
                raise TimeoutError(
                    "El motor de voz no terminó la interacción activa en 20 segundos."
                )

        state_is_listening = bool(
            state is not None
            and callable(getattr(state, "is_listening", None))
            and state.is_listening()
        )
        audio_active = bool(
            getattr(self._audio_manager, "is_capturing", False)
        ) if self._audio_manager is not None else False
        self._voice_was_active = state_is_listening or audio_active

        if not self._voice_was_active or voice is None:
            return

        # Descartar segmentos viejos para que no se procesen después del onboarding.
        segment_queue = getattr(voice, "_segment_queue", None)
        if segment_queue is not None:
            while True:
                try:
                    segment_queue.get_nowait()
                except queue.Empty:
                    break
        vad = getattr(voice, "_vad", None)
        if vad is not None and callable(getattr(vad, "reset", None)):
            vad.reset()

        loop = asyncio.get_running_loop()
        stop_future = loop.run_in_executor(None, voice.stop)
        # Desde aquí el runtime puede quedar pausado incluso si PortAudio
        # supera el timeout. El finally intentará restaurarlo igualmente.
        self._voice_paused_for_onboarding = True
        try:
            await self._await_operation(
                stop_future,
                timeout=8.0,
                label="pausa del motor de voz",
            )
        except (OnboardingCancelled, asyncio.TimeoutError):
            # El worker del executor no se puede matar: drenar antes de que
            # finally intente abrir un nuevo stream/worker.
            try:
                await asyncio.wait_for(asyncio.shield(stop_future), timeout=8.0)
            except Exception as exc:  # noqa: BLE001
                self._show_error(f"La pausa del motor de voz quedó incompleta: {exc}")
            raise

        # Reabrir el mismo AudioManager con un callback neutro y conservarlo
        # durante todos los pasos. Cada muestra se recoge mediante listener,
        # no con un segundo stream ni reiniciando PortAudio entre frases.
        if self._audio_manager is not None:
            start_future = loop.run_in_executor(
                None, lambda: self._audio_manager.start_capture(lambda *_args: None)
            )
            try:
                await self._await_operation(
                    start_future,
                    timeout=8.0,
                    label="inicio del micrófono para onboarding",
                )
                self._onboarding_capture_stream_started = True
            except (OnboardingCancelled, asyncio.TimeoutError):
                # Si start() ya entró en PortAudio, terminar de resolverlo
                # antes de que finally intente limpiar/restaurar el runtime.
                try:
                    await asyncio.wait_for(asyncio.shield(start_future), timeout=8.0)
                    self._onboarding_capture_stream_started = True
                except Exception as exc:  # noqa: BLE001
                    self._show_error(f"No se pudo completar el inicio del micrófono: {exc}")
                raise

    async def _restart_onboarding_capture_stream(self) -> None:
        """Aplica un cambio de micrófono al stream neutro mantenido por onboarding."""
        if not self._onboarding_capture_stream_started or self._audio_manager is None:
            return
        restart = getattr(self._audio_manager, "restart_capture", None)
        if not callable(restart):
            raise RuntimeError("AudioManager no puede reiniciar el stream tras cambiar de micrófono")
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(None, restart)
        await self._await_operation(
            future,
            timeout=8.0,
            label="reinicio del stream con el nuevo micrófono",
        )

    async def _restore_voice_runtime(self) -> None:
        """Cierra el stream exclusivo y reactiva VoiceManager si estaba activo."""
        if self._onboarding_capture_stream_started and self._audio_manager is not None:
            try:
                stop_future = asyncio.get_running_loop().run_in_executor(
                    None, self._audio_manager.stop_capture
                )
                await asyncio.wait_for(asyncio.shield(stop_future), timeout=8.0)
            except Exception as exc:  # noqa: BLE001
                self._show_error(f"No se pudo cerrar el micrófono de configuración: {exc}")
            finally:
                self._onboarding_capture_stream_started = False

        voice = self._voice_manager
        if voice is not None:
            configure_verification = getattr(
                voice, "configure_speaker_verification", None
            )
            if callable(configure_verification):
                configure_verification(
                    self._speaker_verifier,
                    self._speaker_profile_manager,
                    required=(
                        self._state_manager.state.status == OnboardingStatus.COMPLETED
                    ),
                )

        # Fail closed: si el onboarding no terminó correctamente, no
        # reactivar el micrófono conversacional sin una identidad biométrica
        # configurada. Cancelar/pausar onboarding no equivale a completarlo.
        if self._state_manager.state.status != OnboardingStatus.COMPLETED:
            if voice is not None:
                if not self._voice_paused_for_onboarding and self._voice_initial_state is not None:
                    try:
                        stop_future = asyncio.get_running_loop().run_in_executor(None, voice.stop)
                        await asyncio.wait_for(asyncio.shield(stop_future), timeout=8.0)
                    except Exception as exc:  # noqa: BLE001
                        self._show_error(f"No se pudo mantener la voz desactivada: {exc}")
                state = getattr(voice, "state", None)
                if state is not None:
                    state.set(VoiceState.DISABLED)
            self._voice_was_active = False
            self._voice_initial_state = None
            self._voice_paused_for_onboarding = False
            return

        if not self._voice_paused_for_onboarding:
            # Si JARVIS estaba desactivado antes de empezar, conservarlo así.
            if voice is not None and self._voice_initial_state is not None:
                state = getattr(voice, "state", None)
                if state is not None:
                    state.set(self._voice_initial_state)
            self._voice_initial_state = None
            return

        try:
            if voice is not None and self._voice_was_active:
                user_id = self._state_manager.state.user_id
                if user_id and hasattr(voice, "config"):
                    voice.config.user_id = user_id

                # speak_text() puede dejar el estado en LISTENING/STANDBY
                # aunque el worker esté detenido. Forzar DISABLED antes de
                # start() evita que su guard de idempotencia omita el worker.
                state = getattr(voice, "state", None)
                if state is not None:
                    state.set(VoiceState.DISABLED)

                loop = asyncio.get_running_loop()
                start_future = loop.run_in_executor(None, voice.start)
                await asyncio.wait_for(asyncio.shield(start_future), timeout=12.0)
        except Exception as exc:  # noqa: BLE001
            self._show_error(f"No se pudo reactivar el motor de voz: {exc}")
        finally:
            self._voice_was_active = False
            self._voice_initial_state = None
            self._voice_paused_for_onboarding = False

    def cancel_onboarding(self) -> bool:
        """Solicita cancelación real y libera una captura que esté esperando."""
        if not self._is_running:
            # El asistente puede estar entre pasos manuales: no hay coroutine
            # activa que cancelar, pero sí una configuración pendiente.
            if self._state_manager.state.status == OnboardingStatus.IN_PROGRESS:
                self._state_manager.pause_onboarding()
                self._show_instruction(
                    "Configuración pausada. Puedes retomarla cuando estés listo."
                )
                return True
            return False
        self._cancel_event.set()
        self._async_cancel_event.set()
        wakeup = self._active_capture_wakeup
        if wakeup is not None:
            wakeup.set()
        # Interrumpir únicamente el TTS de JARVIS que esté activo; no cerrar
        # el stream de micrófono persistente del VoiceManager.
        try:
            if self._voice_manager is not None:
                cancel_speech = getattr(self._voice_manager, "_speak_cancel", None)
                if cancel_speech is not None:
                    cancel_speech.set()
                audio = getattr(self._voice_manager, "_audio", None)
                if audio is not None and callable(getattr(audio, "stop_playback", None)):
                    audio.stop_playback()
        except Exception as exc:  # noqa: BLE001
            self._show_error(f"No se pudo detener completamente el audio: {exc}")
        self._show_instruction("Configuración cancelada. Puedes continuar o reintentar cuando estés listo.")
        self._state_manager.pause_onboarding()
        return True
    
    async def _capture_audio_sample(
        self,
        duration: float = 3.0,
        sample_rate: int = 16000,
        allow_silence: bool = False,
        speech_aware: bool = False,
    ) -> np.ndarray | None:
        """Captura desde el stream compartido de AudioManager, sin abrir otro micrófono.

        Si el stream principal no está activo, crea uno temporal con el mismo
        pipeline mono/remuestreo y lo cierra al terminar. El listener se retira
        siempre, incluso ante timeout o cancelación.
        """
        self._check_cancelled()
        if self._audio_manager is None:
            self._show_error("El administrador de audio no está disponible.")
            return None

        add_listener = getattr(self._audio_manager, "add_capture_listener", None)
        remove_listener = getattr(self._audio_manager, "remove_capture_listener", None)
        start_capture = getattr(self._audio_manager, "start_capture", None)
        stop_capture = getattr(self._audio_manager, "stop_capture", None)
        if not all(callable(fn) for fn in (add_listener, remove_listener, start_capture, stop_capture)):
            self._show_error("El motor de audio no admite captura compartida. Actualiza el backend.")
            return None

        started_here = False
        listener = None
        done = threading.Event()
        collect_lock = threading.Lock()
        chunks: list[np.ndarray] = []
        collected = 0
        target_samples = max(1, int(round(duration * sample_rate)))
        capture_elapsed = 0
        speech_started = False
        speech_samples = 0
        last_speech_at = 0.0
        pre_roll: list[np.ndarray] = []
        pre_roll_samples = 0
        speech_chunks: list[np.ndarray] = []
        last_speech_end = 0
        loop = asyncio.get_running_loop()

        try:
            # Resolver dispositivos fuera del event loop: PortAudio puede
            # bloquear al enumerar entradas USB/host APIs.
            device = self._capture_device_index
            if device is None:
                def _resolve_capture_device():
                    devices = self._audio_manager.list_devices()
                    input_devices = [
                        item for item in devices
                        if getattr(item, "max_input_channels", 0) > 0
                    ]
                    return self._select_configured_input_device(input_devices)

                devices_future = loop.run_in_executor(None, _resolve_capture_device)
                selected = await self._await_operation(
                    devices_future,
                    timeout=8.0,
                    label="enumeración y selección del micrófono",
                )
                if selected is None:
                    raise RuntimeError("No hay un micrófono de entrada válido configurado.")
                device = int(selected.index)
                self._capture_device_index = device

            is_capturing = getattr(self._audio_manager, "is_capturing", False)
            if callable(is_capturing):
                is_capturing = is_capturing()

            current_device = getattr(self._audio_manager, "input_device", None)
            if current_device != device:
                set_devices = getattr(self._audio_manager, "set_devices", None)
                if not callable(set_devices):
                    raise RuntimeError(
                        "El AudioManager no puede seleccionar el micrófono configurado."
                    )

                if is_capturing:
                    restart_capture = getattr(
                        self._audio_manager, "restart_capture", None
                    )
                    if not callable(restart_capture):
                        raise RuntimeError(
                            "El micrófono activo no coincide con el configurado "
                            "y el stream no admite reinicio seguro."
                        )

                    def _switch_active_input():
                        set_devices(input_device=device)
                        restart_capture()

                    switch_future = loop.run_in_executor(None, _switch_active_input)
                    await self._await_operation(
                        switch_future,
                        timeout=12.0,
                        label="cambio del micrófono activo",
                    )
                else:
                    set_device_future = loop.run_in_executor(
                        None,
                        lambda: set_devices(input_device=device),
                    )
                    await self._await_operation(
                        set_device_future,
                        timeout=5.0,
                        label="selección del micrófono",
                    )

            if not is_capturing:
                # Usa el mismo InputStream administrado por AudioManager. No se
                # llama a sounddevice.rec()/wait(): abrir un segundo flujo sobre
                # el AM310 podía competir con el stream permanente de JARVIS.
                start_future = loop.run_in_executor(
                    None,
                    lambda: start_capture(lambda *_args: None),
                )
                try:
                    await self._await_operation(
                        start_future,
                        timeout=8.0,
                        label="inicio del stream de captura",
                    )
                    # Si el stream pertenece al ciclo completo de onboarding,
                    # conservarlo hasta _restore_voice_runtime aunque haya
                    # sido necesario reabrirlo tras una caída de PortAudio.
                    started_here = not self._onboarding_capture_stream_started
                except (OnboardingCancelled, asyncio.TimeoutError):
                    try:
                        await asyncio.wait_for(asyncio.shield(start_future), timeout=8.0)
                        started_here = not self._onboarding_capture_stream_started
                    except Exception as exc:  # noqa: BLE001
                        self._show_error(f"No se pudo resolver el inicio del micrófono: {exc}")
                    raise

            def _on_capture_block(block: np.ndarray, _timestamp: float, _status: Any) -> None:
                nonlocal collected, capture_elapsed, speech_started
                nonlocal speech_samples, last_speech_at, pre_roll_samples
                nonlocal last_speech_end
                if done.is_set() or self._cancel_event.is_set():
                    done.set()
                    return
                signal = np.asarray(block, dtype=np.float32).reshape(-1)
                if signal.size == 0:
                    return
                with collect_lock:
                    if speech_aware:
                        capture_elapsed += signal.size
                        now = time.monotonic()
                        block_rms = float(
                            np.sqrt(np.mean(np.square(signal), dtype=np.float64))
                        )
                        block_peak = float(np.max(np.abs(signal)))
                        # Mantener el detector alineado con el validador final:
                        # RMS >= 0.002 y peak >= 0.005. Antes el detector pedía
                        # 0.0025 y podía esperar hasta el timeout con una señal
                        # débil que el validador posterior sí consideraba válida.
                        is_speech = block_rms >= 0.002 and block_peak >= 0.005

                        if not speech_started:
                            # Mantener pre-roll para no cortar la consonante
                            # inicial cuando recién se supera el umbral.
                            pre_roll.append(signal.copy())
                            pre_roll_samples += signal.size
                            max_pre_roll = int(0.35 * sample_rate)
                            while pre_roll and pre_roll_samples > max_pre_roll:
                                removed = pre_roll.pop(0)
                                pre_roll_samples -= removed.size
                            if is_speech:
                                speech_started = True
                                chunks.extend(pre_roll)
                                collected = sum(part.size for part in pre_roll)
                                speech_chunks.append(signal.copy())
                                speech_samples = signal.size
                                last_speech_at = now
                                last_speech_end = collected
                                pre_roll.clear()
                                pre_roll_samples = 0
                        else:
                            remaining = target_samples - collected
                            if remaining > 0:
                                accepted = signal[:remaining].copy()
                                chunks.append(accepted)
                                collected += accepted.size
                                if is_speech:
                                    speech_chunks.append(accepted.copy())
                                    speech_samples += accepted.size
                                    last_speech_at = now
                                    last_speech_end = collected
                                elif (
                                    speech_samples >= int(0.5 * sample_rate)
                                    and last_speech_at
                                    and now - last_speech_at >= 0.65
                                ):
                                    done.set()

                        self._capture_progress = min(1.0, capture_elapsed / target_samples)
                        self._capture_level = min(1.0, block_rms * 20.0)
                        if capture_elapsed >= target_samples:
                            done.set()
                        return

                    remaining = target_samples - collected
                    if remaining <= 0:
                        done.set()
                        return
                    accepted = signal[:remaining].copy()
                    chunks.append(accepted)
                    collected += accepted.size
                    self._capture_progress = min(1.0, collected / target_samples)
                    self._capture_level = min(
                        1.0,
                        float(np.sqrt(np.mean(np.square(accepted), dtype=np.float64))) * 20.0,
                    )
                    if collected >= target_samples:
                        done.set()

            listener = _on_capture_block
            self._capture_active = True
            self._capture_progress = 0.0
            self._capture_level = 0.0
            self._active_capture_wakeup = done
            add_listener(listener)
            self._check_cancelled()

            capture_timeout = max(1.0, duration + 2.0)
            completed = await loop.run_in_executor(
                None, done.wait, capture_timeout
            )
            self._check_cancelled()
            if not completed:
                raise TimeoutError(
                    f"El micrófono no entregó {duration:.1f} segundos de audio "
                    f"en {capture_timeout:.1f} segundos."
                )

            with collect_lock:
                audio_array = (
                    np.concatenate(chunks).astype(np.float32, copy=False)
                    if chunks else np.zeros(0, dtype=np.float32)
                )
            if speech_aware and not speech_started:
                self._show_error(
                    "No detecté voz durante la captura. Habla después de que aparezca "
                    "«ESCUCHANDO» y vuelve a intentarlo."
                )
                return None
            if speech_aware:
                speech_audio = (
                    np.concatenate(speech_chunks).astype(np.float32, copy=False)
                    if speech_chunks else np.zeros(0, dtype=np.float32)
                )
                if not self._validate_audio_quality(speech_audio, sample_rate):
                    self._show_error(
                        "Detecté voz, pero la señal fue demasiado débil, corta o saturada. "
                        "Acércate al micrófono y repite la frase."
                    )
                    return None
                # Mantener solo 150 ms de cola tras el último bloque hablado.
                # La cola da contexto al STT sin diluir innecesariamente el RMS.
                keep_samples = min(
                    audio_array.size,
                    last_speech_end + int(0.15 * sample_rate),
                )
                audio_array = audio_array[:keep_samples]
        except OnboardingCancelled:
            raise
        except Exception as exc:
            self._show_error(f"No se pudo capturar audio: {exc}")
            return None
        finally:
            if listener is not None:
                try:
                    remove_listener(listener)
                except Exception:  # noqa: BLE001
                    pass
            self._active_capture_wakeup = None
            self._capture_active = False
            if started_here:
                try:
                    stop_future = loop.run_in_executor(None, stop_capture)
                    await asyncio.wait_for(asyncio.shield(stop_future), timeout=8.0)
                except Exception as exc:  # noqa: BLE001
                    self._show_error(f"No se pudo cerrar la captura temporal: {exc}")

        stream_rate = int(getattr(self._audio_manager, "sample_rate", sample_rate) or sample_rate)
        if stream_rate != sample_rate:
            audio_array = self._resample_capture(audio_array, stream_rate, sample_rate)

        self._check_cancelled()
        if not self._validate_audio_quality(
            audio_array,
            sample_rate,
            allow_silence=(allow_silence or speech_aware),
        ):
            self._show_error(
                "La muestra llegó vacía o demasiado baja. Revisa el micrófono y vuelve a intentarlo."
            )
            return None
        self._current_error = None
        return audio_array

    def _select_configured_input_device(self, input_devices: list[Any]) -> Any | None:
        """Conserva el micrófono configurado por VoiceManager durante onboarding.

        Nunca elige ciegamente input_devices[0]: PortAudio suele enumerar
        primero el alias "Microsoft Sound Mapper", que no identifica el
        micrófono físico que JARVIS tiene configurado.
        """
        if not input_devices:
            return None

        config = getattr(self._voice_manager, "config", None)
        configured_stable_id = getattr(config, "input_device_id", None)
        if configured_stable_id:
            selected = next(
                (
                    device for device in input_devices
                    if getattr(device, "stable_id", None) == configured_stable_id
                ),
                None,
            )
            if selected is not None:
                return selected

        # El índice de runtime es secundario: puede cambiar entre sesiones,
        # pero sirve como respaldo si el stable_id aún no fue persistido.
        for index in (
            getattr(config, "input_device", None),
            getattr(self._audio_manager, "input_device", None),
        ):
            if index is None:
                continue
            selected = next(
                (device for device in input_devices if device.index == index),
                None,
            )
            if selected is not None:
                return selected

        # Reutilizar el mismo resolver de VoiceManager para respetar
        # mic_preference (AVerMedia/Intel) y sus reglas de fallback.
        resolver = getattr(self._voice_manager, "_resolve_input_device", None)
        if callable(resolver):
            try:
                resolved_index, _mode, resolved_stable_id = resolver()
                selected = next(
                    (
                        device for device in input_devices
                        if device.index == resolved_index
                        or (
                            resolved_stable_id
                            and getattr(device, "stable_id", None) == resolved_stable_id
                        )
                    ),
                    None,
                )
                if selected is not None:
                    return selected
            except Exception:  # noqa: BLE001
                pass

        # Último fallback determinista: priorizar el micrófono físico
        # AVerMedia antes que aliases virtuales/default de PortAudio.
        selected = next(
            (
                device for device in input_devices
                if any(
                    token in (device.name or "").lower()
                    for token in ("avermedia", "aver media", "am310")
                )
            ),
            None,
        )
        if selected is not None:
            return selected

        default_index = AudioManager.default_input_device()
        selected = next(
            (device for device in input_devices if device.index == default_index),
            None,
        )
        return selected or input_devices[0]

    @staticmethod
    def _resample_capture(
        audio: np.ndarray,
        source_rate: int,
        target_rate: int,
    ) -> np.ndarray:
        """Remuestrea una captura nativa al formato mono de procesamiento."""
        signal = np.asarray(audio, dtype=np.float32).reshape(-1)
        if source_rate == target_rate:
            return signal
        from backend.voice.resampler import Resampler

        resampler = Resampler(src_sr=source_rate, dst_sr=target_rate)
        chunks = [resampler.process(signal), resampler.flush()]
        non_empty = [chunk for chunk in chunks if chunk.size]
        return np.concatenate(non_empty) if non_empty else np.zeros(0, dtype=np.float32)

    def _validate_audio_quality(
        self,
        audio: np.ndarray,
        sample_rate: int,
        *,
        allow_silence: bool = False,
    ) -> bool:
        """Valida la calidad del audio capturado.
        
        Args:
            audio: Array numpy con el audio
            sample_rate: Tasa de muestreo
            
        Returns:
            True si el audio es de calidad suficiente
        """
        if audio is None or len(audio) == 0 or sample_rate <= 0:
            return False

        signal = np.asarray(audio, dtype=np.float32).reshape(-1)
        if not np.all(np.isfinite(signal)):
            return False

        # Las muestras del AM310 suelen tener RMS muy inferior a 0.3.
        # Rechazar solo silencio/señal casi nula; el perfil biométrico aplica
        # su propio control de calidad al construir el embedding.
        duration = signal.size / float(sample_rate)
        if duration < 0.5:
            return False

        peak = float(np.max(np.abs(signal)))
        rms = float(np.sqrt(np.mean(np.square(signal), dtype=np.float64)))
        if not allow_silence and (rms < 0.002 or peak < 0.005):
            return False

        # Evitar muestras saturadas: un pequeño número de picos no invalida
        # una grabación, pero clipping sostenido sí degrada los embeddings.
        clipped_ratio = float(np.mean(np.abs(signal) >= 0.999))
        if peak > 1.0 or clipped_ratio > 0.01:
            return False

        return True
    
    async def start_onboarding(self) -> OnboardingResult:
        """Inicia el proceso de onboarding completo."""
        if self._is_running:
            return OnboardingResult(
                success=False,
                message="Onboarding already in progress",
                error="already_running",
            )
        
        self._is_running = True
        self._cancel_event.clear()
        self._async_cancel_event.clear()
        self._current_error = None
        self._state_manager.start_onboarding()
        
        try:
            await self._suspend_voice_runtime()
            # Seleccionar y validar el micrófono antes de capturar identidad
            # o muestras biométricas. Detenerse ante el primer paso no aprobado.
            steps = [
                (OnboardingStep.WELCOME, self._run_welcome_step),
                (OnboardingStep.IDENTITY, self._run_identity_step),
                (OnboardingStep.MICROPHONE_SETUP, self._run_microphone_setup_step),
                (OnboardingStep.BIOMETRIC_TRAINING, self._run_biometric_training_step),
                (OnboardingStep.ENVIRONMENTAL_CALIBRATION, self._run_environmental_calibration_step),
                (OnboardingStep.WAKE_WORD_SETUP, self._run_wake_word_setup_step),
                (OnboardingStep.RESISTANCE_TESTS, self._run_resistance_tests_step),
                (OnboardingStep.DIAGNOSTICS, self._run_diagnostics_step),
                (OnboardingStep.COMPLETION, self._run_completion_step),
            ]
            for step, runner in steps:
                self._check_cancelled()
                await runner()
                self._check_cancelled()
                state = self._state_manager.state
                if step in state.failed_steps or step not in state.completed_steps:
                    self._state_manager.fail_onboarding()
                    return OnboardingResult(
                        success=False,
                        message=f"Onboarding detenido: {step.value} no fue aprobado",
                        error=f"step_not_passed:{step.value}",
                        data={"state": state.to_dict()},
                    )

            self._state_manager.complete_onboarding()

            return OnboardingResult(
                success=True,
                message="Onboarding completado y validado",
                data={"state": self._state_manager.state.to_dict()},
            )
        
        except OnboardingCancelled:
            self._state_manager.pause_onboarding()
            return OnboardingResult(
                success=False,
                message="Configuración cancelada",
                error="cancelled",
                data={"state": self._state_manager.state.to_dict()},
            )
        except Exception as exc:
            self._state_manager.fail_onboarding()
            self._show_error(f"Onboarding failed: {exc}")
            return OnboardingResult(
                success=False,
                message="Onboarding failed",
                error=str(exc),
                data={"state": self._state_manager.state.to_dict()},
            )
        
        finally:
            self._is_running = False
            await self._restore_voice_runtime()
    
    async def _run_welcome_step(self) -> None:
        """Paso 1: Bienvenida con voz y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.WELCOME)
        welcome_phrase = get_phrase_by_index("additional_greetings", 1) or "Le doy la bienvenida a nuestro sistema de voz."
        welcome_message = (
            f"{welcome_phrase} Soy Yarbis, su asistente personal de inteligencia artificial. "
            "Es un placer conocerle. Estoy aquí para simplificar su día, "
            "ayudarle con sus tareas y estar disponible cuando me necesite.\n\n"
            "Para comenzar nuestra colaboración, necesito configurar el sistema de manera óptima. "
            "Este proceso es breve y le guiaré en cada paso.\n\n"
            "¿Está listo para comenzar? Solo dígame «sí» o «adelante» cuando esté preparado."
        )
        self._show_instruction(welcome_message)
        self._update_progress(10, "Bienvenida")
        
        # Hablar primero y después abrir una captura real. No avanzar
        # por un temporizador: la confirmación debe venir del usuario.
        await self._speak(welcome_message)
        accepted = False
        for attempt in range(2):
            self._show_instruction("🎙️ ESCUCHANDO: diga «sí» o «adelante» para continuar.")
            audio = await self._capture_audio_sample(duration=6.0, sample_rate=16000, speech_aware=True)
            self._show_instruction("Procesando su confirmación...")
            transcript = await self._transcribe_audio(audio, sample_rate=16000) if audio is not None else ""
            normalized = " ".join(
                "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in transcript.lower()).split()
            )
            accepted = any(
                token in normalized.split()
                for token in ("si", "sí", "adelante", "listo", "vamos", "comencemos")
            )
            if accepted:
                break
            if attempt == 0:
                await self._speak("No alcancé a reconocer su confirmación. Diga «sí» o «adelante», por favor, señor.")
        if not accepted:
            self._show_error("No pude confirmar que está listo. Puede repetir este paso.")
            self._state_manager.mark_step_failed(OnboardingStep.WELCOME)
            return
        self._state_manager.mark_step_completed(OnboardingStep.WELCOME)
    
    async def _run_identity_step(self) -> None:
        """Paso 2: Registro de identidad con captura real de voz."""
        self._state_manager.update_step(OnboardingStep.IDENTITY)
        identity_phrase = get_phrase_by_index("onboarding", 3) or "¿Cómo prefiere que le llame, señor?"
        identity_message = (
            f"{identity_phrase} Esto me ayudará a personalizar nuestra interacción "
            "y ofrecerle una asistencia más útil.\n\n"
            "Puede decirme su nombre completo o el nombre por el que prefiera que le llame. "
            "Por ejemplo: «Me llamo Diego» o simplemente «Diego»."
        )
        self._show_instruction(identity_message)
        self._update_progress(20, "Registro de identidad")
        
        # Una sola instrucción y captura inmediata: no esperar un evento
        # de estado LISTENING (eso no demuestra que el usuario haya hablado)
        # para luego pedirle que repita el nombre en una segunda grabación.
        await self._speak(identity_message)
        user_name = None
        transcribed_text = ""
        for attempt in range(2):
            self._show_instruction("🎙️ ESCUCHANDO: diga su nombre ahora.")
            audio = await self._capture_audio_sample(duration=8.0, sample_rate=16000, speech_aware=True)
            self._show_instruction("Procesando tu voz...")
            if audio is not None:
                transcribed_text = await self._transcribe_audio(audio, sample_rate=16000)
            user_name = self._extract_name_from_text(transcribed_text) if transcribed_text else None
            if user_name:
                break
            if attempt == 0:
                await self._speak("No alcancé a entender su nombre. Intentémoslo una vez más, señor.")
        if not user_name:
            self._show_error(
                f"No pude identificar su nombre en: '{transcribed_text}'. Por favor, inténtelo de nuevo."
            )
            self._state_manager.mark_step_failed(OnboardingStep.IDENTITY)
            return
        
        # El ID personal se crea una sola vez y se conserva al reintentar
        # el onboarding. Nunca depende del nombre ni del segundo del reloj.
        previous_user_id = self._state_manager.state.user_id
        user_id = previous_user_id or f"user_{uuid.uuid4().hex}"
        self._state_manager.set_user_info(user_name, user_id)

        # La identidad personal se persiste aquí, no se difiere hasta la
        # primera conversación. Si el perfil ya existe, se conserva su
        # nivel de permisos y condición de menor.
        if self._profile_store is not None:
            existing_profile = self._profile_store.get(user_id)
            if existing_profile is None:
                self._profile_store.create(user_id, user_name)
            else:
                self._profile_store.create(
                    user_id,
                    user_name,
                    is_minor=existing_profile.is_minor,
                    permissions=existing_profile.permissions,
                )

        # El runtime adopta inmediatamente el perfil recién identificado
        # y persiste el user_id para que no vuelva a "default" al reiniciar.
        if self._voice_manager is not None:
            updater = getattr(self._voice_manager, "update_config", None)
            if callable(updater):
                updater(user_id=user_id)
            else:
                config = getattr(self._voice_manager, "config", None)
                if config is not None:
                    config.user_id = user_id
                    persist = getattr(self._voice_manager, "_persist_config", None)
                    if callable(persist):
                        persist()
        
        personality_phrase = get_phrase_by_index("personality", 2) or "Es un placer trabajar con usted, señor."
        greeting_message = (
            f"Mucho gusto, {user_name}. {personality_phrase} "
            "Ahora registraré su voz para reconocerle y responder a su perfil autorizado."
        )
        self._show_instruction(greeting_message)
        await self._speak(greeting_message)
        
        self._state_manager.mark_step_completed(OnboardingStep.IDENTITY)
    
    def _extract_name_from_text(self, text: str) -> str | None:
        """Extrae el nombre del usuario del texto transcrito."""
        text = text.strip()
        text_lower = text.lower()
        
        # Patrones comunes para extraer nombres
        patterns = [
            r"me llamo\s+([a-záéíóúñ]+)",
            r"soy\s+([a-záéíóúñ]+)",
            r"mi nombre es\s+([a-záéíóúñ]+)",
            r"me dice\s+([a-záéíóúñ]+)",
            r"soy el\s+([a-záéíóúñ]+)",
            r"soy la\s+([a-záéíóúñ]+)",
        ]
        
        import re
        for pattern in patterns:
            match = re.search(pattern, text_lower)
            if match:
                name = match.group(1).capitalize()
                return name
        
        # Si no hay patrón, asumir que el texto es el nombre
        # Filtrar palabras comunes que no son nombres
        common_words = {"hola", "buenos", "buenas", "días", "tardes", "noches", "jarvis", "por", "favor"}
        words = text.split()
        for word in words:
            word_clean = word.strip(".,!?;:").lower()
            if word_clean not in common_words and len(word_clean) > 1:
                return word_clean.capitalize()
        
        return None
    
    async def _run_biometric_training_step(self) -> None:
        """Paso 3: Entrenamiento biométrico con audio real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.BIOMETRIC_TRAINING)
        biometric_phrase = get_phrase_by_index("onboarding", 4) or "Necesito registrar su voz, señor."
        biometric_instruction = get_phrase_by_index("onboarding", 5) or "Por favor, repita las frases que le indicaré."
        biometric_message = (
            f"{biometric_phrase} Voy a aprender a reconocer su voz.\n\n"
            f"{biometric_instruction} Esto permitirá verificar que la voz corresponde a su perfil.\n\n"
            "Por favor, hable con claridad y a una distancia normal del micrófono, señor. "
            "Le guiaré en cada frase."
        )
        self._show_instruction(biometric_message)
        self._update_progress(30, "Entrenamiento biométrico")
        
        # Hacer que JARVIS hable
        await self._speak(biometric_message)
        
        if self._speaker_verifier is None:
            self._show_error("Speaker verification not available")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return
        
        if self._audio_manager is None:
            self._show_error("Audio manager not available for voice capture")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return
        
        # Frases para entrenamiento
        phrases = [
            "Hola JARVIS, soy yo.",
            "Este es mi registro de voz.",
            "JARVIS, necesito tu ayuda.",
            "Por favor, escúchame bien.",
            "Esta es mi voz de prueba.",
        ]
        
        audio_samples = []
        sample_rate = 16000
        
        if self._stt_engine is None:
            self._show_error("No está disponible el reconocimiento de voz para validar las muestras.")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return

        # Preparar el modelo biométrico ANTES de pedir las frases. SpeechBrain
        # puede descargar/cargar ECAPA-TDNN en su primer uso; hacerlo después
        # de la última frase dejaba al usuario mirando una captura congelada.
        prepare_speaker = getattr(self._speaker_verifier, "prepare", None)
        if not callable(prepare_speaker):
            prepare_speaker = getattr(self._speaker_verifier, "_load_model", None)
        if callable(prepare_speaker):
            if self._active_speaker_future is not None and not self._active_speaker_future.done():
                self._show_error(
                    "El modelo biométrico todavía se está preparando. No iniciaré otra carga en paralelo."
                )
                self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
                return
            if self._active_speaker_future is not None:
                self._active_speaker_future = None
            self._show_instruction(
                "Preparando el motor biométrico ECAPA-TDNN. "
                "La primera carga puede tardar; todavía no necesitas repetir ninguna frase."
            )
            self._update_progress(32, "Preparando el modelo biométrico")
            loop = asyncio.get_running_loop()

            def _prepare_speaker_model():
                with self._speaker_execution_lock:
                    if self._cancel_event.is_set():
                        raise OnboardingCancelled("onboarding_cancelled")
                    return prepare_speaker()

            prepare_future = loop.run_in_executor(None, _prepare_speaker_model)
            self._active_speaker_future = prepare_future
            try:
                await self._await_operation(
                    prepare_future,
                    timeout=180.0,
                    label="preparación del modelo biométrico",
                )
                self._active_speaker_future = None
                self._check_cancelled()
            except OnboardingCancelled:
                raise
            except asyncio.TimeoutError:
                self._show_error(
                    "La carga del modelo biométrico superó 180 segundos. "
                    "No comenzaré a grabar con el motor sin preparar."
                )
                self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
                return
            except Exception as exc:
                self._active_speaker_future = None
                self._show_error(
                    f"No se pudo preparar el modelo biométrico: {exc}. "
                    "Revisa la descarga del modelo y vuelve a intentarlo."
                )
                self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
                return
        else:
            self._show_error("El verificador biométrico no permite preparar el modelo.")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return

        sample_transcripts: list[str] = []
        for i, phrase in enumerate(phrases):
            instruction = (
                f"Frase {i + 1} de {len(phrases)}: repite exactamente:\n"
                f"«{phrase}»\n\n"
                "Espera a que confirme que recibí tu voz antes de continuar."
            )
            self._show_instruction(instruction)
            self._update_progress(
                30 + (i / len(phrases)) * 20,
                f"Frase {i + 1}/{len(phrases)}",
            )

            accepted_audio = None
            accepted_transcript = ""
            for attempt in range(2):
                if attempt == 0:
                    await self._speak(f"Repita exactamente la siguiente frase, por favor, señor: {phrase}")
                else:
                    await self._speak(
                        "No pude reconocer con claridad la muestra anterior. "
                        "Repitamos la misma frase una vez más."
                    )
                await asyncio.sleep(0.5)

                self._show_instruction(
                    f"🎙️ ESCUCHANDO: repite la frase {i + 1} de {len(phrases)}."
                )
                audio = await self._capture_audio_sample(
                    duration=8.0,
                    sample_rate=sample_rate,
                    speech_aware=True,
                )
                self._show_instruction(
                    f"Procesando audio y verificando la frase {i + 1}/{len(phrases)}..."
                )

                if audio is not None:
                    transcript = await self._transcribe_audio(
                        audio,
                        sample_rate=sample_rate,
                    )
                    normalized_words = [
                        "".join(ch for ch in word.lower() if ch.isalnum())
                        for word in transcript.split()
                    ]
                    normalized_words = [word for word in normalized_words if word]
                    expected_words = [
                        "".join(ch for ch in word.lower() if ch.isalnum())
                        for word in phrase.split()
                    ]
                    expected_words = [word for word in expected_words if word]
                    matched_words = set(normalized_words) & set(expected_words)
                    phrase_match = (
                        len(normalized_words) >= 2
                        and len(matched_words) >= 2
                        and len(matched_words) / max(1, len(set(expected_words))) >= 0.6
                    )
                    if phrase_match:
                        accepted_audio = audio
                        accepted_transcript = transcript
                        self._current_error = None
                        break

                self._show_error(
                    f"No pude reconocer una frase hablada completa en la muestra {i + 1}. "
                    "Comprueba el micrófono y vuelve a repetirla."
                )

            if accepted_audio is None:
                self._show_instruction(
                    f"✗ Muestra {i + 1}/{len(phrases)} no validada. "
                    "No la guardaré como parte de tu perfil de voz."
                )
                continue

            audio_samples.append(accepted_audio)
            sample_transcripts.append(accepted_transcript)
            self._state_manager.set_test_result(
                "biometric_capture",
                {
                    "samples_captured": len(audio_samples),
                    "samples_required": len(phrases),
                    "transcripts": sample_transcripts,
                },
            )
            self._show_instruction(
                f"✓ Muestra {i + 1}/{len(phrases)} reconocida: «{accepted_transcript}»"
            )
            await self._speak(
                f"Perfecto, señor. He reconocido su voz en la muestra {i + 1}."
            )
            await asyncio.sleep(0.3)

        # Verificar que tenemos suficientes muestras válidas
        if len(audio_samples) < 3:
            self._show_error("No pude capturar suficientes frases. Por favor, inténtalo de nuevo.")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return
        
        # Registrar hablante
        self._show_instruction("Procesando las muestras y registrando tu perfil biométrico...")
        try:
            speaker_id = f"speaker_{self._state_manager.state.user_id}"
            loop = asyncio.get_running_loop()
            def _register_speaker():
                with self._speaker_execution_lock:
                    if self._cancel_event.is_set():
                        raise OnboardingCancelled("onboarding_cancelled")
                    return self._speaker_verifier.register_speaker(
                        speaker_id=speaker_id,
                        audio_samples=audio_samples,
                        sample_rate=sample_rate,
                        # Debe coincidir con _validate_audio_quality(): una
                        # muestra con RMS >= 0.002 ya fue aceptada y no debe
                        # descartarse después durante el registro biométrico.
                        quality_threshold=0.002,
                    )

            if self._active_speaker_future is not None:
                if not self._active_speaker_future.done():
                    raise TimeoutError(
                        "El registro biométrico anterior sigue ejecutándose; reinicia el backend antes de repetir."
                    )
                self._active_speaker_future = None
            registration = loop.run_in_executor(None, _register_speaker)
            self._active_speaker_future = registration
            await self._await_operation(registration, timeout=90.0, label="registro biométrico")
            self._active_speaker_future = None
            self._check_cancelled()
            
            # Crear perfil
            if self._speaker_profile_manager:
                existing_profile = self._speaker_profile_manager.get_profile(speaker_id)
                if existing_profile is None:
                    self._speaker_profile_manager.create_profile(
                        speaker_id=speaker_id,
                        name=self._state_manager.state.user_name or "Usuario",
                        is_primary=True,
                    )
                else:
                    self._speaker_profile_manager.update_profile(
                        speaker_id,
                        name=self._state_manager.state.user_name or "Usuario",
                        is_primary=True,
                        is_authorized=True,
                    )
            
            self._state_manager.set_primary_speaker(speaker_id)
            self._state_manager.add_registered_speaker(speaker_id)
            # Vincular el identificador biométrico al perfil personal de
            # SQLite; el JSON de onboarding queda como estado de flujo, no
            # como única fuente de la relación usuario ↔ hablante.
            if self._profile_store is not None:
                update_voice_prefs = getattr(
                    self._profile_store, "update_voice_prefs", None
                )
                if callable(update_voice_prefs):
                    update_voice_prefs(
                        self._state_manager.state.user_id,
                        {
                            "primary_speaker_id": speaker_id,
                            "speaker_enrolled": True,
                            "speaker_enrolled_at": time.time(),
                        },
                    )
            
            success_message = (
                f"¡Excelente trabajo! He aprendido a reconocer tu voz con "
                f"{len(audio_samples)} muestras. Tu perfil biométrico está listo y seguro.\n\n"
                "Ahora puedo identificarte y responder solo a ti."
            )
            self._show_instruction(success_message)
            await self._speak(success_message)
            
            self._state_manager.mark_step_completed(OnboardingStep.BIOMETRIC_TRAINING)

        except OnboardingCancelled:
            raise
        except Exception as exc:
            self._show_error(f"Error durante el entrenamiento biométrico: {exc}")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
    
    async def _run_microphone_setup_step(self) -> None:
        """Paso 4: Configuración de micrófono con detección real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.MICROPHONE_SETUP)
        mic_phrase = get_phrase_by_index("onboarding", 7) or "Ahora voy a calibrar el micrófono, señor."
        mic_message = (
            f"{mic_phrase} Detectaré los dispositivos disponibles y seleccionaré "
            "el que mejor se adapte a su configuración.\n\n"
            "Un micrófono adecuado permitirá capturar su voz con claridad y mejorar "
            "la precisión del reconocimiento."
        )
        self._show_instruction(mic_message)
        self._update_progress(50, "Configuración de micrófono")
        
        # Hacer que JARVIS hable
        await self._speak(mic_message)
        
        if self._audio_manager is None:
            self._show_error("Audio manager not available")
            self._state_manager.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
            return
        
        # Enumerar/resolver dispositivos fuera del event loop: PortAudio
        # puede tardar al consultar WASAPI/USB y congelaría los endpoints de estado.
        try:
            loop = asyncio.get_running_loop()

            def _resolve_microphone():
                available = self._audio_manager.list_devices()
                candidates = [d for d in available if d.max_input_channels > 0]
                selected = self._select_configured_input_device(candidates)
                return candidates, selected

            resolve_future = loop.run_in_executor(None, _resolve_microphone)
            input_devices, selected_device = await self._await_operation(
                resolve_future,
                timeout=12.0,
                label="detección de dispositivos de entrada",
            )
        except OnboardingCancelled:
            raise
        except Exception as exc:
            self._show_error(f"No se pudieron enumerar los micrófonos: {exc}")
            self._state_manager.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
            return
        
        if not input_devices:
            self._show_error("No input devices found")
            self._state_manager.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
            return
        
        # Mostrar dispositivos disponibles sin asumir que el primero es el físico.
        device_list = "\n".join([
            f"{i+1}. {d.name} ({d.max_input_channels} channels, {d.default_samplerate:.0f} Hz)"
            for i, d in enumerate(input_devices[:8])
        ])

        if selected_device is None:
            self._show_error("No pude resolver un micrófono de entrada válido.")
            self._state_manager.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
            return
        device_index = selected_device.index
        self._capture_device_index = int(device_index)
        stable_id = getattr(selected_device, "stable_id", None)

        device_message = (
            f"He detectado estos dispositivos de entrada:\n{device_list}\n\n"
            f"Mantendré el micrófono configurado para JARVIS: {selected_device.name}. "
            "No cambiaré al dispositivo predeterminado de Windows si ya tienes uno seleccionado."
        )
        self._show_instruction(device_message)
        await self._speak(f"Usaré el micrófono configurado: {selected_device.name}, señor.")

        # Si el dispositivo resuelto difiere del activo, sincronizar también
        # VoiceManager para que config, captura y onboarding no diverjan.
        current_index = getattr(self._audio_manager, "input_device", None)
        voice_config = getattr(self._voice_manager, "config", None)
        configured_stable_id = getattr(voice_config, "input_device_id", None)
        needs_sync = (
            current_index != device_index
            or (stable_id is not None and configured_stable_id != stable_id)
        )
        if needs_sync:
            updater = getattr(self._voice_manager, "update_config", None)
            if callable(updater) and stable_id:
                update_future = asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: updater(
                        input_device=device_index,
                        input_device_id=stable_id,
                        input_device_mode="manual",
                    ),
                )
                await self._await_operation(
                    update_future,
                    timeout=8.0,
                    label="actualización de micrófono",
                )
            else:
                set_future = asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: self._audio_manager.set_devices(input_device=device_index),
                )
                await self._await_operation(
                    set_future,
                    timeout=5.0,
                    label="selección de micrófono",
                )

            # VoiceManager está deliberadamente pausado durante el onboarding;
            # update_config() por sí solo no reinicia un stream en estado DISABLED.
            # Reabrir aquí el stream neutro con el dispositivo recién elegido.
            await self._restart_onboarding_capture_stream()
        
        self._state_manager.set_devices(
            input_device=str(device_index),
            output_device=str(self._audio_manager.output_device or 0),
        )
        
        selection_message = (
            f"He seleccionado el micrófono: {selected_device.name}, señor. "
            "Ahora lo probaré para comprobar que funciona correctamente."
        )
        self._show_instruction(selection_message)
        await self._speak(selection_message)
        self._update_progress(60, "Prueba de micrófono")
        
        # Probar captura real
        test_message = (
            "Por favor, hable durante 3 segundos para probar el micrófono. "
            "Puede decir cualquier cosa, por ejemplo: «Hola JARVIS, esto es una prueba»."
        )
        self._show_instruction(test_message)
        await self._speak(test_message)
        
        self._show_instruction("🎙️ ESCUCHANDO: hable durante 3 segundos para probar el micrófono.")
        test_audio = await self._capture_audio_sample(duration=6.0, sample_rate=16000, speech_aware=True)
        self._show_instruction("Procesando nivel y calidad de la captura del micrófono...")

        if test_audio is None:
            self._show_error("No pude probar el micrófono. Por favor, verifica que esté conectado.")
            self._state_manager.mark_step_failed(OnboardingStep.MICROPHONE_SETUP)
            return
        
        # Analizar calidad del audio de prueba
        rms = np.sqrt(np.mean(test_audio ** 2))
        peak = np.max(np.abs(test_audio))
        
        quality_assessment = {
            "rms": float(rms),
            "peak": float(peak),
            "duration": len(test_audio) / 16000,
            "device_name": selected_device.name,
            "device_index": device_index,
            "device_stable_id": stable_id,
            "hostapi_name": getattr(selected_device, "hostapi_name", ""),
            "sample_rate": 16000,
            "captured_at": time.time(),
        }
        
        self._state_manager.set_test_result("microphone_test", quality_assessment)
        
        if rms < 0.005:
            result_message = (
                "El micrófono está funcionando pero el volumen es muy bajo. "
                "Le recomiendo aumentar el volumen del micrófono en la configuración del sistema "
                "o acercarse un poco más al micrófono."
            )
        else:
            result_message = (
                f"¡Perfecto! El micrófono está funcionando correctamente. "
                f"Nivel de señal: {rms:.3f} RMS. "
                "Puedo escucharle con claridad, señor."
            )
        
        self._show_instruction(result_message)
        await self._speak(result_message)
        
        self._state_manager.mark_step_completed(OnboardingStep.MICROPHONE_SETUP)
    
    async def _run_environmental_calibration_step(self) -> None:
        """Paso 5: Calibración ambiental con análisis real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
        calibration_phrase = get_phrase_by_index("onboarding", 9) or "Necesito medir el ruido de su entorno, señor."
        quiet_phrase = get_phrase_by_index("onboarding", 8) or "Por favor, permanezca en silencio un momento."
        cal_message = (
            "Excelente, señor. Voy a calibrar su entorno de audio para distinguir "
            "su voz del ruido ambiental, la música y otras voces.\n\n"
            f"{calibration_phrase} {quiet_phrase} "
            "Mantenga el silencio durante 5 segundos para obtener una medición fiable."
        )
        self._show_instruction(cal_message)
        self._update_progress(70, "Calibración ambiental")
        
        # Hacer que JARVIS hable
        await self._speak(cal_message)
        
        if self._audio_manager is None:
            self._show_error("Audio manager not available for calibration")
            self._state_manager.mark_step_failed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
            return
        
        # Capturar audio ambiental (silencio)
        self._show_instruction("🎙️ ESCUCHANDO: permanezca en silencio durante 5 segundos para medir el ruido ambiental.")
        ambient_audio = await self._capture_audio_sample(
            duration=5.0,
            sample_rate=16000,
            allow_silence=True,
        )
        self._show_instruction("Procesando la medición de ruido ambiental...")

        if ambient_audio is None:
            self._show_error("No pude capturar el audio ambiental")
            self._state_manager.mark_step_failed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
            return
        
        # Analizar ruido ambiental
        ambient_rms = np.sqrt(np.mean(ambient_audio ** 2))
        ambient_peak = np.max(np.abs(ambient_audio))
        
        # Determinar nivel de ruido
        if ambient_rms < 0.001:
            noise_level = "very_low"
        elif ambient_rms < 0.01:
            noise_level = "low"
        elif ambient_rms < 0.05:
            noise_level = "medium"
        else:
            noise_level = "high"
        
        # Capturar audio con voz (usuario hablando)
        confirmation_phrase = get_phrase_by_index("confirmations", 1) or "Perfecto, señor."
        voice_message = (
            f"{confirmation_phrase} Ahora, por favor, hable normalmente durante 5 segundos. "
            "Puede decir cualquier frase, por ejemplo: «Hola JARVIS, esta es una prueba de calibración»."
        )
        self._show_instruction(voice_message)
        await self._speak(voice_message)
        
        self._show_instruction("🎙️ ESCUCHANDO: hable normalmente durante 5 segundos para medir su señal de voz.")
        voice_audio = await self._capture_audio_sample(duration=8.0, sample_rate=16000, speech_aware=True)
        self._show_instruction("Procesando la señal de voz y calculando la relación señal/ruido...")

        if voice_audio is None:
            self._show_error("No pude capturar tu voz para la calibración")
            self._state_manager.mark_step_failed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
            return
        
        # Analizar audio de voz
        voice_rms = np.sqrt(np.mean(voice_audio ** 2))
        voice_peak = np.max(np.abs(voice_audio))
        
        # Calcular relación señal/ruido
        snr = voice_rms / (ambient_rms + 1e-8)
        
        # Determinar calidad de captura
        if snr > 10:
            capture_quality = "excellent"
        elif snr > 5:
            capture_quality = "good"
        elif snr > 2:
            capture_quality = "fair"
        else:
            capture_quality = "poor"
        
        # Generar recomendaciones basadas en el análisis
        recommendations = []
        if noise_level == "high":
            recommendations.append("Considera usar auriculares en entornos ruidosos")
            recommendations.append("El sistema puede tener dificultades para distinguir tu voz")
        if capture_quality == "poor":
            recommendations.append("Aumenta el volumen del micrófono o acércate más")
        if ambient_rms > 0.05:
            recommendations.append("El entorno es ruidoso; se recomienda un lugar más silencioso")
        
        calibration_results = {
            "ambient_noise": {
                "rms": float(ambient_rms),
                "peak": float(ambient_peak),
                "level": noise_level,
            },
            "voice_capture": {
                "rms": float(voice_rms),
                "peak": float(voice_peak),
                "quality": capture_quality,
            },
            "signal_to_noise_ratio": float(snr),
            "recommended_vad_threshold": 0.5 if snr > 5 else 0.7,
            "aec_enabled": True,
            "recommendations": recommendations,
        }
        
        self._state_manager.set_test_result("environmental_calibration", calibration_results)
        
        # Mostrar resultados
        result_message = (
            f"Calibración completada.\n\n"
            f"Nivel de ruido ambiental: {noise_level}\n"
            f"Calidad de captura: {capture_quality}\n"
            f"Relación señal/ruido: {snr:.1f}\n\n"
            + ("Recomendaciones:\n" + "\n".join(f"- {r}" for r in recommendations) if recommendations else "Sin recomendaciones especiales.")
        )
        self._show_instruction(result_message)
        await self._speak("La calibración ambiental ha finalizado, señor. Su entorno de audio está configurado.")
        
        self._state_manager.mark_step_completed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
    
    async def _run_wake_word_setup_step(self) -> None:
        """Paso 6: Configuración de wake word con pruebas reales y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.WAKE_WORD_SETUP)
        wake_phrase = get_phrase_by_index("onboarding", 10) or "Por favor, pronuncie la palabra de activación."
        repeat_phrase = get_phrase_by_index("onboarding", 11) or "Diga 'JARVIS' cuando esté listo, señor."
        wake_message = (
            f"{wake_phrase} La palabra de activación será «JARVIS». "
            "Le pediré que la pronuncie varias veces para comprobar el reconocimiento.\n\n"
            f"{repeat_phrase} Le guiaré en cada intento."
        )
        self._show_instruction(wake_message)
        self._update_progress(80, "Configuración de wake word")
        
        # Hacer que JARVIS hable
        await self._speak(wake_message)
        
        if self._audio_manager is None:
            self._show_error("Audio manager not available for wake word testing")
            self._state_manager.mark_step_failed(OnboardingStep.WAKE_WORD_SETUP)
            return
        
        # La prueba debe usar el mismo detector y STT que el runtime.
        detector = getattr(self._voice_manager, "_wake", None)
        wake_mode = getattr(getattr(self._voice_manager, "config", None), "wake_mode", None)
        if (
            self._stt_engine is None
            or detector is None
            or not callable(getattr(detector, "check", None))
            or wake_mode != "whisper"
        ):
            self._show_error(
                "No puedo validar la wake word: el detector Whisper o el STT real no están disponibles."
            )
            self._state_manager.set_test_result(
                "wake_word_setup",
                {"status": "UNAVAILABLE", "tests_passed": False, "detection_rate": 0.0},
            )
            self._state_manager.mark_step_failed(OnboardingStep.WAKE_WORD_SETUP)
            return

        wake_word_phrases = [
            "JARVIS",
            "Hola JARVIS",
            "JARVIS, necesito ayuda",
            "Oye JARVIS",
        ]
        attempts: list[dict[str, Any]] = []
        successful_detections = 0

        for i, phrase in enumerate(wake_word_phrases):
            instruction = (
                f"Prueba {i + 1} de {len(wake_word_phrases)}: di claramente:\n"
                f"«{phrase}»"
            )
            self._show_instruction(instruction)
            self._update_progress(
                80 + (i / (len(wake_word_phrases) + 1)) * 10,
                f"Wake word {i + 1}/{len(wake_word_phrases)}",
            )
            # No pronunciar la wake word antes de grabar: el propio TTS
            # podría filtrarse al micrófono y producir un falso positivo.
            await self._speak("Cuando esté listo, diga la frase que aparece en pantalla, señor.")
            await asyncio.sleep(0.6)  # Dejar extinguir la cola acústica del TTS.
            self._show_instruction(f"🎙️ ESCUCHANDO: diga «{phrase}» ahora.")
            audio = await self._capture_audio_sample(duration=8.0, sample_rate=16000, speech_aware=True)
            self._show_instruction(f"Procesando detección {i + 1}/{len(wake_word_phrases)}...")
            transcript = await self._transcribe_audio(audio, sample_rate=16000) if audio is not None else ""
            detected = bool(transcript and detector.check(transcript))
            successful_detections += int(detected)
            attempts.append({
                "expected": True,
                "phrase": phrase,
                "transcript": transcript,
                "detected": detected,
            })
            self._show_instruction(
                f"{'✓' if detected else '✗'} {i + 1}/{len(wake_word_phrases)} — "
                f"{transcript or 'No se obtuvo transcripción'}"
            )

        # Control negativo: comprobar que una frase normal no active JARVIS.
        negative_phrase = "Hoy tengo una reunión y necesito organizar mi agenda."
        self._show_instruction(
            "Control de falsos positivos: di esta frase sin mencionar JARVIS: "
            f"«{negative_phrase}»"
        )
        await self._speak("Ahora diga una frase normal sin mencionar la palabra de activación, señor.")
        await asyncio.sleep(0.6)
        self._show_instruction("🎙️ ESCUCHANDO: diga una frase normal sin mencionar JARVIS.")
        negative_audio = await self._capture_audio_sample(duration=8.0, sample_rate=16000, speech_aware=True)
        self._show_instruction("Procesando control de falsos positivos...")
        negative_transcript = (
            await self._transcribe_audio(negative_audio, sample_rate=16000)
            if negative_audio is not None else ""
        )
        false_positive = bool(
            negative_transcript and detector.check(negative_transcript)
        )
        attempts.append({
            "expected": False,
            "phrase": negative_phrase,
            "transcript": negative_transcript,
            "detected": false_positive,
        })

        total_attempts = len(wake_word_phrases)
        detection_rate = successful_detections / total_attempts if total_attempts else 0.0
        tests_passed = (
            all(a["transcript"] for a in attempts)
            and detection_rate >= 0.75
            and not false_positive
        )
        wake_word_results = {
            "status": "PASS" if tests_passed else "FAIL",
            "detection_rate": detection_rate,
            "successful_detections": successful_detections,
            "total_attempts": total_attempts,
            "false_positive": false_positive,
            "false_positive_transcript": negative_transcript,
            "attempts": attempts,
            "tests_passed": tests_passed,
        }
        self._state_manager.set_test_result("wake_word_setup", wake_word_results)

        if tests_passed:
            success_message = (
                f"¡Excelente, señor! La detección de «JARVIS» funciona correctamente. "
                f"Tasa de detección: {detection_rate:.1%} ({successful_detections}/{total_attempts}).\n\n"
                "Ahora puede activarme diciendo «JARVIS» en cualquier momento."
            )
            self._show_instruction(success_message)
            await self._speak("La detección de JARVIS funciona correctamente, señor. Ya puede activarme diciendo «JARVIS».")
            self._state_manager.mark_step_completed(OnboardingStep.WAKE_WORD_SETUP)
        else:
            fail_message = (
                f"La detección de «JARVIS» es baja ({detection_rate:.1%}), señor. "
                "Considere ajustar el micrófono o hablar con mayor claridad. "
                "Puede intentarlo de nuevo más tarde."
            )
            self._show_instruction(fail_message)
            await self._speak("La detección de JARVIS necesita mejorar, señor. Puede repetir la prueba más tarde.")
            self._state_manager.mark_step_failed(OnboardingStep.WAKE_WORD_SETUP)
    
    async def _run_resistance_tests_step(self) -> None:
        """Paso 7: Pruebas de resistencia con verificación real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.RESISTANCE_TESTS)
        resistance_phrase = get_phrase_by_index("onboarding", 12) or "Ahora voy a realizar algunas pruebas, señor."
        resistance_message = (
            f"{resistance_phrase} Comprobaré que puedo distinguir su voz de otras fuentes "
            "de audio.\n\n"
            "Estas pruebas permiten verificar que solo su perfil autorizado active el sistema "
            "y que no confunda su voz con otras personas o sonidos del entorno."
        )
        self._show_instruction(resistance_message)
        self._update_progress(90, "Pruebas de resistencia")
        
        # Hacer que JARVIS hable
        await self._speak(resistance_message)
        
        if self._speaker_verifier is None or self._audio_manager is None:
            self._show_error("Speaker verification or audio manager not available")
            self._state_manager.mark_step_failed(OnboardingStep.RESISTANCE_TESTS)
            return
        
        # Obtener el hablante primario registrado
        primary_speaker_id = self._state_manager.state.primary_speaker_id
        if not primary_speaker_id:
            self._show_error("No primary speaker registered")
            self._state_manager.mark_step_failed(OnboardingStep.RESISTANCE_TESTS)
            return
        
        resistance_results: dict[str, dict[str, Any]] = {}

        async def _verify_primary(audio: np.ndarray, test_name: str) -> dict[str, Any]:
            self._show_instruction(f"Procesando verificación biométrica: {test_name}...")
            loop = asyncio.get_running_loop()
            def _verify_speaker():
                with self._speaker_execution_lock:
                    if self._cancel_event.is_set():
                        raise OnboardingCancelled("onboarding_cancelled")
                    return self._speaker_verifier.verify_speaker(
                        audio,
                        sample_rate=16000,
                    )

            if self._active_speaker_future is not None:
                if not self._active_speaker_future.done():
                    raise TimeoutError(
                        "La verificación biométrica anterior sigue ejecutándose; espera antes de repetir."
                    )
                self._active_speaker_future = None
            verification = loop.run_in_executor(None, _verify_speaker)
            self._active_speaker_future = verification
            result = await self._await_operation(
                verification,
                timeout=45.0,
                label=f"verificación biométrica ({test_name})",
            )
            self._active_speaker_future = None
            self._check_cancelled()
            matched_id = getattr(result, "speaker_id", None) or getattr(result, "best_match_id", None)
            verified = bool(result.is_verified)
            if matched_id is not None:
                verified = verified and matched_id == primary_speaker_id
            return {
                "is_verified": verified,
                "confidence": float(result.confidence),
                "speaker_id": matched_id,
                "captured": True,
            }

        async def _capture_and_verify(
            test_key: str,
            instruction: str,
            *,
            delay_before_capture: float = 0.0,
        ) -> None:
            self._show_instruction(instruction)
            await self._speak(instruction)
            if delay_before_capture:
                await asyncio.sleep(delay_before_capture)

            self._show_instruction(f"🎙️ ESCUCHANDO: {instruction}")
            audio = await self._capture_audio_sample(
                duration=8.0,
                sample_rate=16000,
                speech_aware=True,
            )
            if audio is None:
                resistance_results[test_key] = {
                    "is_verified": False,
                    "confidence": 0.0,
                    "speaker_id": None,
                    "captured": False,
                    "error": self._current_error or "No se pudo capturar audio",
                }
                self._show_error(
                    f"No se pudo capturar la muestra de la prueba «{test_key}». "
                    "No la contaré como una verificación válida."
                )
                return

            resistance_results[test_key] = await _verify_primary(audio, test_key)
            self._show_instruction(
                f"{'✓' if resistance_results[test_key]['is_verified'] else '✗'} "
                f"Prueba «{test_key}» procesada. "
                f"Confianza: {resistance_results[test_key]['confidence']:.2f}"
            )

        # Prueba 1: el usuario habla sin audio externo.
        await _capture_and_verify(
            "user_only",
            "Prueba 1 de 4: hable normalmente durante 3 segundos, sin música ni videos.",
        )

        # Prueba 2: voz del usuario con ruido real de fondo.
        await _capture_and_verify(
            "user_with_noise",
            "Prueba 2 de 4: reproduzca un podcast o video a volumen bajo y hable "
            "normalmente encima durante 3 segundos.",
            delay_before_capture=1.5,
        )

        # Prueba 3: voz externa real. El usuario permanece en silencio.
        await _capture_and_verify(
            "different_voice",
            "Prueba 3 de 4: deje reproduciendo una voz de TV o podcast y no hable "
            "durante 3 segundos. Necesito comprobar que no le confundo con otra persona.",
            delay_before_capture=1.5,
        )

        # Prueba 4: capturar el eco acústico mientras JARVIS reproduce TTS.
        test4_instruction = (
            "Prueba 4 de 4: comprobaré mi propio audio. No hable mientras escucha "
            "la siguiente frase de JARVIS, señor."
        )
        self._show_instruction(test4_instruction)
        speak_task = asyncio.create_task(
            self._speak("Prueba de eco acústico. Estoy reproduciendo mi voz ahora, señor.")
        )
        try:
            # Esperar reproducción real, no un retardo fijo que puede vencer
            # antes del primer chunk de Fish Audio.
            is_playing = getattr(self._audio_manager, "is_playing", None)
            playback_started = False
            playback_deadline = time.monotonic() + 5.0
            while time.monotonic() < playback_deadline:
                self._check_cancelled()
                if callable(is_playing) and is_playing():
                    playback_started = True
                    break
                if speak_task.done():
                    break
                await asyncio.sleep(0.05)

            if not playback_started:
                await speak_task
                resistance_results["jarvis_speaking"] = {
                    "is_verified": False,
                    "confidence": 0.0,
                    "speaker_id": None,
                    "captured": False,
                    "error": "No se confirmó reproducción activa para probar el eco",
                }
            else:
                self._show_instruction(
                    "🎙️ ESCUCHANDO: capturando el audio de JARVIS mientras se reproduce."
                )
                audio = await self._capture_audio_sample(
                    duration=3.5,
                    sample_rate=16000,
                    allow_silence=True,
                )
                if audio is None:
                    resistance_results["jarvis_speaking"] = {
                        "is_verified": False,
                        "confidence": 0.0,
                        "speaker_id": None,
                        "captured": False,
                        "error": self._current_error or "No se pudo capturar audio",
                    }
                else:
                    resistance_results["jarvis_speaking"] = await _verify_primary(
                        audio,
                        "jarvis_speaking",
                    )
        finally:
            if not speak_task.done():
                await speak_task

        # Evaluar resultados: una captura ausente nunca cuenta como prueba negativa válida.
        total_tests = 4
        tests_passed, passed_count, success_rate = _evaluate_resistance_results(
            resistance_results
        )
        
        self._state_manager.set_test_result("resistance_tests", resistance_results)
        
        if tests_passed:
            success_message = (
                f"¡Excelente! Las pruebas de resistencia se completaron exitosamente. "
                f"Tasa de éxito: {success_rate:.1%} ({passed_count}/{total_tests}).\n\n"
                "Puedo distinguir su voz de otras fuentes de audio con precisión."
            )
            self._show_instruction(success_message)
            await self._speak("Las pruebas de resistencia se completaron correctamente, señor. Puedo distinguir su voz con precisión.")
            self._state_manager.mark_step_completed(OnboardingStep.RESISTANCE_TESTS)
        else:
            fail_message = (
                f"Algunas pruebas de resistencia fallaron. "
                f"Tasa de éxito: {success_rate:.1%} ({passed_count}/{total_tests}). "
                "El sistema puede tener dificultades para distinguir voces. "
                "Puede intentarlo de nuevo más tarde."
            )
            self._show_instruction(fail_message)
            await self._speak("Algunas pruebas de resistencia no se aprobaron, señor. El sistema puede tener dificultades para distinguir voces.")
            self._state_manager.mark_step_failed(OnboardingStep.RESISTANCE_TESTS)
    
    async def _run_diagnostics_step(self) -> None:
        """Paso 8: Diagnóstico final con resultados reales y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.DIAGNOSTICS)
        diagnostic_intro = get_phrase_by_index("onboarding", 13) or "Por favor, espere un momento mientras verifico."
        diag_message = (
            f"{diagnostic_intro} Voy a generar un diagnóstico completo de su configuración de voz. "
            "Le comunicaré los resultados después de revisar las comprobaciones."
        )
        self._show_instruction(diag_message)
        self._update_progress(95, "Diagnóstico")
        
        # Hacer que JARVIS hable
        await self._speak(diag_message)
        
        # Obtener resultados de las pruebas
        test_results = self._state_manager.state.test_results
        
        # Analizar resultados de speaker verification
        speaker_verification_status = "NOT_TESTED"
        speaker_confidence = 0.0
        registered_speakers = len(self._state_manager.state.registered_speakers)
        
        if "resistance_tests" in test_results:
            resistance = test_results["resistance_tests"]
            if resistance:
                # Calcular confianza promedio de las pruebas exitosas
                # La confianza primaria se calcula solo con las dos pruebas
                # donde se espera reconocer al usuario; una voz externa o el
                # eco no deben inflar la puntuación biométrica.
                expected_primary = ("user_only", "user_with_noise")
                if any(name in resistance for name in expected_primary):
                    confidences = [
                        resistance[name].get("confidence", 0)
                        for name in expected_primary
                        if name in resistance
                        and resistance[name].get("captured", False)
                        and resistance[name].get("is_verified", False)
                    ]
                else:
                    # Compatibilidad con estados antiguos guardados antes de
                    # que las pruebas tuvieran nombres y flag captured.
                    confidences = [
                        result.get("confidence", 0)
                        for result in resistance.values()
                        if isinstance(result, dict) and result.get("is_verified", False)
                    ]
                if confidences:
                    speaker_confidence = sum(confidences) / len(confidences)
                    if speaker_confidence > 0.7:
                        speaker_verification_status = "PASS"
                    elif speaker_confidence > 0.4:
                        speaker_verification_status = "WARNING"
                    else:
                        speaker_verification_status = "FAIL"
                else:
                    speaker_verification_status = "FAIL"
            else:
                speaker_verification_status = "NOT_TESTED"
        elif self._speaker_verifier is None:
            speaker_verification_status = "UNAVAILABLE"
        
        # Analizar resultados de micrófono
        microphone_status = "NOT_TESTED"
        microphone_quality = "unknown"
        device_name = "unknown"
        
        if "microphone_test" in test_results:
            mic_test = test_results["microphone_test"]
            if mic_test:
                device_name = mic_test.get("device_name", "unknown")
                rms = mic_test.get("rms", 0)
                if rms > 0.01:
                    microphone_status = "PASS"
                    microphone_quality = "good" if rms > 0.05 else "fair"
                elif rms > 0.005:
                    microphone_status = "WARNING"
                    microphone_quality = "fair"
                else:
                    microphone_status = "FAIL"
                    microphone_quality = "poor"
            else:
                microphone_status = "NOT_TESTED"
        elif self._audio_manager is None:
            microphone_status = "UNAVAILABLE"
        
        # Analizar resultados de wake word
        wake_word_status = "NOT_TESTED"
        wake_word_detection_rate = 0.0
        
        if "wake_word_setup" in test_results:
            wake_word = test_results["wake_word_setup"]
            if wake_word:
                wake_word_detection_rate = wake_word.get("detection_rate", 0)
                if wake_word.get("status") == "UNAVAILABLE":
                    wake_word_status = "UNAVAILABLE"
                elif wake_word.get("tests_passed") is True:
                    wake_word_status = "PASS"
                elif wake_word:
                    wake_word_status = "FAIL"
                else:
                    wake_word_status = "NOT_TESTED"
            else:
                wake_word_status = "NOT_TESTED"
        elif self._audio_manager is None:
            wake_word_status = "UNAVAILABLE"
        
        # Analizar resultados de calibración ambiental
        environmental_status = "NOT_TESTED"
        noise_level = "unknown"
        capture_quality = "unknown"
        
        if "environmental_calibration" in test_results:
            env_cal = test_results["environmental_calibration"]
            if env_cal:
                noise_level = env_cal.get("ambient_noise", {}).get("level", "unknown")
                capture_quality = env_cal.get("voice_capture", {}).get("quality", "unknown")
                snr = env_cal.get("signal_to_noise_ratio", 0)
                if snr > 5:
                    environmental_status = "PASS"
                elif snr > 2:
                    environmental_status = "WARNING"
                else:
                    environmental_status = "FAIL"
            else:
                environmental_status = "NOT_TESTED"
        elif self._audio_manager is None:
            environmental_status = "UNAVAILABLE"
        
        # Calcular score general basado en estados
        scores = []
        status_scores = {
            "PASS": 1.0,
            "WARNING": 0.5,
            "FAIL": 0.0,
            "NOT_TESTED": 0.0,
            "UNAVAILABLE": 0.0,
        }
        
        # Pesos para cada componente
        weights = {
            "speaker_verification": 0.3,
            "microphone": 0.25,
            "wake_word": 0.25,
            "environmental": 0.2,
        }
        
        for component, weight in weights.items():
            status = locals().get(f"{component}_status", "NOT_TESTED")
            score = status_scores.get(status, 0.0) * weight
            scores.append(score)
        
        overall_score = sum(scores) if scores else 0.0
        
        # Generar recomendaciones basadas en los resultados
        recommendations = []
        
        if speaker_verification_status == "FAIL":
            recommendations.append("La verificación de voz falló. Considera repetir el entrenamiento biométrico.")
        elif speaker_verification_status == "WARNING":
            recommendations.append("La verificación de voz es inconsistente. Considera mejorar la calidad del audio.")
        elif speaker_verification_status == "UNAVAILABLE":
            recommendations.append("La verificación de voz no está disponible. Verifica que el módulo esté instalado.")
        elif speaker_verification_status == "NOT_TESTED":
            recommendations.append("La verificación de voz no se probó. Considera ejecutar el entrenamiento biométrico.")
        
        if microphone_status == "FAIL":
            recommendations.append("El micrófono tiene problemas graves. Verifica la conexión y el volumen.")
        elif microphone_status == "WARNING":
            recommendations.append("El micrófono tiene calidad limitada. Considera ajustar el volumen o la distancia.")
        elif microphone_status == "UNAVAILABLE":
            recommendations.append("El micrófono no está disponible. Verifica que esté conectado.")
        elif microphone_status == "NOT_TESTED":
            recommendations.append("El micrófono no se probó. Considera ejecutar la configuración de micrófono.")
        
        if wake_word_status == "FAIL":
            recommendations.append("La detección de 'JARVIS' es muy baja. Habla más claramente o ajusta el micrófono.")
        elif wake_word_status == "WARNING":
            recommendations.append("La detección de 'JARVIS' es inconsistente. Practica pronunciarla claramente.")
        elif wake_word_status == "UNAVAILABLE":
            recommendations.append("La detección de wake word no está disponible. Verifica el sistema de audio.")
        elif wake_word_status == "NOT_TESTED":
            recommendations.append("La detección de wake word no se probó. Considera ejecutar la configuración de wake word.")
        
        if environmental_status == "FAIL":
            recommendations.append("El entorno es muy ruidoso. Considera usar auriculares o un lugar más silencioso.")
        elif environmental_status == "WARNING":
            recommendations.append("El entorno tiene ruido moderado. El sistema puede funcionar mejor en un lugar más silencioso.")
        elif environmental_status == "UNAVAILABLE":
            recommendations.append("La calibración ambiental no está disponible. Verifica el sistema de audio.")
        elif environmental_status == "NOT_TESTED":
            recommendations.append("La calibración ambiental no se probó. Considera ejecutar la calibración.")
        
        if noise_level == "high":
            recommendations.append("El ruido ambiental es alto. El sistema puede tener dificultades para distinguir tu voz.")
        
        if not recommendations:
            recommendations.append("Tu configuración está optimizada para uso en interiores")
            recommendations.append("El sistema está listo para uso diario")
        
        # Generar diagnósticos con estados detallados
        diagnostics = {
            "speaker_verification": {
                "status": speaker_verification_status,
                "confidence": speaker_confidence,
                "registered_speakers": registered_speakers,
            },
            "microphone": {
                "status": microphone_status,
                "device": device_name,
                "quality": microphone_quality,
            },
            "wake_word": {
                "status": wake_word_status,
                "detection_rate": wake_word_detection_rate,
            },
            "environmental": {
                "status": environmental_status,
                "noise_level": noise_level,
                "capture_quality": capture_quality,
            },
            "overall_score": overall_score,
            "recommendations": recommendations,
        }
        
        self._state_manager.set_diagnostics(diagnostics)
        
        # Mostrar resumen con estados detallados
        status_display = {
            "PASS": "✓ PASS",
            "WARNING": "⚠ WARNING",
            "FAIL": "✗ FAIL",
            "NOT_TESTED": "○ NOT_TESTED",
            "UNAVAILABLE": "⊘ UNAVAILABLE",
        }
        
        self._show_instruction(
            f"Diagnóstico completado.\n\n"
            f"Verificación de voz: {status_display.get(speaker_verification_status, speaker_verification_status)} ({speaker_confidence:.2f})\n"
            f"Micrófono: {status_display.get(microphone_status, microphone_status)} ({microphone_quality})\n"
            f"Wake word: {status_display.get(wake_word_status, wake_word_status)} ({wake_word_detection_rate:.1%})\n"
            f"Entorno: {status_display.get(environmental_status, environmental_status)} ({noise_level})\n\n"
            f"Score general: {overall_score:.2f}\n\n"
            f"Recomendaciones:\n" + "\n".join(f"- {r}" for r in recommendations)
        )
        
        diagnostic_statuses = (
            speaker_verification_status,
            microphone_status,
            wake_word_status,
            environmental_status,
        )
        if all(status == "PASS" for status in diagnostic_statuses):
            diagnostic_phrase = get_phrase_by_index("diagnostics", 3) or "El diagnóstico es satisfactorio, señor."
            await self._speak(
                f"{diagnostic_phrase} Todas las comprobaciones de voz, micrófono, "
                "activación y entorno han sido aprobadas."
            )
        else:
            await self._speak(
                "El diagnóstico está completo, señor. Hay aspectos que requieren "
                "atención; he dejado los resultados y recomendaciones en pantalla."
            )

        self._state_manager.mark_step_completed(OnboardingStep.DIAGNOSTICS)
    
    async def _run_completion_step(self) -> None:
        """Paso 9: Finalización con resumen completo y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.COMPLETION)
        
        # Obtener diagnósticos finales
        diagnostics = self._state_manager.state.diagnostics
        overall_score = diagnostics.get("overall_score", 0.0)
        
        # Determinar si el onboarding fue exitoso
        completed_steps = len(self._state_manager.state.completed_steps)
        total_steps = len(OnboardingStep)
        success_rate = completed_steps / total_steps
        
        if success_rate >= 0.8 and overall_score >= 0.6:
            completion_message = (
                "¡Felicitaciones! He completado tu configuración de voz.\n\n"
                "JARVIS está listo para ayudarte. Puedes decir 'JARVIS' para activarme en cualquier momento.\n\n"
                f"Puntuación general: {overall_score:.2f}\n"
                f"Pasos completados: {completed_steps}/{total_steps}\n\n"
                "Tu perfil de voz está guardado y protegido. "
                "Puedes actualizarlo en cualquier momento desde los ajustes.\n\n"
                "Es un placer trabajar contigo. Estoy aquí para ayudarte cuando me necesites."
            )
            completion_phrase = get_phrase_by_index("actions", 13) or "Terminé la tarea, señor."
            speak_message = (
                f"{completion_phrase} ¡Felicitaciones! He completado su configuración de voz. "
                "Yarbis está listo para asistirle. "
                "Puede decir «JARVIS» para activarme en cualquier momento. "
                "Es un placer trabajar con usted, señor."
            )
        else:
            completion_message = (
                "He completado la configuración de voz, pero algunos aspectos pueden necesitar atención.\n\n"
                "Yarbis está disponible, pero le recomiendo revisar los diagnósticos y repetir las pruebas que no se aprobaron.\n\n"
                f"Puntuación general: {overall_score:.2f}\n"
                f"Pasos completados: {completed_steps}/{total_steps}\n\n"
                "Puede consultar los diagnósticos en los ajustes para obtener más detalles.\n\n"
                "Estoy a su disposición cuando me necesite, señor."
            )
            speak_message = (
                "He completado la configuración de voz, pero algunos aspectos pueden necesitar atención, señor. "
                "Yarbis está disponible, pero le recomiendo revisar los diagnósticos."
            )
        
        self._show_instruction(completion_message)
        self._update_progress(100, "Completado")
        
        # Hacer que JARVIS hable el mensaje final
        await self._speak(speak_message)
        
        # Limpiar el historial de conversación del onboarding para evitar
        # que el contexto del onboarding contamine las conversaciones normales
        try:
            if hasattr(self, '_conversation_manager') and self._conversation_manager:
                user_id = self._state_manager.state.user_id or "default"
                self._conversation_manager.clear_conversation_history(user_id)
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: Failed to clear conversation history: {exc}")
        
        # No reactivar aquí el worker de voz: el orquestador marca el
        # onboarding como COMPLETED después de que este paso retorna.
        # La restauración del runtime ocurre en el finally del ciclo y así
        # la verificación biométrica se configura obligatoria desde el
        # primer instante de la nueva sesión, sin una ventana permisiva.
        
        if success_rate >= 0.8 and overall_score >= 0.6:
            self._state_manager.mark_step_completed(OnboardingStep.COMPLETION)
        else:
            self._state_manager.mark_step_failed(OnboardingStep.COMPLETION)

    async def _restore_voice_state(self) -> None:
        """Compatibilidad: toda restauración pasa por el gate de onboarding."""
        await self._restore_voice_runtime()

    async def run_single_step(self, step: OnboardingStep) -> OnboardingResult:
        """Ejecuta un solo paso del onboarding."""
        if self._is_running:
            return OnboardingResult(
                success=False,
                message="Onboarding already in progress",
                error="already_running",
            )
        
        self._is_running = True
        self._cancel_event.clear()
        self._async_cancel_event.clear()
        self._current_error = None
        self._state_manager.begin_step(step)
        
        try:
            await self._suspend_voice_runtime()
            if step == OnboardingStep.WELCOME:
                await self._run_welcome_step()
            elif step == OnboardingStep.IDENTITY:
                await self._run_identity_step()
            elif step == OnboardingStep.BIOMETRIC_TRAINING:
                await self._run_biometric_training_step()
            elif step == OnboardingStep.MICROPHONE_SETUP:
                await self._run_microphone_setup_step()
            elif step == OnboardingStep.ENVIRONMENTAL_CALIBRATION:
                await self._run_environmental_calibration_step()
            elif step == OnboardingStep.WAKE_WORD_SETUP:
                await self._run_wake_word_setup_step()
            elif step == OnboardingStep.RESISTANCE_TESTS:
                await self._run_resistance_tests_step()
            elif step == OnboardingStep.DIAGNOSTICS:
                await self._run_diagnostics_step()
            elif step == OnboardingStep.COMPLETION:
                await self._run_completion_step()
            else:
                return OnboardingResult(
                    success=False,
                    message=f"Unknown step: {step}",
                    error="unknown_step",
                )

            self._check_cancelled()
            state = self._state_manager.state
            if step in state.failed_steps or step not in state.completed_steps:
                self._state_manager.fail_onboarding()
                return OnboardingResult(
                    success=False,
                    message=f"El paso {step.value} no superó la validación",
                    error=f"step_not_passed:{step.value}",
                    data={"state": state.to_dict()},
                )
            if step == OnboardingStep.COMPLETION:
                self._state_manager.complete_onboarding()
            return OnboardingResult(
                success=True,
                message=f"Step {step.value} completed",
                data={"state": self._state_manager.state.to_dict()},
            )
        
        except OnboardingCancelled:
            self._state_manager.pause_onboarding()
            return OnboardingResult(
                success=False,
                message=f"Step {step.value} cancelled",
                error="cancelled",
                data={"state": self._state_manager.state.to_dict()},
            )
        except Exception as exc:
            self._state_manager.mark_step_failed(step)
            self._state_manager.fail_onboarding()
            self._show_error(f"El paso {step.value} falló: {exc}")
            return OnboardingResult(
                success=False,
                message=f"Step {step.value} failed",
                error=str(exc),
                data={"state": self._state_manager.state.to_dict()},
            )
        
        finally:
            self._is_running = False
            # Cada paso manual es una operación completa: devolver siempre
            # el micrófono/worker al uso normal. El siguiente paso volverá a
            # suspenderlos antes de capturar para evitar dos consumidores.
            await self._restore_voice_runtime()
    
    def get_status(self) -> dict[str, Any]:
        """Obtiene el estado actual del onboarding."""
        state = self._state_manager.state
        return {
            "status": state.status.value,
            "current_step": state.current_step.value,
            "progress_percent": state.progress_percent,
            "current_step_progress": state.current_step_progress,
            "completed_steps": [s.value for s in state.completed_steps],
            "failed_steps": [s.value for s in state.failed_steps],
            "user_name": state.user_name,
            "instruction": self._current_instruction,
            "error": self._current_error,
            "is_running": self._is_running,
            "capture_active": self._capture_active,
            "capture_progress": self._capture_progress,
            "capture_level": self._capture_level,
            "is_first_run": self._state_manager.is_first_run(),
            "is_completed": self._state_manager.is_completed(),
        }
    
    def reset_onboarding(self) -> None:
        """Reinicia el onboarding."""
        self._state_manager.reset_onboarding()
