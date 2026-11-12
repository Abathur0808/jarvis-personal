# Arquitectura — JARVIS Personal (Fase 1)

## Visión

Asistente personal modular: voz, memoria, perfiles familiares, control
autorizado del PC y acceso remoto. Este documento describe lo construido
en la Fase 1 y las decisiones tomadas.

## Capas

```
API (FastAPI)          backend/api/main.py
   │
ConversationManager    backend/memory/conversation.py
   │                    une memoria + cerebro por turno
   ├── MemoryRepository backend/memory/repository.py
   │     └── Database   backend/memory/database.py  (SQLite + FTS5)
   ├── ProfileStore    backend/users/profiles.py
   └── BrainManager    backend/brain/manager.py
         ├── EchoProvider       (offline, tests)
         ├── OllamaProvider     (modelos locales)
         └── OpenAICompatProvider (Groq/Gemini/OpenRouter free)
```

## Decisiones de la Fase 1

- **SQLite + FTS5** en vez de un vector DB: suficiente para memoria
  personal, cero dependencias, búsqueda full-text en español
  (`remove_diacritics`).
- **sqlite3 síncrono**: el volumen de la Fase 1 no justifica async;
  FastAPI lo ejecuta en threadpool sin problema.
- **Proveedores por capacidad**: `brain/router.py` selecciona por
  capacidades declaradas, nunca por nombre de modelo hardcodeado.
- **Fallback automático**: `BrainManager.generate` prueba cada
  proveedor en orden y emite `ProviderFallbackEvent` en el bus.
- **Memoria separada**: `messages` por `user_id`; `kv_store` con
  namespaces `user:<id>` (privado) y `shared:home` (hogar).
- **Secretos**: solo variables de entorno (`JARVIS_*`); nunca en código.

## Flujo de un turno de chat

1. `POST /chat {user_id, message}` → `ConversationManager.chat`.
2. Se persiste el mensaje del usuario.
3. Se recupera historial (últimos N) + recuerdos relevantes (FTS +
   preferencias) y se construye el system prompt.
4. `BrainManager.generate` → proveedor activo o fallback.
5. Se persiste la respuesta con el proveedor usado.
6. Respuesta `{reply, provider}` al cliente.

## Esquema de datos

- `messages`: turnos con `trace_id`, `user_id`, `role`, `text`, FTS5.
- `kv_store`: `(namespace, key) → JSON` para recuerdos/preferencias.
- `profiles`: usuarios con `is_minor` y `permissions`.

## Riesgos y permisos (preparado para Fase 4)

`backend/users/permissions.py` define 4 niveles (LOW/MEDIUM/HIGH/
CRITICAL). HIGH y CRITICAL requieren aprobación; perfiles
`restricted` solo ejecutan LOW, `standard` hasta MEDIUM, `admin` todo
(aún con aprobación para HIGH+).

## Fase 2 — Recuerdos estructurados

Capa nueva sobre la memoria base:

- **`backend/memory/extractor.py`**: extracción por patrones en español.
  - Explícita ("recuerda que...", "no olvides...", "anota que...") →
    `source='explicit'`, `status='approved'` directo.
  - Inferida ("me gusta X", "mi proyecto es Y", "vivo en Z"...) →
    `source='inferred'`, `status='pending'` (requiere aprobación).
  - Filtro de datos sensibles: nunca almacena contraseñas, tokens,
    tarjetas ni claves privadas.
- **`backend/memory/service.py` (`MemoryService`)**: almacenar,
  recuperar (FTS5, solo `approved`), aprobar/rechazar/corregir/eliminar.
  - Estados: `pending → approved | rejected`; `conflict` ante
    contradicción de valor en la misma clave; `superseded` al aprobar
    un conflicto.
  - Scope `private` (dueño) / `shared` (hogar, `owner_id='home'`).
    Menores no pueden escribir en `shared`.
  - `extract_with_llm`: extracción inteligente opcional, solo con
    proveedor real (nunca con `echo`) y `JARVIS_LLM_MEMORY=1`.
- **Integración**: `ConversationManager` extrae recuerdos tras cada
  mensaje del usuario y recupera los aprobados relevantes antes de
  generar la respuesta.
- **API**: `GET /memory/{user}/items`, `POST .../approve|reject`,
  `PATCH .../memories/{id}`, `DELETE .../memories/{id}`.

## Fase 3 — Sistema de voz

Pipeline completo local (sin audio a terceros):

```
Micrófono -> AudioManager (sounddevice) -> VAD (energía+hangover)
  -> Wake word «jarvis» (vía transcripción STT + alias fonéticos)
  -> STT faster-whisper (base int8 CPU, es) -> texto
  -> ConversationManager (cerebro + memoria, Fases 1-2)
  -> TTS Piper (es_ES-davefx-medium, 22050Hz) -> Altavoces
```

- **`backend/voice/audio.py`**: captura/reproducción, dispositivos,
  liberación de recursos.
- **`backend/voice/vad/detector.py`**: VAD por energía RMS con
  histéresis y ruido de fondo adaptativo (Silero VAD = mejora futura).
- **`backend/voice/stt/whisper.py`**: faster-whisper, modelo
  configurable (tiny/base/small), CPU int8 por defecto.
- **`backend/voice/tts/local.py`**: Piper ONNX, voz configurable.
- **`backend/voice/wake/detector.py`**: wake word por transcripción
  (modo `whisper`) o push-to-talk (modo `manual`). openWakeWord con
  modelo «jarvis» personalizado = trabajo futuro documentado.
- **`backend/voice/manager.py`**: orquesta todo, máquina de estados
  (standby/listening/processing/thinking/speaking/error/disabled),
  barge-in opcional, métricas de latencia.
- **API**: `/voice/status|start|stop|push-to-talk|devices|config|
  transcripts|speak`.

## Pendiente (fases siguientes)

- Fase 4: herramientas del sistema con risk-tiers y aprobaciones.
- Fase 5: frontend con orbe holográfico (consumirá /voice/status).
- Fase 6: PWA móvil + notificaciones.
