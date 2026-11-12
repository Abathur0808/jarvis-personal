# MARK 6 — Investigación arquitectónica y roadmap de evolución

**Fecha:** 2026-11-06
**Alcance:** investigación y planificación. No se modificó código, no se
instalaron dependencias, no se implementó funcionalidad.
**Referencias:** OpenJarvis, Jared Rhod (fullstack-agent, ai-memory-vault,
backtalk, ai-visualizer, barehands), Jarvis Institute.

---

## PARTE I — Estado real de nuestro JARVIS

### 1. Arquitectura verificada en código

| Capa | Componente | Estado real |
|---|---|---|
| API | `backend/api/main.py` (FastAPI, SSE, ~1000 líneas) | Funcional; endpoints de chat, voz, memoria, agente, tareas |
| Cerebro | `backend/brain/` — `BrainManager` + Echo/Ollama/OpenAICompat | Funcional; fallback por proveedor; `describe()` para identidad real |
| Contexto | `backend/brain/context.py` — `DEFAULT_SYSTEM_PROMPT`, `identity_block`, `build_messages` | Corregido en auditoría C1–C4 |
| Memoria | `backend/memory/` — SQLite+FTS5, `MemoryRepository`, `MemoryService`, extractor por patrones, scopes private/shared, estados pending/approved/conflict/superseded | Funcional; sin memoria episódica/semántica/procedimental explícita |
| Perfiles | `backend/users/profiles.py` — is_minor, permissions (LOW→CRITICAL) | Funcional |
| Voz | `backend/voice/` — AudioManager (sounddevice), VAD por energía, Whisper (faster-whisper), Piper + Edge TTS (FallbackTTS), wake word por transcripción, máquina de estados, ciclo instrumentado con latencias | Implementado; **validación física pendiente** |
| Agente | `backend/agent/` — `planner.py`, `executor.py` (26 KB), `models.py` (Task/Step con depends_on, risk, attempts, cancel) | Implementado (Fase 7); persistencia y autorizaciones en 7.2 **abierta** |
| Frontend | `frontend/` — orbe holográfico, paneles, CONFIGURACIÓN con AUDIO, CHAT, AGENTE | Funcional |
| Tests | 216 tests, suite conversacional semántica contra Ollama real | Verde |

### 2. Limitaciones conocidas (no declarar resuelto)

- **Voz física sin validar**: Whisper con voz real, correspondencia
  transcripción↔pregunta↔respuesta, latencia percibida. Los tests
  automatizados no cubren el micrófono real.
- **Fase 7.2 abierta**: persistencia de tareas, reanudación tras cierre,
  autorizaciones de riesgo en flujo completo.
- **Sin scheduler**: no hay ejecución programada de tareas.
- **Sin sandboxing**: las herramientas del agente corren con los
  permisos del proceso; no hay aislamiento.
- **Sin aprendizaje**: no hay routing de modelos por historial ni
  mejora basada en resultados.
- **Memoria reactiva**: la recuperación es por consulta (FTS + kv), no
  proactiva ni estructurada por proyectos.
- **Visualización**: el orbe refleja `voice.state`, pero no hay
  visualización de agentes/tareas/memoria en tiempo real.

---

## PARTE II — Análisis de referencias

### 1. OpenJarvis (github.com/open-jarvis/OpenJarvis)

**Qué es:** framework de investigación para IA personal local-first,
organizado en **cinco primitivas**: Intelligence (catálogo de modelos),
Engine (runtime de inferencia: Ollama, vLLM, llama.cpp, cloud),
Agentic Logic (agentes intercambiables), Memory (5 backends: SQLite/FTS5,
FAISS, ColBERT, BM25, Hybrid con RRF), Learning (políticas de routing
Heuristic/TraceDriven/GRPO).

