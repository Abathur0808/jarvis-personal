# MARK 6 — Plan de implementación

**Fecha:** 2026-11-06
**Alcance de este documento:** auditoría, investigación de referencias y
planificación. **No se modificó código, no se instalaron dependencias.**
**Base previa:** `docs/mark6-investigacion.md` (investigación arquitectónica
ya realizada) + verificación directa del código el 2026-11-06.

---

## 1. Visión del proyecto

JARVIS debe ser un **mayordomo digital**: conoce al usuario, comprende el
contexto, conversa por voz y texto con personalidad propia, ejecuta tareas
bajo supervisión, recuerda, se anticipa y tiene presencia permanente en el
escritorio. No es un chatbot ni una demo visual.

Personalidad central: elegancia, inteligencia, educación, seguridad sin
arrogancia, humor británico, ironía sutil, profesionalismo, cercanía
natural. Misma identidad en voz, chat, notificaciones y acciones.

## 2. Estado real de la arquitectura (verificado en código)

| Capa | Componente | Estado |
|---|---|---|
| API | `backend/api/main.py` — FastAPI, SSE (`/voice/stream`, `/agent/stream`), ~30 endpoints | Implementada y probada |
| Cerebro | `backend/brain/` — `BrainManager` + Echo/Ollama/OpenAICompat, `describe()`, fallback | Implementada y probada |
| Contexto | `backend/brain/context.py` — system prompt, `identity_block`, `build_messages` | Implementada y probada |
| Memoria | `backend/memory/` — SQLite+FTS5, `MemoryRepository`, `MemoryService`, scopes, estados pending/approved/conflict/superseded | Implementada y probada |
| Perfiles | `backend/users/profiles.py` — is_minor, permissions LOW→CRITICAL | Implementada y probada |
| Voz | `backend/voice/` — AudioManager (sounddevice), VAD por energía, faster-whisper, Piper + Edge TTS (FallbackTTS), wake word por transcripción, máquina de estados, ciclo instrumentado | Implementada; **8/8 ciclos validados físicamente** (última validación) |
| Agente | `backend/agent/` — planner + executor (depends_on, risk, attempts, cancel), persistencia, autorizaciones HIGH/CRITICAL | Implementada (Fases 7 y 7.2) |
| Eventos | `backend/core/events.py` — `EventBus` pub/sub síncrono, eventos inmutables con `trace_id` | Implementada (mínima: 3 eventos de dominio) |
| Frontend | `frontend/` — orbe holográfico (`sphere.js`), paneles, CONFIGURACIÓN/AUDIO, CHAT, AGENTE (`app.js` ~54 KB) | Implementada y probada |
| Escritorio | `desktop/` — pywebview + pystray + backend_manager | Implementada y probada |
| Tests | **222 tests** en verde (ejecutados 2026-11-06, 41 s) | Verde |

### Corrección reciente verificada

- `get_history()` devolvía mensajes antiguos → corregido a recientes
  (`rows[:limit]`), con tests de regresión.
- `OllamaProvider` reintenta 3 veces ante contenido vacío y nunca lo trata
  como éxito; `BrainManager` mantiene el rechazo de vacío.
- 20 solicitudes consecutivas reales sin respuestas vacías.

## 3. Estado de las 14 fases del roadmap

| Fase | Nombre | Estado |
|---|---|---|
| 1 | Núcleo e infraestructura | Cerrada |
| 2 | Memoria personal y contextual | Cerrada |
| 3 | Sistema de voz natural | Cerrada (8/8 validación física) |
| 4 | Cerebro, razonamiento y personalidad | Cerrada |
| 5 | Presencia holográfica e interfaz | Cerrada |
| 6 | Aplicación de escritorio | Cerrada |
| 7 | Agentes y ejecución de tareas | Cerrada (7.2 validada) |
| 8 | Percepción y control del computador | **Pendiente — siguiente gran objetivo** |
| 9 | Memoria avanzada y conocimiento operativo | Pendiente |
| 10 | Orquestación y agentes especializados | Pendiente |
| 11 | Mission Control y supervisión | Pendiente |
| 12 | Proactividad, rutinas y automatización | Pendiente |
| 13 | Aprendizaje controlado y mejora continua | Pendiente |
| 14 | Continuidad, nube y madurez | Pendiente |

