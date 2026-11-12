# E6 — Arquitectura de memoria continua de JARVIS (v3.1, definitiva)

**Fecha:** 8 de noviembre de 2026 · **Tipo:** documento de diseño cerrado (sin implementación) · **Base:** auditoría E6-1 + verificación E6-1.1 + revisiones v2/v3 + correcciones técnicas v3.1 validadas en SQLite temporal

Este documento traduce la visión E6-MEMORY a una arquitectura concreta sobre el código existente. No introduce embeddings ni bases vectoriales. Todo lo propuesto es aditivo y reversible. **v3 incorpora las 8 correcciones técnicas exigidas para cerrar la arquitectura.**

---

## 1. Los cuatro planos de memoria

| Plano | Qué es | Dónde vive | Ciclo de vida |
|---|---|---|---|
| **A. Historial episódico** | Conversaciones originales íntegras | `messages` (+FTS5) — **ya existe, intacto** | Permanente, nunca se resume ni borra |
| **B. Memoria persistente** | Conocimiento consolidado (hechos, preferencias, proyectos, decisiones, compromisos, personas) | `memories` enriquecida + `entities`/`memory_links`/`entity_links` | Vigente → histórica → reemplazada → archivada |
| **C. Contexto de trabajo** | Estado de la tarea actual | `work_context` (nuevo) + `agent_tasks` (ya existe) | Muere con la tarea; **nunca** se promueve a memoria personal automáticamente |
| **D. Resumen de conocimiento** | Perfil contextual compacto y evolutivo del usuario | `user_knowledge` (nuevo) | Se regenera desde recuerdos `approved`, nunca por invención del LLM |

**Regla de oro**: el historial (A) es la fuente de verdad; la memoria persistente (B) es una vista consolidada con procedencia; el contexto (C) es desechable; el resumen (D) es derivado y regenerable.

---

## 2. Modelo de datos (SQLite, migraciones aditivas)

### 2.1 Restricciones heredadas que condicionan el diseño (verificado en `database.py`)

El esquema actual tiene `CHECK` constraints que **SQLite no permite alterar sin reconstruir la tabla**:

- `memories.status CHECK IN ('pending','approved','rejected','conflict','superseded')` — **no incluye `archived`**.
- `memories.scope CHECK IN ('private','shared')` — **no incluye `system`**.
- `memories.category CHECK IN ('preference','project','goal','fact','note')` — solo 5 valores.
- `memories` ya tiene `UNIQUE(owner_id, scope, key)` y FTS5 externo (`memories_fts` sobre `key,value,category`).

**Decisión de diseño**: para no reconstruir `memories` en M1 (riesgo sobre datos existentes):

- `archived` → en M1 se representa con columna `archived_at` (§2.2, §4.6): `status` permanece `'approved'` y `archived_at NOT NULL` marca el retiro. No se confunde con `rejected` (que nunca fue válido) ni viola el CHECK. La reconstrucción de tabla para `status='archived'` nativo se difiere a M3 (§11.3).
- `scope='system'` → convención `owner_id='jarvis'` + `scope='shared'`, **sin** tocar el CHECK.
- `category` (legado) y `kind` (nuevo) **coexisten**: `kind` es la clasificación rica; `category` se sincroniza al valor más cercano para no romper FTS ni consumidores actuales.

### 2.2 `memories` — columnas nuevas (ALTER TABLE aditivo, seguro)

```sql
ALTER TABLE memories ADD COLUMN kind TEXT;            -- fact|preference|goal|project|decision|commitment|opinion|hypothesis|instruction|temporary
ALTER TABLE memories ADD COLUMN importance TEXT;      -- critical|high|medium|low|temporary
ALTER TABLE memories ADD COLUMN epistemic TEXT;       -- confirmed|inferred|hypothesis|opinion
ALTER TABLE memories ADD COLUMN valid_from TEXT;      -- ISO 8601, solo si se conoce
ALTER TABLE memories ADD COLUMN valid_to TEXT;        -- ISO 8601, fin de vigencia
ALTER TABLE memories ADD COLUMN last_confirmed_at TEXT;
ALTER TABLE memories ADD COLUMN supersedes_id INTEGER;-- id de la memoria que esta reemplaza
ALTER TABLE memories ADD COLUMN entity_id INTEGER;    -- entidad principal (SIN FK en M1; FK en M3, ver §11)
ALTER TABLE memories ADD COLUMN archived_at TEXT;    -- ISO 8601; NOT NULL = archivada (M1), ver §4.6
```

`source_message_id` **ya existe** en el esquema real (`database.py:98`, INTEGER nullable) — no requiere columna nueva; se usa tal cual para la trazabilidad §4.5.

`kind`, `importance`, `epistemic` se validan contra enums en `MemoryService` (SQLite no puede añadir CHECK sin reconstruir).

### 2.3 Tablas nuevas — **8 en total**