**Piezas clave:**
- `BaseAgent` ABC + `ToolUsingAgent`; 9 agentes: Simple, Orchestrator
  (bucle tool-calling), NativeReAct (Thought-Action-Observation),
  NativeOpenHands (CodeAct), RLM (descomposición recursiva), Operative
  (agente persistente con estado), MonitorOperative (monitoreo
  long-horizon con compresión).
- `EventBus` thread-safe pub/sub; eventos `AGENT_TURN_START/END`,
  `TOOL_CALL_START/END`, `INFERENCE_START/END` (vía
  `InstrumentedEngine`).
- `TelemetryStore` + `TraceCollector`: trazas completas de cada
  operación.
- `SandboxedAgent`: wrapper que ejecuta cualquier agente en contenedor
  Docker/Podman con enforcement de mounts.
- Scheduler: agentes scheduled/continuous (p. ej. `morning_digest`).
- Evaluación: energía, FLOPs, latencia y costo como métricas de primera
  clase junto a accuracy.

**Qué problema resuelve:** coordina agentes especializados con
trazabilidad total y mejora continua basada en trazas reales.

**Ventaja para nosotros:** su separación en primitivas con ABCs es
exactamente el patrón que ya usamos (BrainManager≈Engine,
ConversationManager≈Agentic Logic, MemoryRepository≈Memory). Lo que nos
falta: Learning, sandboxing, scheduler y trazas unificadas.

**Limitaciones:** es un framework de investigación (PyTorch-style),
pesado; sus agentes asumen un engine con `generate/stream`; el sandbox
requiere Docker (no trivial en Windows).

**Equivalente nuestro:** BrainManager, agent/planner+executor,
memory/, core/events.py (bus ya existe).

**Qué falta / qué adaptar:**
- **Traces unificadas**: ya tenemos `cycle_log` de voz y `usage_log`
  del brain; falta un `TraceCollector` transversal (chat + agente +
  voz) con IDs correlacionados.
- **Agentes especializados**: hoy hay UN executor genérico; el patrón
  `BaseAgent` + registro por nombre permitiría agentes por dominio
  (investigación, archivos, sistema) sin duplicar el motor.
- **Learning/routing**: seleccionar modelo Ollama según tipo de tarea
  (chat rápido vs. razonamiento) usando historial de trazas. Empezar
  con heurística, no GRPO.
- **Sandbox**: en Windows, Docker Desktop es opcional; alternativa
  realista: permisos por herramienta + working directory restringido +
  lista de comandos permitidos (ya tenemos risk-tiers).

### 2. Jared Rhod — ecosistema (5 repos)

#### 2a. ai-memory-vault (730★)

**Qué es:** sistema de memoria en **Markdown puro** (Obsidian) que el
agente lee/escribe. Sin vector DB. Piezas: boot config (CLAUDE.md fuera
del vault), VAULT-INDEX (perfil + mapa), notas diarias automáticas con
índice por sesión, perfil dinámico, **Jobs** (una nota maestra por tarea
recurrente que carga solo el contexto necesario), wikilinks.

**Ideas transferibles (conceptuales, no el sistema Obsidian):**
- **Memoria como archivos legibles y exportables**: complemento natural
  de SQLite. SQLite = fuente de verdad estructurada; Markdown = capa de
  lectura humana y respaldo. Regla: una sola fuente de verdad por dato
  (SQLite), Markdown generado/exportado, nunca editado a mano como
  segunda verdad.
- **Notas diarias automáticas**: resumen del día con índice de sesiones
  → implementable como job nocturno que consolida `messages` y tareas.
- **Jobs**: "nota maestra por tarea recurrente" ≈ nuestro equivalente
  sería **perfiles de tarea** (playbooks) en memoria procedimental:
  "cuando Diego pida X, usar estas herramientas y este contexto".
- **Perfil dinámico**: el vault aprende del usuario; nuestro
  `MemoryService` ya extrae preferencias — falta consolidación
  periódica (ver Pilar A).

**Limitación:** asume un agente que lee archivos (Claude Code); nuestro
runtime es FastAPI+SQLite, así que adoptamos el *modelo mental*, no el
formato Obsidian.

