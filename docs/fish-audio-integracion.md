# Informe — Integración Fish Audio (voz oficial JARVIS)

**Estado**: implementado, probado con servicio real y reproducido físicamente. No se avanzó a M6-2 ni a otras tareas de MARK 6.

## 1. Archivos creados / modificados

| Archivo | Cambio |
|---|---|
| `backend/voice/tts/fish.py` | **Nuevo.** `FishAudioTTS`: adaptador TTSEngine → `POST https://api.fish.audio/v1/tts`, `reference_id` oficial, modelo `s2.1-pro-free`, formato WAV 44.1 kHz, auth Bearer desde `FISH_API_KEY`, timeout 30 s, errores → `TTSError`. `status()` nunca expone la clave. |
| `backend/voice/manager.py` | `VoiceConfig.tts_provider` admite `'fish'`; nuevo parámetro opcional `tts_engines` (dict proveedor→motor) para selección en caliente; `_pick_tts` lo consulta; modo privado prefiere Piper local; `status()` expone `tts.provider`. Sin cambios en el pipeline M6-1 (segmentación, cola FIFO, cancelación). |
| `backend/api/main.py` | Construcción de motores: `fish_chain = FallbackTTS(fish, FallbackTTS(edge, piper))`; `JARVIS_TTS_PROVIDER` por defecto **`fish`**; `tts_engines={"fish","edge","piper"}`; validación de `tts_provider` en `POST /voice/config`. |
| `tests/test_tts_fish.py` | **Nuevo.** 9 tests con mocks (payload, referencia, modelo, errores HTTP/red, no-filtrado de clave, selección de proveedor). |
| `data/voice_config.json` | `tts_provider` → `"fish"` (preferencia persistida del usuario). Resto de ajustes intactos. |

**No se tocaron**: Ollama, memoria, STT, turn management, Piper, Edge TTS, ni configuraciones existentes (salvo el proveedor TTS pedido).

## 2. Arquitectura de integración

```
JARVIS_TTS_PROVIDER=fish (defecto)
        │
        ▼
FishAudioTTS (reference_id 21adf3…, modelo s2.1-pro-free, WAV 44.1k)
        │ TTSError (red/HTTP/timeout/sin clave)
        ▼
FallbackTTS → EdgeTTS (es-CL-LorenzoNeural) → PiperTTS (local)
```

- M6-1 intacto: `_speak_streaming` segmenta por oraciones y reproduce por chunks; Fish recibe texto corto por llamada (prosodia natural por fragmento).
- Selección en caliente: `POST /voice/config {"tts_provider": "fish|edge|piper"}` (validado; 400 si es inválido).
- Modo privado: fuerza Piper local (Fish y Edge son servicios externos).
- Sin clave → `FishAudioTTS.is_ready()=False` → la cadena cae a Edge/Piper sin errores visibles.

## 3. Configuración requerida

- `FISH_API_KEY` — **ya configurada** a nivel de usuario de Windows (User scope, longitud 51). No está en código, logs ni Git. Los procesos nuevos la heredan; hay que **reiniciar el backend** para que la tome.
- Opcional: `JARVIS_TTS_PROVIDER=fish|edge|piper` (defecto `fish`), `JARVIS_TTS_EDGE_VOICE`, `JARVIS_TTS_VOICE` (Piper).
- Modelo de producción `s2.1-pro`: **no activado** (de pago, requiere autorización).

## 4. Resultado de pruebas

### Unitarias (mocks) — 32/32 ✅
`test_tts_fish.py` (9), `test_tts_streaming.py` (8), `test_tts_segmenter.py` (10), `test_voice_cycle.py` (5).

### Servicio real Fish Audio ✅
- Conexión OK, `reference_id` correcto, modelo `s2.1-pro-free`.
- 3 frases en español consecutivas sintetizadas (36/74/48 chars → 94k/163k/106k samples @44.1 kHz).
- **Reproducción física**: WAV de 8.3 s reproducido por `AudioManager` en los altavoces (9.2 s).
- WAV de prueba: `%TEMP%\jarvis_fish_test.wav`.

### Suite completa
**248 passed, 1 failed en 43 s** — el fallo es `test_api.py::test_voice_config` (`wake_word` persistido = "yarvis", preferencia tuya; el test asume el defecto "jarvis"). **No relacionado con Fish**; es ambiental y preexistente.

## 5. Latencias medidas (Fish Audio, tier free)

| Métrica | Valor |
|---|---|
| Primera frase (36 chars) | **3641 ms** |
| Frases siguientes (74/48 chars) | 3573 / 2534 ms |
| Total 3 frases | 10 350 ms |

Comparativa: Piper primer chunk ~565 ms (local). Fish es más lento por llamada, pero M6-1 solapa síntesis y reproducción: el primer chunk suena a los ~3.6 s y los siguientes se preparan mientras habla. Para producción evaluar `s2.1-pro` (menor latencia) o caché de frases frecuentes.

## 6. Problemas encontrados

- Latencia del tier free (~2.5–3.6 s/frase) — mitigada por streaming M6-1; evaluar `s2.1-pro` con autorización.
- `test_voice_config` falla por `wake_word` persistido ("yarvis") — ambiental, no de esta integración.
- La clave vive en User scope de Windows: si se ejecuta el backend desde un shell antiguo, reiniciarlo para heredarla.

## 7. Confirmación

- **Piper**: intacto, disponible (`tts_provider="piper"` o fallback final).
- **Edge TTS**: intacto, disponible (`tts_provider="edge"` o fallback intermedio).
- **M6-1**: sin regresiones (23/23 tests de streaming/segmentador/ciclo).
- **API key**: no aparece en código, tests, logs ni informe.

**Pendiente de validación física por ti**: escuchar la voz de JARVIS en una conversación real (el WAV de prueba ya sonó en tus altavoces) y confirmar timbre/identidad. No afirmo validación subjetiva de la voz.

**No avancé a M6-2. Esperando tu autorización.**