```sql
-- 1. Entidades: personas, proyectos, lugares, herramientas, temas
CREATE TABLE IF NOT EXISTS entities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'private' CHECK (scope IN ('private','shared')),
  type TEXT NOT NULL CHECK (type IN ('person','project','place','tool','topic','event')),
  name TEXT NOT NULL,
  aliases TEXT,                    -- JSON array para resolución de referencias
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(owner_id, scope, type, name)
);
CREATE INDEX IF NOT EXISTS idx_entities_owner ON entities(owner_id, scope, type);
-- Índice único requerido como destino de FKs compuestas (§2.4).
-- ORDEN OBLIGATORIO: (id, owner_id) — debe coincidir con REFERENCES memories(id, owner_id).
CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_owner_id ON entities(id, owner_id);

-- 2. Relaciones memoria↔entidad (aislamiento reforzado, §2.4)
CREATE TABLE IF NOT EXISTS memory_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,          -- denormalizado: mismo owner que la memoria y la entidad
  memory_id INTEGER NOT NULL,
  entity_id INTEGER NOT NULL,
  relation TEXT NOT NULL,          -- about|decided|uses|depends_on|related_to
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(memory_id, entity_id, relation),
  FOREIGN KEY (memory_id, owner_id) REFERENCES memories(id, owner_id) ON DELETE CASCADE,
  FOREIGN KEY (entity_id, owner_id) REFERENCES entities(id, owner_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memory_links_mem ON memory_links(memory_id);
CREATE INDEX IF NOT EXISTS idx_memory_links_ent ON memory_links(entity_id);
CREATE INDEX IF NOT EXISTS idx_memory_links_owner ON memory_links(owner_id);

-- 3. Relaciones entidad↔entidad (mismo owner en ambos extremos, §2.4)
CREATE TABLE IF NOT EXISTS entity_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,          -- denormalizado: owner común de ambas entidades
  from_entity INTEGER NOT NULL,
  to_entity INTEGER NOT NULL,
  relation TEXT NOT NULL,          -- part_of|depends_on|uses|related_to
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(from_entity, to_entity, relation),
  FOREIGN KEY (from_entity, owner_id) REFERENCES entities(id, owner_id) ON DELETE CASCADE,
  FOREIGN KEY (to_entity, owner_id) REFERENCES entities(id, owner_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_entity_links_from ON entity_links(from_entity);
CREATE INDEX IF NOT EXISTS idx_entity_links_to ON entity_links(to_entity);
CREATE INDEX IF NOT EXISTS idx_entity_links_owner ON entity_links(owner_id);

-- 4. Episodios: resumen de una sesión/conversación (derivado, regenerable)
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,
  thread_id TEXT,
  started_at TEXT, ended_at TEXT,
  summary TEXT NOT NULL,
  topics TEXT,                     -- JSON array de entity_ids/temas
  message_range TEXT,              -- "min_id-max_id" para trazabilidad
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_episodes_owner ON episodes(owner_id, started_at);

-- 5. Contexto de trabajo (plano C): efímero, ligado a tarea/sesión
CREATE TABLE IF NOT EXISTS work_context (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,
  task_id TEXT,                    -- agent_tasks.id o session id
  objective TEXT, state TEXT, files TEXT, decisions TEXT,
  errors TEXT, next_step TEXT, constraints TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  expires_at TEXT                  -- TTL; el consolidado lo limpia
);
CREATE INDEX IF NOT EXISTS idx_workctx_owner ON work_context(owner_id, expires_at);

-- 6. Resumen de conocimiento (plano D): perfil contextual compacto
CREATE TABLE IF NOT EXISTS user_knowledge (
  owner_id TEXT NOT NULL,
  scope TEXT NOT NULL DEFAULT 'private' CHECK (scope IN ('private','shared')),
  summary TEXT NOT NULL,
  generated_at TEXT NOT NULL DEFAULT (datetime('now')),
  source_memory_ids TEXT,          -- JSON: qué recuerdos lo componen (trazabilidad)
  dirty INTEGER NOT NULL DEFAULT 0,-- 1 = pendiente de regeneración
  PRIMARY KEY (owner_id, scope)
);

-- 7. Auditoría de memoria: quién/qué/cuándo/por qué cambió
CREATE TABLE IF NOT EXISTS memory_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  memory_id INTEGER,
  owner_id TEXT NOT NULL,
  event TEXT NOT NULL,             -- proposed|approved|rejected|corrected|superseded|consolidated|expired|injected|queued|extract_failed|requeued|deleted
  actor TEXT NOT NULL,             -- user|voice|llm|system|ui
  detail TEXT,                     -- JSON: motivo, evidencia, mensaje fuente
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_memory_events_mem ON memory_events(memory_id);
CREATE INDEX IF NOT EXISTS idx_memory_events_owner ON memory_events(owner_id, created_at);

-- 8. Cola persistente de consolidación (ver §4.4)
CREATE TABLE IF NOT EXISTS memory_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dedup_key TEXT NOT NULL UNIQUE,  -- hash(owner_id+kind+valor normalizado)
  owner_id TEXT NOT NULL,
  payload TEXT NOT NULL,           -- JSON: candidato completo + source_message_id
  status TEXT NOT NULL DEFAULT 'queued'
         CHECK (status IN ('queued','processing','done','failed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  requeue_count INTEGER NOT NULL DEFAULT 0,  -- reactivaciones manuales (anti-bucle, §4.4)
  next_retry_at TEXT,
  locked_at TEXT,                  -- lease: cuándo se marcó processing
  worker_id TEXT,                  -- quién lo procesa (diagnóstico)
  last_error TEXT,
  error_kind TEXT,                 -- 'retryable' | 'terminal' (NULL si no hay error)
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_memory_queue_status ON memory_queue(status, next_retry_at);
```