MARK 6 es un **hito técnico** dentro de este roadmap, no una fase nueva.

## 4. Funcionalidades verificadas

- Chat texto con memoria persistente y contexto (FTS5 + kv).
- Voz completa: wake word «Jarvis», VAD, Whisper STT, TTS (Edge/Piper con
  fallback), máquina de estados, ciclo instrumentado con latencias por
  etapa, `cycle_log`.
- Agente: plan→pasos→verificación, cancelación, persistencia, autorizaciones
  interactivas, SSE de eventos.
- Perfiles, permisos, modo privado (bloquea proveedores externos),
  dispositivos de audio configurables en caliente.
- Escritorio: ventana pywebview + bandeja + gestor de backend.
- Corrección de historial Ollama (recientes + reintentos).

## 5. Funcionalidades parcialmente implementadas

- **TTS**: sintetiza la respuesta **completa** antes de reproducir
  (`_synthesize` → `play`). No hay streaming por oraciones → latencia
  percibida alta en respuestas largas (problema registrado).
- **EventBus**: existe pero solo 3 eventos de dominio; voz y agente no
  publican trazas unificadas (cada uno tiene su propio log).
- **Estados visuales**: el orbe refleja `voice.state`; los estados de
  agente (PLANNING/EXECUTING/VERIFYING/WAITING_APPROVAL) no llegan al orbe.
- **Barge-in**: implementado pero desactivado por defecto (la propia voz
  de JARVIS lo activaba por eco).
- **Transcripciones**: fragmentos de respuestas anteriores se cuelan en
  transcripciones (problema registrado, causa no aislada).

## 6. Funcionalidades pendientes (fuera de MARK 6)

- Percepción del computador (pantalla, ventanas, procesos) → **Fase 8**.
- Control del PC (ratón/teclado) → **Fase 8**.
- Memoria episódica/semántica/procedimental explícita → Fases 9-10.
- Scheduler/rutinas/briefings → Fase 12.
- Mission Control completa → Fase 11.
- Aprendizaje/routing de modelos → Fase 13.
- Multi-dispositivo/nube → Fase 14.

## 7. Resultado de las pruebas

- Suite: **222 passed** (2026-11-06).
- Voz física: **8/8 ciclos** respondidos (última validación de Diego).
- Regresión Ollama: 20/20 solicitudes sin vacíos.
- **No confundir**: los tests automatizados no validan micrófono real;
  la animación del orbe refleja estados reales (verificado en código);
  una respuesta generada no equivale a una tarea ejecutada (el agente
  tiene estados y verificación propios).

## 8. Problemas técnicos actuales

1. **Latencia TTS en respuestas largas** (registrado): síntesis completa
   antes de reproducir. Causa: `synthesize()` devuelve el array entero.
2. **Eco en transcripciones** (registrado): fragmentos de la voz de
   JARVIS se transcriben como si fueran del usuario. Causa probable:
   VAD no distingue eco del altavoz; `allow_barge_in` off mitiga pero
   no elimina.
3. **EventBus infrautilizado**: sin trazas unificadas chat+voz+agente.
4. **Sin estados de agente en UI**: el orbe no muestra PLANNING/EXECUTING.
5. **Deuda técnica menor**: scripts `_dbg_*.py`/`_audit_*.py` en raíz
   (limpiables); `app.js` monolítico (~54 KB).

---

## 9. Investigación de OpenJarvis

**Qué es:** framework de investigación de IA personal local-first con
cinco primitivas: Intelligence (catálogo de modelos), Engine (runtime de
inferencia), Agentic Logic (agentes intercambiables), Memory (5 backends),
Learning (routing de modelos).

**Piezas relevantes:**
- `BaseAgent` ABC + agentes especializados (Orchestrator, NativeReAct,
  Operative, MonitorOperative).
- `EventBus` thread-safe + `TraceCollector`/`TelemetryStore`: trazas
  completas de cada operación.
- `SandboxedAgent`: ejecución en contenedor.
- Scheduler de agentes; evaluación de energía/latencia/costo.

**Equivalente nuestro:** BrainManager≈Engine, ConversationManager≈Agentic
Logic, MemoryRepository≈Memory, `core/events.py`≈EventBus.

**Qué aporta a JARVIS:**
- **Trazas unificadas**: ya tenemos `cycle_log` (voz) y `usage_log`
  (brain); falta un `TraceCollector` transversal con IDs correlacionados
  (chat + voz + agente en una sola traza).