#### 2b. backtalk (92★)

**Qué es:** voz para Claude Code. Hold-key → STT local → sesión caliente
del agente → **TTS por oraciones según se generan** (~1–2 s a primer
audio). Barge-in con `--open-mic --barge-in` (requiere auriculares).
**Voice console**: frases exactas para control ("clear the session",
"go hands free", "stop asking for permission"). **Permisos hablados**:
el agente pide aprobación en voz y un sí/no hablado decide.
**Resume de sesión** y **velocidad de voz configurable**.

**Ideas transferibles (sin tocar nuestro Voice Engine):**
- **TTS streaming por oraciones**: hoy sintetizamos la respuesta
  completa (Edge ~2–4 s, Piper ~0,2 s). Partir la respuesta en
  oraciones y sintetizar/reproducir en pipeline reduce el tiempo a
  primer audio drásticamente. Compatible con Piper/Edge actuales.
- **Voice console**: comandos hablados de control ("modo manos libres",
  "cambia al modelo profundo", "aprueba", "rechaza") → nuevo intent
  layer delante de `_voice_chat`, sin cambiar STT/TTS.
- **Aprobaciones habladas**: cuando una tarea del agente requiere
  HIGH/CRITICAL, JARVIS podría preguntar por voz y escuchar sí/no.
  Encaja con el sistema de autorizaciones existente.
- **Barge-in**: ya existe `allow_barge_in` (off por defecto porque la
  propia voz se cortaba). Con auriculares o cancelación de eco real,
  se puede activar.

**Limitación:** está acoplado al SDK de Claude Code; nosotros tenemos
nuestro propio loop — solo copiamos patrones.

#### 2c. ai-visualizer (116★)

**Qué es:** visualizadores full-screen (circuit board, orbe de
partículas, Matrix, constelación) **sin dependencias**, servidos por un
mini-servidor Python, **sincronizados con el bus de señales real** del
agente de voz: idle/listening/thinking/speaking + nivel de micrófono.

**Transferible:** ya tenemos orbe + estados; el diferencial es
**granularidad de estados** (SPEECH_DETECTED, TRANSCRIBING, PLANNING,
EXECUTING, VERIFYING, WAITING_APPROVAL) y **visualización de agentes**.
Nuestra arquitectura SSE (`/voice/stream`, `/agent/stream`) ya es el
"bus de señales" equivalente; falta emitir eventos de agente al mismo
canal visual.

#### 2d. barehands (1109★)

**Qué es:** control de pantalla/gestos con webcam (MediaPipe), sin
headset. Manipula notas/imágenes en un tablero propio.

**Evaluación de viabilidad en Windows:** técnicamente posible
(MediaPipe + OpenCV), pero: (1) es una interfaz de *tablero de notas*,
no control general del PC; (2) latencia de webcam + tracking es alta
para interacción fluida; (3) seguridad: gestos accidentales pueden
disparar acciones. **Recomendación: NO priorizar.** Si algún día se
quiere "control visual del entorno", empezar por automatización de
escritorio acotada (pyautogui con permisos) antes que gestos.

#### 2e. fullstack-agent (1234★)

**Qué es:** meta-instalador (wizard de Claude Code) que ensambla los 4
repos anteriores. Filosofía: "configuration-over-relocation", piezas
opcionales, adopta instalaciones previas.

**Transferible:** es un *installer*, no una arquitectura. Su valor para
nosotros es nulo como código; como referencia de UX de setup, nuestro
instalador ya es más maduro (venv, scripts, docs).

### 3. Jarvis Institute (jarvis.institute)

**Qué es:** producto comercial de referencia (Windows, $9.99 lifetime).
Sin código abierto; se estudian capacidades visibles.

**Capacidades observadas:**
- **Command Center**: pantalla única con tareas activas (barras de
  progreso), operaciones actuales, aprobaciones (Needs You con
  Approve/Decline), actividad reciente, alertas, dispositivos.
