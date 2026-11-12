# Informe — Corrección de integración Fish Audio (JARVIS PERSONAL)

## 1. Diagnóstico inicial (causa exacta del problema)

**JARVIS usaba Edge TTS por dos motivos verificados:**

1. **Backend desactualizado**: el proceso en ejecución (PID 2720, iniciado 16:10) es **anterior a la integración Fish**. `GET /voice/status` reportaba `engine: edge-tts+fallback:piper`, `voice: es-CL-LorenzoNeural`. El proceso no tenía el código de Fish ni la variable `FISH_API_KEY` (configurada después, a nivel User de Windows; los procesos antiguos no la heredan).
2. **Sin selector en la UI**: `frontend/js/app.js` no incluía `tts_provider` en el formulario de configuración; solo existía el campo `tts_voice` (voz Piper). No había forma visible de elegir Fish.

`data/voice_config.json` ya tenía `tts_provider: "fish"` (persistido correctamente), pero el proceso viejo lo ignoraba.

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/fallback.py` | Nueva propiedad `active` → motor que respondió la última síntesis (telemetría). |
| `backend/voice/manager.py` | `status().tts` ahora expone `provider`, `active` (motor real que habló) y `last_error` del fallback. |
| `frontend/js/app.js` | Selector **Proveedor TTS** (`fish`/`edge`/`piper`) en Configuración; panel de audio muestra PROVEEDOR / MOTOR / ACTIVO / VOZ; barra de estado muestra proveedor + motor activo. |
| `backend/api/main.py` | *(sin cambios en esta corrección; ya validaba `tts_provider` y lo persistía)* |

`backend/voice/tts/fish.py`, M6-1 y M6-2 **sin cambios**.

## 3. Arquitectura final

```
UI (Config → Proveedor TTS: fish | edge | piper)
        │ POST /voice/config {tts_provider} → persiste en data/voice_config.json
        ▼
VoiceManager._pick_tts() → tts_engines[provider]
        │
   fish → FallbackTTS(FishAudioTTS → EdgeTTS → PiperTTS)
   edge → FallbackTTS(EdgeTTS → PiperTTS)
   piper→ PiperTTS (local)
        │
        ▼  M6-1: segmentación por oraciones + streaming FIFO + cancelación
        ▼  M6-2: turnos, eco, barge-in opt-in, timeout 15 s
   AudioManager.play → altavoces
```

- **FishAudioTTS**: `POST https://api.fish.audio/v1/tts`, `reference_id=21adf3cda02a4aa88dc593353cc9d715`, header `model: s2.1-pro-free` (verificado vigente: la API responde 200), WAV 44.1 kHz, clave desde `FISH_API_KEY` (nunca en código/logs).
- **Fallback explícito**: si Fish falla (sin clave, red, HTTP), la cadena cae a Edge y luego a Piper; `status().tts.active` y `last_error` muestran qué motor habló realmente.
- **Modo privado**: fuerza Piper local.

## 4. Pruebas y resultados

### Automatizadas (pytest)
- `test_turn_management` + `test_voice_cycle` + `test_tts_streaming` + `test_tts_fish` + `test_tts_segmenter` + `test_api`: **54 passed, 1 failed** — el fallo es `test_voice_config` (`wake_word`="yarvis" persistido, ambiental y preexistente).
- Suite completa previa: 258 passed, mismo único fallo ambiental.

### Verificación en vivo (instancia de prueba, puerto 47822, sin tocar el backend del usuario)
- `GET /voice/status` → `provider: "fish"`, `engine: "fish-audio+fallback:edge-tts+fallback:piper"`, `active: "fish-audio"`, `ready: true`, `voice: 21adf3…d715`.
- `POST /voice/config {"tts_provider":"edge"}` → persiste `edge`; `{"tts_provider":"fish"}` → restaura `fish`. **Conmutación y persistencia OK**.
- `POST /voice/speak {"text":"Prueba de voz Fish Audio."}` → **audio generado y reproducido por el pipeline real** en ~9.1 s; `status` confirma `active: fish-audio`, `last_error: null`, estado vuelve a `listening` (M6-2 intacto).

### Validación física — PENDIENTE DEL USUARIO
No afirmo que la voz de Fish suene correctamente en tus altavoces dentro de una conversación real: la instancia de prueba reprodujo audio, pero debes reiniciar JARVIS y comprobarlo tú.

## 5. Limitaciones

- **Reinicio obligatorio**: el backend en ejecución es anterior a Fish. Debes **cerrar y volver a abrir JARVIS** para que cargue el código nuevo y herede `FISH_API_KEY` (User scope).
- **Latencia tier free**: ~2.5–3.6 s por frase; M6-1 la solapa con la reproducción. `s2.1-pro` (producción) no activado (de pago, requiere autorización).
- **Barge-in** sigue OFF por defecto (M6-2); sin AEC, activarlo puede confundir la voz de JARVIS con la del usuario.
- `tts_voice` en el formulario sigue siendo la voz Piper; con proveedor `fish` el campo informativo muestra el `reference_id`.

## 6. Instrucciones para configurar y seleccionar la voz

1. **Reiniciar JARVIS** (cerrar la app y volver a abrirla) — imprescindible para cargar Fish y `FISH_API_KEY`.
2. Abrir **Configuración → Proveedor TTS** y elegir `fish` (ya está guardado como `fish` por defecto).
3. Verificar en el panel de audio: `PROVEEDOR: fish`, `ACTIVO: fish-audio` tras la primera respuesta.
4. Para volver atrás: seleccionar `edge` o `piper` en el mismo selector (se guarda al instante y persiste tras reiniciar).
5. `FISH_API_KEY` ya está configurada a nivel de usuario de Windows; no hace falta hacer nada más. Si la cambias, vuelve a abrir JARVIS.

## 7. Checklist de las 10 pruebas pedidas

| # | Prueba | Resultado |
|---|---|---|
| 1 | Fish aparece en el selector | ✅ (nuevo desplegable en Config) |
| 2 | Se puede seleccionar y guardar | ✅ (POST /voice/config verificado) |
| 3 | Persiste al reiniciar | ✅ (`voice_config.json` → `tts_provider`; verificado en instancia) |
| 4 | Voice ID correcto | ✅ (`21adf3…d715` en status y payload) |
| 5 | API Key detectada sin exponerse | ✅ (`has_api_key`/`ready`; nunca en logs ni respuestas) |
| 6 | Audio en español | ✅ (síntesis real verificada; WAV de prueba previo) |
| 7 | Funciona en conversación real | ⏳ **pendiente tu validación física tras reiniciar** |
| 8 | M6-1 y M6-2 pasan | ✅ (42/42 tests de voz/TTS) |
| 9 | Edge y Piper siguen funcionando | ✅ (cadena de fallback intacta; conmutación verificada) |
| 10 | Fallback cuando Fish no está disponible | ✅ (FishAudioTTS → Edge → Piper; probado en tests y por diseño) |

**No avancé a M6-3. Esperando tu autorización.**
