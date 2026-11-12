# Auditoría: Play/STT + contaminación de memoria (E6-M1.1)

**Fecha:** 8 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin implementación**

---

## Resumen ejecutivo

Los dos incidentes tienen **causas distintas pero encadenadas**:

- **Incidente A (Play → transcripción sin intervención)**: el botón Play **no controla la captura ni el STT**; en `wake_mode=manual` + `conversation_mode=true` el micrófono está siempre en LISTENING y el VAD segmenta audio ambiental de forma continua. Un segmento de ~1 s de audio no-voz (clic/ambiental/residual) fue transcrito por Whisper como «JARVIS.» y procesado como consulta.
- **Incidente B (memoria confundida)**: el LLM **alucinó/confabuló** «tu plato favorito es el otoño» a partir de una entrada degenerada («JARVIS.») y un contexto contaminado por fragmentos de mensajes FTS que mezclan «plato favorito» y «otoño». **La recuperación estructurada de memoria se comportó correctamente**: el recuerdo pendiente (id 19, `favorite:comida`) **nunca** se entregó al LLM; el aprobado (id 20, `favorite:estacion`) sí es recuperable legítimamente.

---

## INCIDENTE A — Play inicia transcripción sin intervención

### Evidencia (cycle_log, ciclo `cvc1`)

```
1794181919.52  speech_detected   state=listening
1794181920.58  speech_ended      state=listening   (segmento ~1.06 s)
1794181920.58  cycle_started     state=processing  turn=turn1
1794181920.58  stt_started
1794181924.29  stt_completed     text="JARVIS."    (STT 3.71 s — modelo frío)
1794181924.29  transcript_received text="JARVIS."
1794181924.29  chat_started
...            (LLM 11.6 s, TTS Fish WS, 3 fragmentos)
1794181946.82  voice_cycle_completed
1794181948.82  echo_window_open  ms=2000
1794181948.82  turn_ended
```

DB: mensaje 883 `user` = «JARVIS.» (23:52:04) → mensaje 884 `assistant` = «Sí, ya lo había recordado… tu plata favorito es el otoño…» (23:52:16).

### Qué hace exactamente el botón Play

- UI → `POST /voice/push-to-talk` → `VoiceManager.push_to_talk()` (`backend/voice/manager.py:556-560`):
  ```python
  def push_to_talk(self) -> None:
      if not self.state.is_listening():
          return
      self.state.set(VoiceState.LISTENING)
  ```
- **Solo fija el estado a LISTENING. No inicia captura, no resetea el VAD, no vacía la cola de segmentos, no arma ninguna bandera de «esperar nueva voz».**

### Estados del micrófono antes/después

- `wake_mode=manual` → `start()` pone `initial=LISTENING` (`manager.py:295-299`).
- `conversation_mode=true` → `_idle_state()` devuelve LISTENING (`manager.py:827-831`).
- **El micrófono está capturando de forma continua en LISTENING en todo momento** (`_on_audio_block` procesa cada bloque; VAD segmenta; los segmentos se encolan en `_segment_queue`).
- Play, por tanto, **no cambia nada**: el estado ya era LISTENING.

### Causa raíz demostrada

1. **Captura siempre activa**: en manual+conversation no hay gating; el VAD segmenta audio ambiental continuamente.
2. **Segmento no-voz**: `speech_detected` 919.52 → `speech_ended` 920.58 (~1.06 s) — audio de clic del botón, ruido ambiental o residual; **no hubo voz humana** (el usuario «no alcanzó a hablar»).
3. **Whisper alucinó «JARVIS.»** sobre ese audio no-voz (STT 3.7 s, modelo frío tras reinicio). «JARVIS.» **no está** en `_STT_HALLUCINATION_PHRASES` (solo «transcripción en español», «subtítulos», etc.) y `_valid_transcript` lo acepta (6 letras ≥ 2).
4. **Carrera/cola**: el segmento se encoló en `speech_ended` (920.58) y el worker lo procesó en la rama LISTENING → STT → chat. **Play no interviene en este camino**; el segmento se habría procesado igual sin pulsar Play.
5. **Play no espera nueva intervención**: no hay mecanismo que descarte segmentos capturados antes del clic ni que exija un `speech_start` posterior.

### Hipótesis no demostradas (evidencia faltante)