- **Cuatro pestañas**: Command Center, AI Core, AI Voice, Settings.
- **Bottom bar**: hablar o escribir; "Speak responses"; **Free Hand**
  ("Hey Jarvis"); **Auto-approve** (off por defecto, con aviso).
- **Emergency Stop** y **Take Control**: detienen herramientas, voz y
  rutinas al instante; Resume/Give Back.
- **Rutinas programadas**: describir en lenguaje natural, elegir
  horario, pausar/editar/ejecutar.
- **Briefings**: resumen matutino y digest nocturno por WhatsApp,
  respetando quiet hours y cooldown.
- **Privacidad visible**: modo STRICT local-only; log de qué modelos
  cloud fueron llamados (sin contenido); tokens cifrados en dispositivo.
- **70+ herramientas**: shell, archivos, git, Docker, navegador, Jira,
  mensajería — con aprobaciones.
- **Resiliencia**: si una fuente del briefing falla, el resto se muestra.

**Qué replicar con nuestra arquitectura (conceptos, no su UI):**
- Pantalla Mission Control (Pilar C) — ya tenemos la mitad (SSE +
  paneles); falta vista de tareas/agentes/aprobaciones.
- Emergency Stop / Take Control — trivial de implementar sobre
  `AgentManager.cancel` + `voice.stop` + scheduler pause.
- Rutinas — scheduler simple (ver roadmap).
- Briefings — job nocturno/matutino que consolida memoria + tareas y
  notifica (SSE + futura PWA).
- "Needs You" — ya existe el flujo de autorizaciones; falta la vista
  dedicada.

---

## PARTE III — Análisis comparativo consolidado

| Capacidad | OpenJarvis | Jared Rhod | Jarvis Institute | **JARVIS hoy** | Brecha |
|---|---|---|---|---|---|
| Agentes especializados | 9 tipos con ABC | — | herramientas | 1 executor genérico | Media |
| Planificación | Orchestrator/RLM | — | — | planner+executor con depends_on | Baja |
| Verificación | TraceCollector | — | muestra resultado | TaskState.VERIFYING | Baja |
| Persistencia de tareas | Operative/Monitor | — | rutinas | 7.2 en curso | Media |
| Scheduler | Sí (scheduled/continuous) | — | rutinas + briefings | No | Alta |
| Sandbox | Docker/Podman | — | permisos | risk-tiers sin aislamiento | Media |
| Learning/routing | TraceDriven/GRPO | — | — | No | Alta |
| Trazas | EventBus + TelemetryStore | bus de señales | log de modelos cloud | cycle_log + usage_log parciales | Media |
| Memoria | 5 backends + hybrid | vault Markdown + Jobs + diarias | memoria local | SQLite+FTS5+kv+servicio | Media |
| Voz | — | backtalk (streaming TTS, voice console, aprobaciones habladas) | voz + Free Hand | Whisper+Piper/Edge, VAD, wake word, barge-in opcional | Baja-Media |
| Visual | — | ai-visualizer (estados reales) | Command Center completo | orbe + paneles básicos | Media |
| Control de pantalla | NativeOpenHands (CodeAct) | barehands (gestos) | 70+ herramientas | herramientas del agente (Fase 4/7) | Media |
| Aprobaciones | — | permisos hablados | Needs You + auto-approve | risk-tiers HIGH/CRITICAL | Baja |
| Emergency stop | — | — | Sí | cancel de tarea; no global | Baja |
| Briefings | morning_digest | — | sí (WhatsApp) | No | Media |

---

## PARTE IV — Roadmap propuesto (tres pilares)

### PILAR A — Memoria realmente inteligente

**Diagnóstico:** tenemos persistencia robusta (SQLite+FTS5, scopes,
aprobaciones, conflictos) pero 100% reactiva. Falta: estructura por
tipo de memoria, consolidación, proactividad y legibilidad.