### 2.4 Aislamiento relacional reforzado (corrección v3)

El problema: una FK simple `memory_links.memory_id → memories.id` permite crear una fila que referencia una memoria de **otro** `owner_id` si el servicio comete un error o una consulta posterior omite el filtro. Solución en dos capas:

**Capa 1 — FKs compuestas (defensa en base de datos)**:
- `memory_links` y `entity_links` llevan `owner_id` denormalizado.
- `FOREIGN KEY (memory_id, owner_id) REFERENCES memories(id, owner_id)` exige que exista un índice único `(id, owner_id)` en `memories`. Como `id` es PK, se crea `CREATE UNIQUE INDEX idx_memories_owner_id ON memories(owner_id, id)` (aditivo).
- `FOREIGN KEY (entity_id, owner_id) REFERENCES entities(id, owner_id)` igual, con `idx_entities_owner_id`.
- En `entity_links`, **la misma columna `owner_id`** se usa en ambas FKs → es imposible que `from_entity` y `to_entity` pertenezcan a propietarios distintos: la FK compuesta lo rechaza a nivel de BD.
- **Efecto**: aunque una consulta futura olvide `WHERE owner_id=?`, la BD ya impidió la fila cruzada en el momento del INSERT/UPDATE. El aislamiento es estructural, no solo de consulta.

**Capa 2 — Validación en servicio**: `MemoryService` siempre escribe `owner_id` coherente (el del usuario en sesión) y verifica que memoria y entidad pertenecen a ese owner antes de crear el link. La FK compuesta es la red de seguridad.

**Alcance**: el aislamiento es por `owner_id`. `scope` (private/shared) se sigue resolviendo en consulta; un link nunca cruza owners, pero una memoria `private` puede linkar a una entidad `shared` del mismo owner (correcto: la entidad es del usuario).

### 2.5 Índices adicionales sobre `memories` (aditivos)

```sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_owner_id ON memories(id, owner_id);  -- orden (id, owner_id), ver §2.4
CREATE INDEX IF NOT EXISTS idx_memories_owner_status ON memories(owner_id, scope, status);
CREATE INDEX IF NOT EXISTS idx_memories_valid ON memories(status, valid_to);
CREATE INDEX IF NOT EXISTS idx_memories_entity ON memories(entity_id);
```

`memories_fts` no cambia. `bm25()` funciona sobre la tabla FTS5 externa existente.

### 2.6 Aislamiento por usuario — reglas completas

- **Toda tabla nueva con datos de usuario lleva `owner_id`**; `memory_links`/`entity_links` lo llevan denormalizado y lo refuerzan por FK compuesta (§2.4).
- **Toda consulta** filtra `owner_id = ?` y, cuando `scope` existe, `scope IN ('private','shared')` según `allow_shared`.
- `owner_id='jarvis'` + `scope='shared'` = memoria general del sistema (convención §2.1).
- **Test de aislamiento por tabla en M3** (cuando existan links): verificar que un INSERT con `owner_id` distinto al de la memoria/entidad es rechazado por la FK.
- La API REST sin auth (riesgo E6-1.1) sigue documentada; **§12 impone restricción localhost**.

---

## 3. Recuperación inteligente (plano B + A)

### 3.1 Pipeline de recuperación por turno

```
consulta del usuario
  → sanitize_fts_query (existente)
  → candidatos en paralelo:
      a) memories FTS5 (bm25)  — recuerdos consolidados (status='approved', vigentes)
      b) messages FTS5 (bm25, solo rol='user') — episodios históricos
      c) entities por alias/nombre — resolución de referencias
      d) commitments pendientes — contexto de tareas (E5-4C, intacto)
      e) work_context activo no expirado — continuación de tarea en curso
      f) user_knowledge — perfil compacto del usuario (siempre disponible, bajo presupuesto)
  → scoring híbrido determinista (§3.4)
  → dedup por (clave normalizada | message_id | entity_id)
  → presupuesto de contexto (p.ej. ≤800 tokens de memoria)
  → inyección estructurada al system prompt
```

### 3.2 Reglas deterministas

- **Solo `approved`** en memorias persistentes; `pending`/`conflict` solo en turnos de aprobación.
- **Vigencia**: `valid_to` nulo o futuro; `superseded`/`rejected` nunca como vigente (sí como historial con etiqueta temporal).
- **Aislamiento**: `owner_id` + `scope` en TODAS las consultas (§2.6).
- **Presupuesto**: si excede, se trunca por score ascendente y se registra `memory_events(event='injected', detail={kept, dropped})`.
- **Interfaz de ranking**: `MemoryRanker` como protocolo (`rank(candidates, query, ctx) -> list[ScoredMemory]`) para enchufar embeddings en el futuro sin reescribir el pipeline.

### 3.3 Recuperación episódica

- `search_messages` pasa a `bm25()` y filtra `role='user'` para datos del usuario.
- «¿Te acuerdas por qué decidimos mantener Fish Audio?» → FTS encuentra mensajes → se sigue `source_message_id`/`memory_links` hasta la `decision` → se responde con evidencia o se declara «no tengo registro».
- **Nunca presentar inferencias como citas**: el prompt distingue `confirmed` de `inferred`.

