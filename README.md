# JARVIS Personal

Asistente personal de IA modular: voz, memoria persistente, perfiles
familiares, control autorizado del PC y acceso desde el teléfono.

Proyecto **independiente**. El repositorio PersonalJarvis/Dodaios se usa
solo como referencia técnica; este código no depende de él en tiempo de
ejecución.

## Estado actual — FASE 1

Backend funcional con:

- API FastAPI (`/health`, `/chat`, `/memory`, `/users`).
- Memoria persistente en SQLite con búsqueda full-text (FTS5).
- Perfiles de usuario con memoria privada y compartida del hogar.
- Capa de proveedores de IA intercambiables:
  - `echo` — proveedor offline para desarrollo y pruebas.
  - `ollama` — modelos locales gratuitos (requiere Ollama instalado).
- Clasificación de riesgo de acciones (BAJO/MEDIO/ALTO/CRÍTICO) lista
  para la fase de herramientas.

## Inicio rápido

```powershell
# 1. Entorno virtual (Python 3.11+)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Dependencias
pip install -e ".[dev]"

# 3. Configuración mínima (opcional, hay valores por defecto)
copy .env.example .env

# 4. Arrancar el servidor
jarvis            # o: uvicorn backend.api.main:app --port 47821
```

Probar:

```powershell
curl http://localhost:47821/health
curl -X POST http://localhost:47821/chat -H "Content-Type: application/json" -d '{"user_id":"default","message":"Hola JARVIS"}'
```

## Pruebas

```powershell
pytest
```

## Estructura

```
backend/
  core/       config, events, security, protocols
  brain/      manager, router, context, providers/
  memory/     database (SQLite+FTS5), repository, conversation, profiles
  users/      profiles, permissions (risk tiers)
  api/        FastAPI app y rutas
tests/        pytest
docs/         architecture, extraction-log, runbook
data/         SQLite y datos locales (no se commitea)
```

## Hoja de ruta

- **Fase 1 (actual):** chat por texto con contexto y memoria.
- **Fase 2:** recuperación de recuerdos, preferencias, aislamiento por perfil.
- **Fase 3:** voz (wake word, STT, TTS).
- **Fase 4:** herramientas y control del PC con aprobaciones.
- **Fase 5:** interfaz holográfica (orbe reactivo).
- **Fase 6:** acceso móvil (PWA + notificaciones).
- **Fase 7:** agentes especializados y automatizaciones.