- **Timestamp exacto del clic en Play**: `push_to_talk` no emite evento de ciclo; no se puede correlacionar el clic con `speech_detected`. **Falta instrumentación** (evento `push_to_talk` con timestamp).
- **Contenido exacto del segmento** (clic vs. residual TTS vs. ruido): no se almacena audio; solo la transcripción «JARVIS.».
- **Si el segmento se capturó antes o después del clic**: sin el timestamp del clic no se puede saber; ambas posibilidades convergen en la misma causa raíz (captura siempre activa + STT sin gating).

### Archivos y funciones responsables

- `backend/voice/manager.py`:
  - `push_to_talk()` (l.556-560) — no resetea VAD ni vacía cola.
  - `_on_audio_block()` (l.614-678) — segmenta audio ambiental en LISTENING.
  - `_handle_segment()` (l.720-772) — rama LISTENING procesa cualquier segmento como consulta.
  - `_valid_transcript()` (l.801-825) — acepta «JARVIS.».
  - `_STT_HALLUCINATION_PHRASES` (l.768-775) — no incluye «jarvis» ni wake-word-only.
- `backend/api/main.py`: `voice_push_to_talk()` (l.912-916) — endpoint sin efectos secundarios.

---

## INCIDENTE B — Confusión de memoria

### Evidencia

- DB `memories`: id 19 `favorite:comida` = «la sopa de lasaña» **pending**; id 20 `favorite:estacion` = «el otoño» **approved**.
- DB `messages`: 881 user «…cuál es mi plata favorito.» → 882 assistant «…tu plata favorito es... (pausa) No, espera. No tengo información suficiente…» → 883 user «JARVIS.» → 884 assistant «…tu plata favorito es el otoño. ¿Es correcto?».
- `retrieve_for_context()` (`backend/memory/service.py:480-507`): **solo `status='approved'`** → el pendiente id 19 **nunca** se entrega.
- `list_memories()` (`backend/memory/repository.py:190-195`): lee `kv_store` (almacenamiento legado separado de la tabla `memories`); no contiene los recuerdos estructurados 19/20.
- `_collect_memories()` (`backend/memory/conversation.py:365-393`): para «JARVIS.» (`_is_smalltalk`=False) ejecuta:
  - `search_messages("JARVIS.")` → FTS «jarvis» → devuelve **fragmentos crudos de mensajes** recientes que contienen «jarvis»: incluye 881 («plata favorito»), 865/866/869/870 («estación favorita… otoño»), 875/876, etc.
  - `retrieve_for_context("JARVIS.")` → FTS «jarvis» sobre `memories_fts` → probablemente [] (ningún key/value contiene «jarvis»); en cualquier caso **excluye pending**.

### Causa raíz demostrada

**Alucinación/confabulación del LLM sobre entrada degenerada + contexto contaminado:**

1. La entrada del usuario fue «JARVIS.» (sin pregunta ni solicitud) — resultado del Incidente A.
2. El historial (últimos 20 mensajes) contiene el hilo «plata favorito» (881/882) y el hilo «estación favorita… otoño» (865/866/869/870).
3. `search_messages` inyectó además fragmentos crudos de esos mismos mensajes como «recuerdos relevantes» (duplicación del historial con texto sin etiquetar por categoría).
4. El LLM (Ollama) fusionó «plato/plata favorito» (historial) con «el otoño» (historial + memoria aprobada id 20) y lo presentó como hecho: «tu plata favorito es el otoño». **Violó la instrucción «nunca inventes recuerdos»** (`DEFAULT_SYSTEM_PROMPT`), pero los LLM confabulan con entradas sin sentido.
5. **La memoria pendiente id 19 NO participó**: `retrieve_for_context` filtra `status='approved'`; `kv_store` no contiene los recuerdos estructurados. **No hubo fuga de pendiente como hecho confirmado por la capa de recuperación.**

### Regla crítica verificada

«Un recuerdo pendiente nunca debe presentarse como un hecho confirmado»: **la capa de recuperación lo cumple** (pending excluido). **La capa LLM no lo garantiza** cuando la entrada es degenerada y el contexto mezcla categorías — el LLM puede confabular incluso con solo recuerdos aprobados (confundió `favorite:estacion` con «plato favorito»).

### Hipótesis no demostradas (evidencia faltante)

