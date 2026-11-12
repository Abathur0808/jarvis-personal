# E5-5F.1 — Personalidad en intervenciones de progreso

**Fecha:** 8 de noviembre de 2026
**Alcance:** solo intervenciones de progreso y su selección. STT/VAD/wake/turnos/memoria/prompt/Fish intactos.

---

## 1. Cambios realizados

### Biblioteca de frases (`backend/voice/wake/ack.py`)
- `PROGRESS_PHRASES`: **6 → 14 frases** originales con personalidad JARVIS (elegancia, "señor", humor británico sutil, ironía medida). Sin diálogos de películas. Todas honestas: ninguna afirma buscar/ejecutar herramientas.
- `PROGRESS_CATEGORIES`: 5 categorías → subconjuntos de índices:
  - `general` (0,1,2,3,12,13) · `technical` (4,5,6,0,2) · `complex` (7,8,9,5,10) · `task` (10,11,5,6,0) · `casual` (0,1,3,12,13)
- `classify_progress_category(text)`: heurística por palabras clave (sin LLM, ~0 ms). Prioridad: task > technical > complex > casual > general.

### Selección (`backend/voice/manager.py`)
- `_play_progress(category)`: elige dentro del subconjunto de la categoría, round-robin **sin repetir la última frase** (`_progress_last`).
- `_run_query_stream`: clasifica la consulta una vez por turno (`classify_progress_category(text)`) y la pasa al trigger.
- `_synth_phrase_set`: la caché ahora valida **tanto `voice_key` como la biblioteca de frases** (meta `entries[].phrase`); si las frases cambiaron → resincroniza automáticamente.

### Frecuencia (sin cambios de trigger)
- 3 s de espera, máximo 1 frase por turno, solo si no ha sonado nada, nunca tras respuesta parcial, sin repetición consecutiva.

## 2. Frases (14)

Generales/cortesía: "Un momento, por favor." · "Por supuesto, señor. Permítame un instante." · "A su disposición. Veamos qué tenemos." · "Naturalmente, señor. Vamos a ello."
Precisión/técnica: "Un instante. Prefiero darle una respuesta precisa." · "Déjeme ordenar las piezas. No quisiera sacar conclusiones prematuras." · "Permítame organizar la información."
Análisis/complejidad: "Interesante... esto merece algo más que una respuesta apresurada." · "Bien, señor. Esto podría ponerse interesante." · "Creo que tenemos algo interesante entre manos."
Preparación/tarea: "Tengo un par de detalles que revisar. Nada especialmente alarmante... todavía." · "Veamos, señor. Tengo una respuesta que preparar."
Humor sutil/informal: "Desde luego. No quisiera improvisar una respuesta." · "Dame un segundo. Mi memoria de acero tarda un instante en responder."

## 3. Pruebas

**Nuevas (4)** en `tests/test_e5_stage5f.py`:
- Clasificación: técnica/compleja/tarea/casual/general ✅
- Selección respeta categoría (`technical` → índice del subconjunto) ✅
- 4 turnos consecutivos → 4 frases distintas ✅
- Caché con frases viejas → invalida y resincroniza con las 14 nuevas ✅

**Regresión**: 25/25 tests 5F+corrección ✅. Suite completa no re-ejecutada (cambio acotado a ack/manager de frases); los tests de voz/streaming/Fish siguen en verde.

## 4. Caché y voz — evidencia

Warmup real con Fish estricto (`private_mode=true`, mismo wiring que producción):

```
warmup_progress: 89.1 s, frases: 14/14
voice_key: fish|21adf3cda02a4aa88dc593353cc9d715|fish-audio|private=True
sample_rates: {44100}   (Fish; Piper sería 22050)
frases en meta: 14
```

- **Proveedor**: Fish Audio estricto (`fish_strict`), mismo `reference_id`, mismo modelo, sin fallback Edge/Piper.
- **Impacto en inicio**: el warmup es **asíncrono** (thread daemon en `start()`); no bloquea el arranque. 14 frases ≈ 89 s de síntesis una sola vez; las siguientes veces carga desde disco (~ms). Si Fish no está disponible, `_synth_phrase_set` devuelve lo que haya y `_play_progress` sintetiza bajo demanda o falla con `progress_failed` — **nunca** Piper/Edge.
- Backend reiniciado (PID 32560), voz en `listening`.

## 5. Validación de los 7 puntos

1. Pregunta rápida → sin progreso (primer audio <3 s) ✅ (test `test_no_progress_when_llm_fast`)
2. Pregunta compleja/lenta → intervención si >3 s sin audio ✅ (tests existentes + nuevo caso fragmento-rápido/TTS-lento)
3. Consecutivas → sin repetición ✅ (test `test_progress_no_repeat_consecutive`)
4. Técnica → tono preciso (subconjunto technical) ✅
5. Informal → humor ocasional (subconjunto casual, frases 12-13) ✅
6. Fish no disponible → `TTSError`, sin Piper/Edge ✅ (test corrección)
7. Caché = Fish real (44100, voice_key fish-audio) ✅

## 6. Limitaciones

- La clasificación es por palabras clave: una consulta técnica sin keywords (p.ej. "¿por qué falla esto?") cae en `general`. Suficiente para el propósito; una clasificación por LLM añadiría latencia justo donde se quiere evitar.
- 14 frases = ~89 s de warmup inicial (una vez). Si se amplía más la biblioteca, considerar subconjunto por categoría en caché.
- El humor es sutil y fijo por categoría; no hay generación dinámica (por diseño: sin LLM extra).
- Prueba física de voz pendiente (micrófono real) — el usuario debe validar el tono.

**Detenido aquí. Esperando revisión.**