- **Agentes por dominio**: patrón `BaseAgent` + registro permitiría
  agentes de investigación/archivos/sistema sin duplicar el motor.
- **Learning/routing**: seleccionar modelo según tipo de tarea usando
  historial de trazas (empezar con heurística, no GRPO).

**Limitaciones:** framework de investigación pesado (PyTorch-style);
sandbox requiere Docker (no trivial en Windows).

**Decisión:** **adaptar** (trazas + patrón BaseAgent). **Descartar**:
sandbox Docker obligatorio, GRPO, multi-backend de memoria.

## 10. Investigación de Jared Rhod

### 10a. ai-memory-vault

Sistema de memoria en **Markdown puro** (Obsidian) que el agente lee/escribe.
Piezas: boot config, VAULT-INDEX, notas diarias automáticas, perfil
dinámico, **Jobs** (nota maestra por tarea recurrente).

**Transferible (modelo mental, no Obsidian):**
- Memoria como archivos legibles: SQLite = verdad estructurada; Markdown =
  capa de exportación/lectura humana (nunca segunda fuente de verdad).
- Notas diarias automáticas → job nocturno de consolidación.
- Jobs ≈ **playbooks/procedimientos** en memoria procedimental.
- Perfil dinámico → consolidación periódica de preferencias.

**Decisión:** **adaptar** en Fases 9-10 (memoria avanzada). No en MARK 6.

### 10b. backtalk

Voz para Claude Code: **TTS por oraciones según se generan** (~1-2 s a
primer audio), barge-in, voice console (comandos hablados de control),
**aprobaciones habladas** (sí/no hablado decide), resume de sesión.

**Transferible (sin tocar el Voice Engine):**
- **TTS streaming por oraciones**: partir la respuesta en oraciones y
  sintetizar/reproducir en pipeline → reduce tiempo a primer audio
  drásticamente. Compatible con Piper/Edge actuales. **Mayor impacto
  percibido, menor riesgo.**
- Voice console: comandos hablados ("modo manos libres", "aprueba",
  "rechaza") → intent layer delante de `_voice_chat`.
- Aprobaciones habladas: cuando una tarea HIGH/CRITICAL requiere
  autorización, JARVIS pregunta por voz y escucha sí/no.
- Barge-in: ya existe `allow_barge_in`; con auriculares o cancelación
  de eco real se puede activar.

**Decisión:** **adoptar** TTS streaming + voice console en MARK 6.
Aprobaciones habladas → Fase 11 (Mission Control). Barge-in → investigar
en MARK 6, activar solo si el eco se resuelve.

### 10c. ai-visualizer

Visualizadores full-screen sincronizados con el **bus de señales real**
del agente (idle/listening/thinking/speaking + nivel de micrófono).

**Transferible:** ya tenemos orbe + estados; el diferencial es
**granularidad de estados** (SPEECH_DETECTED, TRANSCRIBING, PLANNING,
EXECUTING, VERIFYING, WAITING_APPROVAL) y visualización de agentes.
Nuestra SSE ya es el "bus de señales" equivalente.

**Decisión:** **adaptar** en MARK 6 (estados de agente al orbe vía SSE).

### 10d. barehands

Control de pantalla/gestos con webcam (MediaPipe). Interfaz de tablero
de notas, no control general del PC.

**Evaluación:** latencia alta, seguridad riesgosa (gestos accidentales),
no es control general. **Decisión:** **descartar**. Si se quiere control
visual, empezar por automatización de escritorio acotada (Fase 8).

### 10e. fullstack-agent

Meta-instalador (wizard) que ensambla los 4 repos anteriores.

**Decisión:** **descartar** como código; nuestro instalador ya es más
maduro.

## 11. Investigación de Jarvis Institute

Producto comercial de referencia (Windows, $9.99 lifetime). Sin código
abierto; se estudian capacidades visibles.

**Capacidades observadas:**
- **Command Center**: tareas activas, operaciones, aprobaciones (Needs
  You con Approve/Decline), actividad reciente, alertas.
- **Emergency Stop** y **Take Control**: detienen herramientas, voz y
  rutinas al instante.
