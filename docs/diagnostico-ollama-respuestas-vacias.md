# Diagnóstico — Ollama respuestas vacías intermitentes (voz)

**Fecha:** 2026-11-06
**Síntoma reportado por Diego:** tras VC1/VC2 correctos, VC3/VC4/VC5 fallaron
con `ollama: respuesta vacía` (~1,1 s, `brain_failed` → `voice_cycle_failed`).

---

## 1. Causa raíz (demostrada)

**`MemoryRepository.get_history()` devolvía los mensajes MÁS ANTIGUOS en
lugar de los más recientes.**

`backend/memory/repository.py`, antes de la corrección:

```python
rows = self._db.query(... ORDER BY id DESC LIMIT ?)   # DESC: índice 0 = más nuevo
...
return [{"role": r["role"], "content": r["text"]}
        for r in reversed(rows[-limit:])]              # <-- rows[-limit:] = los MÁS ANTIGUOS
```

`rows` está en orden descendente (más reciente primero). `rows[-limit:]`
toma los **últimos** `limit` elementos de esa lista, es decir los **más
antiguos** del historial. El mensaje actual del usuario (el de mayor `id`)
quedaba **fuera del contexto** siempre que el historial superaba `limit`
(20 mensajes).

### Cadena causal completa

1. El payload enviado a Ollama **terminaba en un mensaje `assistant`**
   (el más antiguo de la ventana), no en el `user` actual.
2. La plantilla de chat de llama3.2, al terminar en `assistant`, pide al
   modelo **continuar** ese turno en lugar de responder al usuario.
3. Como el turno del asistente ya estaba completo, el modelo muestrea un
   token **EOS como primer token de generación**.
4. Ollama devuelve HTTP 200 con `message.content = ""`,
   `done_reason="stop"`, `eval_count=1`.
5. `BrainManager.generate()` lo rechaza (`respuesta vacía`) → sin
   fallback (solo Ollama configurado) → `ProviderError` → voz en ERROR.

### Evidencias

- **Log de Ollama** (`%LOCALAPPDATA%\Ollama\server.log`), tarea 2724
  (VC3, 17:37:35):
  `eval time = 0.00 ms / 1 tokens`, `stop processing: n_tokens = 1470`
  → exactamente 1 token generado (EOS), sin errores de servidor.
- **Base de datos**: mensajes 486-488 (VC3-VC5) persistidos como `user`
  **sin** respuesta `assistant` → el fallo ocurría antes de persistir.
- **Reproducción aislada**: con el historial real de `regress20`,
  `get_history()` devolvía `last role: assistant` y el payload directo a
  Ollama devolvía `len=0, eval=1` en 3/3 intentos.
- **Bisect**: `system+user` sin historial → OK; cualquier sufijo del
  historial real (que terminaba en `assistant`) → vacío.
- **Intermitencia explicada**: cuando el historial total ≤ `limit` (20),
  `rows[-limit:]` coincide con todos los mensajes y el último es `user`
  → funciona. Al superar 20 mensajes, el último pasa a ser `assistant`
  → falla. Dependía del tamaño/paridad del historial, no del azar.

### Por qué "se quedaba" en rojo

Cada fallo dejaba el mensaje `user` sin respuesta. El siguiente intento
reconstruía el mismo historial antiguo (la ventana no cambiaba) → mismo
payload terminado en `assistant` → mismo EOS → fallo permanente hasta
que el historial cambiara lo suficiente. La voz sí volvía a
`LISTENING/STANDBY` tras 0,5 s (estado ERROR transitorio), pero cada
nueva pregunta fallaba igual.

---

## 2. Archivos y funciones involucrados

| Archivo | Función | Rol |
|---|---|---|
| `backend/memory/repository.py` | `get_history()` | **Causa raíz** (slice incorrecto) |
| `backend/memory/conversation.py` | `chat()` | Persiste user, llama `get_history`, `brain.generate` |
| `backend/brain/context.py` | `build_messages()` | Devuelve historial tal cual |
| `backend/brain/providers/ollama.py` | `generate()` | Leía `message.content` sin validar vacío |
| `backend/brain/manager.py` | `generate()` | Rechazaba vacío pero sin reintento |
| `backend/voice/manager.py` | `_run_query()` | Propagaba el error y volvía a idle |

---

## 3. Cambios realizados

### Corrección de raíz (obligatoria)

- **`backend/memory/repository.py` — `get_history()`**: `rows[-limit:]`
  → `rows[:limit]`. Ahora devuelve los mensajes **más recientes** en
  orden cronológico, e incluye el mensaje actual del usuario como
  último elemento del contexto.