### 3.4 Ranking híbrido — normalización, pesos, desempates y evaluación (corrección v3)

**Normalización de BM25** (corregida v3.1): `bm25()` de FTS5 devuelve scores **negativos** donde **más negativo = más relevante**. La normalización debe dar el valor más alto al mejor candidato:
```
bm25_norm = (bm25_max - bm25_raw) / (bm25_max - bm25_min)   # en [0,1]
```
- `bm25_raw` = score devuelto (negativo; el mejor es el más negativo = `bm25_min`).
- Mejor candidato (`raw = min`) → `(max - min)/(max - min) = 1.0`.
- Peor candidato (`raw = max`) → `0.0`.
- Si `max == min` (un solo candidato o empate) → `0.5` para todos.
- Candidato sin match FTS → `bm25_norm = 0`.
Se calcula sobre el conjunto de candidatos de esa consulta (determinista dentro del turno). **La fórmula anterior `(raw-min)/(max-min)` estaba invertida y se corrige aquí.**

**Pesos iniciales** (suman 1.0, ajustables tras benchmark §3.5):

| Componente | Peso | Definición |
|---|---|---|
| `w1` relevancia textual | 0.40 | `bm25_norm` |
| `w2` importancia | 0.20 | `importance_weight`: critical=1.0, high=0.8, medium=0.6, low=0.3, temporary=0.1 |
| `w3` recencia | 0.15 | `exp(-edad_días / vida_media)`; vida_media=30 días para memories, 7 para messages |
| `w4` vigencia | 0.10 | 1.0 si vigente (`valid_to` nulo/futuro), 0.3 si histórica, 0 si `superseded`/`rejected` |
| `w5` entidad | 0.10 | 1.0 si matchea entidad resuelta de la consulta, 0.5 si relacionado, 0 si no |
| `w6` confianza | 0.05 | `confidence` (0..1) |

**Desempates** (deterministas, en orden): score desc → `importance_weight` desc → `last_confirmed_at` desc (NULLS LAST) → `id` desc.

**Criterios de evaluación** (§3.5): el ranking no se considera válido hasta pasar el benchmark.

### 3.5 Benchmark de recuperación (gate antes de activar M2)

- **Conjunto**: ~30 consultas reales representativas (hechos, preferencias, decisiones, "¿te acuerdas…?", referencias indirectas, "no tengo registro").
- ** ground truth**: para cada consulta, los `memory_id`/`message_id` esperados.
- **Métricas**: `recall@5`, `precision@5`, `MRR`, % de consultas que inyectan dentro del presupuesto, latencia p95 del pipeline.
- **Comparación**: bm25-only vs híbrido; umbral mínimo: `recall@5 ≥ 0.8` en consultas con evidencia, `precision@5 ≥ 0.6`, latencia p95 < 200 ms.
- **Regresión**: cualquier cambio de pesos/pipeline re-ejecuta el benchmark; si empeora, se revierte.

---

## 4. Consolidación continua (segundo plano)

### 4.1 Pipeline

```
cola persistente memory_queue (ver §4.4)
  → validación determinista (estructura, usuario, permisos, duplicados, sensibles)
  → dedup: dedup_key UNIQUE + similitud Jaccard ≥ umbral
  → relación: ¿existe memoria similar? ¿la contradice? ¿la amplía?
      · similar+misma vigencia → fusionar (consolidated)
      · contradice → status='conflict', proponer al usuario
      · nueva y estable → pending (proponer aprobación)
  → actualización de user_knowledge (ver §4.7)
  → memory_events (auditoría de cada paso)
```

### 4.2 Propiedades

- **No bloquea la conversación**: corre en hilo/async tras el turno o por lotes.
- **Idempotente**: `dedup_key = hash(owner_id + kind + valor_normalizado)` con UNIQUE.
- **Extracción LLM bajo demanda**: no una llamada por mensaje; se dispara cuando (a) señal explícita, (b) detector heurístico marca dato importante, o (c) consolidación por lote. Regex queda para patrones verificables.

### 4.3 Memoria adaptativa (correcciones)

- Detector de correcciones: «no, eso no es así», «te dije que…», «prefiero que…», «siempre/nunca» repetidos → candidato `preference`/`instruction` con `epistemic='inferred'` y evidencia = mensajes fuente.
- **Umbral de evidencia**: corrección aislada → `pending` baja confianza; correcciones repetidas del mismo tipo → sube confianza y prioriza propuesta.
- Nunca convertir patrones débiles en hechos.

### 4.4 Cola persistente `memory_queue` — adquisición atómica, fallos y reactivación (corrección v3)

**Adquisición atómica multi-proceso** (corrección 2): un lock en memoria no basta si hay varios procesos. Se usa una **adquisición atómica en una sola sentencia SQL**, aprovechando que SQLite serializa escritores:

```sql
UPDATE memory_queue
SET status='processing', locked_at=datetime('now'), worker_id=?, updated_at=datetime('now')
WHERE id = (
  SELECT id FROM memory_queue
  WHERE status='queued' AND (next_retry_at IS NULL OR next_retry_at <= datetime('now'))
  ORDER BY created_at LIMIT 1
)
AND status='queued';   -- guarda optimista: si otro proceso ya lo tomó, rowcount=0
```

