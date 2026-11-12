# E6-M1 / VOICE FIX — Recuperación de fragmentos perdidos en Fish WebSocket

**Fecha:** 8 de noviembre de 2026 · **Caso:** turno vc1, recuerdo 19, msg 859 · **Estado:** implementado y verificado

---

## 1. Causa raíz

El protocolo Fish WS (`text`+`flush` por fragmento, audio sin etiquetar por fragmento) no permite saber **qué** fragmento perdió su audio cuando la sesión muere a mitad. En vc1: `errors:1`, 34 s, 2 chunks para 5 fragmentos → el fragmento 5 (propuesta de memoria) quedó sin audio y el turno terminó sin él.

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/fish_ws.py` | `synthesize_stream` ahora registra en `last_session`: `fragments_sent`, `sent_after_reader_done`, `reader_failed`, `finish_reason`, `clean_end`. Nuevo evento `reader_failed` (fin de lector SIN `finish` limpio). |
| `backend/voice/manager.py` | `_plan_ws_recovery()` (planner puro), `_drain_frag_q()` (drena fragmentos/`done`/`error` residuales), `_run_ws_recovery()` (HTTP selectivo en orden), `_WS_RECOVER_MAX=4`, y el hook de recuperación en `_produce_ws` tras el stream WS. |
| `tests/test_fish_ws_recovery.py` | **Nuevo** — 18 pruebas. |
| `tests/test_fish_ws.py` | `test_voice_ws_error_after_audio_no_duplicate` actualizado al comportamiento correcto (ver §5). |

**No se tocó:** proveedor/modelo/reference_id/API key/parámetros/protocolo/MessagePack/FIFO/segmentador/STT/VAD/wake word/barge-in/E5-5E/E5-5F/config de voz. Sin fallback a Piper/Edge. Lógica de memoria intacta.

## 3. Diseño de recuperación

### 3.1 Diferenciación de estados (req. 2)

- **Enviado:** `ws.send(text+flush)` completado → `fragments_sent++`.
- **Recibido por Fish / audio recibido:** mensajes `audio` del lector (sin mapa a fragmento — limitación del protocolo).
- **Audio en FIFO:** `_put()` a `synth_q`.
- **Reproducido:** consumidor del FIFO (`tts_chunk_played`).

### 3.2 Certeza vs ambigüedad (req. 9)

El audio WS **no está etiquetado por fragmento**, así que solo hay certeza en tres casos:

1. **Nunca enviados:** `offered[sent:]` — fragmentos cedidos al stream pero sin `ws.send` confirmado (fallo de envío o stream abandonado).
2. **Enviados tras la muerte del lector:** `sent_after_reader_done` — `reader_failed` (lector terminó sin `finish` limpio) ya estaba activo → la sesión muerta no los sintetiza. Son la **cola** de los enviados.
3. **Aún en cola:** `_drain_frag_q()` — fragmentos que nunca se cedieron al stream (el generador quedó abandonado).

Los fragmentos enviados con sesión viva pero sin `finish` limpio son **ambiguos** (su audio puede o no haber llegado) → **no se repiten a ciegas**; se registran como `ws_partial_loss_ambiguous`.

### 3.3 Ejecución

- Tras el fin de `synthesize_stream`, si hubo audio (`first_audio_put`) y el turno no está cerrado: se planifica, se drena la cola, y `_run_ws_recovery` sintetiza por HTTP (`_synthesize_with_rate`, camino existente) **solo** los ciertos, **en orden**, con tope `_WS_RECOVER_MAX=4`.
- El audio recuperado entra al mismo FIFO **después** de todo el audio WS → orden de reproducción conservado.
- Sin concurrencia: la recuperación corre en el mismo hilo productor, tras el cierre de la sesión WS.
- Respeta cancelación (`_speak_cancel`/`state_box["closed"]`) y `_put` (FIFO cerrado → stop).
- Error HTTP → `ws_recovery_failed` y **stop** (no reintenta a ciegas).
- `_drain_frag_q` además captura `done`/`error` residuales → el turno completa correctamente aunque el generador de textos haya quedado abandonado.

### 3.4 Caso vc1 bajo este diseño

Los 5 fragmentos se enviaron y el lector murió durante el drenaje (tras los envíos) → `sent_after_reader_done=0`, `clean_end=False` → los 5 quedan **ambiguos** → se registra `ws_partial_loss_ambiguous fragments=5` y **no se repite audio a ciegas** (req. 9). La pérdida de vc1 es inherentemente ambigua en este protocolo; el fix recupera los casos con certeza (envío fallido, sesión muerta antes del envío, fragmentos en cola) y hace visible el resto.

## 4. Evidencia de no duplicación

- El planner solo devuelve fragmentos **no entregados con certeza**; los ambiguos se excluyen.
- `_run_ws_recovery` sintetiza cada fragmento una vez, en orden, y se detiene ante error/cancelación/FIFO cerrado.
- Test `test_voice_ws_error_after_audio_no_duplicate`: WS entregó «Uno.» (2 chunks), murió antes de «Dos.» → HTTP recupera **solo «Dos.»** (`tts.texts == ["Dos."]`), «Uno.» no se repite. `played == 3` (2 WS + 1 HTTP).
- Test `test_plan_unclean_all_sent_is_ambiguous_not_repeated`: 5 enviados sin finish limpio → `certain == []`, `ambiguous == 5`.

## 5. Resultados de pruebas

| Suite | Resultado |
|---|---|
| `tests/test_fish_ws_recovery.py` (nueva) | **18/18** — planner, drenaje, recuperación HTTP (orden, error, cancelación, FIFO cerrado, vacío), `synthesize_stream` con WS simulado (éxito limpio, error pre-audio, error post-chunks, muerte de lector, cancelación) |
| `tests/test_fish_ws.py` + recovery | 36/36 |
| Suite de voz (voice, e5_stage5e, e5_5f_correction, e5_stage5f, system_status, recovery) | 76/76 |
| **Suite completa** | **431 passed**, 1 deselected (`test_voice_config`, preexistente: `wake_word` yarvis/jarvis) |

Cobertura de los casos obligatorios: sesión exitosa ✅, error antes del primer audio ✅, error tras chunks ✅, pérdida del último fragmento ✅ (cierto y ambiguo), error HTTP en recuperación ✅, cancelación ✅, no duplicación ✅, orden ✅, timeout/deadline ✅ (timeouts WS existentes + tope `_WS_RECOVER_MAX`), sin audio cuando la recuperación falla ✅ (`put_fn` False / error → stop).

`test_conversational_suite::test_who_created_you` falló una vez en una corrida completa y pasó en la siguiente (dependiente de LLM, no relacionado).

## 6. Latencia antes/después

- **Sesión limpia:** overhead = un `dict()` + drenaje de cola vacío + planner O(n). Despreciable (<1 ms). Sin cambio de latencia.
- **Sesión degradada con certeza:** +1 síntesis HTTP por fragmento faltante (tope 4). Antes: silencio total del fragmento. Ahora: audio tardío pero completo.
- **Sesión degradada ambigua:** solo un evento de log. Sin latencia añadida, sin repetición.

## 7. Riesgos restantes

- **Pérdida ambigua (caso vc1):** si Fish muere tras recibir todo el texto pero antes de emitir todo el audio, no hay forma de saber qué fragmento falta → se registra, no se recupera. Mitigación futura posible: confirmación por `finish` o audio etiquetado (requiere cambio de protocolo, fuera de alcance).
- **`_WS_RECOVER_MAX=4`:** si faltan >4 fragmentos, el resto se registra como `ws_recovery_truncated` (no se recupera, por latencia).
- **HTTP recovery usa el mismo motor Fish HTTP** (no Piper/Edge): si Fish HTTP también está caído, `ws_recovery_failed` y stop.

## 8. Pasos de validación física

1. Reiniciar backend.
2. Decir: «JARVIS quiero que recuerdes que mi comida favorita es la sopa de lasaña.»
3. Verificar en `/voice/status` → `cycle_log`: `fragment_to_tts` n=5 (propuesta) y, si la sesión WS se degrada, `ws_fragment_recovered` / `ws_partial_loss_ambiguous`.
4. Confirmar que la pregunta de confirmación se escucha (recuperación) o que el fallo queda registrado (ambiguo).
5. Responder «sí» / «no» para validar el flujo de decisión de voz.

**Detenido. No se inicia E6-M2.**
