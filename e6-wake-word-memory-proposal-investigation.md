# Investigación: propuesta de memoria espontánea tras wake word

**Fecha:** 9 de noviembre de 2026 · **Modalidad:** solo lectura · **Sin implementación**

---

## Resumen ejecutivo

**La frase NO fue generada por `_maybe_voice_proposal` ni por el sistema de propuestas pendientes.** Fue generada por el **LLM (Ollama)** como respuesta a una **tercera captura de audio** que Whisper transcribió como «¡Eh!» — una interjección vocal (ruido del usuario o ambiente) que pasó los filtros y llegó al chat. El LLM confabuló sobre «plato favorito» usando el **historial de conversación** (mensajes 881/882), no el recuerdo pendiente id 19.

**E6-M1.2 funcionó correctamente**: ambos «JARVIS.» fueron rechazados como `wake_word_only` sin llegar al LLM.

---

## Cronología exacta (cycle_log)

### Intento 1 — «JARVIS» (cvc1)
```
1794183047.25  speech_detected   listening
1794183048.29  speech_ended      listening   (segmento ~1.04 s)
1794183048.29  cycle_started     processing  turn=turn1
1794183048.29  stt_started
1794183048.93  stt_completed     text="JARVIS."   (STT 0.64 s)
1794183048.93  wake_word_only_rejected  text="JARVIS."
1794183048.93  voice_cycle_failed  error="wake word sin consulta"
1794183051.93  listen_timeout
```
→ **Registrado y rechazado correctamente.** No hubo `chat_started`, no hubo LLM, no hubo respuesta. El primer intento SÍ quedó registrado (cvc1) y fue descartado en la validación wake-word-only (E6-M1.2).

### Intento 2 — «JARVIS» (cvc2)
```
1794183059.28  speech_detected   listening
1794183060.43  speech_ended      listening   (segmento ~1.15 s)
1794183060.43  cycle_started     processing  turn=turn2
1794183060.43  stt_started
1794183060.80  stt_completed     text="JARVIS."   (STT 0.37 s)
1794183060.80  wake_word_only_rejected  text="JARVIS."
1794183060.80  voice_cycle_failed  error="wake word sin consulta"
```
→ **También rechazado correctamente.** Sin LLM, sin respuesta.

### Intento 3 — «¡Eh!» (cvc3) ← LA RESPUESTA ESPONTÁNEA
```
1794183063.39  speech_detected   listening   (~3.4 s después del rechazo cvc2)
1794183064.39  speech_ended      listening   (segmento ~1.0 s)
1794183064.39  cycle_started     processing  turn=turn3
1794183064.39  stt_started
1794183064.80  stt_completed     text="¡Eh!"   (STT 0.41 s)
1794183064.80  transcript_received  text="¡Eh!"
1794183064.80  chat_started      thinking
1794183064.80  tts_started       speaking
1794183065.72  mark_memory_user_done
1794183065.72  mark_prompt_ready
1794183066.54  mark_llm_first_token   ms=1589.8
1794183066.54  fragment_to_tts   n=1 chars=37
1794183068.73  first_audio_synthesized
1794183068.73  playback_started
1794183068.73  fragment_to_tts   n=2 chars=64
1794183068.73  fragment_to_tts   n=3 chars=31
1794183068.73  mark_llm_done     ms=2069.1
1794183072.16  tts_chunk_played idx=1
1794183072.53  fish_ws_session   clean_end=true errors=0
1794183076.39  tts_chunk_played idx=2
1794183079.05  tts_chunk_played idx=3
1794183079.05  tts_completed
1794183079.05  response_done     provider=ollama fragments=3
1794183079.05  voice_cycle_completed  total_ms=14656.6
1794183079.05  echo_window_open  ms=2000
1794183081.05  turn_ended
```

DB: mensaje 885 `user` = «¡Eh!» (00:11:04) → mensaje 886 `assistant` = «Disculpa. Parece que cometí un error. No tengo información suficiente para recordar tu plato favorito. ¿Podrías ayudarme a recordarlo?» (00:11:06, **provider=ollama**).

---

## Respuestas a las preguntas de investigación

### 1. Ciclo exacto del segundo intento
**cvc2** (ts 1794183059-060): STT «JARVIS.» → `wake_word_only_rejected` → sin respuesta. El segundo «JARVIS» **no** produjo la frase.

### 2. Origen de la frase pronunciada
**LLM (Ollama)** — `provider=ollama`, `response_done fragments=3`. La frase «No recuerdo tu plato favorito, ¿me ayudarías?» es una **paráfrasis LLM** de la respuesta real «Disculpa. Parece que cometí un error. No tengo información suficiente para recordar tu plato favorito. ¿Podrías ayudarme a recordarlo?» (mensaje 886).

