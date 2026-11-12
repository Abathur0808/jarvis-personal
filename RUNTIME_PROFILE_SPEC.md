# Especificación de Perfil de Ejecución

## RuntimeProfile

Representa un perfil de ejecución basado en capacidades detectadas del entorno.

### Propósito

Los perfiles de ejecución permiten que JARVIS se adapte automáticamente a diferentes entornos, optimizando el rendimiento y la compatibilidad según las capacidades disponibles.

### Campos

#### Identificación
- `profile_id` (str): ID único del perfil (generado automáticamente)
- `profile_name` (str): Nombre descriptivo del perfil
- `version` (str): Versión del perfil (default: "1.0")

#### Configuración de Audio
- `sample_rate` (int): Frecuencia de muestreo en Hz (default: 16000)
- `block_size` (int): Tamaño de bloque en muestras (default: 512)
- `channels` (int): Número de canales (default: 1)
- `format` (AudioFormat): Formato de audio (default: FLOAT32)

#### Configuración de Procesamiento
- `vad_threshold_start` (float): Umbral RMS para inicio de voz (default: 0.015)
- `vad_threshold_end` (float): Umbral RMS para fin de voz (default: 0.008)
- `vad_silence_ms` (int): Milisegundos de silencio para fin de habla (default: 900)

#### Configuración de STT
- `stt_model_size` (str): Tamaño del modelo Whisper (tiny, base, small, medium, large)
- `stt_device` (str): Dispositivo de ejecución (auto, cpu, cuda)
- `stt_compute_type` (str): Tipo de cómputo (auto, int8, float16, float32)

#### Configuración de TTS
- `tts_provider` (str): Proveedor de TTS (fish, edge, piper)
- `tts_voice` (str): Voz de TTS a usar

#### Configuración de LLM
- `llm_model` (str): Modelo de lenguaje a usar
- `llm_context_size` (int): Tamaño del contexto en tokens

#### Configuración de Rendimiento
- `max_concurrent_streams` (int): Máximo de streams de audio concurrentes
- `buffer_size_multiplier` (float): Multiplicador del tamaño de buffer

#### Metadatos
- `created_at` (float): Timestamp de creación (Unix time)
- `environment_hash` (str): Hash del entorno que generó el perfil

### Generación de Perfiles

Los perfiles se generan automáticamente basándose en:

1. **Memoria disponible**:
   - < 4 GB: Modelo tiny, contexto 2048, buffer 0.5x
   - < 8 GB: Modelo base, contexto 3072, buffer 0.75x
   - >= 8 GB: Modelo small, contexto 4096, buffer 1.0x

2. **GPU disponible**:
   - Con GPU: stt_device="cuda", stt_compute_type="float16"
   - Sin GPU: stt_device="cpu", stt_compute_type="int8"

3. **Plataforma**:
   - iOS/Android: block_size=256, max_concurrent_streams=1
   - Desktop: block_size=512, max_concurrent_streams=1

4. **CPU**:
   - < 2 núcleos: stt_model_size="tiny", max_concurrent_streams=1
   - >= 2 núcleos: Configuración normal

### Persistencia

Los perfiles se guardan en `profiles/` como archivos JSON:
- `profile_{hash}.json`: Archivo del perfil
- El hash se genera a partir de características del entorno

### Uso

```python
from backend.voice.universal import SystemRuntimeProfileManager, SystemEnvironmentDiscovery

# Descubrir entorno
discovery = SystemEnvironmentDiscovery()
env = discovery.discover_environment()

# Generar perfil
manager = SystemRuntimeProfileManager()
profile = manager.generate_profile(env)

# Usar perfil
print(f"Sample rate: {profile.sample_rate}")
print(f"STT model: {profile.stt_model_size}")
print(f"STT device: {profile.stt_device}")

# Guardar y cargar
manager.save_profile(profile)
loaded = manager.load_profile(profile.profile_id)
```

### Personalización

Los perfiles pueden ser personalizados manualmente:

```python
profile = RuntimeProfile(
    profile_id="custom_profile",
    profile_name="Custom High Performance",
    sample_rate=48000,
    block_size=1024,
    stt_model_size="large",
    stt_device="cuda",
    stt_compute_type="float16",
    llm_context_size=8192,
)
```

### Validación

Los perfiles deben ser validados antes de usar:
- Sample rate debe ser soportado por el dispositivo
- Block size debe estar dentro de los límites del dispositivo
- STT model debe ser compatible con el hardware
- TTS provider debe estar disponible

### Versionado

Los perfiles incluyen versión para permitir evolución:
- Cambios menores: Incrementar versión menor (1.0 -> 1.1)
- Cambios mayores: Incrementar versión mayor (1.0 -> 2.0)

### Compatibilidad

Los perfiles son compatibles entre versiones si:
- Los campos obligatorios no cambian
- Los nuevos campos tienen valores por defecto
- Los campos eliminados se marcan como deprecated