- **Rutinas programadas** en lenguaje natural.
- **Briefings**: resumen matutino y digest nocturno.
- **Privacidad visible**: modo STRICT local-only; log de modelos cloud.
- **70+ herramientas** con aprobaciones.
- **Resiliencia**: si una fuente del briefing falla, el resto se muestra.

**Transferible (conceptos, no su UI):**
- Pantalla Mission Control → Fase 11.
- Emergency Stop / Take Control → trivial sobre `AgentManager.cancel` +
  `voice.stop`; **candidato a MARK 6** (barato, alto valor).
- Rutinas/briefings → Fase 12.
- "Needs You" → ya existe el flujo de autorizaciones; falta la vista.

**Decisión:** **adaptar** Emergency Stop en MARK 6; el resto en fases
posteriores.

## 12. Investigación de Dani el Arquitecto.com

**URL identificada:** `https://dannyelarquitecto.com/` (sitio correcto:
"Danny el Arquitecto", JARVIS cinematográfico).

**Qué es:** producto comercial JARVIS con versiones Free/Plus/Pro,
entregado como acceso digital (no app descargable). Características:
- **Marks**: versionado por "Marks" (MARK 6, 7, 8...) — coincide con
  nuestra nomenclatura de hitos.
- **Copiloto (MARK 6)**: su MARK 6 es un copiloto web que vive en
  cualquier página del navegador.
- **Mission Control**: centro de operaciones con equipo de agentes.
- **Voz cinematográfica** (Cartesia, clonada) en Pro; voz del navegador
  (Web Speech API) en Free.
- **BYOK**: el usuario conecta su propia llave de IA (Gemini, Cartesia);
  JARVIS no incluye créditos de IA.
- **Memoria**: "memoria que lo recuerda de verdad, sesión a sesión";
  "memoria semántica profunda" en Pro.
- **Multi-dispositivo**: 2 dispositivos simultáneos; "su JARVIS lo sigue
  en todos sus equipos".
- **Token Pro**: acceso por token, 2 dispositivos, liberación manual.

**Qué aporta a JARVIS:**
- **Validación de nomenclatura**: "Marks" como hitos de evolución es una
  convención real en productos JARVIS.
- **Copiloto web**: su MARK 6 es un copiloto en el navegador — análogo
  conceptual a nuestra futura presencia en el escritorio/navegador.
  Refuerza que MARK 6 debe mejorar la **experiencia de presencia y voz**,
  no añadir capacidades de Fase 8.
- **BYOK**: ya tenemos BrainManager con proveedores configurables;
  refuerza la importancia de la privacidad visible.
- **Voz cinematográfica**: su diferenciador Pro es la voz; nuestro
  equivalente es Piper/Edge local — la **calidad de voz y latencia** es
  un diferenciador clave (refuerza TTS streaming).
- **Multi-dispositivo**: Fase 14.

**Limitaciones:** producto cerrado, sin código; sus "Marks" son suyos,
no los nuestros. No copiar su UI ni su modelo de negocio.

**Decisión:** **referencia conceptual**. Sin adopción técnica directa.

## 13. Investigación de Trokko / Troko Desk

**URL identificada:** `https://troko.vercel.app/` (sitio correcto:
"Troko — Un pequeño robot. Grandes ideas.").

**Qué es:** compañero de escritorio **hardware** (robot físico ESP32-S3,
pantalla 240×240, micrófono, altavoz, carcasa 3D). Basado en el servidor
open-source **Xiaozhi**. Todo se maneja por **comando de voz**.

**Capacidades:**
- Conversación y control por voz.
- **Hábitos y tareas**: crearlos, marcarlos, revisar progreso.
- **Recordatorios y temporizadores**.
- **Modo concentración** integrado.
- **Búsqueda web** integrada (responde hablando).
- **Estado del equipo**: "pregúntale cómo va tu ordenador".
- **Escritorio ordenado**: gestiona carpetas del escritorio y lo limpia.
- **Notificaciones y control por Telegram**: avisa en el móvil y se
  controla desde la app sin voz.
- Pantalla 240×240: un mensaje por pantalla, estados legibles a distancia.
- Ojos que comunican escucha/pensamiento/alegría/sueño/curiosidad.
- Hardware abierto (ESP32, firmware legible).

