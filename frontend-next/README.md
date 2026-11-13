# JARVIS Next Interface

Nueva interfaz independiente basada en React, Vite, Three.js y shaders GLSL.

## Desarrollo local

Desde esta carpeta:

```powershell
npm install
npm run dev
```

El servidor Vite usa http://127.0.0.1:5174 y redirige las llamadas API al backend local en http://127.0.0.1:47821.

## Compilación para FastAPI / pywebview

```powershell
npm run build
```

Vite genera `frontend-next/dist`. FastAPI sirve ese build en la raíz cuando existe; mientras no exista, conserva el frontend anterior como fallback. No se elimina ni se sobrescribe el frontend legacy.

## Contrato visual de voz

La escena consume el estado de `/voice/stream` y `/voice/status`. Para sincronización acústica exacta durante SPEAKING, el frontend admite `output_level`, `tts_level` o `audio_level` normalizado entre 0 y 1. El backend actual publica `mic_level`, pero todavía no publica amplitud de salida Fish; mientras tanto el núcleo mantiene una pulsación procedural de habla. La sincronización con el audio real de Fish requiere instrumentar la señal de reproducción del backend, sin capturar el micrófono ni modificar AEC.

## Alcance de esta primera entrega

- Núcleo 3D procedural con desplazamiento GPU y plasma azul.
- Anillos orbitales y partículas espaciales.
- Shell espacial negro, navegación y vistas iniciales.
- Chat conectado a `/chat` y `/chat/history`.
- Memoria conectada a endpoints de recuerdos.
- Agente conectado a `/agent/run` y `/agent/tasks`.
- Telemetría de voz, dispositivos y proveedor de IA.
- Configuración inicial del proveedor de IA.

Las vistas de onboarding, herramientas, actividad, controles avanzados y configuración detallada de voz deben completarse antes de considerar la migración integral terminada.
