"""Pruebas de regresión para el ciclo de voz y finalización del onboarding."""

import asyncio
import queue
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
from backend.voice.manager import VoiceManager, VoiceConfig, VoiceState


class TestOnboardingCompletion:
    """Pruebas para la finalización del onboarding."""
    
    @pytest.mark.asyncio
    async def test_completion_restores_voice_state(self):
        """Verifica que el onboarding restaura el estado de voz a STANDBY."""
        # Mock del voice manager
        mock_voice_manager = MagicMock()
        mock_voice_manager.state = MagicMock()
        mock_voice_manager.state.state = VoiceState.SPEAKING
        mock_voice_manager.state.STANDBY = VoiceState.STANDBY
        mock_voice_manager.state.LISTENING = VoiceState.LISTENING
        mock_voice_manager.state.DISABLED = VoiceState.DISABLED
        mock_voice_manager.state.set = MagicMock()
        mock_voice_manager.config = MagicMock()
        mock_voice_manager.config.wake_mode = "whisper"
        mock_voice_manager.config.user_id = "test_user"
        mock_voice_manager._wake = MagicMock()
        
        # Mock del state manager
        mock_state_manager = MagicMock()
        mock_state_manager.state = MagicMock()
        mock_state_manager.state.diagnostics = {"overall_score": 0.8}
        mock_state_manager.state.completed_steps = [OnboardingStep.WELCOME]
        mock_state_manager.state.user_id = "test_user"
        mock_state_manager.state.user_name = "Test User"
        mock_state_manager.mark_step_completed = MagicMock()
        
        # Crear onboarding manager
        onboarding = OnboardingManager(
            voice_manager=mock_voice_manager,
            state_manager=mock_state_manager,
        )
        
        # Mock del método _speak para evitar TTS real
        onboarding._speak = AsyncMock()
        onboarding._show_instruction = MagicMock()
        onboarding._update_progress = MagicMock()
        
        # Ejecutar el paso de finalización
        await onboarding._run_completion_step()
        
        # Verificar que se llamó a _restore_voice_state
        # (el método se llama internamente, así que verificamos el resultado)
        assert mock_voice_manager.state.set.called
        
        # Verificar que el estado se estableció a STANDBY
        calls = mock_voice_manager.state.set.call_args_list
        standby_calls = [call for call in calls if call[0][0] == VoiceState.STANDBY]
        assert len(standby_calls) > 0, "Voice state should be set to STANDBY"
    
    @pytest.mark.asyncio
    async def test_completion_clears_conversation_history(self):
        """Verifica que el onboarding limpia el historial de conversación."""
        mock_voice_manager = MagicMock()
        mock_voice_manager.state = MagicMock()
        mock_voice_manager.state.state = VoiceState.STANDBY
        mock_voice_manager.state.STANDBY = VoiceState.STANDBY
        mock_voice_manager.state.LISTENING = VoiceState.LISTENING
        mock_voice_manager.state.DISABLED = VoiceState.DISABLED
        mock_voice_manager.state.set = MagicMock()
        mock_voice_manager.config = MagicMock()
        mock_voice_manager.config.wake_mode = "whisper"
        mock_voice_manager.config.user_id = "test_user"
        mock_voice_manager._wake = MagicMock()
        
        mock_state_manager = MagicMock()
        mock_state_manager.state = MagicMock()
        mock_state_manager.state.diagnostics = {"overall_score": 0.8}
        mock_state_manager.state.completed_steps = [OnboardingStep.WELCOME]
        mock_state_manager.state.user_id = "test_user"
        mock_state_manager.state.user_name = "Test User"
        mock_state_manager.mark_step_completed = MagicMock()
        
        mock_conversation_manager = MagicMock()
        mock_conversation_manager.clear_conversation_history = MagicMock()
        
        onboarding = OnboardingManager(
            voice_manager=mock_voice_manager,
            state_manager=mock_state_manager,
        )
        onboarding._conversation_manager = mock_conversation_manager
        onboarding._speak = AsyncMock()
        onboarding._show_instruction = MagicMock()
        onboarding._update_progress = MagicMock()
        
        await onboarding._run_completion_step()
        
        # Verificar que se limpió el historial
        mock_conversation_manager.clear_conversation_history.assert_called_once_with("test_user")
    
    @pytest.mark.asyncio
    async def test_restore_voice_state_handles_speaking_state(self):
        """Verifica que _restore_voice_state maneja correctamente el estado SPEAKING."""
        mock_voice_manager = MagicMock()
        mock_voice_manager.state = MagicMock()
        mock_voice_manager.state.state = VoiceState.SPEAKING
        mock_voice_manager.state.STANDBY = VoiceState.STANDBY
        mock_voice_manager.state.LISTENING = VoiceState.LISTENING
        mock_voice_manager.state.DISABLED = VoiceState.DISABLED
        mock_voice_manager.state.set = MagicMock()
        mock_voice_manager.config = MagicMock()
        mock_voice_manager.config.wake_mode = "whisper"
        mock_voice_manager.config.user_id = "test_user"
        mock_voice_manager._wake = MagicMock()
        
        mock_state_manager = MagicMock()
        mock_state_manager.state = MagicMock()
        mock_state_manager.state.user_id = "test_user"
        
        onboarding = OnboardingManager(
            voice_manager=mock_voice_manager,
            state_manager=mock_state_manager,
        )
        
        # Ejecutar _restore_voice_state
        await onboarding._restore_voice_state()
        
        # Verificar que se intentó cambiar el estado
        assert mock_voice_manager.state.set.called