**Qué aporta a JARVIS:**
- **Validación de concepto**: un compañero de escritorio con voz,
  hábitos, recordatorios, modo concentración y control del PC es
  exactamente la visión de JARVIS. Troko lo hace en hardware; nosotros en
  software (orbe + voz + agentes).
- **Hábitos/tareas/recordatorios**: conceptos de Fase 12 (proactividad)
  y Fase 9 (memoria de compromisos). El modelo "hábitos con progreso"
  es más ligero que "tareas complejas" — buen punto de partida.
- **Estado del equipo**: "¿cómo va mi ordenador?" → Fase 8 (percepción).
  Troko ya lo tiene; nosotros lo tendremos en Fase 8.
- **Escritorio ordenado**: gestión de archivos del escritorio → Fase 8.
- **Telegram**: canal de notificaciones/control remoto → Fase 14
  (multi-dispositivo). Idea valiosa: JARVIS podría notificar por
  Telegram sin ser nube completa.
- **Pantalla de estados**: "un mensaje por pantalla, legible a distancia"
  → refuerza que el orbe debe comunicar estado de un vistazo.
- **Ojos con estados**: validación de que los estados visuales
  (escucha/pensamiento/alegría) son el lenguaje correcto.

**Limitaciones:** es hardware (ESP32), no software de escritorio;
su "IA" vive en el servidor Xiaozhi (cloud); no tiene agentes ni
planificación compleja. Su escritorio limpio es básico (ordenar
carpetas), no control del PC.

**Decisión:** **adaptar conceptos** (hábitos, recordatorios, modo
concentración, estado del equipo, Telegram) en fases 8/12/14. **No
adoptar** su arquitectura (Xiaozhi/cloud) ni su hardware.

---

## 14. Comparación referencias vs. arquitectura propia

| Referencia | Aporte principal | Qué tenemos | Qué falta | Decisión |
|---|---|---|---|---|
| OpenJarvis | Trazas unificadas, BaseAgent, learning | EventBus mínimo, BrainManager, Memory | TraceCollector transversal, agentes por dominio, routing | Adaptar trazas; agentes en Fase 10 |
| ai-memory-vault | Markdown legible, notas diarias, Jobs/playbooks | SQLite+FTS5+kv, MemoryService | Consolidación nocturna, procedimientos, export Markdown | Adaptar en Fases 9-10 |
| backtalk | TTS streaming por oraciones, voice console, aprobaciones habladas | TTS completo (no streaming), voz validada | Streaming TTS, comandos hablados, aprobaciones por voz | **Adoptar streaming + voice console en MARK 6** |
| ai-visualizer | Estados granulares sincronizados con bus real | Orbe + voice.state + SSE | Estados de agente en orbe | Adaptar en MARK 6 |
| barehands | Gestos webcam | — | — | Descartar |
| fullstack-agent | Installer wizard | Instalador propio más maduro | — | Descartar |
| Jarvis Institute | Mission Control, Emergency Stop, rutinas, briefings | Autorizaciones, cancel de tarea | Emergency Stop global, vista Mission Control | Emergency Stop en MARK 6; resto Fases 11-12 |
| Dani el Arquitecto | Marks, Copiloto web, voz cinematográfica, BYOK, multi-dispositivo | Nomenclatura Marks, BrainManager multi-proveedor | Copiloto web, voz premium, multi-dispositivo | Referencia conceptual |
| Troko | Hábitos, recordatorios, modo concentración, estado del equipo, Telegram, estados visuales | Orbe + voz + agentes | Hábitos/recordatorios (F12), estado PC (F8), Telegram (F14) | Adaptar conceptos en fases posteriores |

## 15. Ideas que conviene adoptar

1. **TTS streaming por oraciones** (backtalk) — reduce latencia percibida.
2. **Voice console** (backtalk) — comandos hablados de control.
3. **Emergency Stop global** (Jarvis Institute) — `/control/stop` +
   `/control/resume` sobre cancel + voice.stop.
4. **Estados de agente en el orbe** (ai-visualizer) — PLANNING/EXECUTING/
   VERIFYING/WAITING_APPROVAL vía SSE existente.
5. **TraceCollector transversal** (OpenJarvis) — IDs correlacionados
   chat+voz+agente.

## 16. Ideas que conviene adaptar

