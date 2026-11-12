# Informe — Diagnóstico Fish Audio en la app de escritorio real (puerto 47821)

## 1. Diagnóstico (Fase 1) — evidencia

| Punto | Resultado |
|---|---|
| Proceso en 47821 | `.venv\Scripts\python.exe -m uvicorn backend.api.main:app --host 127.0.0.1 --port 47821` (PID 30048, iniciado **17:04** — reiniciado por el usuario tras la corrección anterior). Antes de ese reinicio era un proceso de las 16:10 **sin el código Fish**. |
| Directorio de ejecución | `C:\Users\acgld\Desktop\PROYECTO JARVIS` (correcto). |
| Código Fish en el proceso | **Sí** (tras el reinicio): `GET /voice/status` → `engine: "fish-audio+fallback:edge-tts+fallback:piper"`. |
| `GET /voice/config` expone `tts_provider` | **Sí** → `"fish"`. |
| `GET /voice/status` expone proveedor y motor activo | **Sí** → `provider: "fish"`, `active: "fish-audio"`, `ready: true`, `voice: 21adf3…d715`. |
| `FISH_API_KEY` disponible para el proceso | **Sí** (sin imprimirla): `ready: true` y síntesis real correcta; la clave está en User scope y el proceso nuevo la heredó. |
| Frontend que carga el escritorio | `desktop/app.py` → `webview.create_window(url=backend.base_url)` → `http://127.0.0.1:47821` → `StaticFiles(directory=frontend/)`. **Sin copia ni build**: sirve `frontend/js/app.js` directamente. |
| Caché de interfaz | WebView2 con `storage_path=data/webview`. `app.js` se sirve con ETag/Last-Modified; el riesgo real es una **ventana abierta desde antes de la edición** (JS viejo en memoria), no un archivo duplicado. |
| Selector conectado al endpoint | Sí: `POST /voice/config {"tts_provider": ...}` verificado en 47821 (edge→fish→edge→piper→fish). |
| Guardado y recuperación | Sí: persiste en `data/voice_config.json` (`tts_provider: "fish"`). |

**Comparación 47821 vs 47822**: idéntico código y configuración; la única diferencia era que 47821 estaba corriendo un proceso **anterior a la integración** hasta que se reinició a las 17:04. La instancia de prueba 47822 (ya eliminada) solo demostraba que el código era correcto; el problema real era el proceso viejo + la ventana del escritorio con JS antiguo.

## 2. Causa raíz (Fase 2)

**Causa raíz doble, ambas de proceso/ventana, no de código:**

1. **Backend viejo en 47821**: el proceso de las 16:10 se inició antes de que existiera `fish.py` y antes de configurar `FISH_API_KEY`. Por eso `/voice/status` reportaba `edge-tts+fallback:piper`. **Resuelto por el reinicio de las 17:04** (verificado: ahora reporta Fish).
2. **Ventana del escritorio con JS antiguo**: si la ventana pywebview estaba abierta desde antes de la edición de `app.js`, mantiene el JavaScript viejo en memoria aunque el servidor sirva el nuevo. El selector no aparece hasta **recargar la ventana o reiniciar la app de escritorio**.

No hubo API Key incorrecta (demostrado: `ready: true` y síntesis real en 47821), ni duplicación de proveedores, ni ruta de assets alternativa.

## 3. Corrección (Fase 3)

**No fue necesario modificar código**: la integración ya era correcta. La corrección fue operativa:

- Reinicio del backend (ya realizado por el usuario a las 17:04) → 47821 sirve Fish.
- **Pendiente del usuario**: recargar/cerrar y reabrir la ventana de JARVIS para que cargue el `app.js` nuevo con el selector.

Archivos modificados en esta corrección: **ninguno** (solo verificación). Cambios previos que hacen posible todo: `backend/voice/tts/fish.py`, `backend/voice/manager.py`, `backend/api/main.py`, `frontend/js/app.js`, `backend/voice/tts/fallback.py`.

## 4. Validación en el puerto 47821 real (Fase 4)

### Pruebas de API (ejecutadas por mí contra 127.0.0.1:47821)

| # | Prueba | Resultado |
|---|---|---|
| 1 | Selector Fish aparece | ✅ `app.js` servido contiene `tts_provider` y "Proveedor TTS" (verificado vía HTTP). **Visible en la ventana tras recargarla.** |
| 2 | Se puede seleccionar | ✅ `POST /voice/config {"tts_provider":"edge"}` → `edge`; `{"tts_provider":"fish"}` → `fish`. |
| 3 | Persiste tras reiniciar | ✅ `data/voice_config.json` → `tts_provider: "fish"` (sobrevive reinicios del backend). |
| 4 | `/voice/status` informa proveedor | ✅ `provider: "fish"`, `voice: 21adf3…d715`. |
| 5 | Fish genera audio real | ✅ `POST /voice/speak` → síntesis + reproducción en ~9.0 s. |
| 6 | Motor activo = `fish-audio` | ✅ `status.tts.active: "fish-audio"`, `last_error: null`. |
| 7 | Edge y Piper funcionan | ✅ `edge → active: edge-tts`; `piper → active: piper`; restaurado a `fish`. |

### Validación física — PENDIENTE DEL USUARIO
No afirmo que hayas visto el selector ni escuchado la voz: debes **recargar la ventana de JARVIS** (o cerrar y reabrir la app) y comprobarlo tú.

## 5. Instrucciones para el usuario

1. **Cierra y vuelve a abrir JARVIS** (o recarga la ventana) para que cargue el `app.js` nuevo.
2. Abre **Configuración → Proveedor TTS**: verás `fish`, `edge`, `piper` (actual: `fish`).
3. El panel de audio muestra `PROVEEDOR: fish` y, tras hablar, `ACTIVO: fish-audio`.
4. Si alguna vez suena Edge/Piper, el panel `ACTIVO` lo indicará y `last_error` explicará el fallback.

**No avancé a M6-3. Esperando tu autorización.**