- Si `rowcount=1` → el worker adquirió el trabajo de forma atómica (la subconsulta + UPDATE son una sola operación; SQLite garantiza un solo escritor a la vez).
- Si `rowcount=0` → otro proceso lo tomó o no hay trabajo; el worker no hace nada.
- **Lease**: `locked_at` + timeout (p.ej. 5 min). Al arrancar, `status='processing'` con `locked_at` más viejo que el timeout → se marca `queued` de nuevo (recuperación de leases muertos, §4.4 reinicio).
- **Multi-proceso**: seguro porque la adquisición es una única sentencia UPDATE atómica; no hay ventana entre "leer" y "marcar".

**Clasificación de fallos** (corrección 3):

| Tipo | Ejemplos | ¿Reintentable? | Acción |
|---|---|---|---|
| **Retryable** | timeout LLM, error de red, `SQLITE_BUSY`, OOM transitorio | Sí | `attempts+=1`, `error_kind='retryable'`, backoff, reintento hasta `max_attempts=3` |
| **Terminal** | validación determinista fallida, esquema inválido, contenido sensible, dedup irresoluble, `epistemic` incoherente | No | `status='failed'`, `error_kind='terminal'`, evento, **no reintenta** |

**Reactivación de un trabajo fallido** (corrección 3):
- **Automática**: solo los `retryable` con `attempts < max_attempts` y `next_retry_at <= now`.
- **Manual**: operación `requeue(memory_queue_id)` (servicio/admin/UI) que:
  1. Verifica que el trabajo existe y está `failed`.
  2. Incrementa `requeue_count`.
  3. Si `requeue_count > max_requeues` (p.ej. 5) → **no reactiva**, marca `error_kind='terminal'` + evento `requeue_exhausted` (anti-bucle infinito).
  4. Si no → `status='queued'`, `attempts=0`, `next_retry_at=now`, `last_error=NULL`, `error_kind=NULL`, registra `memory_events(event='requeued')`.
- **Anti-ciclos**: `attempts` (por ciclo) + `requeue_count` (total) garantizan que un trabajo no se procese indefinidamente; tras agotar ambos, queda `failed` terminal y solo una intervención humana explícita (nueva fila, no requeue) podría retomarlo.

**Reinicio del backend**: al arrancar, el consolidado (a) recupera leases muertos (`processing` con `locked_at` viejo → `queued`), (b) reprocesa `queued`/`retryable` con `next_retry_at <= now`.

**Duplicado**: `dedup_key` UNIQUE → `INSERT OR IGNORE`; si existe `done`, ignora; si existe `queued`/`failed`, actualiza `payload` y `next_retry_at`.

**Orden**: FIFO por `created_at`; los `failed` no bloquean la cola.

**Lote**: tamaño configurable (p.ej. 5 por ciclo).

### 4.5 Trazabilidad completa (corrección 6)

Cadena de procedencia de punta a punta, todo verificable:

```
messages.id (mensaje original del usuario, role='user')
  → memory_queue.payload.source_message_id  (candidato encolado)
  → memories.source_message_id              (memoria persistente, tras aprobación)
  → memory_events(memory_id, event, detail) (proposed→approved/rejected/corrected)
  → episodes.message_range = "min_id-max_id" (episodio que resume la sesión)
  → user_knowledge.source_memory_ids        (JSON de memories.id que componen el resumen)
```

- **Mensaje → candidato**: `memory_queue.payload` guarda `source_message_id`.
- **Candidato → aprobación**: `memory_events` con `event='proposed'`/`'approved'`/`'rejected'`/`'corrected'` y `detail` con el candidato exacto.
- **Aprobación → memoria**: `memories.source_message_id` + `memories.id`.
- **Memoria → episodio**: `episodes.message_range` cubre los `messages.id` de la sesión; `episodes.topics` referencia `entities.id`.
- **Memoria → resumen**: `user_knowledge.source_memory_ids` lista los `memories.id` usados.
- **Consulta inversa**: dado un `memory_id`, se puede recuperar el mensaje original (`source_message_id` → `messages`), los eventos de su ciclo de vida (`memory_events`), el episodio que lo contextualiza (`episodes` por rango/owner) y si compone el resumen (`user_knowledge.source_memory_ids`).
- **Regla**: ningún eslabón se rompe; si falta `source_message_id`, la memoria se marca `epistemic='inferred'` sin cita textual.

### 4.6 Ciclo de vida de una memoria — archivar vs rechazar vs eliminar (corrección 4)

| Estado | Significado | ¿Recuperable como vigente? | ¿Recuperable como historial? | Transiciones |
|---|---|---|---|---|
| `pending` | Candidato propuesto, sin confirmar | No | No | → approved / rejected / conflict |
| `approved` | Confirmado por el usuario | Sí | Sí | → superseded / archived / deleted |
| `rejected` | Propuesta descartada (nunca fue válida) | No | No (se conserva el registro y el evento) | → (re-propuesta crea nueva fila) |
| `conflict` | Posible contradicción detectada | No | No | → approved (tras resolver) / rejected |
| `superseded` | Reemplazada por una versión más reciente | No | **Sí** (con etiqueta temporal) | terminal |
| `archived` | Retirada tras haber sido válida. **En M1**: `status='approved'` + `archived_at NOT NULL` (no viola el CHECK, no se confunde con `rejected`). **En M3**: `status='archived'` nativo tras reconstrucción (§11.3) | No (excluida por `archived_at`) | **Sí** (con etiqueta temporal) | terminal |
| `deleted` | **Eliminación física** — solo por política explícita (§4.6.1) | No | No | terminal |

