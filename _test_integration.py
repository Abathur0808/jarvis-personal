"""Test de integración del sistema de onboarding y Voice Engine Manager."""

import asyncio
import sys
from pathlib import Path

# Asegurar que el proyecto está en el path
sys.path.insert(0, str(Path(__file__).parent))

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfileManager
from backend.voice.vad.silero import SileroVAD
from backend.voice.audio import AudioManager
from backend.voice.engine_manager import VoiceEngineManager, EngineType


async def test_integration():
    """Prueba la integración completa del sistema."""
    print("=" * 80)
    print("TEST: Integración Completa del Sistema")
    print("=" * 80)
    
    # 1. Inicializar Voice Engine Manager
    print("\n1. Inicializando Voice Engine Manager...")
    try:
        engine_manager = VoiceEngineManager()
        print("   [OK] Voice Engine Manager inicializado")
        
        # Mostrar configuración de motores
        engines = engine_manager.get_all_engines()
        print(f"   Motores configurados: {len(engines)}")
        for engine_type, config in engines.items():
            print(f"     - {engine_type.value}: {config.runtime.value} en {config.device}")
    except Exception as exc:
        print(f"   [ERROR] Error inicializando Voice Engine Manager: {exc}")
        return
    
    # 2. Inicializar componentes de onboarding
    print("\n2. Inicializando componentes de onboarding...")
    
    try:
        vad = SileroVAD(sample_rate=16000, threshold=0.5)
        print("   [OK] VAD inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error VAD: {exc}")
        return
    
    try:
        speaker_verifier = SpeakerVerifier(
            device="auto",
            threshold=0.5,
            model_cache_dir=Path("data/speaker_models"),
        )
        print("   [OK] Speaker Verifier inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error Speaker Verifier: {exc}")
        return
    
    try:
        speaker_profile_manager = SpeakerProfileManager(
            profiles_dir=Path("data/speaker_profiles")
        )
        print("   [OK] Speaker Profile Manager inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error Speaker Profile Manager: {exc}")
        return
    
    try:
        state_manager = OnboardingStateManager()
        print("   [OK] State Manager inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error State Manager: {exc}")
        return
    
    try:
        audio_manager = AudioManager(sample_rate=16000, block_size=512)
        print("   [OK] Audio Manager inicializado")
    except Exception as exc:
        print(f"   [ERROR] Error Audio Manager: {exc}")
        return
    
    # 3. Inicializar Onboarding Manager
    print("\n3. Inicializando Onboarding Manager...")
    onboarding_manager = OnboardingManager(
        audio_manager=audio_manager,
        speaker_verifier=speaker_verifier,
        speaker_profile_manager=speaker_profile_manager,
        vad=vad,
        state_manager=state_manager,
    )
    print("   [OK] Onboarding Manager inicializado")
    
    # 4. Configurar callbacks
    def progress_callback(progress: float, message: str):
        print(f"   [PROGRESS] {progress:.1f}% - {message}")
    
    def instruction_callback(instruction: str):
        print(f"   [INSTRUCTION] {instruction}")
    
    def error_callback(error: str):
        print(f"   [ERROR] {error}")
    
    onboarding_manager.set_progress_callback(progress_callback)
    onboarding_manager.set_instruction_callback(instruction_callback)
    onboarding_manager.set_error_callback(error_callback)
    
    # 5. Verificar estado inicial
    print("\n4. Verificando estado inicial...")
    status = onboarding_manager.get_status()
    print(f"   Estado: {status['status']}")
    print(f"   Paso actual: {status['current_step']}")
    print(f"   Progreso: {status['progress_percent']}%")
    print(f"   Es primera ejecución: {status['is_first_run']}")
    
    # 6. Verificar configuración de motores según hardware
    print("\n5. Verificando configuración de motores según hardware...")
    hardware = engine_manager.get_hardware_capabilities()
    if hardware:
        print(f"   Perfil de hardware: {engine_manager.get_hardware_profile()}")
        print(f"   GPU dedicada: {hardware.gpu_dedicated}")
        print(f"   CUDA disponible: {hardware.cuda_available}")
        print(f"   VRAM: {hardware.gpu_vram_gb:.1f} GB" if hardware.gpu_vram_gb else "   VRAM: N/A")
        
        # Verificar que los motores están configurados correctamente
        speaker_config = engine_manager.get_engine_config(EngineType.SPEAKER_VERIFICATION)
        if speaker_config:
            print(f"   Speaker Verification: {speaker_config.runtime.value} en {speaker_config.device}")
        
        vad_config = engine_manager.get_engine_config(EngineType.VAD)
        if vad_config:
            print(f"   VAD: {vad_config.runtime.value} en {vad_config.device}")
        
        stt_config = engine_manager.get_engine_config(EngineType.STT)
        if stt_config:
            print(f"   STT: {stt_config.runtime.value} en {stt_config.device} ({stt_config.model_name})")
    
    # 7. Simular inicio de onboarding (sin audio real para test)
    print("\n6. Simulando inicio de onboarding...")
    print("   NOTA: Este test no captura audio real para evitar interferencias.")
    print("   En producción, el onboarding capturará audio real del usuario.")
    
    # Marcar algunos pasos como completados para simular progreso
    state_manager.update_step(OnboardingStep.WELCOME)
    state_manager.mark_step_completed(OnboardingStep.WELCOME)
    
    state_manager.update_step(OnboardingStep.IDENTITY)
    state_manager.set_user_info("Usuario de Prueba", "user_test_123")
    state_manager.mark_step_completed(OnboardingStep.IDENTITY)
    
    state_manager.update_step(OnboardingStep.BIOMETRIC_TRAINING)
    state_manager.set_primary_speaker("speaker_user_test_123")
    state_manager.add_registered_speaker("speaker_user_test_123")
    state_manager.mark_step_completed(OnboardingStep.BIOMETRIC_TRAINING)
    
    state_manager.update_step(OnboardingStep.MICROPHONE_SETUP)
    state_manager.set_devices(input_device="0", output_device="0")
    state_manager.mark_step_completed(OnboardingStep.MICROPHONE_SETUP)
    
    state_manager.update_step(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
    state_manager.set_test_result("environmental_calibration", {
        "ambient_noise": {"level": "low", "rms": 0.005},
        "voice_capture": {"quality": "good", "rms": 0.05},
        "signal_to_noise_ratio": 10.0,
    })
    state_manager.mark_step_completed(OnboardingStep.ENVIRONMENTAL_CALIBRATION)
    
    state_manager.update_step(OnboardingStep.WAKE_WORD_SETUP)
    state_manager.set_test_result("wake_word_setup", {
        "detection_rate": 0.85,
        "successful_detections": 4,
        "total_attempts": 5,
    })
    state_manager.mark_step_completed(OnboardingStep.WAKE_WORD_SETUP)
    
    state_manager.update_step(OnboardingStep.RESISTANCE_TESTS)
    state_manager.set_test_result("resistance_tests", {
        "user_only": {"is_verified": True, "confidence": 0.95},
        "user_with_noise": {"is_verified": True, "confidence": 0.88},
        "different_voice": {"is_verified": False, "confidence": 0.30},
        "jarvis_speaking": {"is_verified": False, "confidence": 0.25},
    })
    state_manager.mark_step_completed(OnboardingStep.RESISTANCE_TESTS)
    
    state_manager.update_step(OnboardingStep.DIAGNOSTICS)
    state_manager.set_diagnostics({
        "speaker_verification": {"status": "operational", "confidence": 0.92},
        "microphone": {"status": "operational", "quality": "good"},
        "wake_word": {"status": "operational", "detection_rate": 0.85},
        "environmental": {"status": "calibrated", "noise_level": "low"},
        "overall_score": 0.88,
        "recommendations": ["Configuración optimizada"],
    })
    state_manager.mark_step_completed(OnboardingStep.DIAGNOSTICS)
    
    state_manager.update_step(OnboardingStep.COMPLETION)
    state_manager.mark_step_completed(OnboardingStep.COMPLETION)
    state_manager.complete_onboarding()
    
    print("   [OK] Onboarding simulado completado")
    
    # 8. Verificar estado final
    print("\n7. Verificando estado final...")
    final_status = onboarding_manager.get_status()
    print(f"   Estado: {final_status['status']}")
    print(f"   Paso actual: {final_status['current_step']}")
    print(f"   Progreso: {final_status['progress_percent']}%")
    print(f"   Completado: {final_status['is_completed']}")
    
    # 9. Verificar hablantes registrados
    print("\n8. Verificando hablantes registrados...")
    speakers = speaker_profile_manager.list_profiles()
    print(f"   Hablantes registrados: {len(speakers)}")
    for speaker in speakers:
        print(f"   - {speaker.name} (ID: {speaker.speaker_id})")
    
    # 10. Verificar diagnósticos
    print("\n9. Verificando diagnósticos...")
    state = onboarding_manager.state
    if state.diagnostics:
        print(f"   Score general: {state.diagnostics.get('overall_score', 0):.2f}")
        print(f"   Recomendaciones: {len(state.diagnostics.get('recommendations', []))}")
    
    print("\n" + "=" * 80)
    print("TEST COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(test_integration())
