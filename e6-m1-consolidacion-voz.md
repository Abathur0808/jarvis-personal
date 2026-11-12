# E6-M1 — Consolidación, auditoría y cierre funcional de entrada de voz

**Fecha:** 9 de noviembre de 2026 · **Modalidad:** auditoría + propuesta de diseño · **Sin implementación arquitectónica**

---

## 1. Estado inicial

- E6-M1.1 (escucha post-TTS): filtro de alucinaciones STT + `echo_tail_ms=2000` — **validado**.
- E6-M1.2 (Play gating + wake-word-only + aislamiento de memoria) — **validado** (43 tests).
- E6-M1.3 (filtro de interjecciones) — **validado** (43 tests).
- Config efectiva: `wake_mode=manual`, `conversation_mode=true`, `echo_tail_ms=2000`, `listen_timeout_s=15`.

## 2. Auditoría y causas raíz demostradas

### 2.1 Wake Word «JARVIS» — DEFECTO CRÍTICO (causa raíz demostrada)

**El detector de wake word existe y funciona, pero NUNCA se ejecuta en la configuración actual.**

Cadena de causa:

1. `wake_mode=manual` → `start()` instancia `ManualWakeDetector` (`manager.py:227-231`), que siempre devuelve `check()=True` y no se usa en la rama LISTENING.
2. `conversation_mode=true` → `_idle_state()` (`manager.py:920-925`) devuelve **LISTENING** siempre:
   ```python
   VoiceState.STANDBY
   if self.config.wake_mode == "whisper" and not self.config.conversation_mode
   else VoiceState.LISTENING
   ```
3. En LISTENING, `_handle_segment()` procesa TODO segmento como consulta; la rama STANDBY (donde `WhisperWakeDetector.check()` se invoca, `manager.py:765-783`) **nunca se ejecuta**.
4. Incluso si `wake_mode=whisper`, `conversation_mode=true` → `_idle_state()`=LISTENING → la rama STANDBY sigue sin ejecutarse → `WhisperWakeDetector` sigue muerto.
5. «JARVIS.» en LISTENING → `wake_word_only_rejected` (E6-M1.2) → se descarta como no-consulta. **Correcto como filtro, pero no hay mecanismo de activación.**

**Conclusión**: no es un fallo del detector (`WhisperWakeDetector` con variantes yarvis/llarvis/javier está bien implementado en `backend/voice/wake/detector.py`), sino de la **máquina de estados**: `conversation_mode` y wake word son mutuamente excluyentes en el diseño actual.

### 2.2 Push-to-Talk / botón Play — DEFECTO CRÍTICO (causa raíz demostrada)

**La cadena frontend→backend→micrófono está completa y funciona; el problema es semántico.**

Cadena verificada:
- Frontend: `frontend/index.html:101` botón `#btn-ptt` («◉ PUSH-TO-TALK») → `frontend/js/app.js:196-198` → `POST /voice/push-to-talk`.
- Backend: `backend/api/main.py:912-916` → `voice.push_to_talk()`.
- `push_to_talk()` (`manager.py:561-583`): reset VAD + flush cola + `_ptt_armed=True` + `state=LISTENING` + evento `push_to_talk`.
- `_on_audio_block()` acepta solo speech_start post-armado; `_handle_segment()` procesa el segmento.

**Por qué «no funciona» desde la perspectiva del usuario**:
- Con `wake_mode=manual` + `conversation_mode=true`, el estado ya es **LISTENING permanente** → el micrófono ya captura y el VAD ya segmenta **antes** de pulsar Play.
- Play no produce ninguna transición visible (ya está en LISTENING) ni cambia el comportamiento perceptible: los ciclos espontáneos por audio ambiental continúan igual.
- El gating E6-M1.2 solo afecta a segmentos **pre-clic**; como el estado ya era LISTENING, el usuario no percibe diferencia.

**Conclusión**: PTT funciona técnicamente pero es **redundante** en la configuración actual. Para que sea significativo, el estado idle no debe ser LISTENING permanente.

### 2.3 Defecto compartido

Ambos defectos comparten la misma raíz: **`_idle_state()` devuelve LISTENING permanente cuando `conversation_mode=true`**, lo que:
- Mata el wake word (STANDBY nunca se alcanza).
- Hace PTT redundante (ya se está escuchando).
- Permite ciclos espontáneos por audio ambiental (la causa de los incidentes E6-M1.1/M1.2/M1.3).

### 2.4 Riesgo «Claro»/«Vale» (E6-M1.3)

«Claro» y «Vale» se rechazan como interjecciones incluso cuando son **respuestas legítimas** a una pregunta de JARVIS (p. ej. «¿Confirmas que lo recuerde?» → «Claro»). Solución segura propuesta (no implementada): solo rechazar como interjección si el **último mensaje assistant no terminó en pregunta** (sin `?`/`¿`); si JARVIS preguntó algo, «claro»/«vale» se aceptan como respuesta. Requiere acceso al último mensaje assistant — acoplamiento menor, implementable de forma segura.

## 3. Diseño propuesto (NO implementado — requiere autorización)

### 3.1 Dos estados idle distintos

Introducir la distinción entre **idle de conversación** (LISTENING, follow-ups permitidos) e **idle de espera** (STANDBY, wake word requerido):

