# Runbook — JARVIS Personal

## Requisitos

- Python 3.11+ (probado con 3.14; si hay incompatibilidades usar 3.12
  en un entorno virtual).
- Windows 11 (diseñado para Windows; el código es portable).

## Instalación

```powershell
cd "C:\Users\acgld\Desktop\PROYECTO JARVIS"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Ejecutar

```powershell
# Servidor API en http://127.0.0.1:47821
jarvis
# o directamente:
python -m backend.main
```

Detener: `Ctrl+C` en la terminal del servidor.

## Proveedor de IA

Por defecto usa `echo` (offline, sin IA real). Para IA real:

### Ollama (local, gratis)

```powershell
# 1. Instalar Ollama desde https://ollama.com
# 2. Descargar un modelo (manual, ~2GB):
ollama pull llama3.2:3b
# 3. Configurar:
copy .env.example .env
# editar .env: JARVIS_BRAIN_PROVIDER=ollama
```

### API gratuita compatible con OpenAI (Groq, Gemini, OpenRouter)

```powershell
# En .env:
# JARVIS_BRAIN_PROVIDER=openai_compat
# JARVIS_OPENAI_BASE_URL=https://api.groq.com/openai/v1
# JARVIS_OPENAI_MODEL=llama-3.3-70b-versatile
# JARVIS_OPENAI_API_KEY=<tu-key>
```

## Pruebas

```powershell
pytest -v
```

## Estructura de datos

`data/jarvis.db` — SQLite con mensajes (FTS5), kv_store y profiles.
Se crea automáticamente. Para resetear: borrar el archivo con el
servidor detenido.

## Voz (Fase 3)

Componentes: `sounddevice` (audio), `faster-whisper` (STT local),
`piper-tts` (TTS local), VAD propio por energía, wake word por
transcripción («jarvis» + variantes fonéticas).

Wake word: el nombre canónico es «jarvis», pero el detector acepta la
pronunciación natural en español chileno (yeísmo): «yarvis», «llarvis»,
«i arvis», «y arvis», más errores típicos de Whisper («javier»,
«charvis»). La normalización (minúsculas, sin diacríticos, puntuación)
se aplica solo al matching de la wake word. Verificado con audio real:
Piper pronuncia «Yarvis» con /ʝ/ y Whisper small+prompt lo transcribe
como «JARVIS» → activación correcta.

### Modelos descargados (data/ y caché HF)

- Whisper `small` int8 CPU: ~460MB (caché HuggingFace).
  NOTA: `base` (~145MB) NO detecta la wake word «jarvis» de forma
  fiable; `small` + sesgo (`initial_prompt`) sí (verificado).
- Voz Piper `es_ES-davefx-medium`: ~60MB en `data/voices/` (fallback).
- **Edge TTS** (`es-CL-LorenzoNeural`, chileno): neuronal online,
  gratis, sin descarga de modelo. Requiere internet; si falla, cae
  automáticamente a Piper. Selección: `JARVIS_TTS_PROVIDER=edge|piper`,
  `JARVIS_TTS_EDGE_VOICE=<voz>`. Muestras en `data/voices/samples/`.

### Uso

```powershell
jarvis   # o: python -m backend.main
```

```powershell
# Estado
curl http://127.0.0.1:47821/voice/status
# Activar escucha (micrófono se enciende de forma visible)
curl -X POST http://127.0.0.1:47821/voice/start
# Detener (libera el micrófono)
curl -X POST http://127.0.0.1:47821/voice/stop
# Push-to-talk (modo manual, sin wake word)
curl -X POST http://127.0.0.1:47821/voice/push-to-talk
# Probar TTS por altavoces
curl -X POST http://127.0.0.1:47821/voice/speak -H "Content-Type: application/json" -d '{"text":"Hola"}'
```

### Conversación por voz

1. `POST /voice/start` → estado `standby`.
2. Decir «JARVIS» + consulta (o usar push-to-talk en modo manual).
3. JARVIS transcribe, consulta al cerebro con memoria y responde en voz.
4. `POST /voice/stop` para apagar el micrófono.

### Solución de problemas de voz

- **`/voice/status` → available:false**: falta `sounddevice` o el
  venv no es el de Python 3.11.
- **STT tarda la primera vez**: el modelo se precarga al hacer start;
  la primera transcripción puede tardar ~3s.
- **Wake word no detecta**: Whisper puede transcribir «jarvis» como
  «javier» (cubierto por alias). Si falla, usar modo `manual`:
  `POST /voice/config {"wake_mode":"manual"}`.
- **Cambiar micrófono/altavoz**: `GET /voice/devices` lista índices;
  configurar en `AudioManager(input_device=..., output_device=...)`.

## Solución de problemas

- **Puerto ocupado**: cambia `JARVIS_PORT` en `.env`.
- **Ollama no responde**: verifica `ollama serve` y el modelo descargado.
- **openai_compat falla**: revisa que `JARVIS_OPENAI_API_KEY` esté en el
  entorno o `.env`.
