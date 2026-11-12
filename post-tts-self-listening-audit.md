# Auditoría: conversación espontánea después de TTS (auto-escucha)

**Fecha:** 8 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin implementación**

---

## 1. Causa raíz demostrada

**Escenario A: un segundo ciclo STT iniciado automáticamente por el bleed del propio TTS hacia el micrófono, con Whisper alucinando «Transcripción en español.» sobre audio no-voz.**

Evidencia en `data/jarvis.db` (tabla `messages`):

| id | rol | texto | hora |
|---|---|---|---|
| 875 | user | «El asistente se llama JARVIS.» | 23:01:44 |
| 876 | assistant | «¡Genial! Ya lo había recordado… El asistente se llama JARVIS…» | 23:01:48 |
| **877** | **user** | **«Transcripción en español.»** | **23:02:15** |
| 878 | assistant | «¡Claro que sí! La transcripción en español es un recordatorio importante…» | 23:02:18 |
| **879** | **user** | **«Transcripción en español.»** | **23:02:39** |
| 880 | assistant | «Ya lo había recordado, pero es siempre bueno repetirlo…» | 23:02:41 |
| 881 | user | «JARVIS, entonces puedes recordar cuál es mi plata favorito.» | 23:03:10 |

**«Transcripción en español.» no es una pregunta del usuario**: es la alucinación clásica de Whisper sobre audio no-voz (reverberación de parlantes, cola del TTS, ruido de sala). Dos ciclos consecutivos idénticos = **bucle de auto-escucha**: la respuesta de JARVIS sangra al mic → VAD dispara → Whisper alucina → nuevo ciclo → su respuesta vuelve a sangrar → segundo ciclo.

## 2. Configuración relevante (vía `/voice/status`)

- `conversation_mode = true` → tras `turn_ended`, `_idle_state()` = **LISTENING** (micrófono abierto de forma continua, sin wake word).
- `wake_mode = manual` → el wake word no interviene; el ciclo se abre por VAD.
- `echo_tail_ms = 400` → solo 400 ms de protección anti-eco tras el TTS.
- `state = disabled` (voz apagada al momento de la consulta).

## 3. Cronología del mecanismo

```
23:01:44  usuario: «El asistente se llama JARVIS.»
23:01:48  JARVIS responde (4 fragmentos, ~12 s de audio TTS)
          → tts_completed → echo_window_open (400 ms) → turn_ended
          → conversation_mode → LISTENING (mic abierto)
23:02:15  bleed/reverb del TTS (o cola del parlante) activa VAD
          → segmento capturado → Whisper alucina «Transcripción en español.»
          → ciclo STT espontáneo → JARVIS responde (23:02:18)
          → su respuesta vuelve a sangrar al mic
23:02:39  segundo ciclo idéntico «Transcripción en español.» → responde (23:02:41)
23:03:10  el usuario retoma el control con una pregunta real
```

Los eventos de `cycle_log` de esos dos ciclos ya fueron desplazados (el log conserva los últimos ~200 eventos), pero la DB es concluyente: dos mensajes `user` con la misma alucinación de Whisper, sin intervención humana.

## 4. Componente responsable

- **`backend/voice/manager.py`**:
  - `_on_audio_block` (l.627-633): en LISTENING/STANDBY el mic captura; los segmentos se descartan solo si `_last_speech_start_ts < _echo_until` (ventana de 400 ms).
  - `_worker_loop` (l.684-700): `listen_timeout_s` solo expira LISTENING por tiempo, no por eco.
  - `_idle_state()`: con `conversation_mode=true` devuelve LISTENING → escucha continua.
- **STT (Whisper)**: alucina «Transcripción en español.» sobre audio no-voz; no hay filtro de alucinaciones ni umbral de confianza.
- **`echo_tail_ms=400`**: insuficiente para la cola de reverberación de la sala/parlantes (puede durar segundos).

## 5. Hipótesis ordenadas por evidencia

1. **Bleed del TTS → VAD → Whisper alucina** (demostrada por DB: dos «Transcripción en español.» consecutivos).
2. Falso wake word por la palabra «JARVIS» en la propia respuesta — **descartada**: `wake_mode=manual` y `conversation_mode=true` no requieren wake word; además `wake_ack_played` no aparece.
3. Continuación del LLM en el mismo turno — **descartada**: `response_done` con `fragments` completo y `voice_cycle_completed` antes de cada ciclo espontáneo.
4. TTS que no se detuvo — **descartada**: `tts_completed` y todos los `tts_chunk_played` registrados.

## 6. Corrección mínima recomendada

**Dos medidas complementarias (elegir una o ambas):**

- **A. Ampliar la ventana anti-eco post-TTS**: subir `echo_tail_ms` de 400 ms a ~1500-2500 ms (o hacerla proporcional a la duración del último chunk). Cubre la cola de reverb del bleed. Riesgo: retrasa la escucha real del usuario tras cada respuesta.
- **B. Filtro de alucinaciones STT**: descartar transcripciones que sean alucinaciones conocidas de Whisper («transcripción en español», «subtítulos», «gracias por ver», etc.) cuando el segmento sea corto o de baja energía. No afecta al wake word ni a la escucha legítima. Riesgo: filtrar una frase real idéntica (improbable).

Recomendación: **B primero** (quirúrgica, sin afectar latencia de escucha) + **A como refuerzo** si el bleed persiste.

## 7. Riesgos de afectar wake word / escucha / barge-in

- Ampliar `echo_tail_ms`: el usuario que hable inmediatamente tras la respuesta podría ser ignorado hasta que expire la ventana → mitigar con valor moderado (~1.5 s) y/o VAD energy gate.
- Filtro de alucinaciones: si el usuario dice literalmente «transcripción en español» como pregunta real, se descartaría → aceptable (frase sin valor conversacional).
- No tocar `conversation_mode` ni `listen_timeout_s`: son configuración del usuario.

## 8. Pruebas necesarias

1. **Unitario**: `_on_audio_block`/`_worker_loop` con segmento cuya transcripción sea «Transcripción en español.» → no inicia ciclo (filtro).
2. **Unitario**: segmento con transcripción legítima tras `echo_tail_ms` → ciclo normal.
3. **Integración**: simular bleed post-TTS (segmento de ruido) → Whisper devuelve alucinación → filtrada → sin `chat_started`.
4. **Regresión**: suite de voz completa + `test_e5_stage5e` (anti-eco) + `test_e6_m1_1_voice_progress`.
5. **Validación física**: repetir la pregunta «El asistente se llama JARVIS.» y verificar que NO aparecen ciclos «Transcripción en español.» en la DB.

## 9. Instrumentación que falta

El `cycle_log` (últimos ~200 eventos) desplazó los eventos de los ciclos espontáneos. Para reproducir y demostrar el problema haría falta:
- Log persistente (no solo en memoria) de `speech_detected`, `speech_ended`, `stt_completed` con texto y energía del segmento.
- Registrar la duración y energía RMS del segmento que produjo la alucinación (para distinguir bleed de voz real).
- Exponer `echo_until` y `_last_speech_start_ts` en el ciclo para verificar la ventana anti-eco.

**Detenido. Sin implementación. Esperando autorización.**