- **Texto exacto del system prompt y de la lista `memories` inyectada en este turno**: no se registra el prompt completo; se infiere por el código y por los mensajes FTS coincidentes. **Falta logging del contexto de memoria por turno** (solo se registran eventos, no el payload).
- **Si `retrieve_for_context` devolvió [] o algún recuerdo**: no se puede saber sin el log; en ambos casos el pendiente id 19 está excluido por diseño.

### Archivos y funciones responsables

- `backend/memory/conversation.py`:
  - `_collect_memories()` (l.365-393) — inyecta fragmentos crudos de mensajes (`search_messages`) sin etiquetar categoría/estado.
  - `_is_smalltalk()` (l.42-43) — «JARVIS.» no se considera smalltalk → se recuperan memorias para una entrada sin sentido.
- `backend/brain/context.py`: `DEFAULT_SYSTEM_PROMPT` (l.9-81) — instrucción «nunca inventes recuerdos» insuficiente para entrada degenerada.
- `backend/memory/service.py`: `retrieve_for_context()` (l.480-507) — **correcto** (solo approved).

---

## Diferenciación clara de los dos problemas

| Aspecto | Incidente A (Play/STT) | Incidente B (memoria) |
|---|---|---|
| Capa responsable | Voz: captura/VAD/STT/Play | Cerebro: LLM + contexto de memoria |
| Causa raíz | Captura siempre activa + Whisper alucina «JARVIS.» + Play sin gating | LLM confabula con entrada degenerada + contexto FTS mezclado |
| Memoria pendiente filtrada | N/A | **Sí, correctamente** (no hubo fuga) |
| Corrección mínima | Gatear Play (reset VAD + flush cola) + descartar wake-word-only | Evitar entrada degenerada (misma corrección que A) + etiquetar/limitar `search_messages` |

**El Incidente B es en gran parte consecuencia del Incidente A**: si «JARVIS.» no hubiera llegado al chat, no habría confabulación.

---

## Corrección mínima recomendada (NO implementada)

### Para el Incidente A

1. **`push_to_talk` con gating real** (`manager.py:556-560`):
   - `self._vad.reset()` — descartar estado VAD previo.
   - Vaciar `_segment_queue` (segmentos capturados antes del clic).
   - Armar bandera `_ptt_armed=True`: el próximo `speech_start` inicia el segmento válido; segmentos sin `speech_start` posterior al clic se descartan.
   - Emitir evento de ciclo `push_to_talk` con timestamp (instrumentación faltante).
2. **Descartar transcripciones wake-word-only en LISTENING**: si el transcript normalizado es solo la wake word («jarvis», «yarvis»), no iniciar ciclo (es activación, no consulta). Alternativa: añadir «jarvis»/«yarvis» a una lista de «no-query» separada de las alucinaciones STT.
3. **No añadir «jarvis» a `_STT_HALLUCINATION_PHRASES`**: «jarvis» no es una alucinación de Whisper; es un caso semántico distinto (wake-word-only).

### Para el Incidente B

1. **Corregir A primero**: sin entrada degenerada, el LLM recibe consultas reales.
2. **Etiquetar `search_messages`**: los fragmentos de mensajes inyectados como «recuerdos» deberían marcarse como «fragmentos de conversaciones anteriores» (no como recuerdos aprobados), o limitarse a los N más recientes relevantes, para que el LLM no los trate como hechos confirmados.
3. **Refuerzo de system prompt** (opcional): «Si el mensaje del usuario no contiene una pregunta o solicitud clara, responde brevemente pidiendo aclaración; no recuperes ni afirmes recuerdos.»
4. **Logging del contexto de memoria por turno** (instrumentación): registrar la lista `memories` inyectada (truncada) para auditoría futura.

---

## Pruebas de regresión necesarias

1. **Play gating**: pulsar Play → verificar que segmentos capturados antes del clic se descartan y que solo se procesa voz posterior.
2. **Wake-word-only**: transcript «JARVIS.» en LISTENING → no inicia ciclo (o responde pidiendo la consulta).
3. **Memoria pendiente**: con `favorite:comida` pending y `favorite:estacion` approved, consultar «¿cuál es mi plato favorito?» → el LLM debe decir que no tiene ese dato confirmado (o proponer guardarlo), **nunca** presentar «el otoño» como plato favorito.
4. **Entrada degenerada**: «JARVIS.» → respuesta breve de aclaración, sin afirmar recuerdos.
5. **Regresión**: suite de voz + memoria + conversación completa.

---

**DETENIDO. Auditoría completada. Esperando autorización para implementar.**
