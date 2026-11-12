# E6-M1.3 — Filtro de interjecciones y no-consultas

**Fecha:** 9 de noviembre de 2026 · **Base:** `e6-wake-word-memory-proposal-investigation.md` · **Estado:** implementado y probado

---

## 1. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/manager.py` | `_INTERJECTION_ONLY` (set de interjecciones normalizadas) + `_is_interjection_only()` + rechazo `non_query_rejected` en `_handle_segment()` (rama LISTENING, tras wake-word-only, antes de `_run_query`) |
| `tests/test_e6_m1_2_play_memory.py` | +23 pruebas E6-M1.3 (14 rechazadas + 7 aceptadas + 2 de comportamiento) |

**No se tocó**: Fish Audio, `_maybe_voice_proposal`, `wake_word_only_rejected`, recuerdos, recuperación de memoria, dependencias.

## 2. Causa y solución

### Causa
El ciclo cvc3 transcribió «¡Eh!» → pasó `_valid_transcript` (2 letras), no era wake-word-only ni alucinación conocida → `chat_started` → LLM confabuló «plato favorito» desde el historial.

### Solución
Filtro de interjecciones **como turno completo**, en el mismo punto del pipeline que wake-word-only (antes de `_run_query`):

- `_INTERJECTION_ONLY = {"eh", "ah", "oh", "mmm", "uy", "aja", "claro", "vale"}` — normalizadas (sin acentos/puntuación/mayúsculas vía `_normalize_for_match`).
- `_is_interjection_only(text)`: `norm in _INTERJECTION_ONLY` — **igualdad exacta** tras normalización; nunca parcial.
- Rechazo con evento `non_query_rejected` (motivo="interjección", texto truncado) → `_cycle_end(ok=False)` → `_idle_state()` (LISTENING).
- **Antes de `_run_query`** → no LLM, no recuperación de memoria, no `_maybe_voice_proposal`, no TTS.

### Por qué en `manager.py` y no en `conversation.py`
El requisito es que la interjección **no produzca TTS ni propuestas de memoria ni llegue al LLM** — debe rechazarse antes de `_run_query`, igual que `wake_word_only_rejected`. `conversation.py` solo se alcanza tras `_run_query`.

## 3. Pruebas ejecutadas y resultados

**`tests/test_e6_m1_2_play_memory.py`: 43 passed** (20 previas + 23 nuevas)

Rechazadas (14 variantes): «Eh», «¡Eh!», «EH.», «Mmm», «¡Mmm!», «Ajá», «Aja», «Claro», «¡Claro!», «Vale», «¡Vale!», «Ah», «Oh», «Uy» → `non_query_rejected`, sin `chat_started`, sin `tts_started`, sin `response_done`.

Aceptadas (7): «Ah, ¿cuál es mi plato favorito?», «Claro, ¿qué recuerdas de mí?», «Vale, ¿qué hora es?», «Eh, ¿puedes repetir eso?», «¿Qué recuerdas de mí?», «Sí.», «No.» → `chat_started` normal.

Comportamiento: interjección no reproduce audio (`audio.played` vacío), no completa ciclo de voz, vuelve a LISTENING.

## 4. Regresiones

**Regresión dirigida (voz + memoria + conversación + Fish + progreso): 284 passed, 1 failed**
- `test_conversational_suite.py::test_context_name` — **flaky Ollama** (pasó aislado; depende del LLM real, no del código).

**Suites específicas intactas**:
- `test_e6_m1_1_listening` (26) — filtro de alucinaciones + echo_tail 2000 ✓
- `test_e6_m1_1_voice_progress` (14) — progreso no bloqueante ✓
- `test_fish_ws_drain` (12) + `test_fish_ws_recovery` (13) — Fish WS intacto ✓
- `test_e6_m1_2_play_memory` (43) — Play gating + wake-word-only + memoria + interjecciones ✓
- `test_e5_stage5e/f`, `test_e6_m1`, `test_memory*`, `test_voice*`, `test_turn_management` ✓

## 5. Confirmaciones

- **Fish Audio**: sin cambios; drain/recovery/progress pasan.
- **wake-word-only**: sin cambios; «JARVIS.» sigue rechazado como `wake_word_only_rejected` (test dedicado pasa).
- **Memoria**: sin cambios; `_maybe_voice_proposal` intacto; recuerdos approved/pending sin tocar.
- **Recuperación de memoria**: sin cambios fuera de este caso.
- **Dependencias**: ninguna nueva.

## 6. Riesgos residuales

- **«Vale»/«Claro» como respuesta legítima**: si el usuario responde «vale» o «claro» a una pregunta de JARVIS (p. ej. «¿Confirmas?»), se rechazará como interjección. Trade-off aceptado por el spec (están en la lista obligatoria). «Sí»/«No» NO están en la lista → se preservan como respuestas cortas legítimas.
- **Interjecciones no listadas**: «ajá» cubierto («aja» normalizado); otras («ehh», «mmm-hmm») no — se pueden añadir a `_INTERJECTION_ONLY` si aparecen.
- **Consulta breve legítima de 1 palabra**: «hola» → smalltalk (no interjección) → chat normal; «repite» → no es interjección → chat normal.

**Detenido. No se inició E6-M2.**