**Propuesta por fases (sin duplicar la BD):**

1. **A1 — Tipos de memoria explícitos** (sin migración disruptiva):
   añadir `kind` a los recuerdos existentes (`episodic`, `semantic`,
   `procedural`, `preference`) inferido por el extractor; los kv
   existentes se clasifican como `semantic`/`preference`.
   - *Episódica*: eventos con fecha ("el 3/11 probamos X") → derivable
     de `messages` + tareas; no duplicar, indexar.
   - *Semántica*: hechos del usuario (ya existe).
   - *Procedimental*: playbooks ("cómo hago X") → nueva tabla ligera
     `procedures` o namespace kv `user:<id>:procedures`.
   - *Contextual*: estado actual del proyecto/sesión → efímero, no
     persistido como recuerdo.
2. **A2 — Consolidación nocturna** (job): resume el día, detecta
   contradicciones (ya existe `conflict`), propone fusiones, genera
   nota diaria en `data/daily/YYYY-MM-DD.md` (capa Markdown legible,
   SQLite sigue siendo la verdad).
3. **A3 — Recuperación proactiva selectiva**: en `ConversationManager`,
   además de FTS por consulta, inyectar **máximo 3 recuerdos** de alto
   valor: (a) del proyecto activo detectado por palabras clave del
   workspace, (b) compromisos pendientes (nueva tabla `commitments` o
   recuerdos con `kind=commitment` + fecha), (c) correcciones
   recientes del usuario. Regla dura: saludos → 0 recuerdos (ya
   implementado); preguntas generales → solo si FTS score alto.
4. **A4 — Perfil dinámico**: consolidar preferencias dispersas en un
   `profile_summary` por usuario, regenerado en A2, inyectado como
   bloque corto (≤10 líneas) en el system prompt.
5. **A5 — Trazabilidad**: cada recuerdo guarda `source_message_id`
   (ya existe) + `created_by` (user/agent/system) + `confidence`.

**Privacidad:** se conserva todo lo actual (scopes, aprobaciones,
menores, filtro de sensibles). Markdown es exportación, nunca fuente
de escritura manual.

### PILAR B — Mission Control y orquestación

**Diagnóstico:** `planner.py` + `executor.py` ya hacen plan→pasos→
verificación con `depends_on`, `risk`, `attempts`, cancelación y
persistencia (7.2). Falta: coordinador multi-agente, scheduler,
sandbox real, reintentos inteligentes y la vista Mission Control.

**Propuesta:**

1. **B1 — Cerrar 7.2 primero** (requisito previo): persistencia de
   tareas, reanudación tras reinicio, flujo de autorización completo.
2. **B2 — CoordinatorAgent**: patrón `BaseAgent` (inspirado en
   OpenJarvis) sobre nuestro executor: descompone objetivos complejos
   en subtareas, asigna a "agentes de dominio" (investigación, archivos,
   sistema, memoria) que son **perfiles de herramientas**, no procesos
   separados. Un solo proceso, múltiples roles — suficiente para
   hardware local y evita la complejidad de multi-proceso.
3. **B3 — Scheduler**: tabla `schedules` (cron simple o intervalo) +
   worker en el lifespan de FastAPI; rutinas en lenguaje natural se
   convierten a plan una vez y se re-ejecutan. Briefing matutino como
   primera rutina.
4. **B4 — Sandbox pragmático Windows**: sin Docker obligatorio.
   Capas: (a) working directory por tarea, (b) allowlist de comandos
   por risk-tier, (c) timeouts y límites de output, (d) opcional:
   job objects de Windows para límites de recursos. Docker como
   backend opcional si el usuario lo instala.
