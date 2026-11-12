"""Test completo del sistema de speaker verification con audio real."""

import asyncio
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

# Asegurar que el proyecto está en el path
sys.path.insert(0, str(Path(__file__).parent))

from backend.voice.speaker.verification import SpeakerVerifier
from backend.voice.speaker.profiles import SpeakerProfileManager
from backend.voice.vad.silero import SileroVAD


async def test_speaker_verification():
    """Prueba el sistema de verificación de hablantes."""
    print("=" * 80)
    print("TEST: Sistema de Verificación de Hablantes")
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
    
    # Listar dispositivos de audio
    print("\n2. Dispositivos de audio disponibles:")
    devices = sd.query_devices()
    input_devices = [d for d in devices if d['max_input_channels'] > 0]
    
    for i, device in enumerate(input_devices[:5]):  # Mostrar primeros 5
        print(f"   {i}: {device['name']} (channels: {device['max_input_channels']})")
    
    if not input_devices:
        print("   [ERROR] No se encontraron dispositivos de entrada")
        return
    
    # Seleccionar primer dispositivo de entrada
    selected_device = input_devices[0]
    device_index = devices.index(selected_device)
    print(f"\n   Dispositivo seleccionado: {selected_device['name']} (index: {device_index})")
    
    # Configuración de captura
    sample_rate = 16000
    duration = 3.0  # 3 segundos por muestra
    num_samples = int(sample_rate * duration)
    
    # Paso 1: Registrar hablante
    print("\n3. Registrando hablante...")
    print("   INSTRUCCIONES:")
    print("   1. Habla claramente durante 3 segundos")
    print("   2. Di: 'Hola JARVIS, soy yo'")
    print("   3. Mantén una distancia normal del micrófono")
    print("   4. Presiona Enter para comenzar...")
    
    input("   Presiona Enter para comenzar la grabación...")
    
    # Capturar audio
    print("   Grabando...")
    audio_data = sd.rec(
        num_samples,
        samplerate=sample_rate,
        channels=1,
        dtype='float32',
        device=device_index
    )
    sd.wait()  # Esperar a que termine la grabación
    
    audio_array = audio_data.flatten()
    print(f"   Grabación completada: {len(audio_array)} samples")
    
    # Verificar calidad del audio
    rms = np.sqrt(np.mean(audio_array ** 2))
    peak = np.max(np.abs(audio_array))
    print(f"   Calidad del audio:")
    print(f"     RMS: {rms:.4f}")
    print(f"     Peak: {peak:.4f}")
    
    if rms < 0.01:
        print("   [WARNING] Audio muy bajo, puede haber problemas de captura")
    
    # Registrar hablante
    speaker_id = f"test_speaker_{int(time.time())}"
    try:
        speaker_embedding = speaker_verifier.register_speaker(
            speaker_id=speaker_id,
            audio_samples=[audio_array],
            sample_rate=sample_rate,
        )
        print(f"   [OK] Hablante registrado: {speaker_id}")
        print(f"     Muestras: {speaker_embedding.sample_count}")
        print(f"     Calidad: {speaker_embedding.quality_score:.3f}")
    except Exception as exc:
        print(f"   [ERROR] Error al registrar hablante: {exc}")
        return
    
    # Crear perfil
    speaker_profile_manager.create_profile(
        speaker_id=speaker_id,
        name="Usuario de Prueba",
        is_primary=True,
    )
    print(f"   [OK] Perfil creado para {speaker_id}")
    
    # Paso 2: Verificar hablante
    print("\n4. Verificando hablante...")
    print("   INSTRUCCIONES:")
    print("   1. Habla nuevamente durante 3 segundos")
    print("   2. Di la misma frase: 'Hola JARVIS, soy yo'")
    print("   3. Presiona Enter para comenzar...")
    
    input("   Presiona Enter para comenzar la verificación...")
    
    # Capturar audio de verificación
    print("   Grabando...")
    audio_data = sd.rec(
        num_samples,
        samplerate=sample_rate,
        channels=1,
        dtype='float32',
        device=device_index
    )
    sd.wait()
    
    audio_array = audio_data.flatten()
    print(f"   Grabación completada: {len(audio_array)} samples")
    
    # Verificar hablante
    try:
        result = speaker_verifier.verify_speaker(
            audio=audio_array,
            sample_rate=sample_rate,
            threshold=0.5,
        )
        
        print(f"   Resultado de verificación:")
        print(f"     ¿Verificado?: {result.is_verified}")
        print(f"     Confianza: {result.confidence:.3f}")
        print(f"     Mejor coincidencia: {result.best_match_id}")
        print(f"     Score: {result.best_match_score:.3f}")
        print(f"     Umbral: {result.threshold:.3f}")
        
        if result.is_verified:
            print("   [OK] ¡Hablante verificado correctamente!")
        else:
            print("   [WARNING] Hablante no verificado (score bajo)")
    
    except Exception as exc:
        print(f"   [ERROR] Error en verificación: {exc}")
    
    # Paso 3: Probar con audio diferente (opcional)
    print("\n5. Prueba opcional: Verificar con audio diferente...")
    print("   INSTRUCCIONES:")
    print("   1. Di una frase diferente o habla de otra manera")
    print("   2. Presiona Enter para comenzar (o 's' para saltar)...")
    
    response = input("   Presiona Enter para continuar o 's' para saltar: ")
    
    if response.lower() != 's':
        print("   Grabando...")
        audio_data = sd.rec(
            num_samples,
            samplerate=sample_rate,
            channels=1,
            dtype='float32',
            device=device_index
        )
        sd.wait()
        
        audio_array = audio_data.flatten()
        
        try:
            result = speaker_verifier.verify_speaker(
                audio=audio_array,
                sample_rate=sample_rate,
                threshold=0.5,
            )
            
            print(f"   Resultado de verificación:")
            print(f"     ¿Verificado?: {result.is_verified}")
            print(f"     Confianza: {result.confidence:.3f}")
            print(f"     Mejor coincidencia: {result.best_match_id}")
            print(f"     Score: {result.best_match_score:.3f}")
            
            if result.is_verified:
                print("   [OK] Hablante verificado con audio diferente")
            else:
                print("   [INFO] Hablante no verificado con audio diferente (esperado)")
        
        except Exception as exc:
            print(f"   [ERROR] Error en verificación: {exc}")
    
    # Listar hablantes registrados
    print("\n6. Hablantes registrados:")
    profiles = speaker_profile_manager.list_profiles()
    for profile in profiles:
        print(f"   - {profile.name} (ID: {profile.speaker_id})")
        print(f"     Primario: {profile.is_primary}")
        print(f"     Autorizado: {profile.is_authorized}")
        print(f"     Creado: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(profile.created_at))}")
    
    print("\n" + "=" * 80)
    print("TEST COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    asyncio.run(test_speaker_verification())
