"""Gestor principal del onboarding de voz."""

from __future__ import annotations

import asyncio
import queue
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import numpy as np

from backend.voice.onboarding.state import (
    OnboardingState,
    OnboardingStateManager,
    OnboardingStatus,
    OnboardingStep,
)

# No cargar bibliotecas ni modelos de audio al mostrar la bienvenida.
# Los tipos se resuelven sin importar torch, torchaudio ni Silero en runtime.
if TYPE_CHECKING:
    from backend.voice.speaker.verification import SpeakerVerifier
    from backend.voice.speaker.profiles import SpeakerProfileManager
    from backend.voice.vad.silero import SileroVAD
    from backend.voice.audio import AudioManager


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
        voice_manager: Any | None = None,  # VoiceManager para TTS
        stt_engine: Any | None = None,  # STT para captura de voz
    ) -> None:
        self._audio_manager = audio_manager
        self._speaker_verifier = speaker_verifier
        self._speaker_profile_manager = speaker_profile_manager
        self._vad = vad
        self._state_manager = state_manager or OnboardingStateManager()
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
        self._last_instruction: str = ""
        self._last_setup_error: str = ""
        # Diagnóstico no sensible de captura (sin guardar PCM).
        self._last_capture_info: dict[str, Any] = {}
        # Progreso efímero de las cinco frases. Solo metadatos visibles;
        # nunca almacenar muestras PCM del entrenamiento en el estado UI.
        self._training_progress: dict[str, Any] = {}
        # Reutilización SOLO en RAM durante el proceso actual: evita
        # volver a pronunciar cinco frases si falla la inscripción del
        # modelo tras una captura válida. Nunca se escribe PCM a disco.
        self._pending_biometric_samples: tuple[str, list[np.ndarray]] | None = None
    
    async def _speak(self, text: str) -> bool:
        """Reproduce el TTS real sin bloquear el backend; comunica fallos."""
        if self._voice_manager and hasattr(self._voice_manager, "speak_text"):
            try:
                # El método puede devolver None en dobles de pruebas
                # antiguos; solo False explícito es fallo de playback.
                voice = self._voice_manager
                provider = getattr(getattr(voice, "config", None), "tts_provider", "")
                # El usuario eligió Fish: durante el onboarding no cambiar
                # silenciosamente a Edge/Piper (otra voz). Si Fish falla,
                # comunicar el error y dejar que el usuario decida.
                fish_only = getattr(voice, "speak_text_strict_fish", None)
                if provider == "fish" and callable(fish_only):
                    played = await asyncio.to_thread(fish_only, text)
                else:
                    played = await asyncio.to_thread(voice.speak_text, text)
                if played is False:
                    reason = str(getattr(voice, "_last_error", "TTS falló"))
                    if provider == "fish":
                        self._show_error(
                            "Fish Audio no pudo reproducir la indicación: "
                            + reason + ". No se cambió a otra voz."
                        )
                    else:
                        self._show_error(
                            "No se pudo reproducir la voz de JARVIS: " + reason
                        )
                    return False
                if self._training_progress:
                    if provider == "fish" and callable(fish_only):
                        # Se reprodujo con motor estricto, no leer el
                        # último motor (posiblemente Edge) del fallback.
                        self._training_progress["voice_engine"] = "fish-audio"
                    else:
                        pick = getattr(voice, "_pick_tts", None)
                        if callable(pick):
                            engine = pick()
                            active = getattr(engine, "active", engine)
                            self._training_progress["voice_engine"] = str(
                                getattr(active, "name", type(active).__name__)
                            )
                return True
            except Exception as exc:
                self._show_error(f"TTS del onboarding falló: {exc}")
                return False
        self._show_error("No está disponible el motor de voz de JARVIS.")
        return False
    
    async def _transcribe_audio(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe audio a texto usando STT."""
        if self._stt_engine is None:
            return ""
        
        try:
            # STT es síncrono, lo ejecutamos en un thread separado
            loop = asyncio.get_event_loop()
            text = await asyncio.to_thread(
                self._stt_engine.transcribe,
                audio,
                sample_rate=sample_rate,
            )
            return text.strip()
        except Exception as exc:
            detail = f"{type(exc).__name__}: {str(exc)[:220]}"
            self._last_capture_info["stt_error"] = detail
            self._show_error(f"Whisper no pudo transcribir la muestra: {detail}")
            return ""
    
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
        """Muestra una instrucción al usuario."""
        self._last_instruction = instruction
        if self._instruction_callback:
            self._instruction_callback(instruction)
    
    def _show_error(self, error: str) -> None:
        """Muestra un error al usuario."""
        self._last_setup_error = error
        if self._error_callback:
            self._error_callback(error)
    
    async def _capture_audio_sample(
        self,
        duration: float = 3.0,
        sample_rate: int = 16000,
        *,
        require_voice: bool = True,
    ) -> np.ndarray | None:
        """Captura desde el dispositivo YA seleccionado, a frecuencia válida.

        Cuando JARVIS ya escucha, toma el PCM de su mismo stream (16k);
        no abre un segundo micrófono concurrente. Cuando no hay captura
        continua, graba explícitamente a la frecuencia NATIVA del equipo,
        remuestreando después. Nunca cambia dispositivos ni AEC.
        """
        manager = self._audio_manager
        self._last_capture_info = {
            "requested_seconds": float(duration),
            "sample_rate": int(sample_rate),
            "require_voice": bool(require_voice),
            "phase": "preparing",
        }
        if manager is None:
            self._last_capture_info["error"] = "audio_manager_unavailable"
            self._show_error("El motor de audio no está disponible.")
            return None
        try:
            stream = getattr(manager, "_stream", None)
            active = stream is not None and bool(getattr(stream, "active", False))
            self._last_capture_info["device_index"] = getattr(manager, "input_device", None)
            self._last_capture_info["source"] = "active_stream" if active else "native_capture"
            if active:
                # Captura compartida: no competir con VoiceManager por
                # la misma interfaz WASAPI/PortAudio.
                self._last_capture_info["phase"] = "recording"
                audio = await asyncio.to_thread(
                    manager.record_from_active_capture, duration
                )
                input_rate = int(getattr(manager, "sample_rate", sample_rate))
            else:
                import sounddevice as sd

                device = manager.input_device
                native = manager._input_device_samplerate(device)
                native_sr = int(round(native or sample_rate))
                if native_sr < 8000:
                    raise RuntimeError("Frecuencia nativa de micrófono inválida")

                def capture() -> tuple[np.ndarray, int]:
                    # Restaurar primero la ruta mono/16k que el onboarding
                    # utilizaba cuando SÍ capturaba. Dispositivos que solo
                    # soportan 48k pasan a su frecuencia nativa una vez.
                    rates = [sample_rate]
                    if native_sr != sample_rate:
                        rates.append(native_sr)
                    errors: list[str] = []
                    for rate in rates:
                        try:
                            recording = sd.rec(
                                max(1, int(rate * duration)),
                                samplerate=rate,
                                channels=1,
                                dtype="float32",
                                device=device,
                            )
                            sd.wait()
                            return np.asarray(recording, dtype=np.float32).reshape(-1), rate
                        except Exception as exc:
                            errors.append(f"{rate} Hz: {type(exc).__name__} {str(exc)[:140]}")
                            try:
                                sd.stop()
                            except Exception:
                                pass
                    raise RuntimeError("No se pudo grabar en mono: " + "; ".join(errors))

                self._last_capture_info["phase"] = "recording"
                audio, input_rate = await asyncio.to_thread(capture)

            if input_rate != sample_rate:
                audio = manager._resample(audio, input_rate, sample_rate)
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            finite = bool(audio.size and np.all(np.isfinite(audio)))
            rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if finite else 0.0
            peak = float(np.max(np.abs(audio))) if finite else 0.0
            self._last_capture_info.update({
                "source_sample_rate": int(input_rate),
                "samples": int(audio.size),
                "rms": round(rms, 6),
                "peak": round(peak, 6),
                "valid": False,
            })
            if not self._validate_audio_quality(
                audio, sample_rate, require_voice=require_voice
            ):
                reason = (
                    "Se recibió audio sin voz suficiente"
                    if finite else "El micrófono no entregó muestras válidas"
                )
                self._last_capture_info["error"] = "invalid_signal"
                self._last_capture_info["phase"] = "invalid"
                self._show_error(
                    f"{reason} del dispositivo {getattr(manager, 'input_device', 'predeterminado')}: "
                    f"RMS {rms:.5f}, pico {peak:.5f}, muestras {audio.size}, "
                    f"fuente {self._last_capture_info['source']}. "
                    "Hable mientras la pantalla muestre GRABANDO."
                )
                return None
            self._last_capture_info["valid"] = True
            self._last_capture_info["phase"] = "completed"
            return audio
        except Exception as exc:
            self._last_capture_info["error"] = type(exc).__name__
            self._last_capture_info["phase"] = "error"
            self._last_capture_info["detail"] = str(exc)[:240]
            self._show_error(
                f"No se pudo capturar desde el micrófono seleccionado: {exc}"
            )
            return None

    def _validate_audio_quality(
        self,
        audio: np.ndarray,
        sample_rate: int,
        *,
        require_voice: bool = True,
    ) -> bool:
        """Distingue silencio ambiental válido de muestra hablada.

        El micrófono del usuario puede generar voz ~0.003 RMS; el límite
        anterior 0.01 descartaba voz audible real.
        """
        if audio is None or audio.size < sample_rate // 2:
            return False
        if not np.all(np.isfinite(audio)):
            return False
        peak = float(np.max(np.abs(audio)))
        if peak > 1.05:
            return False
        if not require_voice:
            return True  # Silencio real es el resultado esperado en entorno.
        rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
        return rms >= 0.0007 and peak >= 0.003

    async def start_onboarding(self) -> OnboardingResult:
        """Inicia el proceso de onboarding completo."""
        if self._is_running:
            return OnboardingResult(
                success=False,
                message="Onboarding already in progress",
                error="already_running",
            )
        
        self._is_running = True
        self._state_manager.start_onboarding()
        
        try:
            # Ejecutar pasos del onboarding
            await self._run_welcome_step()
            await self._run_microphone_setup_step()
            await self._run_identity_step()
            await self._run_biometric_training_step()
            await self._run_environmental_calibration_step()
            await self._run_wake_word_setup_step()
            await self._run_resistance_tests_step()
            await self._run_diagnostics_step()
            await self._run_completion_step()

            # La ruta antigua de onboarding completo también debe
            # respetar el contrato del endpoint /onboarding/finish:
            # no declarar éxito si falló alguna etapa o no abrió el mic.
            incomplete = [
                step.value for step in OnboardingStep
                if step not in self._state_manager.state.completed_steps
            ]
            if incomplete or self._state_manager.state.failed_steps:
                return OnboardingResult(
                    success=False,
                    message="Onboarding incompleto: faltan etapas verificadas",
                    error=", ".join(incomplete) or "failed_steps",
                )

            self._state_manager.complete_onboarding()

            return OnboardingResult(
                success=True,
                message="Onboarding completed successfully",
                data={"state": self._state_manager.state.to_dict()},
            )
        
        except Exception as exc:
            self._state_manager.fail_onboarding()
            self._show_error(f"Onboarding failed: {exc}")
            return OnboardingResult(
                success=False,
                message="Onboarding failed",
                error=str(exc),
            )
        
        finally:
            self._is_running = False
    
    async def _run_welcome_step(self) -> None:
        """Paso 1: Bienvenida con voz y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.WELCOME)
        welcome_message = (
            "Bienvenido, señor. Soy JARVIS, su asistente personal. "
            "Mis sistemas están preparados para asistirle. "
            "Este protocolo le permitirá revisar su identidad, voz y dispositivos "
            "sin perder las preferencias que ya tenga guardadas.\n\n"
            "Usted controla cada etapa. No iniciaré grabaciones ni calibraciones "
            "sin una acción explícita. Cuando esté listo, continúe desde la pantalla."
        )
        self._show_instruction(welcome_message)
        self._update_progress(10, "Bienvenida")
        
        # Hacer que JARVIS hable
        await self._speak(welcome_message)
        
        # Dar tiempo al usuario para leer y escuchar
        self._state_manager.mark_step_completed(OnboardingStep.WELCOME)
    
    async def _run_identity_step(self) -> None:
        """Paso 2: Registro de identidad con captura real de voz."""
        self._state_manager.update_step(OnboardingStep.IDENTITY)
        identity_message = (
            "Señor, necesito confirmar cómo prefiere que me dirija a usted. "
            "Puede decir su nombre completo o el nombre que desee utilizar.\n\n"
            "Cuando aparezca la indicación, confirme que está listo y responda "
            "por el micrófono seleccionado. Si ya configuró su identidad, "
            "puede omitir este paso desde la pantalla."
        )
        self._show_instruction(identity_message)
        self._update_progress(20, "Registro de identidad")
        
        # Hacer que JARVIS hable
        await self._speak(identity_message)
        
        # Esperar a que el usuario esté listo para responder
        self._show_instruction("Señor, confirme en pantalla cuando esté listo para decir su nombre.")
        await self._speak("Señor, confirme en pantalla cuando esté listo para decir su nombre.")
        
        # Esperar respuesta del usuario (máximo 30 segundos)
        response_received = await self._wait_for_user_response(timeout=30.0)
        
        if not response_received:
            self._show_error("No recibí respuesta. Por favor, inténtalo de nuevo.")
            self._state_manager.mark_step_failed(OnboardingStep.IDENTITY)
            return
        
        # Tras pulsar «Estoy listo», grabar SIN otra frase TTS.
        # Antes, JARVIS decía «Perfecto, ahora di tu nombre», y el
        # usuario hablaba durante el TTS, antes de que se abriera la
        # grabación. Mostrar GRABANDO sin bloquear con reproducción.
        self._show_instruction(
            "GRABANDO · Diga su nombre ahora, señor. "
            "Dispone de 7 segundos; no hay ninguna voz de JARVIS sonando."
        )
        audio = await self._capture_audio_sample(duration=7.0, sample_rate=16000)

        if audio is None:
            # No sobrescribir el error real (RMS, dispositivo o PortAudio)
            # con el antiguo mensaje genérico «No pude capturar tu voz».
            if not self._last_setup_error:
                self._show_error("La captura no entregó una muestra válida.")
            self._state_manager.mark_step_failed(OnboardingStep.IDENTITY)
            return
        
        # Transcribir audio a texto
        transcribed_text = await self._transcribe_audio(audio, sample_rate=16000)
        
        if not transcribed_text:
            if not self._last_capture_info.get("stt_error"):
                self._show_error(
                    "No hubo una transcripción reconocible. "
                    "Puede volver a decir su nombre o escribirlo en pantalla."
                )
            self._state_manager.mark_step_failed(OnboardingStep.IDENTITY)
            return
        
        # IMPORTANTE: un resultado de STT nunca es identidad confirmada.
        # Guardar solo la propuesta, para que el usuario pueda corregirla
        # desde React antes de incorporar un nombre al estado persistente.
        user_name = self._extract_name_from_text(transcribed_text)
        self._state_manager.set_test_result("identity_capture", {
            "transcription": transcribed_text[:200],
            "candidate": user_name,
            "confirmed": False,
            "source": "stt",
        })
        if user_name:
            self._state_manager.clear_step_failure(OnboardingStep.IDENTITY)
            self._show_instruction(
                f"He entendido «{user_name}». Por favor, confirme o corrija "
                "su nombre en la pantalla para que pueda dirigirme a usted "
                "correctamente."
            )
            # Voz explícita de la PROPUESTA; solo la confirmación de UI
            # tiene permiso de actualizar perfil y memoria conversacional.
            await self._speak(
                f"He entendido {user_name}. ¿Es correcto, señor? "
                "Confirme el nombre en pantalla."
            )
        else:
            self._show_instruction(
                f"Señor, el reconocimiento transcribió «{transcribed_text[:120]}». "
                "No parece un nombre. Escríbalo en la pantalla para continuar."
            )
            self._show_error(
                "La transcripción no contiene un nombre fiable. "
                "Escriba y confirme su nombre; no se guardará texto ambiguo."
            )
        # La propuesta reconocida es un paso PENDIENTE de confirmación,
        # no una prueba STT fallida. No borrar nombre ni declarar completo.
        if not user_name:
            self._state_manager.mark_step_failed(OnboardingStep.IDENTITY)

    def _extract_name_from_text(self, text: str) -> str | None:
        """Extrae una propuesta de nombre, nunca la confirma.

        Solo acepta 1-3 palabras o expresiones de identidad reconocibles;
        descarta interrogaciones/palabras de relleno, p. ej. «como¿».
        """
        import re
        import unicodedata

        clean = text.strip().strip("¡!¿?.,:; ").strip()
        normalized = "".join(
            c for c in unicodedata.normalize("NFKD", clean.casefold())
            if not unicodedata.combining(c)
        )
        if not normalized:
            return None

        stop = {
            "como", "que", "quien", "cuando", "donde", "porque", "por",
            "favor", "hola", "jarvis", "oye", "si", "no", "bueno",
            "listo", "gracias", "perdon", "escucha", "escuchame",
            "nombre", "llamo", "dime", "digo", "soy", "yo", "aqui",
            "esta", "estas", "me", "de", "el", "la", "un", "una",
        }
        prefix = re.match(
            r"^(?:(?:me llamo|mi nombre es|me dicen|me dice|soy)\s+)(.+)$",
            normalized,
        )
        if prefix:
            normalized = prefix.group(1).strip()
        words = normalized.split()
        if not 1 <= len(words) <= 3:
            return None
        if any(word in stop or not re.fullmatch(r"[a-z]+", word) for word in words):
            return None
        if len(words[0]) < 2:
            return None
        return " ".join(word.capitalize() for word in words)

    async def _run_biometric_training_step(self) -> None:
        """Paso 3: Entrenamiento biométrico con audio real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.BIOMETRIC_TRAINING)

        user_id = self._state_manager.state.user_id or "default"
        pending = self._pending_biometric_samples
        if pending is not None and pending[0] == user_id:
            self._training_progress.update({
                "phase": "enrolling", "valid_count": len(pending[1]),
                "retry_samples_available": True,
            })
            self._show_instruction(
                "Las cinco frases ya fueron capturadas. Reintentando solo "
                "el registro biométrico, sin volver a abrir el micrófono."
            )
            await self._register_biometric_samples(pending[1], 16000)
            return

        biometric_message = (
            "Excelente. Ahora viene la parte más importante: voy a aprender a reconocer tu voz.\n\n"
            "Te voy a pedir que repitas algunas frases que te diré. "
            "Esto me permitirá identificarte y asegurar que solo responda a ti.\n\n"
            "Por favor, habla claramente y a una distancia normal del micrófono. "
            "No te preocupes, te guiaré en cada frase."
        )
        self._show_instruction(biometric_message)
        self._update_progress(30, "Entrenamiento biométrico")
        
        # Hacer que JARVIS hable
        if (await self._speak(biometric_message)) is False:
            self._show_instruction(
                "No se pudo reproducir la explicación del entrenamiento. "
                "Revise la salida de voz antes de empezar las cinco frases."
            )
            self._training_progress = {
                "phase": "error", "phrase_index": 0, "phrase_total": 5,
                "detail": self._last_setup_error,
            }
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return

        if self._speaker_verifier is None:
            self._show_error("Speaker verification not available")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return
        
        if self._audio_manager is None:
            self._show_error("Audio manager not available for voice capture")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return
        
        # Verificar que ECAPA-TDNN puede cargar ANTES de pedir cinco
        # grabaciones. La primera descarga/carga de SpeechBrain puede
        # fallar por versiones, permisos de cache o memoria. Así el
        # usuario no tiene que repetir cinco frases inútilmente.
        load_model = getattr(self._speaker_verifier, "_load_model", None)
        if callable(load_model):
            self._training_progress = {
                "phase": "preparing_model", "phrase_index": 0,
                "phrase_total": 5, "valid_count": 0,
            }
            self._show_instruction(
                "Preparando el modelo biométrico ECAPA-TDNN. "
                "Todavía no hable; JARVIS avisará cuando comience la frase 1."
            )
            try:
                await asyncio.to_thread(load_model)
            except Exception as exc:
                detail = f"{type(exc).__name__}: {str(exc)[:350]}"
                self._training_progress.update({
                    "phase": "error", "detail": detail,
                })
                self._show_error(
                    "No pude preparar SpeechBrain para registrar su voz. "
                    f"{detail}. No se solicitó ninguna grabación."
                )
                self._state_manager.mark_step_failed(
                    OnboardingStep.BIOMETRIC_TRAINING
                )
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
        name = (self._state_manager.state.user_name or "").strip()
        address = f"{name}, " if name else "Señor, "

        for i, phrase in enumerate(phrases):
            self._training_progress = {
                "phase": "speaking", "phrase_index": i + 1,
                "phrase_total": len(phrases), "phrase": phrase,
                "valid_count": len(audio_samples),
            }
            self._show_instruction(
                f"{address}frase {i+1} de {len(phrases)}. "
                f"Escuche primero a JARVIS: «{phrase}». "
                "Espere a que termine de hablar; después aparecerá GRABANDO."
            )
            self._update_progress(
                30 + (i / len(phrases)) * 20,
                f"Frase {i+1}/{len(phrases)}: anunciando",
            )

            # No grabar a ciegas: si no sonó la explicación, el usuario
            # no sabe qué debe repetir. El fallo se muestra y la etapa
            # se puede reintentar sin borrar identidad ni memoria.
            spoken = await self._speak(
                f"{address}repita después de escucharme. Frase {i+1}: {phrase}"
            )
            if spoken is False:
                detail = self._last_setup_error or "No se reprodujo audio."
                self._training_progress.update({
                    "phase": "error", "detail": detail,
                })
                self._show_error(
                    f"No pude pronunciar la frase {i+1}/{len(phrases)}. "
                    f"{detail} No se grabó nada; no tiene que adivinar la frase."
                )
                self._state_manager.mark_step_failed(
                    OnboardingStep.BIOMETRIC_TRAINING
                )
                return

            self._training_progress["phase"] = "recording"
            self._show_instruction(
                f"GRABANDO · {name + ', ' if name else 'Señor, '}"
                f"repita AHORA la frase {i+1}/{len(phrases)}: «{phrase}». "
                "Tiene cinco segundos."
            )
            audio = await self._capture_audio_sample(
                duration=5.0, sample_rate=sample_rate
            )
            if audio is None:
                detail = (
                    self._last_setup_error or
                    "No se recibió una señal de voz válida."
                )
                self._training_progress.update({
                    "phase": "error", "detail": detail,
                })
                self._show_error(
                    f"Falló la captura de la frase {i+1}/{len(phrases)}. "
                    f"{detail} El entrenamiento se detuvo para que pueda "
                    "corregir la entrada antes de reintentar."
                )
                self._state_manager.mark_step_failed(
                    OnboardingStep.BIOMETRIC_TRAINING
                )
                return

            audio_samples.append(audio)
            self._training_progress.update({
                "phase": "captured", "valid_count": len(audio_samples),
            })
            self._show_instruction(
                f"Frase {i+1}/{len(phrases)} recibida, {name or 'señor'}. "
                "JARVIS continuará con la siguiente frase."
            )

        # Se solicitaron cinco frases: no inscribir perfil parcial como
        # si fuera el entrenamiento completo de cinco muestras.
        if len(audio_samples) != len(phrases):
            self._show_error("Entrenamiento incompleto: faltan frases de voz.")
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)
            return

        self._training_progress.update({"phase": "enrolling"})

        # Guardar muestras únicamente en memoria hasta que el modelo
        # confirme la inscripción, para poder reintentar esta operación.
        self._pending_biometric_samples = (user_id, audio_samples)
        await self._register_biometric_samples(audio_samples, sample_rate)

    async def _register_biometric_samples(
        self, audio_samples: list[np.ndarray], sample_rate: int
    ) -> None:
        """Inscripción ECAPA con muestras capturadas, sin nueva grabación."""
        name = (self._state_manager.state.user_name or "").strip()
        user_id = self._state_manager.state.user_id or "default"
        self._training_progress.update({
            "phase": "enrolling", "valid_count": len(audio_samples),
            "retry_samples_available": True,
        })
        try:
            speaker_id = f"speaker_{user_id}"
            speaker_embedding = await asyncio.to_thread(
                self._speaker_verifier.register_speaker,
                speaker_id=speaker_id,
                audio_samples=audio_samples,
                sample_rate=sample_rate,
            )

            if self._speaker_profile_manager:
                self._speaker_profile_manager.create_profile(
                    speaker_id=speaker_id,
                    name=name or "Usuario",
                    is_primary=True,
                )

            self._state_manager.set_primary_speaker(speaker_id)
            self._state_manager.add_registered_speaker(speaker_id)
            self._pending_biometric_samples = None
            self._training_progress.update({
                "phase": "completed", "retry_samples_available": False,
            })
            self._state_manager.set_test_result("biometric_training_result", {
                "registered": True,
                "samples": int(speaker_embedding.sample_count),
            })
            self._state_manager.mark_step_completed(OnboardingStep.BIOMETRIC_TRAINING)

            success_message = (
                f"Excelente, {name or 'señor'}. He registrado su voz con "
                f"{speaker_embedding.sample_count} muestras válidas. "
                "Su perfil biométrico quedó guardado para las verificaciones "
                "de voz de JARVIS."
            )
            self._show_instruction(success_message)
            # El registro ya se guardó: si el TTS de confirmación falla,
            # mostrar la incidencia sin deshacer la inscripción.
            await self._speak(success_message)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {str(exc)[:350]}"
            self._training_progress.update({
                "phase": "error", "detail": detail,
                "retry_samples_available": self._pending_biometric_samples is not None,
            })
            self._state_manager.set_test_result(
                "biometric_training_last_error",
                {"stage": "enrolling", "detail": detail[:350]},
            )
            self._show_error(
                "Las cinco muestras llegaron, pero falló el registro ECAPA-TDNN: "
                f"{detail}. Si JARVIS sigue abierto, puede reintentar "
                "solo la inscripción sin repetir las frases."
            )
            self._state_manager.mark_step_failed(OnboardingStep.BIOMETRIC_TRAINING)

    async def _run_microphone_setup_step(self) -> None:
        """Primero verificar entrada actual, sin escoger el primer micrófono.

        El dispositivo solo se cambia por acción explícita en la UI usando
        /voice/config; esta etapa únicamente inspecciona y comprueba.
        """
        step = OnboardingStep.MICROPHONE_SETUP
        self._state_manager.update_step(step)
        self._show_instruction(
            "Señor, primero comprobaré su micrófono seleccionado. "
            "No cambiaré dispositivos ni recalibraré nada sin autorización. "
            "Cuando JARVIS termine de hablar, diga 'Prueba de micrófono' "
            "durante los siguientes tres segundos."
        )
        self._update_progress(15, "Comprobación de micrófono")
        manager = self._audio_manager
        if manager is None:
            self._show_error("No está disponible el motor de audio.")
            self._state_manager.mark_step_failed(step)
            return
        try:
            inputs = [d for d in manager.list_devices() if d.max_input_channels > 0]
            current = manager.input_device
            # None equivale al predeterminado del sistema, no al índice 0.
            if current is None:
                from backend.voice.audio import AudioManager
                current = AudioManager.default_input_device()
            selected = next((d for d in inputs if d.index == current), None)
            if selected is None:
                raise RuntimeError(
                    "El micrófono activo no aparece entre los dispositivos. "
                    "Seleccione uno desde el panel de audio y vuelva a probar."
                )
            self._show_instruction(
                f"Micrófono actual: {selected.name} ({selected.default_samplerate:.0f} Hz). "
                "Hable al terminar esta indicación. No se cambiará el dispositivo."
            )
            await self._speak(
                "Señor, voy a comprobar su micrófono actual. "
                "Hable normalmente cuando termine de escucharme."
            )
            audio = await self._capture_audio_sample(
                duration=3.0, sample_rate=16000
            )
            if audio is None:
                self._state_manager.mark_step_failed(step)
                return
            rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2)))
            peak = float(np.max(np.abs(audio)))
            self._state_manager.set_devices(
                input_device=selected.stable_id,
                output_device=str(manager.output_device)
                if manager.output_device is not None else "system",
            )
            self._state_manager.set_test_result("microphone_test", {
                "rms": rms,
                "peak": peak,
                "duration": len(audio) / 16000,
                "device_name": selected.name,
                "device_id": selected.stable_id,
                "device_index": selected.index,
                "verified": True,
            })
            self._show_instruction(
                f"Micrófono comprobado: {selected.name}. "
                f"Señal recibida: {rms:.4f} RMS. Puede continuar con su identidad."
            )
            self._state_manager.mark_step_completed(step)
        except Exception as exc:
            self._show_error(f"Prueba de micrófono fallida: {exc}")
            self._state_manager.mark_step_failed(step)

    async def _run_environmental_calibration_step(self) -> None:
        """Paso 5: Calibración ambiental con análisis real y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
        cal_message = (
            "Excelente. Ahora voy a calibrar tu entorno de audio. "
            "Esto es crucial para que pueda distinguir tu voz de ruido ambiental, "
            "música o otras voces.\n\n"
            "Primero, necesito medir el ruido de fondo. "
            "Por favor, permanece en silencio durante 5 segundos. "
            "No hables, no te muevas mucho, solo espera."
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
        ambient_audio = await self._capture_audio_sample(
            duration=5.0, sample_rate=16000, require_voice=False
        )
        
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
        voice_message = (
            "Perfecto. Ahora, por favor, habla normalmente durante 5 segundos. "
            "Puedes decir cualquier cosa, por ejemplo: 'Hola JARVIS, esto es una prueba de calibración'."
        )
        self._show_instruction(voice_message)
        await self._speak(voice_message)
        
        voice_audio = await self._capture_audio_sample(duration=5.0, sample_rate=16000)
        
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
            "aec_enabled": getattr(self._voice_manager, "_fd_engine", None) is not None,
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
        await self._speak("Calibración ambiental completada. Tu entorno de audio está configurado.")
        
        self._state_manager.mark_step_completed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
    
    async def _run_wake_word_setup_step(self) -> None:
        """Comprueba STT + detector wake REAL usado por VoiceManager.

        No confunde esta comprobación guiada con una captura wake continua
        extremo a extremo; esta se valida durante conversación normal.
        """

        step = OnboardingStep.WAKE_WORD_SETUP
        self._state_manager.update_step(step)
        voice_config = getattr(self._voice_manager, "config", None)
        if getattr(voice_config, "wake_mode", None) == "manual":
            self._show_instruction(
                "La activación por palabra no está habilitada en el modo manual. "
                "Esta comprobación se registra como omitida, sin cambiar su configuración."
            )
            self._state_manager.skip_step(step)
            return
        if self._audio_manager is None or self._stt_engine is None:
            self._show_error(
                "Falta micrófono o motor de transcripción para comprobar la palabra JARVIS."
            )
            self._state_manager.mark_step_failed(step)
            return

        successful = 0
        attempts = 2
        transcriptions: list[str] = []
        for i in range(attempts):
            self._show_instruction(
                f"Prueba {i+1}/{attempts}: cuando termine la indicación de voz, "
                "diga claramente 'JARVIS'. Se transcribirá el audio realmente capturado."
            )
            await self._speak(
                "Señor, diga JARVIS cuando termine de escuchar esta indicación."
            )
            audio = await self._capture_audio_sample(duration=4.0)
            if audio is None:
                transcriptions.append("")
                continue
            recognized = await self._transcribe_audio(audio, sample_rate=16000)
            transcriptions.append(recognized)
            detector = getattr(self._voice_manager, "_wake", None)
            if detector is not None and callable(getattr(detector, "check", None)):
                if detector.check(recognized):
                    successful += 1

        detection_rate = successful / attempts
        self._state_manager.set_test_result("wake_word_setup", {
            "check_type": "guided_stt_plus_real_wake_detector",
            "wake_engine_verified": bool(
                callable(getattr(
                    getattr(self._voice_manager, "_wake", None), "check", None
                ))
            ),
            "live_wake_stream_verified": False,
            "detection_rate": detection_rate,
            "successful_detections": successful,
            "total_attempts": attempts,
            "transcriptions": transcriptions,
            "tests_passed": successful >= 1,
        })
        if successful:
            self._show_instruction(
                "El micrófono, STT y detector de activación de JARVIS "
                "reconocieron su palabra en la prueba guiada. La captura "
                "continua se verifica después al conversar normalmente."
            )
            self._state_manager.mark_step_completed(step)
        else:
            self._show_error(
                "Whisper no transcribió la palabra 'JARVIS'. "
                f"Resultado: {transcriptions!r}. Compruebe entrada y STT."
            )
            self._state_manager.mark_step_failed(step)

    async def _run_resistance_tests_step(self) -> None:
        """Autentica la voz registrada; no simula hablantes desconocidos."""
        step = OnboardingStep.RESISTANCE_TESTS
        self._state_manager.update_step(step)
        speaker_id = self._state_manager.state.primary_speaker_id
        if not speaker_id:
            self._show_instruction(
                "Señor, el reconocimiento biométrico no está configurado. "
                "La verificación de resistencia es opcional y se omitirá. "
                "Esto no significa que se haya comprobado su identidad."
            )
            self._state_manager.skip_step(step)
            return
        if self._speaker_verifier is None or self._audio_manager is None:
            self._show_error("No están disponibles los componentes de verificación de hablante.")
            self._state_manager.mark_step_failed(step)
            return

        self._show_instruction(
            "Señor, comprobaré dos muestras de su voz registrada. "
            "Esta prueba no confirma rechazo de voces desconocidas."
        )
        results: dict[str, dict[str, Any]] = {}
        for i in range(2):
            self._show_instruction(
                f"Muestra {i+1}/2: cuando termine la indicación, hable "
                "normalmente durante cinco segundos."
            )
            if not await self._speak(
                "Señor, hable cuando termine mi indicación."
            ):
                # Si Fish falla, no grabar sin avisar ni continuar como
                # si la orden se hubiera pronunciado.
                self._state_manager.set_test_result("resistance_tests", results)
                self._show_error(
                    "La prueba no pudo continuar porque Fish Audio no "
                    "pronunció la indicación. Revise la voz en Configuración."
                )
                self._state_manager.mark_step_failed(step)
                return
            audio = await self._capture_audio_sample(duration=5.0)
            key = f"sample_{i+1}"
            if audio is None:
                details = dict(self._last_capture_info)
                results[key] = {
                    "captured": False,
                    "is_verified": False,
                    "reason": details.get("error", "invalid_voice_sample"),
                    "rms": details.get("rms"),
                    "peak": details.get("peak"),
                    "source": details.get("source"),
                }
                continue
            try:
                result = await asyncio.to_thread(
                    self._speaker_verifier.verify_speaker,
                    audio, sample_rate=16000
                )
                same_user = (
                    bool(result.is_verified)
                    and result.speaker_id == speaker_id
                )
                details = dict(self._last_capture_info)
                # El audio puede venir de un micrófono integrado, USB o
                # móvil. Informar calidad acústica sin depender de la
                # marca y sin cambiar el umbral de autenticación.
                signal_report = None
                focus_score = None
                try:
                    from backend.voice.speaker.portable_audio import (
                        analyze_voice_signal, focus_active_region,
                    )
                    signal_report = analyze_voice_signal(
                        audio, sample_rate=16000
                    ).to_dict()
                    # SOLO diagnóstico: experimentar con extremos sin
                    # habla para conocer si el silencio afecta a ECAPA.
                    # Jamás usar este score para marcar un PASS: necesita
                    # evaluación adicional contra hablantes impostores.
                    if not same_user:
                        focused = focus_active_region(audio, 16000)
                        if focused is not None:
                            focused_result = await asyncio.to_thread(
                                self._speaker_verifier.verify_speaker,
                                focused, sample_rate=16000,
                            )
                            focus_score = float(focused_result.best_match_score)
                except Exception:
                    # El diagnóstico no debe cambiar el resultado oficial.
                    pass
                results[key] = {
                    "captured": True,
                    "is_verified": same_user,
                    "confidence": float(result.confidence),
                    "speaker_id": result.speaker_id,
                    # Guardar diagnóstico no sensible (NO guardar PCM
                    # ni embeddings de la grabación de comprobación).
                    "best_match_id": result.best_match_id,
                    "similarity": float(result.best_match_score),
                    "threshold": float(result.threshold),
                    "rms": details.get("rms"),
                    "peak": details.get("peak"),
                    "source": details.get("source"),
                    "signal": signal_report,
                    "focused_similarity_diagnostic_only": focus_score,
                }
            except Exception as exc:
                results[key] = {
                    "captured": True,
                    "is_verified": False,
                    "reason": f"{type(exc).__name__}: {str(exc)[:160]}",
                }
                self._state_manager.set_test_result("resistance_tests", results)
                self._show_error(f"Falló la verificación biométrica: {exc}")
                self._state_manager.mark_step_failed(step)
                return

        self._state_manager.set_test_result("resistance_tests", results)
        # Dos grabaciones VÁLIDAS de la identidad inscrita, no 1/2 ni una
        # coincidencia con otro hablante. El umbral NO se reduce.
        if len(results) == 2 and all(
            r.get("captured") and r.get("is_verified")
            for r in results.values()
        ):
            self._show_instruction(
                "Ambas muestras corresponden al perfil registrado. "
                "La prueba no ha evaluado voces de terceros."
            )
            self._state_manager.mark_step_completed(step)
        else:
            summary = []
            for key, result in results.items():
                if not result.get("captured"):
                    summary.append(
                        f"{key}: audio no válido ({result.get('reason')})"
                    )
                elif result.get("similarity") is not None:
                    summary.append(
                        f"{key}: similitud {result['similarity']:.3f} "
                        f"(umbral {result['threshold']:.3f}); "
                        f"identidad {result.get('best_match_id') or 'sin coincidencia'}"
                    )
                else:
                    summary.append(f"{key}: error al comparar la voz")
            detail = "; ".join(summary) or "ninguna grabación válida"
            self._show_error(
                "No se pudo confirmar su identidad biométrica: " + detail
                + ". Se conserva su perfil y sus etapas anteriores."
            )
            self._state_manager.mark_step_failed(step)

    async def _run_diagnostics_step(self) -> None:
        """Paso 8: Diagnóstico final con resultados reales y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.DIAGNOSTICS)
        diag_message = (
            "Perfecto. Ahora voy a generar un diagnóstico completo de tu configuración de voz. "
            "Esto me permitirá verificar que todo está funcionando correctamente."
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
                confidences = [r.get("confidence", 0) for r in resistance.values() if r.get("is_verified", False)]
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
                if wake_word.get("wake_engine_verified") is False:
                    # STT entendió la frase, pero el detector wake-word real
                    # NO fue validado: informar advertencia, jamás PASS.
                    wake_word_status = "WARNING" if wake_word_detection_rate > 0 else "FAIL"
                elif wake_word_detection_rate > 0.75:
                    wake_word_status = "PASS"
                elif wake_word_detection_rate > 0.5:
                    wake_word_status = "WARNING"
                else:
                    wake_word_status = "FAIL"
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
        
        self._state_manager.mark_step_completed(OnboardingStep.DIAGNOSTICS)
    
    async def _run_completion_step(self) -> None:
        """Paso 9: Finalización con resumen completo y personalidad de JARVIS."""
        self._state_manager.update_step(OnboardingStep.COMPLETION)
        
        # Obtener diagnósticos finales
        diagnostics = self._state_manager.state.diagnostics
        overall_score = diagnostics.get("overall_score", 0.0)
        
        # Determinar si el onboarding fue exitoso
        # Las omisiones son progreso del asistente, no certificaciones.
        completed_steps = len(
            self._state_manager.state.completed_steps
            - self._state_manager.state.skipped_steps
        )
        total_steps = len(OnboardingStep)
        success_rate = completed_steps / total_steps
        
        if success_rate >= 0.8 and overall_score >= 0.6:
            completion_message = (
                "¡Felicitaciones! He completado tu configuración de voz.\n\n"
                "JARVIS está listo para ayudarte. Puedes decir 'JARVIS' para activarme en cualquier momento.\n\n"
                f"Score general: {overall_score:.2f}\n"
                f"Pasos completados: {completed_steps}/{total_steps}\n\n"
                "Tu perfil de voz está guardado y protegido. "
                "Puedes actualizarlo en cualquier momento desde los ajustes.\n\n"
                "Es un placer trabajar contigo. Estoy aquí para ayudarte cuando me necesites."
            )
            speak_message = (
                "¡Felicitaciones! He completado tu configuración de voz. "
                "JARVIS está listo para ayudarte. "
                "Puedes decir JARVIS para activarme en cualquier momento. "
                "Es un placer trabajar contigo."
            )
        else:
            completion_message = (
                "He completado la configuración de voz, pero algunos aspectos pueden necesitar atención.\n\n"
                "JARVIS está disponible, pero te recomiendo revisar los diagnósticos y repetir las pruebas que fallaron.\n\n"
                f"Score general: {overall_score:.2f}\n"
                f"Pasos completados: {completed_steps}/{total_steps}\n\n"
                "Puedes acceder a los diagnósticos en los ajustes para más detalles.\n\n"
                "Estoy aquí para ayudarte cuando me necesites."
            )
            speak_message = (
                "He completado la configuración de voz, pero algunos aspectos pueden necesitar atención. "
                "JARVIS está disponible, pero te recomiendo revisar los diagnósticos."
            )
        
        self._show_instruction(completion_message)
        self._update_progress(100, "Completado")
        
        # Hacer que JARVIS hable el mensaje final
        spoken = await self._speak(speak_message)
        if spoken is False:
            self._state_manager.mark_step_failed(OnboardingStep.COMPLETION)
            return

        # Conservamos las conversaciones normales después de configurar voz:
        # no deben eliminarse en la finalización del onboarding.
        
        # El onboarding no está listo hasta que VoiceManager abre de
        # verdad el micrófono. Cambiar solo VoiceState a STANDBY dejaba
        # la aplicación aparentemente preparada, pero sin escuchar.
        if not await self._restore_voice_state():
            self._state_manager.mark_step_failed(OnboardingStep.COMPLETION)
            return

        self._state_manager.mark_step_completed(OnboardingStep.COMPLETION)
    
    async def _restore_voice_state(self) -> bool:
        """Tras el onboarding, conectar el motor de voz a su stream real.

        No fuerza estados, no elimina mensajes/colas de conversaciones,
        no toca biometría y no asume que STANDBY significa que hay audio.
        """
        voice = self._voice_manager
        if voice is None or getattr(voice, "_audio", None) is None:
            self._show_error("Motor de voz no disponible al terminar el onboarding.")
            return False
        try:
            # start() es idempotente solo cuando existe captura activa;
            # realizar en otro hilo para no bloquear FastAPI ni la UI.
            await asyncio.to_thread(voice.start)
            stream = getattr(voice._audio, "_stream", None)
            if stream is None or not bool(getattr(stream, "active", False)):
                self._show_error(
                    "La configuración terminó, pero el micrófono aún no está "
                    "capturando. No se marcará listo hasta abrirlo."
                )
                return False
            return True
        except Exception as exc:
            self._show_error(
                "No se pudo iniciar la escucha al terminar el onboarding: "
                f"{type(exc).__name__}: {str(exc)[:240]}"
            )
            return False

    async def run_single_step(self, step: OnboardingStep) -> OnboardingResult:
        """Ejecuta un solo paso del onboarding."""
        if self._is_running:
            return OnboardingResult(
                success=False,
                message="Onboarding already in progress",
                error="already_running",
            )
        
        self._is_running = True
        self._last_setup_error = ""
        self._last_instruction = ""

        # La captura guiada necesita el MISMO stream físico, pero el
        # STT de wake/conversación no debe procesar simultáneamente las
        # cinco frases del entrenamiento. AudioManager hace capture tap
        # antes del callback VoiceManager: no interrumpe la grabación.
        voice_paused = False
        if step in (
            OnboardingStep.BIOMETRIC_TRAINING, OnboardingStep.RESISTANCE_TESTS
        ):
            voice = self._voice_manager
            if voice is not None and hasattr(voice, "pause_for_onboarding"):
                voice.pause_for_onboarding()
                voice_paused = True
        try:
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
            
            failed = step in self._state_manager.state.failed_steps
            completed = step in self._state_manager.state.completed_steps
            if step == OnboardingStep.IDENTITY and not failed and not completed:
                capture = self._state_manager.state.test_results.get(
                    "identity_capture", {}
                )
                if capture.get("candidate") and not capture.get("confirmed"):
                    return OnboardingResult(
                        success=False,
                        message="Nombre reconocido, pendiente de confirmación.",
                        error="identity_confirmation_required",
                        data={"state": self._state_manager.state.to_dict()},
                    )
            if failed or not completed:
                return OnboardingResult(
                    success=False,
                    message=f"Etapa {step.value} no completada",
                    error=self._last_setup_error or "La etapa no terminó correctamente.",
                    data={"state": self._state_manager.state.to_dict()},
                )
            return OnboardingResult(
                success=True,
                message=f"Step {step.value} completed",
                data={"state": self._state_manager.state.to_dict()},
            )
        
        except Exception as exc:
            self._last_setup_error = str(exc)
            return OnboardingResult(
                success=False,
                message=f"Step {step.value} failed",
                error=str(exc),
            )
        
        finally:
            if voice_paused and self._voice_manager is not None:
                self._voice_manager.resume_after_onboarding()
            self._is_running = False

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
            "skipped_steps": [s.value for s in state.skipped_steps],
            "user_name": state.user_name,
            "identity_capture": state.test_results.get("identity_capture"),
            "capture_diagnostics": dict(self._last_capture_info),
            "resistance_results": state.test_results.get("resistance_tests"),
            "training_progress": {
                **self._training_progress,
                "retry_samples_available": bool(
                    self._pending_biometric_samples
                    and self._pending_biometric_samples[0] ==
                    (state.user_id or "default")
                ),
            },
            "is_first_run": self._state_manager.is_first_run(),
            "is_completed": self._state_manager.is_completed(),
            "waiting_for_user": self._waiting_for_user,
            "is_running": self._is_running,
            "instruction": self._last_instruction,
            "last_error": self._last_setup_error,
        }
    
    def reset_onboarding(self) -> None:
        """Reinicia el onboarding (sin tocar perfiles ni audio existentes)."""
        self._last_instruction = ""
        self._last_setup_error = ""
        self._training_progress = {}
        self._pending_biometric_samples = None
        self._last_capture_info = {}
        self._state_manager.reset_onboarding()