5. **B5 — Reintentos y verificación**: backoff exponencial por paso,
   verificación con segunda llamada al modelo ("¿el resultado cumple el
   objetivo?") solo para tareas HIGH, registro de lecciones en memoria
   procedimental (A1).
6. **B6 — Emergency Stop global**: endpoint `/control/stop` que cancela
   tareas, detiene voz y pausa scheduler; `/control/resume`.
7. **B7 — Notificaciones**: SSE ya existe; añadir toast en frontend +
   sonido TTS opcional al completar/fallar tarea.

### PILAR C — Presencia visual viva y sincronizada

**Diagnóstico:** orbe + `voice.state` + mic_level ya sincronizados con
señales reales. Falta granularidad de estados de agente y vista
Mission Control.

**Propuesta:**

1. **C1 — Máquina de estados visual unificada**: extender
   `VoiceState` con estados de agente (`PLANNING`, `EXECUTING`,
   `VERIFYING`, `WAITING_APPROVAL`, `COMPLETED`) emitidos por
   `AgentManager` al mismo bus SSE. Regla: ningún estado visual sin
   evento real detrás (ya cumplido en voz; extender a agente).
2. **C2 — Orbe por capas**: anillos orbitales que giran al EXECUTING,
   onda de partículas al SPEAKING, pulso de aprobación en
   WAITING_APPROVAL. Todo con Canvas 2D (sin dependencias nuevas) o
   WebGL ligero si se justifica.
3. **C3 — Mission Control (nueva vista)**: panel con agentes/tareas
   activas, progreso por paso, herramientas usadas, aprobaciones
   pendientes (Approve/Decline), memoria recuperada en el último turno
   y actividad reciente. Datos 100% desde `/agent/*` y `/voice/status`
   existentes + nuevos endpoints de tareas.
4. **C4 — Panel compacto expandible**: la esfera como launcher;
   click expande Mission Control; drag para reposicionar.
5. **C5 — TTS streaming visual**: cuando se implemente TTS por
   oraciones (B-vía backtalk), el orbe muestra "hablando" por oración
   real, no por temporizador.

---

## PARTE V — Priorización y dependencias

```
Fase 7.2 (cerrar) ──► B2 Coordinator ──► B3 Scheduler ──► B4 Sandbox
       │                                    │
       ▼                                    ▼
A1 Tipos memoria ──► A2 Consolidación ──► A3 Recuperación proactiva
       │
       ▼
C1 Estados visuales ──► C3 Mission Control ──► C2 Orbe por capas
```

**Orden recomendado:**
1. **Validación física de voz** (pendiente del usuario) — sin esto,
   todo lo demás se apoya en una base no confirmada.
2. **Cerrar Fase 7.2** — prerequisito de B.
3. **A1 + C1** (baratos, alto impacto percibido).
4. **B2 + B6** (coordinador + emergency stop).
5. **A2/A3 + C3** (memoria proactiva + Mission Control).
6. **B3 scheduler + briefings**.
7. **B4 sandbox** (cuando haya herramientas de riesgo real).
8. **C2/C4/C5** (pulido visual).

**Lo que NO se recomienda ahora:** barehands/gestos, multi-proceso de
agentes, vector DB, Docker obligatorio, GRPO learning, copiar UI de
Jarvis Institute.

---

## PARTE VI — Riesgos

- **Scope creep**: MARK 6 es amplio; cada pilar debe cerrarse con
  validación física como Fase 7.2.
- **Latencia de voz**: TTS streaming (backtalk) es la mejora de mayor
  impacto percibido y menor riesgo — candidata a adelantar.
- **Memoria proactiva**: riesgo de "recuerdos aleatorios"; mitigar con
  top-3 duro y scores mínimos.
- **Scheduler**: tareas descontroladas; empezar con briefings
  read-only.
- **Windows**: sandbox y gestos son las áreas más frágiles; preferir
  soluciones nativas.

---

## Fuentes consultadas

- github.com/open-jarvis/OpenJarvis (+ docs open-jarvis.github.io)
- github.com/jaredrhod/{ai-memory-vault, backtalk, ai-visualizer,
  barehands, fullstack-agent} (+ jaredrhod.com)
- jarvis.institute (+ /dashboard-guide, /guide, blog)
