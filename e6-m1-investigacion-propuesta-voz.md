# E6-M1 — Investigación: propuesta de memoria no pronunciada

**Fecha:** 8 de noviembre de 2026 · **Caso:** recuerdo ID 19 (`favorite:comida` = «la sopa de lasaña», msg 859) · **Tipo:** auditoría de solo lectura

---

## 1. Recorrido real del flujo (verificado en código y logs)

```
msg 859 «JARVIS quiero que recuerdes que mi comida favorita es la sopa de lasaña.»
  → chat_stream() → handle_voice_decision() → None (sin propuesta previa)
  → add_message + process_user_message()
      → extract_candidates(): NO match explícito («JARVIS quiero que…» no empieza
        con «recuerda…»); guards OK; patrón «mi comida favorita es» → candidato
      → _store_candidate() → INSERT memories id=19, status='pending',
        kind='preference', importance='high', epistemic='inferred',
        source_message_id=859  ✓ (memory_events 'proposed' registrado)
  → LLM genera respuesta (ollama) → 4 fragmentos
  → _maybe_voice_proposal() → propose_for_voice() → item 19
      → voice_proposal_text() → «Señor, hay algo que convendría conservar…
        la sopa de lasaña. ¿Desea que lo recuerde?»
  → yield {"type":"fragment","text":" "+proposal}   ← SE EMITIÓ
  → yield done
```

## 2. Punto exacto donde se pierde la propuesta

**La propuesta NO se pierde en la lógica de memoria: se pierde en la capa TTS (Fish WebSocket).**

Evidencia del `cycle_log` del turno real (`vc1`, conservado en memoria del proceso):

| Evento | Detalle |
|---|---|
| `fragment_to_tts` n=1..4 | fragmentos del LLM (50-59 chars) |
| `mark_llm_done` | ms=1777.8 |
| **`fragment_to_tts` n=5, chars=112** | **LA PROPUESTA** — emitida a TTS correctamente |
| `fish_ws_session` | **`errors: 1`, `chunks: 2`, `connect_ms: 937`, `first_audio_ms: 3962`, `total_ms: 34243`** |
| `progress_played` | frase de progreso a los **27.7 s** (TTS anormalmente lento) |
| `playback_started` | a los 37 s desde el fin de habla |
| `tts_chunk_played` idx=1,2 | solo **2 chunks** de audio reproducidos |
| `response_done` | provider=ollama, fragments=5 |

## 3. Causa raíz demostrada

- **Memoria: correcta.** Recuerdo 19 creado `pending` con trazabilidad; `memory_events` tiene `proposed`; `_voice_pending` quedó poblado (la propuesta se emitió como fragmento n=5).
- **TTS Fish WS: degradado.** La sesión WebSocket reportó **1 error**, tardó **34.2 s** en total, entregó solo **2 chunks de audio** para 5 fragmentos enviados, y el primer audio llegó a los ~4 s pero la reproducción real no arrancó hasta los ~37 s (de ahí la frase de progreso a los 27.7 s).
- El fragmento de la propuesta (n=5, el **último** texto enviado a Fish) quedó sin audio entregado: el lector WS terminó con error y el drenaje final (`aborted`/`idle_timeout`) no produjo el chunk correspondiente. Los 2 chunks reproducidos corresponden a los fragmentos iniciales del LLM — por eso el usuario escuchó «lo recordaré» (texto del LLM, msg 860) pero nunca la pregunta de confirmación.

**No es un problema de orden ni de supresión**: no existe condición que oculte la propuesta cuando el LLM dice «lo recordaré». El fragmento se generó y se envió a Fish; la sesión WS falló antes de devolver su audio.

## 4. Diferencia: propuesta persistida vs pronunciada

| Capa | Estado |
|---|---|
| Candidato persistido (`memories` id=19, `pending`) | ✅ Correcto |
| Evento de auditoría (`memory_events` 'proposed') | ✅ Correcto |
| `_voice_pending` poblado | ✅ Correcto (TTL 180 s) |
| Fragmento emitido al stream (`fragment_to_tts` n=5) | ✅ Correcto |
| Audio de la propuesta reproducido | ❌ **Perdido en Fish WS** (errors:1, 2 chunks/5 fragmentos) |

## 5. Hipótesis sobre el error WS

El `errors: 1` de `fish_ws_session` indica un fallo del lector o del envío en la sesión. Con 5 `text`+`flush` seguidos y un `stop` final, el servidor Fish puede haber cerrado/errored la sesión antes de sintetizar el último flush, o el `idle_timeout_s`/`drain_deadline` expiró esperando audio que nunca llegó. La latencia total de 34 s sugiere congestión o reintento interno del proveedor.

## 6. Corrección mínima recomendada (NO implementada)

El fallo está en la entrega TTS del **último** fragmento, no en la memoria. Opciones, de menor a mayor alcance:

- **A (recomendada, mínima):** en `_produce_ws`, cuando la sesión WS termina con error tras `first_audio_put`, sintetizar por HTTP (`_synthesize_with_rate`, camino existente) **solo los fragmentos cuyo audio no se entregó** — hoy el fallback HTTP solo cubre el caso `not first_audio_put` (fallo total). Extenderlo a fallo parcial evita perder el fragmento final.
- **B:** emitir la propuesta de memoria como **utterance TTS separada post-`done`** (HTTP directo), independiente de la sesión WS del turno — garantiza entrega pero añade una síntesis extra.
- **C:** reintento de la sesión WS para el fragmento final antes de rendirse.

La opción A reutiliza el fallback ya existente y cubre cualquier fragmento perdido, no solo el de memoria.

## 7. Estado del recuerdo 19

Sigue `pending`, aprobable por UI (`/memory/default/memories/19/approve`) o por voz dentro del TTL de 180 s (ya expirado → la propuesta hablada expiró; el recuerdo persiste para UI). **No se aprobó ni rechazó**, conforme a las restricciones.

**Detenido. Sin implementación.**