1. **Memoria Markdown exportable** (ai-memory-vault) — Fases 9-10.
2. **Playbooks/procedimientos** (ai-memory-vault Jobs) — Fase 10.
3. **Notas diarias automáticas** (ai-memory-vault) — Fase 12.
4. **Hábitos/recordatorios/modo concentración** (Troko) — Fase 12.
5. **Estado del equipo / escritorio ordenado** (Troko) — Fase 8.
6. **Telegram como canal** (Troko) — Fase 14.
7. **Aprobaciones habladas** (backtalk) — Fase 11.
8. **Barge-in con cancelación de eco** (backtalk) — MARK 6 investigación.

## 17. Ideas que conviene descartar

1. **barehands/gestos** — latencia, seguridad, no es control general.
2. **fullstack-agent** — installer, no arquitectura.
3. **Sandbox Docker obligatorio** (OpenJarvis) — Windows; usar
   permisos por herramienta + working directory (Fase 8/10).
4. **GRPO learning** (OpenJarvis) — demasiado pesado para hardware local.
5. **Copiar UI de Jarvis Institute o Troko** — conceptos sí, UI no.
6. **Multi-backend de memoria** (OpenJarvis) — SQLite+FTS5 es suficiente.
7. **Hardware Troko** — no es nuestro dominio.

---

## 18. Alcance definitivo propuesto para MARK 6

MARK 6 = **Excelencia de la experiencia de voz y presencia**, sentando
las bases de trazabilidad y estados reales para las fases 8-14.

**Criterio de inclusión:** mejora perceptible inmediata, bajo riesgo,
sobre componentes ya validados, sin empezar Fase 8.

**Subhitos propuestos (ordenados):**

1. **M6-1 — TTS streaming por oraciones**: partir la respuesta del
   cerebro en oraciones y sintetizar/reproducir en pipeline. Primer
   audio en <1 s para respuestas largas. Compatible con Piper/Edge.
2. **M6-2 — Gestión de turnos y eco**: investigación y corrección del
   eco en transcripciones (fragmentos de la voz de JARVIS). Posibles
   mitigaciones: cancelación de eco, VAD más estricto durante SPEAKING,
   o supresión de STT mientras JARVIS habla (salvo barge-in).
3. **M6-3 — EventBus y trazabilidad**: extender `core/events.py` con
   eventos de voz (STT_DONE, BRAIN_DONE, TTS_DONE) y agente
   (PLAN_CREATED, STEP_STARTED, STEP_DONE, TASK_COMPLETED), publicar
   desde los managers existentes, y un `TraceCollector` que correlacione
   por `trace_id`/`cycle_id`. Sin cambiar la arquitectura.
4. **M6-4 — Estados reales en el orbe**: emitir estados de agente
   (PLANNING/EXECUTING/VERIFYING/WAITING_APPROVAL/COMPLETED) al mismo
   canal SSE y reflejarlos en el orbe. Regla: ningún estado visual sin
   evento real detrás.
