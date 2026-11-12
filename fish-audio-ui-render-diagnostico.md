# Informe — Diagnóstico UI: Fish Audio no aparecía en la ventana real

## 1. Recorrido completo de la interfaz real (evidencia)

| Punto | Resultado |
|---|---|
| Lanzador | `C:\Users\acgld\Desktop\JARVIS PERSONAL.bat` → `cd "PROYECTO JARVIS"` + `start http://127.0.0.1:47821` + `uvicorn backend.api.main:app --port 47821`. **La "app de escritorio" es el navegador del sistema** (no pywebview en este flujo; `desktop/app.py` es una vía alternativa). |
| URL cargada | `http://127.0.0.1:47821/` → `StaticFiles(directory=frontend/, html=True)` (`backend/api/main.py:1079`). |
| Ruta física del JS | `C:\Users\acgld\Desktop\PROYECTO JARVIS\frontend\js\app.js` — **único** `app.js` del proyecto (verificado con búsqueda; la otra carpeta `JARVIS PROJECT\PersonalJarvis` no tiene `app.js` de frontend). |
| El archivo contiene el selector | **Sí**: `app.js` incluye `tts_provider` y "Proveedor TTS" (verificado vía HTTP y en disco). |
| Duplicados de frontend | **No** hay copias de `app.js`/HTML en el proyecto activo. |
| Dos instancias/backends | No: un solo uvicorn en 47821 (la instancia de prueba 47822 fue eliminada). |
| Renderizado del formulario | `loadConfig()` (`app.js:407`) construye `#cfg-form` con el campo `tts_provider` (select fish/edge/piper); la sección CONFIG (`index.html:223`) siempre se muestra al pulsar la pestaña. Sin condiciones que lo oculten. |
| Errores JS | Ninguno que impida el render (el formulario se genera dinámicamente; el selector está en la lista `fields`). |

## 2. Causa raíz

**Caché del navegador por versionado de assets no actualizado.**

`frontend/index.html:235` cargaba:

```html
<script src="js/app.js?v=20261105g"></script>
```

El parámetro `?v=` existe precisamente para invalidar caché, **pero no se incrementó al editar `app.js`**. El navegador del `.bat` (`start http://127.0.0.1:47821`) tenía cacheado `app.js?v=20261105g` con el contenido **anterior** (sin selector). Como la URL no cambió, el navegador nunca pidió el archivo nuevo → el selector no aparecía aunque el servidor sirviera el `app.js` correcto (verificado por HTTP: el servidor sí devolvía el selector).

Por eso todas las verificaciones por HTTP daban "correcto" y la ventana real no lo mostraba: **el servidor estaba bien; el cliente tenía el JS viejo en caché**.

## 3. Corrección aplicada

1. **`frontend/index.html`**: `app.js?v=20261105g` → `app.js?v=20261107a` (nueva URL → el navegador descarga el JS nuevo inevitablemente).
2. **`backend/api/main.py`**: middleware anti-caché del frontend:
   - HTML (`/`, `*.html`) → `Cache-Control: no-cache` (siempre revalida).
   - Assets `/js/`, `/css/` → `Cache-Control: public, max-age=3600` (cachean 1 h; con `?v=` nuevo se invalidan al cambiar la versión).

Verificado con TestClient: `GET /` → `no-cache`; `GET /js/app.js?v=20261107a` → `max-age=3600` y contiene `tts_provider`.

**Nota**: el middleware requiere que el backend se reinicie una vez más (el proceso actual de 47821 aún no lo tiene). El bump de `?v=` ya es suficiente por sí solo una vez que el navegador obtenga el nuevo `index.html`.

## 4. Archivos modificados

- `frontend/index.html` (versión de asset).
- `backend/api/main.py` (middleware anti-caché).

Sin cambios en Fish Audio, backend TTS, Ollama, Whisper ni memoria.

## 5. Pruebas

- **Automatizadas**: `test_api.py` + `test_turn_management.py` → 22 passed, 1 failed (ambiental preexistente: `wake_word`="yarvis").
- **Verificación HTTP**: `app.js?v=20261107a` servido con selector; cabeceras anti-caché correctas.
- **Validación física — PENDIENTE DEL USUARIO**: debes **reiniciar JARVIS** (cerrar el `.bat`/uvicorn y volver a abrirlo) para que el backend cargue el middleware y el navegador obtenga el nuevo `index.html`. Si tras eso aún no aparece, pulsa **Ctrl+F5** en la ventana para forzar la recarga sin caché.

## 6. Qué debes ver tras reiniciar

- Pestaña **CONFIG** → campo **"Proveedor TTS"** con opciones `fish` / `edge` / `piper` (actual: `fish`).
- Pestaña **DISPOSITIVOS** → bloque MOTOR DE VOZ con `PROVEEDOR: fish`, `ACTIVO: fish-audio` tras hablar.

**No avancé a M6-3. Esperando tu autorización.**