**4.6.1 Política de eliminación física** (corrección 4):
- **Nunca automática**: el consolidado, la consolidación y el LLM **no pueden** borrar recuerdos.
- **Solo por acción explícita del usuario**: «elimina este recuerdo» / UI con confirmación que muestre el contenido completo.
- **Siempre auditado**: `memory_events(event='deleted', actor='user', detail={memory_id, value})` antes del DELETE físico.
- **Cascada**: `ON DELETE CASCADE` en `memory_links`/`entity_links`; `memory_events` conserva el evento (no se borra la auditoría).
- **Historial episódico intacto**: `messages` **nunca** se borra; la memoria persistente puede eliminarse, la conversación no.
- **`rejected` ≠ `deleted`**: `rejected` conserva la fila y el evento (trazabilidad de lo propuesto y descartado); `deleted` es la única eliminación física y requiere la política anterior.

### 4.7 `user_knowledge` — criterios de regeneración y recuperación (completado)

**Cuándo se regenera** (invalidación por cambio de `approved`):
- Tras `approve`/`reject`/`supersede`/`consolidate`/`archive`/`delete` de una memoria → marca `user_knowledge.dirty=1` para ese `(owner_id, scope)`.
- El consolidado, al final de cada lote, regenera los `dirty` en segundo plano.
- **Nunca** síncrono en el turno de chat.

**Qué contiene** (solo desde `approved`):
- Solo `status='approved'`, `importance IN ('critical','high','medium')`, vigentes, del `owner_id`+`scope`.
- Máximo ~400 tokens; si excede, prioriza por `importance` + `last_confirmed_at`.
- `source_memory_ids` = JSON con los ids usados → trazabilidad (§4.5).
- **Nunca** incluye `pending`, `rejected`, `conflict`, `superseded`, `archived`, ni texto del LLM sin memoria aprobada detrás.

**Cómo se recupera**:
- Se inyecta como bloque de perfil en el system prompt (prioridad alta, presupuesto ~150 tokens).
- Si no existe o está vacío → no se inyecta nada.
- `generated_at` detecta desfase; si hay `approved` más nuevas que `generated_at` sin regenerar, se prefiere la memoria individual sobre el resumen.

---

## 5. Modelo temporal y vigencia

- `valid_from`/`valid_to` solo cuando se conocen (**nunca inventadas**).
- Al aprobar una memoria que contradice a otra vigente con misma `kind`+entidad → la anterior pasa a `superseded` + `valid_to` = fecha de la nueva; **nunca se borra**.
- Recuperación por defecto devuelve la vigente; preguntas en pasado recuperan la `superseded` con etiqueta temporal.
- `importance='temporary'` → limpieza por consolidación (no se promueve a `user_knowledge`).

---

## 6. Memoria relacional (SQLite, sin grafo)

- `entities` + `memory_links` + `entity_links` cubren el caso de uso sin Neo4j.
- Resolución de referencias: «mi proyecto» → entidad `project` del usuario con más `memory_links` recientes; «Fish Audio» → entidad `tool` por alias.
- Recorrido: «¿qué depende del proyecto JARVIS?» → `entity_links` desde la entidad + `memory_links` de sus memorias.
- **Aislamiento estructural**: las FK compuestas (§2.4) garantizan que ningún link cruce propietarios, aunque una consulta futura omita el filtro.
- Límite conocido: consultas de grafo complejas (multi-salto) menos elegantes que en una BD de grafos; la interfaz `EntityGraph` lo permite sin reescribir servicios.

---

## 7. Aprobación y experiencia conversacional

### 7.1 Flujo de aprobación (voz + UI)

- Candidato `pending` importante → JARVIS propone una vez, de forma natural.
- **Máquina de estados en el turno**: `proposed → awaiting_confirmation → approved|rejected|corrected`. La confirmación debe referirse al candidato exacto mostrado.
- **Nunca** aprobar con «ya», «claro», respuestas ambiguas o silencio. Confirmación explícita: «sí, recuérdalo», «adelante», «no», «olvídalo», o corrección.
- UI: lista completa (contenido, tipo, importancia, confianza, fuente, fecha, estado), acciones ver/editar/aprobar/rechazar/archivar/eliminar (eliminar sigue §4.6.1).
- Corrección del usuario → actualiza el candidato antes de aprobar.

### 7.2 Uso natural (sin anunciar)

- La memoria se inyecta al prompt como contexto, no como narración.
- Detección de «ya te lo dije»: `memory_events(event='injected')` por turno.
- «No tengo información»: si la recuperación no encuentra evidencia, el prompt instruye declarar la ausencia.

---

## 8. Multiusuario y continuidad en nube (diseño, sin implementar sync)

- Todo registro lleva `owner_id` + `scope`; la memoria pertenece al usuario, no al dispositivo.
- Memoria general de JARVIS: convención `owner_id='jarvis'` + `scope='shared'` (§2.1).
- Futuras sesiones/dispositivos: tabla `devices`/`sessions` (fase posterior); sincronización «BD central o replicación por owner_id» — **decisión pendiente**.
- Aislamiento verificado en E6-1.1 se mantiene; **§12 impone restricción localhost**.

