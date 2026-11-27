# Audio universal JARVIS — contrato multiplataforma

## Objetivo
JARVIS debe poder conversar con micrófonos comunes: integrado de notebook,
auriculares con cable/Bluetooth, USB, iPhone y Android. No exige marca, ganancia
fija ni GPU. La biometría falla de manera segura cuando falta evidencia.

## Separar hardware, señal e inteligencia

1. Adaptadores de captura por plataforma: PortAudio/sounddevice para Windows,
   macOS y Linux; futuro AVAudioEngine en iOS y AudioRecord en Android;
   transporte remoto únicamente mediante conexión autenticada y consentimiento.
2. Contrato común: frames PCM mono float32, frecuencia declarada, timestamp
   monotónico, información de continuidad y metadatos de dispositivo. Se
   remuestrea a 16 kHz en los servicios STT y ECAPA (AEC puede requerir otra
   frecuencia y una referencia far-end separada).
3. Acondicionamiento independiente de marcas: mono sin cancelación de fase,
   control de clipping, voz por VAD entrenado, AEC/NS/AGC según dispositivo.
   No aplicar ganancia fija sin mediciones, ni borrar el inicio de la voz.
4. Servicios de voz: wake, Whisper, biometría, LLM, TTS. Nunca deben utilizar
   nombres o índices del micrófono para tomar decisiones de identidad.
5. Desconexión: reportar el dispositivo efectivo, elegir fallback controlado
   y nunca cambiar silenciosamente de micrófono en medio de la biometría.

## Seguridad de identidad y robustez

- Un perfil corresponde a un HABLANTE, no al periférico. Cambiar de notebook
  no borra ni invalida automáticamente el identificador del hablante.
- No reducir umbrales de seguridad sin datos de falsos rechazos y falsos
  positivos en usuarios legítimos y hablantes impostores.
- RMS no es VAD: ruido de ventilador o una TV puede ser fuerte; no aceptarlo
  como voz humana ni como confirmación biométrica.
- Primera implementación: backend.voice.speaker.portable_audio ofrece
  diagnósticos escalares y un recorte por energía de bordes exclusivamente
  para comparación diagnóstica cuando una muestra no supera el umbral.
  No cambia el resultado PASS/FAIL; no guarda PCM, voz ni embeddings.
- Si el análisis indica diferencias, evaluar después Silero VAD y
  normalización consistente de registro y verificación, además de pruebas
  multi-dispositivo con impostores, antes de activar nuevos criterios.
- Permitir muestras adicionales voluntarias para robustez si el usuario
  quiere, sin exigir registrar cinco frases por cada dispositivo.

## Qué está y qué no

Disponible: audio desktop y resampling, ECAPA-TDNN, AEC existente, estado
biométrico persistente, diagnósticos portables no intrusivos.

Pendiente: adaptadores y aplicaciones iOS/Android, transporte remoto seguro,
mediciones FAR/FRR por dispositivo y VAD de voz validado en entrenamiento/
verificación. No prometer equivalencia en ambientes extremos.

## Matriz de pruebas necesaria

Equipos: Intel/Realtek integrado, micrófono USB, auriculares cableados,
Bluetooth, iPhone y Android. Condiciones: habitación silenciosa, calle,
ventilador, TTS sonando con AEC, distancia normal/larga, 16/44.1/48 kHz.
Criterios: STT, activación, latencia, verificación genuina, rechazo impostor,
persistencia del perfil tras reiniciar y privacidad del audio. No convertir
una muestra fallida en aprobada por un cambio experimental sin validación.