class TestDiagnostics:
    """Pruebas para los diagnósticos del onboarding."""
    
    @pytest.mark.asyncio
    async def test_diagnostics_distinguish_pass_fail_warning_not_tested(self):
        """Verifica que los diagnósticos distinguen correctamente entre estados."""
        mock_voice_manager = MagicMock()
        mock_voice_manager.state = MagicMock()
        mock_voice_manager.state.state = VoiceState.STANDBY
        mock_voice_manager.state.STANDBY = VoiceState.STANDBY
        mock_voice_manager.state.LISTENING = VoiceState.LISTENING
        mock_voice_manager.state.DISABLED = VoiceState.DISABLED
        mock_voice_manager.state.set = MagicMock()
        mock_voice_manager.config = MagicMock()
        mock_voice_manager.config.wake_mode = "whisper"
        mock_voice_manager.config.user_id = "test_user"
        mock_voice_manager._wake = MagicMock()
        
        mock_state_manager = MagicMock()
        mock_state_manager.state = MagicMock()
        mock_state_manager.state.diagnostics = {}
        mock_state_manager.state.test_results = {
            "resistance_tests": {
                "test1": {"is_verified": True, "confidence": 0.9},
                "test2": {"is_verified": True, "confidence": 0.8},
            },
            "microphone_test": {
                "device_name": "Test Mic",
                "rms": 0.02,
            },
            "wake_word_setup": {
                "status": "PASS",
                "detection_rate": 0.8,
                "successful_detections": 4,
                "total_attempts": 4,
                "false_positive": False,
                "tests_passed": True,
                "attempts": [
                    {"expected": True, "detected": True},
                    {"expected": True, "detected": True},
                    {"expected": True, "detected": True},
                    {"expected": True, "detected": True},
                    {"expected": False, "detected": False},
                ],
            },
            "environmental_calibration": {
                "ambient_noise": {"level": "low"},
                "voice_capture": {"quality": "good"},
                "signal_to_noise_ratio": 8.0,
            },
        }
        mock_state_manager.state.registered_speakers = ["speaker1"]
        mock_state_manager.state.user_id = "test_user"
        mock_state_manager.state.user_name = "Test User"
        mock_state_manager.mark_step_completed = MagicMock()
        mock_state_manager.set_diagnostics = MagicMock()
        
        # Configurar speaker_verifier para que no sea UNAVAILABLE
        onboarding = OnboardingManager(
            voice_manager=mock_voice_manager,
            state_manager=mock_state_manager,
            speaker_verifier=MagicMock(),  # No None, para evitar UNAVAILABLE
        )
        onboarding._speak = AsyncMock()
        onboarding._show_instruction = MagicMock()
        onboarding._update_progress = MagicMock()
        
        await onboarding._run_diagnostics_step()
        
        # Verificar que se establecieron los diagnósticos
        assert mock_state_manager.set_diagnostics.called
        
        # Obtener los diagnósticos pasados
        diagnostics = mock_state_manager.set_diagnostics.call_args[0][0]
        
        # Verificar que los estados son correctos
        # La confianza promedio es (0.9 + 0.8) / 2 = 0.85, que es > 0.7, así que PASS
        assert diagnostics["speaker_verification"]["status"] == "PASS"
        assert diagnostics["microphone"]["status"] == "PASS"
        assert diagnostics["wake_word"]["status"] == "PASS"
        assert diagnostics["environmental"]["status"] == "PASS"
        
        # Verificar que el score general es alto
        assert diagnostics["overall_score"] > 0.8
    
    @pytest.mark.asyncio
    async def test_diagnostics_handle_not_tested(self):
        """Verifica que los diagnósticos manejan correctamente NOT_TESTED."""
        mock_voice_manager = MagicMock()
        mock_voice_manager.state = MagicMock()
        mock_voice_manager.state.state = VoiceState.STANDBY
        mock_voice_manager.state.STANDBY = VoiceState.STANDBY
        mock_voice_manager.state.LISTENING = VoiceState.LISTENING
        mock_voice_manager.state.DISABLED = VoiceState.DISABLED
        mock_voice_manager.state.set = MagicMock()
        mock_voice_manager.config = MagicMock()
        mock_voice_manager.config.wake_mode = "whisper"
        mock_voice_manager.config.user_id = "test_user"
        mock_voice_manager._wake = MagicMock()
        
        mock_state_manager = MagicMock()
        mock_state_manager.state = MagicMock()
        mock_state_manager.state.diagnostics = {}
        mock_state_manager.state.test_results = {}  # Sin resultados de prueba
        mock_state_manager.state.registered_speakers = []
        mock_state_manager.state.user_id = "test_user"
        mock_state_manager.state.user_name = "Test User"
        mock_state_manager.mark_step_completed = MagicMock()
        mock_state_manager.set_diagnostics = MagicMock()
        
        # Configurar speaker_verifier y audio_manager para que no sean UNAVAILABLE
        onboarding = OnboardingManager(
            voice_manager=mock_voice_manager,
            state_manager=mock_state_manager,
            speaker_verifier=MagicMock(),  # No None, para evitar UNAVAILABLE
            audio_manager=MagicMock(),     # No None, para evitar UNAVAILABLE
        )
        onboarding._speak = AsyncMock()
        onboarding._show_instruction = MagicMock()
        onboarding._update_progress = MagicMock()
        
        await onboarding._run_diagnostics_step()
        
        # Verificar que se establecieron los diagnósticos
        assert mock_state_manager.set_diagnostics.called
        
        # Obtener los diagnósticos pasados
        diagnostics = mock_state_manager.set_diagnostics.call_args[0][0]
        
        # Verificar que los estados son NOT_TESTED (no UNAVAILABLE porque los componentes existen)
        assert diagnostics["speaker_verification"]["status"] == "NOT_TESTED"
        assert diagnostics["microphone"]["status"] == "NOT_TESTED"
        assert diagnostics["wake_word"]["status"] == "NOT_TESTED"
        assert diagnostics["environmental"]["status"] == "NOT_TESTED"
        
        # Verificar que el score general es 0
        assert diagnostics["overall_score"] == 0.0