---

## 9. Auditoría y transparencia

- `memory_events` registra cada propuesta, aprobación, rechazo, corrección, consolidación, expiración, inyección, encolado, reactivación y eliminación.
- «¿Qué recuerdas de mí?» → consulta `memories` approved + `user_knowledge` + `episodes` recientes, con procedencia (`source_message_id` → mensaje original).
- «¿Por qué crees que…?» → responde con la evidencia o declara que es inferencia (`epistemic='inferred'`).
- Nada de información sensible a usuarios no autorizados: los filtros `owner_id`/`scope` se aplican también a las consultas de auditoría.

---

## 10. Independencia del LLM

| Responsabilidad | LLM | Determinista |
|---|---|---|
| Interpretar conversación | ✅ | — |
| Proponer candidatos | ✅ (esquema JSON validable) | valida estructura |
| Clasificar tipo/epistemic | ✅ propone | valida contra enums |
| Resúmenes de episodios | ✅ | guarda con trazabilidad |
| Persistencia, identidad, permisos | — | ✅ |
| Estados de aprobación | — | ✅ |
| Dedup, vigencia, supersede | — | ✅ |
| Control de acceso, procedencia | — | ✅ |
| Integridad, auditoría | — | ✅ |
| Eliminación física | — | ✅ (solo por política §4.6.1) |

- El LLM **nunca** escribe directamente en `memories`; todo pasa por `MemoryService` con validación.
- Salida LLM inválida/incompleta/alucinada → rechazo + evento; reintento acotado.
- Afirmaciones en hipótesis del usuario → `epistemic='hypothesis'`, nunca `confirmed`.
- Texto generado por JARVIS o informes de agente → no es evidencia de recuerdo del usuario sin confirmación explícita.
- Extracción por mensaje solo con justificación; consolidación por lote para el resto.

---

## 11. Fases de implementación — dependencias y ausencia de ciclos (corrección 8)

Verificación explícita: **no hay dependencias circulares ni fases que requieran tablas de fases posteriores.**

| Fase | Tablas que introduce | Tablas que consume | ¿Requiere tablas futuras? |
|---|---|---|---|
| **M1** | `memories` (ALTER: kind/importance/epistemic/valid_*/last_confirmed_at/supersedes_id/entity_id **sin FK**/archived_at), `memory_events` | `messages`, `memories`, `commitments` | **No** — `entity_id` es INTEGER plano sin FK (la FK se añade en M3 cuando exista `entities`) |
| **M2** | ninguna (solo código de ranking/recuperación) | `memories`, `messages`, `commitments` | **No** |
| **M3** | `entities`, `memory_links`, `entity_links`, `user_knowledge` | `memories`, `messages`, `entities` | **No** — consume M1/M2 ya existentes; **añade la FK de `memories.entity_id`→`entities` mediante reconstrucción controlada de tabla (§11.3)** |
| **M4** | `memory_queue`, `episodes`, `work_context` | `memories`, `messages`, `entities`, `user_knowledge` | **No** — consume M3 ya existente |
| **M5** | ninguna (métricas, limpieza, eval embeddings) | todas | **No** |

**Reglas de dependencia**:
- Lineal estricta: M1 → M2 → M3 → M4 → M5. Ninguna fase vuelve atrás.
- Cada fase introduce **solo** las tablas que consume; las tablas de fases posteriores no existen aún y no se referencian.
- `memory_events` se introduce en **M1** (no en M3) porque la auditoría es necesaria desde la primera aprobación.
- `memory_queue` se introduce en **M4** (no antes) porque M1/M2/M3 usan extracción síncrona por turno; la consolidación por lotes es M4.
- `entity_id` en `memories` se añade en M1 **sin FK** (columna INTEGER nullable); la FK compuesta se crea en M3 junto con `entities`. Esto evita que M1 dependa de una tabla inexistente.
- Si una fase necesita un campo de una tabla futura, se añade como columna nullable en la fase que la introduce y se completa después — nunca se crea la tabla futura antes de tiempo.

### 11.3 Reconstrucción controlada de `memories` en M3 (corrección v3.1)

SQLite **no permite** `ALTER TABLE ADD CONSTRAINT`. Para añadir la FK `memories.entity_id → entities.id` en M3 se requiere reconstrucción controlada:

```sql
PRAGMA foreign_keys = OFF;
BEGIN;
CREATE TABLE memories_new (...esquema completo con FK entity_id REFERENCES entities(id)...);
INSERT INTO memories_new SELECT ... FROM memories;          -- preserva las 17+ filas y todas las columnas
DROP TABLE memories;
ALTER TABLE memories_new RENAME TO memories;
-- Recrear índices: idx_memories_owner_id, idx_memories_owner_status, idx_memories_valid, idx_memories_entity, idx_messages_* (no aplica), etc.
-- Recrear triggers memories_ai/ad/au (FTS5).
-- FTS5: memories_fts es external-content sobre memories. Tras el DROP/RENAME hay que
--   reconstruir el índice FTS: INSERT INTO memories_fts(memories_fts) VALUES('rebuild');
--   (o recrear la virtual table y repoblar desde memories).
COMMIT;
PRAGMA foreign_keys = ON;
PRAGMA foreign_key_check;   -- verifica integridad referencial
```

