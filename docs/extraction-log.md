# Registro de extracción — componentes reutilizados

Repositorio de referencia: `C:\Users\acgld\Desktop\JARVIS PROJECT\PersonalJarvis`
(Dodaios, Apache License 2.0). Solo lectura; nunca se modifica.

| Componente | Origen | Licencia | Qué se extrajo | Modificaciones |
|---|---|---|---|---|
| Esquema de memoria SQLite+FTS5 | `dodaios/memory/schema.sql` | Apache-2.0 | Patrón de tablas `messages` + FTS5 external-content + triggers + `kv_store` | Reescrito simplificado: `user_id` en vez de `thread_id` como eje, sin awareness_*, roles reducidos a 3, `profiles` añadido |
| Clasificación de riesgo | `dodaios/safety/risk_tier.py` | Apache-2.0 | Concepto de 4 niveles y aprobación para HIGH/CRITICAL | Reimplementación propia en `backend/users/permissions.py` (~50 líneas) |
| Bus de eventos tipado | `dodaios/core/bus.py` | Apache-2.0 | Patrón: eventos frozen, suscriptores a prueba de fallos | Implementación propia mínima en `backend/core/events.py` |
| Gestión de secretos | `dodaios/core/config.py` | Apache-2.0 | Patrón env-first, nunca secretos en repo | Implementación propia en `backend/core/security.py` (solo env por ahora; keyring en fase posterior) |

## Componentes analizados y DESCARTADOS (Fase 1)

- `dodaios/brain/manager.py` (708 KB), `speech/pipeline.py` (996 KB),
  `realtime/session.py` (670 KB): monolitos acoplados; se reescribe
  la lógica equivalente de forma modular.
- `dodaios/agentic_ide/`, `codex_app_server.py`, `agents/`: gestión de
  coding-agents CLI, fuera del alcance del asistente personal.
- `dodaios/telephony/`, `contacts/`: telefonía/Twilio, fuera de alcance.
- `dodaios/marketplace/`, `society/`, `games/`, `verse_host/`:
  no aportan al objetivo.

## Reglas respetadas

- Ningún archivo del repositorio original fue modificado.
- No se copiaron secretos, credenciales ni configuraciones privadas.
- No se copiaron archivos monolíticos sin reescritura.
- `NOTICE` en la raíz atribuye la reutilización (Apache-2.0).
