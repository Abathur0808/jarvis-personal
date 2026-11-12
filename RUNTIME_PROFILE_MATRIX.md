# Matriz de Perfiles de Ejecución

## Resumen

Este documento describe los perfiles de ejecución generados automáticamente por el `AdaptiveRuntimeProfileEngine` de MARK 7.13.

## Perfiles por Escenario

### PC de Alto Rendimiento (GPU NVIDIA + 32GB RAM)

```python
{
    "profile_id": "adaptive_abc12345",
    "profile_name": "Adaptive Profile (windows)",
    "sample_rate": 16000,
    "block_size": 512,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "small",
    "stt_device": "cuda",
    "stt_compute_type": "float16",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 4096,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 1.0,
}
```

**Justificación:**
- GPU NVIDIA con CUDA disponible
- 32GB RAM permite modelos más grandes
- Block size estándar para desktop
- Contexto LLM amplio para mejor comprensión

### PC de Gama Media (GPU AMD/Intel + 16GB RAM)

```python
{
    "profile_id": "adaptive_def67890",
    "profile_name": "Adaptive Profile (windows)",
    "sample_rate": 16000,
    "block_size": 512,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "small",
    "stt_device": "cpu",
    "stt_compute_type": "int8",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 4096,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 1.0,
}
```

**Justificación:**
- GPU AMD/Intel sin CUDA
- 16GB RAM suficiente para modelos medianos
- CPU para STT con int8 para eficiencia
- Contexto LLM estándar

### PC de Gama Baja (Sin GPU + 8GB RAM)

```python
{
    "profile_id": "adaptive_ghi12345",
    "profile_name": "Adaptive Profile (windows)",
    "sample_rate": 16000,
    "block_size": 512,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "base",
    "stt_device": "cpu",
    "stt_compute_type": "int8",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 3072,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 0.75,
}
```

**Justificación:**
- Sin GPU dedicada
- 8GB RAM requiere modelos más pequeños
- CPU para STT con int8
- Contexto LLM reducido
- Buffer reducido para ahorrar memoria

### PC con Poca RAM (< 4GB)

```python
{
    "profile_id": "adaptive_jkl67890",
    "profile_name": "Adaptive Profile (windows)",
    "sample_rate": 16000,
    "block_size": 512,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "tiny",
    "stt_device": "cpu",
    "stt_compute_type": "int8",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 2048,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 0.5,
}
```

**Justificación:**
- Memoria muy limitada
- Modelo tiny para STT
- Contexto LLM mínimo
- Buffer mínimo para ahorrar memoria
- Máximo 1 stream concurrente

### Entorno Móvil (Android/iOS)

```python
{
    "profile_id": "adaptive_mno12345",
    "profile_name": "Adaptive Profile (android)",
    "sample_rate": 16000,
    "block_size": 256,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "base",
    "stt_device": "cpu",
    "stt_compute_type": "int8",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 3072,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 0.75,
}
```

**Justificación:**
- Plataforma móvil detectada
- Block size más pequeño (256) para menor latencia
- Modelo base para equilibrio rendimiento/batería
- Contexto LLM moderado
- Buffer reducido para ahorrar memoria

### Entorno con Alta Presión de Memoria

```python
{
    "profile_id": "adaptive_pqr67890",
    "profile_name": "Adaptive Profile (windows)",
    "sample_rate": 16000,
    "block_size": 512,
    "channels": 1,
    "format": "float32",
    "vad_threshold_start": 0.015,
    "vad_threshold_end": 0.008,
    "vad_silence_ms": 900,
    "stt_model_size": "tiny",
    "stt_device": "cpu",
    "stt_compute_type": "int8",
    "tts_provider": "fish",
    "tts_voice": "default",
    "llm_model": "auto",
    "llm_context_size": 2048,
    "max_concurrent_streams": 1,
    "buffer_size_multiplier": 0.5,
}
```

**Justificación:**
- Alta presión de memoria detectada
- Modelo tiny para minimizar uso de memoria
- Contexto LLM mínimo
- Buffer mínimo
- Máximo 1 stream concurrente

## Matriz de Decisión

| Escenario | RAM | GPU | STT Model | STT Device | STT Compute | LLM Context | Block Size | Buffer Mult |
|-----------|-----|-----|-----------|------------|-------------|-------------|------------|-------------|
| Alto rendimiento | >= 16GB | NVIDIA CUDA | small | cuda | float16 | 4096 | 512 | 1.0 |
| Gama media | 8-16GB | AMD/Intel | small | cpu | int8 | 4096 | 512 | 1.0 |
| Gama baja | 4-8GB | Ninguna | base | cpu | int8 | 3072 | 512 | 0.75 |
| Poca RAM | < 4GB | Ninguna | tiny | cpu | int8 | 2048 | 512 | 0.5 |
| Móvil | 4-8GB | Integrada | base | cpu | int8 | 3072 | 256 | 0.75 |
| Alta presión | Variable | Variable | tiny | cpu | int8 | 2048 | 512 | 0.5 |

## Factores de Decisión

### Memoria
- **< 4GB**: tiny, contexto 2048, buffer 0.5x
- **4-8GB**: base, contexto 3072, buffer 0.75x
- **>= 8GB**: small, contexto 4096, buffer 1.0x

### GPU
- **NVIDIA CUDA**: device cuda, compute float16
- **AMD/Intel**: device cpu, compute int8
- **Sin GPU**: device cpu, compute int8

### Plataforma
- **Desktop**: block_size 512
- **Móvil**: block_size 256

### Presión de Memoria
- **Low**: buffer 1.0x
- **Medium**: buffer 0.75x
- **High/Critical**: buffer 0.5x

## Personalización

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
    max_concurrent_streams=2,
    buffer_size_multiplier=1.5,
)
```

## Validación

Los perfiles son validados antes de aplicar:
- Sample rate positivo
- Block size positivo
- Canales positivo
- STT model válido
- STT device válido
- STT compute type válido
- TTS provider válido
- Contexto LLM positivo
- Memoria disponible suficiente
- GPU disponible si se requiere CUDA

## Persistencia

Los perfiles se guardan en `profiles/` como archivos JSON:
- `profile_{hash}.json`: Archivo del perfil
- El hash se genera a partir de características del entorno

## Versionado

Los perfiles incluyen versión para permitir evolución:
- Cambios menores: Incrementar versión menor (1.0 -> 1.1)
- Cambios mayores: Incrementar versión mayor (1.0 -> 2.0)