**Preservación garantizada**: datos (INSERT SELECT completo), índices (recreados), triggers FTS5 (recreados + rebuild), `memories_fts` (rebuild), `source_message_id` y todas las columnas nuevas de M1. **Backup previo obligatorio** (ya hay procedimiento en E6-1.1). Si la reconstrucción falla, se restaura el backup — rollback limpio.

---

## 12. Compatibilidad verificada + restricción de red

| Componente | Estado | Detalle |
|---|---|---|
| **E5-4B** (extracción de compromisos) | ✅ Compatible | `commitments` intacto; en M3 se añade `memory_id` opcional sin romper su API. |
| **E5-4C** (commitments_block + endpoints) | ✅ Compatible | `commitments_block` y `/memory/{user}/commitments` no cambian; la recuperación híbrida los consume como fuente (§3.1d). |
| **SQLite actual** | ✅ Compatible | FTS5 + `bm25()` disponibles; WAL, `foreign_keys=ON` activos. Las 8 tablas nuevas usan `CREATE TABLE IF NOT EXISTS`. **FKs compuestas** (§2.4) requieren `PRAGMA foreign_keys=ON` (ya activo) y los índices únicos `idx_*_owner_id` (aditivos). |
| **`memories` existente** | ✅ Compatible | ALTER TABLE aditivo no toca datos; los 17 recuerdos quedan con `kind/importance/epistemic=NULL` hasta reclasificación en M1. |
| **`messages` + FTS5** | ✅ Intacto | No se modifica; solo cambia la consulta (bm25, role filter). |
| **Cadena de voz Fish** | ✅ Intacta | La memoria vive en el chat (`chat_stream`), no en el pipeline de audio. Fish, STT, VAD, wake word, barge-in, WebSocket/MessagePack/FIFO no se tocan. La aprobación por voz usa el turno existente. |
| **`agent_tasks`** | ✅ Intacto | `work_context` lo referencia por `task_id`; `recall_memory`/`commitments_list` siguen funcionando. |
| **API REST actual** | ✅ Compatible + **restricción** | Endpoints se extienden con campos nuevos. **Restricción de red (corrección 7): el backend DEBE bindear solo a `127.0.0.1` mientras no exista autenticación.** No se habilita `0.0.0.0` ni exposición LAN/WAN. Cualquier cambio a bind de red requiere auth previa (D4). |

---

## 13. Decisiones abiertas (ninguna aprobada aún)

### D1 — Sincronización en nube
- **Alternativas**: (a) BD central única; (b) replicación por `owner_id` con merge; (c) solo local por ahora.
- **Riesgos**: (a) punto único de fallo y latencia; (b) conflictos de merge; (c) no cumple «continuidad entre dispositivos» a corto plazo.
- **Recomendación**: (c) ahora, diseñar esquema para (a)/(b) después. **No implementado.**

### D2 — Política de extracción LLM
- **Alternativas**: (a) LLM en cada mensaje; (b) LLM por lotes + señales explícitas; (c) regex siempre + LLM bajo demanda.
- **Riesgos**: (a) coste/latencia, alucinaciones; (b) latencia en consolidación; (c) regex frágil.
- **Recomendación**: (b)+(c) híbrido. **Pendiente de aprobación.**

### D3 — Limpieza de usuarios de test
- **Alternativas**: (a) archivar fuera de la BD; (b) `is_test` en `profiles` + exclusión en métricas; (c) no tocar.
- **Riesgos**: (a) pérdida de auditoría; (b) filtros en todas las consultas; (c) contaminación persistente.
- **Recomendación**: (b). **Pendiente de aprobación.**

### D4 — Autenticación de API
- **Alternativas**: (a) token local estático; (b) auth por usuario; (c) no tocar (localhost).
- **Riesgos**: (a) token compartido; (b) complejidad innecesaria; (c) exposición si se abre el puerto.
- **Recomendación**: (a) token local antes de cualquier exposición en red; **mientras tanto, bind solo a `127.0.0.1`** (§12). **Pendiente de aprobación.**

### D5 — Regeneración de `user_knowledge`
- **Alternativas**: (a) por consolidación (invalidación); (b) bajo demanda por turno; (c) programada.
- **Riesgos**: (a) desfase si consolidación se retrasa; (b) latencia/coste; (c) datos obsoletos.
- **Recomendación**: (a) invalidación + regeneración en segundo plano con `generated_at`. **Pendiente de aprobación.**

---

## 14. Restricciones respetadas

- SQLite + FTS5 + BM25; sin embeddings ni vectores en esta etapa.
- `MemoryService` se extiende, no se reemplaza; `commitments` E5-4C intacto.
- Migraciones aditivas y reversibles; backup verificado antes de cada fase.
- Sin dependencias nuevas; sin cambio de modelo LLM; sin tocar voz.
- **Backend restringido a `127.0.0.1` mientras no haya auth** (§12).
- Compatibilidad con interfaces actuales (`/memory/...`, `recall_memory`, `commitments_list`).

**Fin del documento v3.1 — arquitectura definitiva. Sin implementación. M1 continúa pendiente de autorización explícita.**