5. **M6-5 — Voice console**: comandos hablados de control ("modo manos
   libres", "aprueba", "rechaza", "cambia al modelo profundo") como
   intent layer delante de `_voice_chat`. No cambia STT/TTS.
6. **M6-6 — Emergency Stop global**: endpoint `/control/stop` que
   cancela tareas, detiene voz y (futuro) pausa scheduler;
   `/control/resume`. Botón en frontend.
7. **M6-7 — Personalidad coherente**: auditoría del system prompt y
   `identity_block` para garantizar la misma voz en chat, voz,
   notificaciones y acciones. Sin cambiar el modelo.
8. **M6-8 — Preparación memoria/agentes**: documentar (no implementar)
   los puntos de extensión para Fases 9-10 (tipos de memoria,
   procedimientos, coordinador). Solo diseño.

**Lo que NO entra en MARK 6:** Fase 8 (percepción/control PC), scheduler,
Mission Control completa, memoria avanzada, multi-dispositivo, sandbox.

## 19. Subhitos ordenados (tabla)

| Subhito | Objetivo | Referencia | Dependencias | Archivos afectados | Prueba de aceptación |
|---|---|---|---|---|---|
| M6-1 | TTS streaming por oraciones | backtalk | Ninguna (Piper/Edge actuales) | `backend/voice/tts/*`, `backend/voice/manager.py` | Respuesta larga: primer audio <1 s; 8/8 ciclos voz sin regresión |
| M6-2 | Gestión de turnos y eco | backtalk (barge-in) | M6-1 (para probar barge-in) | `backend/voice/manager.py`, `backend/voice/vad/*`, `backend/voice/stt/*` | 10 turnos voz sin eco en transcripción; barge-in opcional funciona con auriculares |
| M6-3 | EventBus + trazabilidad | OpenJarvis | Ninguna | `backend/core/events.py`, `backend/voice/manager.py`, `backend/agent/*`, `backend/api/main.py` | Traza única por ciclo de voz y por tarea de agente; tests de eventos |
| M6-4 | Estados de agente en orbe | ai-visualizer | M6-3 | `backend/agent/*`, `backend/api/main.py`, `frontend/js/app.js`, `frontend/js/sphere.js` | Orbe muestra PLANNING/EXECUTING/VERIFYING/WAITING_APPROVAL en tarea real; sin estados falsos |
| M6-5 | Voice console | backtalk | M6-2 | `backend/voice/manager.py`, `backend/brain/context.py` | 5 comandos hablados reconocidos y ejecutados; no rompe chat normal |
| M6-6 | Emergency Stop global | Jarvis Institute | M6-3 | `backend/api/main.py`, `backend/agent/*`, `backend/voice/manager.py`, `frontend/js/app.js` | `/control/stop` cancela tarea + detiene voz en <1 s; `/control/resume` restaura |
| M6-7 | Personalidad coherente | Visión del proyecto | Ninguna | `backend/brain/context.py`, `backend/memory/conversation.py` | Auditoría de 10 interacciones (chat+voz) con identidad consistente; sin adulaciones genéricas |
| M6-8 | Diseño Fases 9-10 | ai-memory-vault, OpenJarvis | Ninguna | `docs/` (solo documento) | Documento de diseño aprobado por el usuario |

## 20. Archivos y módulos afectados

- `backend/voice/tts/base.py`, `tts/edge.py`, `tts/local.py`,
  `tts/fallback.py` — streaming por oraciones (M6-1).
- `backend/voice/manager.py` — pipeline TTS, turnos, eco, voice console,
  emergency stop (M6-1, M6-2, M6-5, M6-6).
- `backend/voice/vad/detector.py`, `backend/voice/stt/*` — eco (M6-2).
- `backend/core/events.py` — nuevos eventos (M6-3).
- `backend/agent/executor.py`, `backend/agent/models.py` — eventos de
  agente (M6-3, M6-4).
- `backend/api/main.py` — endpoints `/control/*`, SSE (M6-3, M6-4, M6-6).
- `frontend/js/app.js`, `frontend/js/sphere.js` — estados de agente,
  botón emergency stop (M6-4, M6-6).
- `backend/brain/context.py` — personalidad (M6-7).
- `docs/` — diseño Fases 9-10 (M6-8).

## 21. Dependencias

- **Ninguna dependencia externa nueva** para M6-1 a M6-7.
- M6-1 puede requerir refactor interno de TTS (generador por oraciones)
  sin nuevas librerías.
- M6-2 puede requerir `webrtcvad` o `noisereduce` **solo si** la
  cancelación de eco por software lo justifica → **requiere autorización**
  antes de instalar.
- M6-8 es solo documento.

## 22. Riesgos

| Riesgo | Probabilidad | Impacto | Mitigación |
|---|---|---|---|
| TTS streaming introduce artefactos de prosodia entre oraciones | Media | Medio | Sintetizar con contexto de oración anterior; validar con 8/8 voz |
| Cancelación de eco degrada STT | Media | Alto | Hacerla opcional; validar con voz real antes de activar |
| EventBus síncrono bloquea audio callback | Baja | Alto | Publicar desde worker thread, nunca desde callback de audio |
| Estados de agente falsos en UI | Baja | Medio | Regla: solo estados con evento real; tests |
| Voice console confunde comandos con chat normal | Media | Medio | Lista cerrada de comandos; fallback a chat si no coincide |
| Emergency Stop mata tarea legítima | Baja | Medio | Confirmación para tareas HIGH; stop es reversible (resume) |
| Scope creep | Media | Alto | Cada subhito se cierra con validación física como Fase 7.2 |

## 23. Pruebas necesarias

- **M6-1**: test unitario de segmentación por oraciones; test de
  integración TTS streaming; **8/8 ciclos de voz física** con respuestas
  largas; medición de tiempo a primer audio.
- **M6-2**: test de eco simulado; **10 turnos de voz física** sin
  fragmentos de JARVIS en transcripción; test de barge-in con
  auriculares.
- **M6-3**: tests de eventos (publicación, suscripción, correlación por
  trace_id); test de que un suscriptor roto no afecta al bus.
- **M6-4**: test de estados de agente emitidos; test visual manual del
  orbe durante una tarea real.
- **M6-5**: tests de reconocimiento de comandos; test de fallback a chat.
- **M6-6**: test de `/control/stop` cancelando tarea + voz; test de
  `/control/resume`.
- **M6-7**: auditoría manual de 10 interacciones; sin tests automáticos
  (calidad subjetiva).
- **M6-8**: revisión del documento por el usuario.
- **Regresión**: suite completa (222+ tests) tras cada subhito.

## 24. Criterios de aceptación de MARK 6

1. Respuesta larga por voz: primer audio audible en <1 s (medido).
2. 10 turnos de voz física sin eco en transcripciones.
3. Traza única por ciclo de voz y por tarea de agente, consultable.
4. Orbe muestra estados de agente reales durante una tarea.
5. 5 comandos hablados de control funcionando.
6. Emergency Stop global detiene voz + tareas en <1 s y es reversible.
7. Identidad consistente en 10 interacciones chat+voz.
8. Suite completa en verde; sin regresiones.
9. Documento de diseño Fases 9-10 aprobado.
10. **Validación física de voz** al cierre de cada subhito que toque voz.

## 25. Preparación para FASE 8

MARK 6 deja las bases para Fase 8 (percepción y control del computador):

- **Trazabilidad** (M6-3): las acciones de Fase 8 necesitarán trazas
  completas (qué vio, qué decidió, qué ejecutó).
- **Estados de agente** (M6-4): la percepción generará estados visuales
  (OBSERVING, ANALYZING) que se sumarán a los de MARK 6.
- **Emergency Stop** (M6-6): crítico antes de dar control del PC a
  JARVIS.
- **Voice console** (M6-5): base para comandos de control ("abre X",
  "cierra Y") en Fase 8.
- **Diseño Fases 9-10** (M6-8): memoria avanzada y coordinador se
  apoyarán en los tipos de memoria y el patrón BaseAgent diseñados.

Fase 8 tendrá su propio diseño y criterios de aceptación; **no comienza
en MARK 6**.

## 26. Decisiones que requieren autorización del usuario

1. **Aprobar el alcance de MARK 6** (M6-1 a M6-8) o ajustar subhitos.
2. **Autorizar instalación de `webrtcvad` o `noisereduce`** si la
   cancelación de eco por software lo justifica (M6-2). Alternativa:
   mitigación solo por VAD/gestión de turnos, sin dependencias.
3. **Confirmar que MARK 6 no incluye Fase 8** (percepción/control PC).
4. **Confirmar que la voz sigue siendo Piper/Edge local** (sin servicios
   cloud de voz como Cartesia) — coherente con privacidad local-first.
5. **Aprobar el orden de subhitos** o proponer reordenación.

---

## Anexo — Verificación de versiones y configuración reales

- Python 3.11.9 (venv `.venv/`).
- FastAPI >=0.115, uvicorn, pydantic >=2.7, httpx.
- sounddevice, faster-whisper, piper-tts, edge-tts, soundfile.
- pywebview, pystray, pillow.
- Ollama con `llama3.2:latest` en `http://127.0.0.1:11434`.
- SQLite + FTS5 (`backend/memory/database.py`).
- Suite: 222 tests en verde (2026-11-06).
- Voz: 8/8 ciclos validados físicamente (última validación de Diego).

## Anexo — Referencias consultadas

- github.com/open-jarvis/OpenJarvis (+ docs open-jarvis.github.io)
- github.com/jaredrhod/{ai-memory-vault, backtalk, ai-visualizer,
  barehands, fullstack-agent}
- jarvis.institute (+ /dashboard-guide, /guide, blog)
- dannyelarquitecto.com (+ /jarvis, /jarvis.html, /detalles.html,
  /mission-control)
- troko.vercel.app
- heyorbo.com (Orbo — referencia adicional de asistente de voz Windows)
- store.steampowered.com/app/4417720 (AI Desk Pet — referencia adicional)
