# Auditoría MARK VIII: estabilidad de voz antes de ampliar capacidades

Evidencia aportada por el usuario (25-11-2026): activaciones espontáneas con «El asistente se llama», cambios breves de timbre/volumen y habla ininteligible, texto truncado, sesiones Fish WS no limpias, AEC degradado. El registro confirma Groq activo; no cambiar LLM, UI, dispositivos ni calibración durante la primera ronda.

## Hallazgos y alcance
- STT: prompt por defecto contenía la frase exacta y wake detector acepta el nombre en cualquier posición. Se retira el prompt por defecto y se añade rechazo exacto de la firma anterior. Preservar comandos reales y probar reconocimiento chileno físicamente.
- Voz: API configura Fish -> Edge -> Piper; recuperación HTTP y síntesis por fragmento pueden activar respaldo. No se ha identificado el motor del cambio oído; Fish puede producir artefactos por sí mismo. Se registran motor efectivo, frecuencia, muestras, pico y RMS de síntesis HTTP y recepción WS (sin grabar audio).
- Audio: revisar por separado caché/voz de progreso, cambios de motor, PCM, resampling, clipping, normalización y AEC. No cambiar ganancias arbitrariamente. Comparar el mismo texto por Fish HTTP y WS, con respaldo aislado.
- Texto: revisar finish_reason y presupuesto de tokens, separar formato escrito del texto destinado a TTS (Markdown, LaTeX, tablas, símbolos). No confundir truncamiento de texto con pérdida de audio.
- Web: comprobar consultas Cobreloa, dólar con fecha/fuente y noticias específicas; no presentar snippets sin fecha como cotizaciones verificadas.
- Estados: comprobar que stop manual, barge-in y fallo parcial son distintos; silencio no debe crear mensajes ni llamar al LLM.
- Privacidad: auditar contrato de modo privado y servicios remotos, sin registrar claves.

## Validación por etapas
1. Regresiones automatizadas STT/wake/voz. 2. Silencio/ruido ambiental (5 minutos) y 10 llamadas legítimas. 3. Texto fijo corto y largo por cada motor de voz, sin LLM; escuchar a volumen bajo. 4. Conversación integrada, interrupción y recuperación. 5. Web. 6. Suite completa y comparación de latencias/CPU/RAM/GPU.
No declarar resuelto un fallo sin reproducirlo y validar el cambio en el equipo Windows. No introducir bucles de reintento ni cambiar varios componentes a la vez.

## Barge-in: fallo físico reportado después de la auditoría inicial
El usuario confirma que no puede interrumpir al asistente mientras habla. Registros previos muestran `aec_degraded_sin_doble_habla` en la ruta NLMS y candidatos rechazados. Hallazgo estático: la API carga `voice_config.json` después de construir VoiceManager; AEC3 se construye solo en el constructor, con valor por defecto False. Restaurar las preferencias de construcción antes de elegir el motor, sin forzar AEC3 si el usuario no lo habilitó. Verificar configuración solicitada vs. motor activo y captura de voz real en Windows; no desactivar guardas anti-eco. Criterios: interrupción en mitad de frase, sin perder inicio de nueva consulta, sin audio residual del turno cancelado, sin autoactivaciones durante reproducción; medir latencia física y falsos positivos.