**Descartado `_maybe_voice_proposal`**: la propuesta de voz añade texto del estilo «¿Desea que lo recuerde así?» y solo se emite si hay un candidato pending/conflict relevante; el reply 886 es íntegramente del LLM (provider=ollama, sin sufijo de propuesta visible). Además `_maybe_voice_proposal` se invoca **dentro** de `_run_query_stream` tras el LLM, no de forma espontánea.

### 3. ¿Se usó el recuerdo `favorite:comida` pendiente (id 19)?
**No directamente.** El LLM no recibió el recuerdo id 19 como hecho (está pending, excluido de `retrieve_for_context`). La mención a «plato favorito» proviene del **historial de conversación**: mensajes 881 («cuál es mi plata favorito») y 882 («tu plata favorito es... No tengo información suficiente...»). El LLM continuó ese hilo al recibir «¡Eh!».

### 4. ¿Cuándo se invoca `_maybe_voice_proposal`?
En `_run_query_stream` (`manager.py`), tras `mark_llm_done` y antes de persistir la respuesta: `proposal = self._maybe_voice_proposal(user_id, stored_items)`. Solo actúa si `stored_items` (candidatos del turno actual) o pendientes recientes existen. En cvc3, `stored_items` fue vacío («¡Eh!» no genera candidatos) y `propose_for_voice` pudo devolver None o un pendiente no relacionado; el reply 886 no muestra sufijo de propuesta.

### 5. ¿Una transcripción wake-word-only puede activar propuestas?
**No.** «JARVIS.» → `wake_word_only_rejected` → `_cycle_end(ok=False)` → return **antes** de `_run_query` → `_maybe_voice_proposal` nunca se ejecuta. Verificado en cvc1 y cvc2.

### 6. ¿Propuesta pendiente reproducida automáticamente?
**No.** No existe mecanismo de reproducción automática de propuestas; `_play_wake_ack` solo suena en modo whisper (wake_mode=manual aquí). El audio de cvc3 fue TTS del LLM en tiempo real.

### 7. ¿El primer intento quedó registrado?
**Sí.** cvc1 completo en cycle_log: speech_detected → speech_ended → stt_completed «JARVIS.» → wake_word_only_rejected → voice_cycle_failed. No llegó a STT→chat (fue rechazado tras STT, antes del chat).

---

## Causa raíz

**Una interjección vocal no-consulta («¡Eh!») pasó los filtros y llegó al LLM, que confabuló sobre «plato favorito» usando el historial reciente.**

- «¡Eh!» → `_valid_transcript`: letras E,h = 2 ≥ `_MIN_TRANSCRIPT` → **válido**.
- No es wake-word-only («eh» ∉ {jarvis, yarvis}).
- No es alucinación STT conocida («¡Eh!» ∉ `_STT_HALLUCINATION_PHRASES`).
- `_is_smalltalk` (conversation.py): «¡Eh!» no matchea el regex de smalltalk.
- `_is_degenerate_input`: «eh» es una palabra → no degenerada.
- → `chat_started` → LLM con historial que incluye «plata favorito» → confabulación.

**Es el mismo patrón del Incidente A/B original**: audio no-consulta (interjección, ruido, «¡Eh!», «ajá», «mmm») que pasa los filtros y dispara una respuesta LLM basada en contexto histórico.

---

## Evidencia faltante

- **Contenido exacto del segmento cvc3**: no se almacena audio; solo la transcripción «¡Eh!». No se puede saber si fue el usuario diciendo «eh» o ruido ambiental.
- **Si `_maybe_voice_proposal` devolvió algo en cvc3**: el reply 886 no muestra sufijo de propuesta; `stored_items` fue vacío. No hay log del valor de `proposal`.
- **Por qué el usuario dijo «¡Eh!»**: probablemente una interjección al ver que JARVIS no respondía a los «JARVIS.» — comportamiento humano natural, no un defecto del sistema.

---

## Corrección mínima recomendada (NO implementada)

1. **Filtro de interjecciones/no-consultas**: extender `_is_smalltalk` o añadir `_is_interjection` en `conversation.py` para descartar «eh», «ah», «oh», «mmm», «uy», «ajá», «claro», «vale» (como turno completo, no dentro de frases) → no iniciar chat o responder brevemente sin LLM.
2. **Mínimo de contenido para chat en conversation_mode**: si el transcript es ≤2 palabras sin signo de pregunta ni verbo de solicitud, tratar como no-consulta.
3. **No tocar** `_maybe_voice_proposal`, wake-word-only, ni el filtro de alucinaciones (funcionan correctamente).

---

**DETENIDO. Auditoría completada. Esperando autorización.**