| Situación | Estado resultante |
|---|---|
| `turn_ended` (tras respuesta) | LISTENING si `conversation_mode` (ventana de follow-ups) |
| `listen_timeout` (sin voz en la ventana) | STANDBY si `wake_mode=whisper` (vuelve a esperar wake word) |
| Rechazos (alucinación/interjección/wake-word-only) en LISTENING | LISTENING (no expulsar de la conversación) |
| Wake word detectada en STANDBY | LISTENING + `_play_wake_ack()` |
| `push_to_talk()` | LISTENING + gating (ya implementado) |

Cambios mínimos en `manager.py`:
- `_idle_state()` → devolver STANDBY cuando `wake_mode=="whisper"` (sin condición `conversation_mode`); LISTENING solo para `wake_mode=="manual"` + `conversation_mode`.
- `turn_ended` → `LISTENING if conversation_mode else _idle_state()` (hoy usa `_idle_state()` directamente).
- `listen_timeout` → `_idle_state()` (ya lo hace) → con el nuevo `_idle_state()` devuelve STANDBY en whisper → la ventana de conversación expira correctamente.
- Rechazos en LISTENING → mantener LISTENING explícito (no `_idle_state()`) para no expulsar de la conversación.

### 3.2 Configuración resultante

- `wake_mode=whisper` + `conversation_mode=true`: STANDBY → «JARVIS» → LISTENING → consulta → respuesta → LISTENING (15 s follow-ups) → STANDBY.
- `wake_mode=manual` + `conversation_mode=true`: LISTENING permanente (PTT como gate opcional) — comportamiento actual, sin regresión.
- `wake_mode=whisper` + `conversation_mode=false`: STANDBY → «JARVIS» → LISTENING → consulta → STANDBY (sin follow-ups).

### 3.3 «Claro»/«Vale» contextual

- `_is_interjection_only()`: si el último mensaje assistant terminó en `?`/`¿`, «claro»/«vale» se aceptan como respuesta (no interjección). Implementación: consultar `_transcript_log` o el historial antes del rechazo.

## 4. Pruebas necesarias (para cuando se autorice)

- Wake word: STANDBY → «JARVIS» → LISTENING → consulta → respuesta → follow-up en ventana → STANDBY tras timeout.
- PTT: en whisper mode, Play → gating → consulta → respuesta.
- Interjecciones: «Claro»/«Vale» tras pregunta de JARVIS → aceptados; aislados → rechazados.
- Regresión: suite completa + Fish + memoria.

## 5. Validación física (PENDIENTE — no ejecutada)

No puedo ejecutar pruebas físicas (requieren micrófono/altavoces reales y voz del usuario). Protocolo para el usuario:

**Prueba A — Wake Word** (tras implementar y configurar `wake_mode=whisper`):
1. Dejar JARVIS en espera (STANDBY, sin pulsar botones).
2. Decir «JARVIS» → debe sonar el ack y abrir escucha.
3. Formular una consulta → transcripción → respuesta audible de Fish.
4. Repetir 3 veces.

**Prueba B — Push-to-Talk**:
1. Pulsar Play → confirmar estado LISTENING visual.
2. Hablar → detectar → transcribir → respuesta audible.
3. Repetir 3 veces.

**Prueba C — Robustez**:
- No ciclos espontáneos por ruido/interjecciones.
- JARVIS no se escucha a sí mismo.
- Estados visuales = estados reales del backend.

## 6. Defectos residuales y riesgos

- **Cambio arquitectónico pendiente**: la máquina de estados requiere la distinción idle-conversación/idle-espera. No implementado por ser arquitectónico; diseño propuesto arriba.
- **`test_context_name`**: flaky Ollama (pasa aislado).
- **`test_api.py::test_voice_config`**: preexistente (wake_word "yarvis").
- **Recall FTS español/inglés**: limitación preexistente.

## 7. Estado de criterios de cierre E6-M1

| Criterio | Estado |
|---|---|
| Filtro de interjecciones preservado y validado | ✅ (43 tests) |
| Wake Word funciona físicamente sin Play | ❌ **NO** — defecto arquitectónico demostrado, diseño propuesto |
| Push-to-Talk funciona físicamente | ⚠️ Técnicamente sí, semánticamente redundante en config actual |
| Integración frontend/backend demostrada | ✅ (cadena verificada: btn-ptt → POST → push_to_talk → gating) |
| Sin regresiones críticas | ✅ (284 passed, 1 flaky Ollama) |
| Fallos conocidos documentados | ✅ |
| Pruebas físicas aprobadas | ❌ **PENDIENTES** (requieren usuario) |

**E6-M1 NO puede declararse terminado**: Wake Word y Push-to-Talk requieren el cambio arquitectónico propuesto + validación física.

---

**DETENIDO. Cambio arquitectónico propuesto, no implementado. Esperando autorización.**


---

## Actualización E6-M1.4 (9 nov 2026)

Máquina de estados implementada: `_idle_state()` = STANDBY en whisper / LISTENING en manual; `_conversation_idle_state()` = LISTENING si conversation_mode. `turn_ended` y rechazos usan `_conversation_idle_state()`; `listen_timeout` y errores usan `_idle_state()`.

- Nueva suite `test_e6_m1_4_state_machine.py`: 17 passed.
- Regresión dirigida: 323 passed, 0 failed.
- Suite completa: 572 passed, 2 failed (`test_api.py::test_voice_config` preexistente; `test_conversational_suite.py::test_context_name` flaky Ollama).
- Wake Word y PTT: implementados y probados en tests; **validación física pendiente** (requiere `wake_mode=whisper` para Prueba A).
- Detalle completo en `e6-m1-4-state-machine.md`.

**E6-M1: PARCIALMENTE IMPLEMENTADO — validación física pendiente.**