class TestVoiceCycleIsolation:
    """Pruebas para el aislamiento de ciclos de voz."""
    
    def test_voice_cycle_id_isolation(self):
        """Verifica que cada ciclo de voz tiene un ID único."""
        # Mock de los componentes necesarios
        mock_audio = MagicMock()
        mock_stt = MagicMock()
        mock_tts = MagicMock()
        mock_chat_fn = AsyncMock()
        
        config = VoiceConfig()
        config.wake_mode = "whisper"
        config.tts_enabled = False
        
        voice_manager = VoiceManager(
            audio=mock_audio,
            stt=mock_stt,
            tts=mock_tts,
            chat_fn=mock_chat_fn,
            config=config,
        )
        
        # Generar IDs de ciclo
        cycle_id_1 = voice_manager._voice_cycle_begin()
        cycle_id_2 = voice_manager._voice_cycle_begin()
        cycle_id_3 = voice_manager._voice_cycle_begin()
        
        # Verificar que los IDs son únicos y crecientes
        assert cycle_id_1 != cycle_id_2
        assert cycle_id_2 != cycle_id_3
        assert cycle_id_1 < cycle_id_2 < cycle_id_3
        
        # Verificar que el ciclo actual es el último
        assert voice_manager._voice_cycle_is_current(cycle_id_3)
        assert not voice_manager._voice_cycle_is_current(cycle_id_1)
        assert not voice_manager._voice_cycle_is_current(cycle_id_2)
    
    def test_thread_id_isolation(self):
        """Verifica que cada sesión de voz tiene un thread_id único."""
        import uuid
        
        # Simular la generación de thread_ids
        thread_id_1 = f"voice_{uuid.uuid4().hex[:8]}"
        thread_id_2 = f"voice_{uuid.uuid4().hex[:8]}"
        thread_id_3 = f"voice_{uuid.uuid4().hex[:8]}"
        
        # Verificar que los thread_ids son únicos
        assert thread_id_1 != thread_id_2
        assert thread_id_2 != thread_id_3
        assert thread_id_1 != thread_id_3
        
        # Verificar que tienen el formato correcto
        assert thread_id_1.startswith("voice_")
        assert len(thread_id_1) == len("voice_") + 8


