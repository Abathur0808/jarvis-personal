# E6-M1 — Extracción, clasificación y aprobación de memoria

**Fecha:** 8 de noviembre de 2026 · **Estado:** IMPLEMENTADO Y VERIFICADO · **Arquitectura:** E6 v3.1

---

## 1. Arquitectura implementada

Cuatro planos de E6 v3.1, fase M1:

- **Extracción semántica + validación determinista** (`extractor.py`): patrones en español con clasificación rica (`kind`, `importance`, `epistemic`) separada de `confidence`. Guardas de descarte: preguntas, instrucciones a JARVIS/agentes (ancladas y no ancladas), código, valores sin sustancia (stopwords, longitud), datos sensibles.
- **Persistencia con estados** (`service.py`): `pending → approved | rejected | conflict`; `approved → archived` (vía `archived_at`, representación M1 de v3.1); `superseded` para reemplazos. **Nunca se sobrescribe un recuerdo confirmado**: una contradicción crea un candidato `#alt` en `conflict` que el usuario resuelve.
- **Aprobación explícita voz + UI**: propuesta de UN recuerdo por turno; confirmación solo con verbo de memoria («recuérdalo», «guárdalo», «aprúebalo») o negación explícita — «ya», «claro», «bueno» solos **no** aprueban. Corrección por voz («no, quise decir X») actualiza y re-pregunta.
- **Auditoría** (`memory_events`): `proposed`, `approved`, `rejected`, `corrected`, `consolidated`, `conflict_detected`, `superseded`, `archived`, `unarchived`, `deleted` — cada uno con actor, detalle JSON y `source_message_id` para trazabilidad mensaje→candidato→aprobación→memoria.

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/memory/database.py` | `memory_events` en SCHEMA; 9 columnas nuevas en `memories` (CREATE para DBs nuevas); `_migrate()` idempotente (ALTER TABLE) para DBs existentes |
| `backend/memory/extractor.py` | Reescrito: `MemoryCandidate` con `kind/importance/epistemic`; guardas `_is_question`, `_INSTRUCTION_RE`, `_AGENT_TASK_RE`, `_CODE_RE`, `_valid_value`; patrones con clasificación; goal restringido a metas reales |
| `backend/memory/service.py` | `MemoryItem` +9 campos; `_store_candidate` con clasificación y `_store_conflict_alt` (sin sobrescritura); `approve/reject/archive/unarchive/correct/delete` con eventos; `_resolve_conflict_approval` (supersede + renombrado de clave); `propose_for_voice`, `voice_proposal_text`, `handle_voice_decision`, `pending_voice_proposal`, `list_events`; retrieval excluye `archived_at` |
| `backend/memory/conversation.py` | `chat()` y `chat_stream()`: decisión de voz antes del turno (respuesta determinista, provider="memory"); propuesta de voz tras extracción (fragmento extra en streaming para TTS) |
| `backend/api/main.py` | Endpoints: `POST .../archive`, `POST .../unarchive`, `GET .../events`, `GET .../pending_proposal` |
| `tests/test_e6_m1.py` | 32 pruebas nuevas (SQLite real, sin mocks) |

**No se tocó**: Fish Audio, STT, VAD, wake word, barge-in, segmentador, WebSocket/MessagePack/FIFO, ni ningún archivo de `backend/voice/`.

## 3 Migraciones realizadas

- **BD nueva**: columnas E6-M1 en `CREATE TABLE memories` + `memory_events`.
- **BD existente** (`data/jarvis.db`): `_migrate()` ejecutó 9 `ALTER TABLE ADD COLUMN` + `CREATE TABLE memory_events`. Verificado: conteos idénticos antes/después (messages=512, memories=18, commitments=0, kv_store=1, agent_tasks=70, profiles=19), `PRAGMA integrity_check=ok`, los 18 recuerdos preservados con valores intactos.
- **Reversibilidad**: las columnas son nullable; rollback = restaurar backup o ignorar columnas. No se eliminó ni alteró ningún dato.

## 4. Respaldo y rollback

- Backups verificados antes de migrar: `jarvis_backup_20261105_141952.db` (integrity ok) y `jarvis_e6_integrity_20261108_150108.db` (integrity ok, 17 memories).
- **Nuevo backup pre-migración**: `data/backups/jarvis_e6_m1_pre_20261108_174422.db` — integrity ok, conteos idénticos a producción.
- Rollback: copiar el backup sobre `data/jarvis.db` con el backend detenido.

## 5. Pruebas ejecutadas y resultados

| Suite | Resultado |
|---|---|
| `tests/test_e6_m1.py` | **32/32 OK** — migración (fresh + BD vieja), extracción clasificada (fact/preference/goal/decision/opinion/hypothesis), descarte (preguntas, instrucciones, tarea de agente, código, valores basura, sensibles), pending→approve/reject, archive/unarchive, contradicción sin sobrescritura (#alt conflict → approve reemplaza / reject conserva), dedup, trazabilidad (`source_message_id` + eventos), aislamiento, voz (approve/reject/correct/ambigua/no-pending/única-propuesta) |
| Suite completa `tests/` | **413 passed**, 1 fallo **preexistente** ajeno a M1: `test_api.py::test_voice_config` (`wake_word` 'yarvis' vs 'jarvis' — configuración de voz, no modificada por este trabajo) |
| Migración en producción | OK — conteos preservados, integrity ok |
| Imports de módulos | OK |

## 6. Evidencia de integración con la memoria existente

- `process_user_message` sigue siendo el punto único de entrada; `commitments` (E5-4B/4C) intacto y probado por la suite existente.
- `retrieve_for_context` y `recall_key` ahora excluyen `archived_at IS NOT NULL` además de `status='approved'`.
- Los 18 recuerdos preexistentes quedan con `kind/importance/epistemic=NULL` (no se inventan valores); se reclasificarán cuando se toquen.
- `memories_fts` y triggers sin cambios; la columna `category` se sigue sincronizando.

## 7. Validación de aprobación por voz e interfaz

- **Voz**: `handle_voice_decision` solo actúa si hay propuesta vigente (TTL 180 s). Aprobación exige verbo de memoria; rechazo exige negación + verbo u orden de olvido; «claro»/«bueno»/«ya» solos → `None` (no decide). Corrección actualiza valor y re-pregunta. Probado en `test_voice_*`.
- **Interfaz**: endpoints approve/reject/correct/delete existentes + archive/unarchive/events/pending_proposal nuevos. `to_dict()` expone los 9 campos nuevos.
- **Unicidad**: `propose_for_voice` elige UN candidato por turno (importance → confidence → id) y no re-propone el mismo dos turnos seguidos.

## 8. Validación de que Fish y el pipeline de voz permanecen intactos

- Cero cambios en `backend/voice/` (Fish, STT, VAD, wake, barge-in, segmentador, WebSocket/MessagePack/FIFO).
- La propuesta de voz viaja como `fragment` adicional en `chat_stream` → el TTS la pronuncia con la misma cadena; la decisión se resuelve en el turno de chat (`provider="memory"`, sin llamada LLM → respuesta instantánea).
- Suite de voz/conversación: 413 tests en verde (salvo el fallo preexistente de config).

## 9. Limitaciones conocidas

- **Extracción por patrones**: cobertura limitada al español y a formulaciones reconocibles; la extracción LLM (`JARVIS_LLM_MEMORY`) sigue disponible pero desactivada por defecto. M2/M5 la complementarán.
- **Propuesta de voz en memoria**: `_voice_pending` es en memoria del proceso; un reinicio pierde la propuesta pendiente (los recuerdos `pending` persisten y son aprobables por UI).
- **`#alt`/`#old` en claves**: mecanismo de conflicto M1; M3 (reconstrucción de tabla) lo reemplazará por `superseded` + `valid_to` nativos.
- **Recuerdos preexistentes sin clasificar**: `kind/importance/epistemic` NULL hasta reclasificación.
- **Auth de API**: sin cambios (D4 pendiente); backend sigue en `127.0.0.1` (`backend/main.py:20`).
- **Fallo preexistente**: `test_voice_config` (wake_word yarvis/jarvis) — no relacionado con M1.

## 10. Recomendación para M2

- Recuperación híbrida con `bm25()` real + `MemoryRanker` protocol + benchmark de evaluación (§3.4-3.5 de la arquitectura).
- Reclasificar los 18 recuerdos existentes con los nuevos campos.
- Considerar extracción LLM por lotes (D2) para ampliar cobertura más allá de patrones.
- Persistir `_voice_pending` si se desea continuidad de propuestas tras reinicio.

**M1 finalizado. Detenido a la espera de autorización para M2.**