### Robustez adicional (defensa en profundidad)

- **`backend/brain/providers/ollama.py` — `generate()`**: si Ollama
  devuelve `content` vacío/blank, se reintenta hasta 3 veces. En los
  reintentos se añade una nota neutra al system prompt para romper la
  similitud de prefijo con la respuesta vacía anterior (el caché de
  Ollama reutiliza contexto y puede repetir el EOS). Si tras 3 intentos
  sigue vacío, se lanza `ProviderError` con diagnóstico
  (`done_reason`, `eval_count`, `prompt_eval_count`). **Nunca** se
  trata una respuesta vacía como exitosa.
- **`backend/brain/manager.py`**: sin cambios (ya rechazaba vacío);
  el reintento vive en el proveedor.

### Regresión añadida

- `tests/test_history_recency.py` (2 tests): `get_history` devuelve los
  más recientes y el mensaje actual queda como último.
- `tests/test_ollama_empty.py` (4 tests): reintento ante vacío,
  error tras 3 vacíos, payload inesperado, error HTTP.

---

## 4. Pruebas ejecutadas y resultados

| Prueba | Tipo | Resultado |
|---|---|---|
| Suite completa | unitarias/integración | **222 passed** (antes 216; +6 nuevos) |
| `test_history_recency.py` | unitarias | 2/2 |
| `test_ollama_empty.py` | unitarias (mock httpx) | 4/4 |
| 20 solicitudes consecutivas por `conv.chat` (usuario `regress20`, Ollama real) | **integración real** | **20/20 OK, 0 vacías, 0 fallos** (antes: 10 OK + 10 fallos) |
| `get_history` para `default`/`regress20`/`auditC` | verificación | `last role: user` (antes `assistant`) |
| Chat tras reinicio del backend | humo | OK |

**No se declararon pruebas físicas de voz como superadas**: la corrección
se validó por integración real (mismo camino de código que usa la voz:
`ConversationManager.chat` → `BrainManager` → `OllamaProvider`), pero la
repetición de la conversación por voz de Diego sigue pendiente.

---

## 5. Limitaciones restantes

- **Calidad del modelo (no del bug)**: algunas respuestas muestran
  defectos de llama3.2: «La hora es aproximadamente las [insertar…]»
  (placeholder no resuelto), «Mi memoria conversacional está vacía»
  (contradice el bloque de identidad), y en un caso repitió la pregunta
  del usuario. Son limitaciones del modelo 3B local, no del pipeline.
  No se cambió el modelo (restricción del encargo).
- **Reintento con nota en system**: en reintentos la respuesta puede ser
  ligeramente más breve. Solo ocurre si el primer intento falló.
- **Historial de `default`**: contiene 3 mensajes `user` sin respuesta
  (VC3-VC5 reales de Diego). Se conservan (son interacciones reales);
  con la corrección, el contexto ahora los incluye correctamente.
- **Datos de prueba**: se eliminaron 20 mensajes `user` de prueba del
  usuario `default` (ids 489-508) generados por mi script de regresión
  antes de la corrección. No se tocó nada más.

---

## 6. Instrucciones para repetir la prueba física de voz

1. Reiniciar JARVIS (el backend ya corre con la corrección en
   `http://127.0.0.1:47821`; si usas `desktop.app`, reinícialo).
2. Abrir CONFIGURACIÓN → AUDIO: verificar micrófono y parlantes.
3. Activar escucha (wake word «Jarvis» o push-to-talk).
4. Conversación continua de **al menos 8 turnos**, incluyendo:
   - «Hola, ¿cómo estás?»
   - «¿Quién te creó?»
   - «¿Cuál es tu propósito?» (la que fallaba)
   - «¿Qué puedes hacer por mí?»
   - «¿Qué recuerdas de mí?»
   - «¿Por qué el cielo es azul?»
   - «Dime la hora.»
   - «¿Qué diferencia hay entre conversar y ejecutar una tarea?»
5. Verificar en cada turno: transcripción correcta, respuesta hablada,
   CHAT actualizado.
6. Al final, consultar `GET /voice/status` → `cycle_log`: todos los
   ciclos deben terminar en `brain_completed` + `tts_completed`, sin
   `brain_failed`. `last_error` debe quedar en `null`.
7. Si algún ciclo falla, anotar el `cycle_log` completo y el mensaje
   transcrito; no borrar el historial.

**Criterio de cierre de Fase 7.2**: 8/8 turnos por voz sin
`brain_failed`, con respuestas habladas y CHAT sincronizado.
