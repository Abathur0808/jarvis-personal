# Auditoría de integración de JARVIS PERSONAL — 24 noviembre 2026

## Objetivo único
Conservar el producto completo (React, onboarding, perfiles y biometría,
memoria, agente, STT Whisper, cerebro Gemini/Ollama, Fish/Edge/Piper,
AEC y wake word) y conectar su **ruta de voz REAL**:

UI React → FastAPI → AudioManager/PortAudio → VAD → STT Whisper →
VoiceManager → ConversationManager/BrainManager → TTS → AudioManager →
altavoz → escucha continua de nuevo.

Sin reemplazar la conversación por respuestas falsas ni establecer
un micrófono de desarrollo como requisito de producto.

## Evidencia y causas confirmadas por lectura del código

1. **P0 / Inicio ausente:** \`/onboarding/finish\` persistía \`completed\`
   sin abrir el stream. \`OnboardingManager._restore_voice_state()\` forzaba
   estados de \`VoiceStateManager\` usando atributos inexistentes; un
   \`STANDBY\` visual no implicaba captura real.
2. **P0 / Inicio ignorado:** \`VoiceManager.start()\` salía si el estado
   parecía escuchar aunque \`AudioManager._stream\` fuera \`None\`, caso
   posible tras la locución TTS en onboarding.
3. **P0 / React falsificaba conexión:** \`EventSource.onopen\` asignaba
   \`stream_connected=true\`, aunque solo se había conectado el canal
   SSE. El botón de voz trataba ese dato como micrófono activo.
4. **P1 / PTT engañoso:** \`/voice/push-to-talk\` respondía \`ok=true\`
   aunque JARVIS estuviera deshabilitado y el método no hiciera nada.
5. **P1 / TTS engañoso:** \`speak_text\` capturaba errores y
   \`/voice/speak\` respondía \`ok=true\`. En streaming el LLM podía
   producir \`done\` y cero chunks reproducidos sin recuperación.
6. **P1 / Dependencias opacas:** fallos de importación/inicialización
   de voz se ocultaban con una excepción general y \`voice=None\`.
7. **P1 / Reapertura:** un \`InputStream\` construido pero inactivo
   bloqueaba nuevas aperturas; el fallo de \`start()\` podía dejar un
   handle sin cerrar.
8. **P1 / Selección no universal:** \`auto\` favorecía marcas y una
   elección manual ausente podía sobrescribirse con el respaldo.
9. **P1 / Hotplug incompleto:** el cambio de lista podía actualizar
   el índice sin reiniciar stream; errores al reabrir se descartaban.
10. **P2 / Onboarding wake:** validaba solo un subconjunto de
    variantes de la palabra, diferente de \`WhisperWakeDetector\`;
    el test guiado no consultaba el detector real.
11. **P1 / Ruta legacy:** \`start_onboarding()\` podía declarar
    \`completed\` tras fallos de etapas.

## Cambios en la rama de corrección

- Audio selector auto: **predeterminado del SO** y alternativas
  agnósticas a fabricante; conservación de preferencia manual.
- Captura: reapertura de stream inactivo, cierre de handles fallidos;
  fallback de apertura controlado (máximo tres entradas adicionales),
  diagnóstico de recuperación y cambio de entrada.
- Inicio voz: solo es idempotente si el stream está **realmente activo**;
  \`/voice/start\` y \`/voice/status\` informan conexión efectiva,
  errores y origen.
- Onboarding: la etapa final inicia VoiceManager y exige stream activo;
  el endpoint \`/onboarding/finish\` vuelve a validar antes de marcar
  \`completed\`. El estado se guarda en el directorio de datos configurado.
  El arranque del backend restaura la escucha automáticamente cuando
  ya hay onboarding completado.
- React: conexión SSE separada de conexión de micrófono; botón de voz
  usa \`stream_connected\` informado por el backend.
- PTT: inicia la captura si faltaba antes de armar el turno.
- TTS: \`speak_text\` devuelve éxito/fallo real; API ya no acepta
  reproducción fallida como correcta; si el cerebro finaliza pero el
  streaming no reprodujo ningún chunk, reintenta **solo el TTS de la
  misma respuesta** mediante el motor existente, una vez, sin llamar
  otra vez al LLM ni repetir la conversación.
- Diagnóstico: fallo import, inicialización, reinicio y callback de
  audio visible; wake guiado usa el detector runtime real y distingue
  su comprobación de una prueba continua end-to-end.
- Tests unitarios de selección por SO, IDs manuales, terminación
  onboarding con/sin stream real y contrato éxito/error de TTS.

## Límites: no afirmar «funciona» aún

Esta auditoría es de **código remoto**, no una prueba física del PC.
No se han ejecutado los tests ni el build en el Windows del usuario;
los commits permanecen en PR draft. Los resultados individuales de
tests son contratos nuevos, **no** evidencia de un PASS ejecutado.

**Bloqueador de entorno todavía sin cerrar:** Windows/PnP reconoce
AVerMedia AM310; Python \`.venv\` lo ve en WASAPI, pero un backend que
respondía en el puerto 47821 enumeraba otro dispositivo bajo el
índice 1 y no mostraba AM310. La causa del desajuste de procesos /
instantáneas de PortAudio no se verificó. Un selector universal **no
puede abrir lo que su proceso no enumera**. Al desplegar, comparar
\`/health.pid\`, el ejecutable del proceso, \`/voice/devices\`,
\`/voice/status.stream_connected\` y una captura real.

**Falta validación E2E:** voz humana, Whisper transcripción, wake,
respuesta del proveedor IA, primer audio Fish, retorno a STANDBY, nueva
pregunta, onboarding completo y restauración tras reinicio.

## Única sesión de aceptación propuesta (Windows real)

1. Guardar cambios locales, actualizar **esta rama**, compilar React
   y cerrar completamente el proceso anterior desde la bandeja antes
   de abrir \`python -m desktop.app\` de \`.venv\`.
2. Completar onboarding paso a paso con **audio real** y verificar que
   \`/voice/status\` muestra \`stream_connected: true\` y sin errores.
3. Decir «Yarbis»; escuchar respuesta de activación. Preguntar
   «¿Qué hora es?» y luego una pregunta no trivial que requiera LLM.
4. Comprobar respuesta audible, volver a espera, volver a conversar,
   cerrar/reabrir sin repetir onboarding.
5. Si falla, recoger **una vez** \`/health\`, \`/voice/status\`,
   \`/voice/diag\`, \`/voice/transcripts\` y la versión de entrada activa.
   No volver a modificar umbrales ni calibrar a ciegas.

## Regresiones prohibidas
- No eliminar React, funcionalidades del agente, memoria ni datos.
- No borrar perfiles de voz ni estado del onboarding salvo orden expresa.
- No cambiar proveedores Gemini/Fish/TTS configurados.
- No repetir mensajes de LLM al recuperar audio.
- No forzar entrada AVerMedia por índice/nombre ni salida Realtek.
- No declarar una funcionalidad verificada si el hardware no fue probado.
