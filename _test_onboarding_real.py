"""Test completo del sistema de onboarding con captura real de audio."""

import asyncio
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

# Asegurar que el proyecto está en el path
sys.path.insert(0, str(Path(__file__).parent))

from backend.voice.onboarding.manager import OnboardingManager
from backend.voice.onboarding.state import OnboardingStateManager, OnboardingStep
from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfileManager
from backend.voice.vad.silero import SileroVAD
from backend.voice.audio import AudioManager


async def test_onboarding_with_real_audio():
    """Prueba el sistema completo de onboarding con audio real."""
    print("=" * 80)
    print("TEST: Sistema de Onboarding con Audio Real")
    print("=" * 80)
    
    # Inicializar componentes
    print("\n1. Inicializando componentes...")
    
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
    
    # Inicializar onboarding manager
    onboarding_manager = OnboardingManager(
        audio_manager=audio_manager,
        speaker_verifier=speaker_verifier,
        speaker_profile_manager=speaker_profile_manager,
        vad=vad,
        state_manager=state_manager,
    )
    
    print("   [OK] Onboarding Manager inicializado")
    
    # Configurar callbacks
    def progress_callback(progress: float, message: str):
        print(f"   [PROGRESS] {progress:.1f}% - {message}")
    
    def instruction_callback(instruction: str):
        print(f"   [INSTRUCTION] {instruction}")
    
    def error_callback(error: str):
        print(f"   [ERROR] {error}")
    
    onboarding_manager.set_progress_callback(progress_callback)
    onboarding_manager.set_instruction_callback(instruction_callback)
    onboarding_manager.set_error_callback(error_callback)
    
    # Verificar estado inicial
    print("\n2. Verificando estado inicial...")
    status = onboarding_manager.get_status()
    print(f"   Estado: {status['status']}")
    print(f"   Paso actual: {status['current_step']}")
    print(f"   Progreso: {status['progress_percent']}%")
    print(f"   Es primera ejecución: {status['is_first_run']}")
    
    # Listar dispositivos de audio
    print("\n3. Dispositivos de audio disponibles:")
    devices = audio_manager.list_devices()
    input_devices = [d for d in devices if d.max_input_channels > 0]
    
    for i, device in enumerate(input_devices[:5]):
        print(f"   {i+1}. {device.name} ({device.max_input_channels} channels, {device.default_samplerate:.0f} Hz)")
    
    if not input_devices:
        print("   [ERROR] No se encontraron dispositivos de entrada")
        return
    
    # Seleccionar primer dispositivo
    selected_device = input_devices[0]
    print(f"\n   Dispositivo seleccionado: {selected_device.name}")
    
    # Configurar dispositivo
    audio_manager.set_devices(input_device=selected_device.index)
    
    # Iniciar onboarding
    print("\n4. Iniciando onboarding...")
    print("   INSTRUCCIONES:")
    print("   - Sigue las instrucciones en pantalla")
    print("   - Habla claramente cuando se te pida")
    print("   - El proceso tomará varios minutos")
    print("   - Presiona Ctrl+C para cancelar")
    
    try:
        result = await onboarding_manager.start_onboarding()
        
        print(f"\n5. Resultado del onboarding:")
        print(f"   Éxito: {result.success}")
        print(f"   Mensaje: {result.message}")
        if result.error:
            print(f"   Error: {result.error}")
        
        # Verificar estado final
        print("\n6. Verificando estado final...")
        final_status = onboarding_manager.get_status()
        print(f"   Estado: {final_status['status']}")
        print(f"   Paso actual: {final_status['current_step']}")
        print(f"   Progreso: {final_status['progress_percent']}%")
        print(f"   Completado: {final_status['is_completed']}")
        
        # Verificar hablantes registrados
        print("\n7. Verificando hablantes registrados...")
        speakers = speaker_profile_manager.list_profiles()
        print(f"   Hablantes registrados: {len(speakers)}")
        for speaker in speakers:
            print(f"   - {speaker.name} (ID: {speaker.speaker_id})")
            print(f"     Primario: {speaker.is_primary}")
            print(f"     Autorizado: {speaker.is_authorized}")
        
        # Verificar diagnósticos
        print("\n8. Verificando diagnósticos...")
        state = onboarding_manager.state
        if state.diagnostics:
            print(f"   Diagnósticos disponibles: {len(state.diagnostics)}")
            for key, value in state.diagnostics.items():
                print(f"   - {key}: {value}")
        else:
            print("   No hay diagnósticos disponibles")
        
        # Verificar resultados de pruebas
        print("\n9. Verificando resultados de pruebas...")
        if state.test_results:
            print(f"   Resultados de pruebas: {len(state.test_results)}")
            for test_name, result in state.test_results.items():
                print(f"   - {test_name}: {result}")
        else:
            print("   No hay resultados de pruebas")
        
    except KeyboardInterrupt:
        print("\n   [INTERRUPTED] Onboarding cancelado por el usuario")
        onboarding_manager.reset_onboarding()
    except Exception as exc:
        print(f"\n   [ERROR] Error durante el onboarding: {exc}")
        import traceback
        traceback.print_exc()
    
    print("\n" + "=" * 80)
    print("TEST COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(test_onboarding_with_real_audio())