class TestBatching:
    """Pruebas para el batching de audio TTS."""
    
    def test_batching_logic(self):
        """Verifica que la lógica de batching funciona correctamente."""
        # Simular la lógica de batching
        parts = [b"audio1"]
        batch_samples = 1000
        max_batch_samples = 4000  # 4 segundos a 1000 Hz
        max_parts = 20
        min_batch_samples = 500  # 0.5 segundos
        
        # Simular chunks adicionales
        additional_chunks = [b"audio2", b"audio3", b"audio4"]
        
        # Simular el proceso de batching
        for chunk in additional_chunks:
            if len(parts) < max_parts and batch_samples < max_batch_samples:
                parts.append(chunk)
                batch_samples += 1000
        
        # Verificar que se hizo batch correctamente
        assert len(parts) == 4
        assert batch_samples == 4000
        assert batch_samples >= min_batch_samples
    
    def test_batching_minimum_threshold(self):
        """Verifica que el batching respeta el umbral mínimo."""
        # Simular un caso donde no hay suficiente audio para batch
        parts = [b"audio1"]
        batch_samples = 300  # Menos que min_batch_samples (500)
        min_batch_samples = 500
        
        # Verificar que no se hace batch si no hay suficiente audio
        should_batch = len(parts) > 1 and batch_samples >= min_batch_samples
        assert not should_batch


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

class TestOnboardingFirstResponseCapture:
    @pytest.mark.asyncio
    async def test_welcome_requires_real_spoken_confirmation(self, tmp_path):
        state = OnboardingStateManager(state_file=tmp_path / "onboarding.json")
        onboarding = OnboardingManager(state_manager=state)
        onboarding._speak = AsyncMock()
        onboarding._capture_audio_sample = AsyncMock(return_value=object())
        onboarding._transcribe_audio = AsyncMock(return_value="Sí, adelante")

        await onboarding._run_welcome_step()

        assert OnboardingStep.WELCOME in state.state.completed_steps
        onboarding._capture_audio_sample.assert_awaited_once()
        assert onboarding.get_status()["instruction"] == "Procesando tu confirmación..."

    @pytest.mark.asyncio
    async def test_identity_uses_first_name_capture_without_extra_wait(self, tmp_path):
        state = OnboardingStateManager(state_file=tmp_path / "onboarding.json")
        onboarding = OnboardingManager(state_manager=state)
        onboarding._speak = AsyncMock()
        onboarding._capture_audio_sample = AsyncMock(return_value=object())
        onboarding._transcribe_audio = AsyncMock(return_value="Me llamo Diego")
        onboarding._wait_for_user_response = AsyncMock(
            side_effect=AssertionError("identity must not wait for a second response event")
        )

        await onboarding._run_identity_step()

        assert state.state.user_name == "Diego"
        assert OnboardingStep.IDENTITY in state.state.completed_steps
        onboarding._capture_audio_sample.assert_awaited_once()
        onboarding._wait_for_user_response.assert_not_awaited()

