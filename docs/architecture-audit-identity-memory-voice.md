# Auditoría estructural MARK 8: identidad, memoria y voz

**Rama:** `mark8/poc-screen-browser`  
**Alcance:** revisión estática del flujo de onboarding, perfiles, recuperación de memoria y entrada de voz.  
**Validación:** no se ejecutaron suites de pruebas ni pruebas físicas de micrófono, por decisión expresa de priorizar el análisis y la refactorización sobre repetir las mismas suites.

## Diagnóstico confirmado

### 1. La identidad personal no se persistía como perfil en el onboarding

El paso de identidad guardaba el nombre y un ID basado en el segundo actual dentro de `OnboardingState`, pero no creaba el perfil en `ProfileStore`. El perfil aparecía más tarde, de forma incidental, cuando una conversación llamaba a `profiles.ensure(user_id)`; en ese caso podía quedar con el ID como nombre visible.

Además, `start_onboarding()` borraba el nombre y el ID al reintentar. Cada reintento podía producir otra identidad y separar conversaciones, recuerdos y biometría.

**Cambio aplicado:**
- ID estable basado en UUID, generado una vez y reutilizado durante reintentos.
- Creación/actualización del perfil SQLite en el propio paso de identidad.
- Conservación de permisos y condición de menor si el perfil ya existía.
- Aplicación inmediata del `user_id` a VoiceManager y persistencia en `voice_config.json`.
- Migración al iniciar de identidades guardadas por el onboarding antiguo.
- El reinicio explícito del onboarding sigue permitiendo borrar la identidad para registrar otra persona.

### 2. La memoria tenía una ruta explícita para hablar de recuerdos pendientes sin que el usuario lo pidiera

En `ConversationManager`, cada turno podía llamar a `propose_for_voice()`. Esa función recuperaba recuerdos pendientes recientes aunque no fueran pertinentes a la consulta actual y añadía la propuesta al texto de respuesta que se enviaba al TTS. Esto podía provocar que JARVIS sacara un dato antiguo espontáneamente.

A la vez, `_collect_memories()` inyectaba al modelo:
- recuerdos pendientes, aunque estuvieran etiquetados como no confirmados;
- fragmentos antiguos recuperados por FTS en conversaciones normales, sin una petición explícita de revisar el historial.

Las etiquetas y las instrucciones del prompt eran una recomendación al modelo, no una barrera efectiva.

**Cambio aplicado:**
- Ningún recuerdo pendiente/conflictivo se inyecta en el contexto conversacional.
- Se eliminó la ruta que agregaba propuestas de memoria espontáneas a las respuestas habladas.
- El historial antiguo por FTS solo se consulta cuando el usuario pide explícitamente recordar o revisar conversaciones anteriores.
- Se conserva la recuperación de recuerdos aprobados y relevantes, con aislamiento por usuario y memoria compartida autorizada.

### 3. La biometría se registraba, pero no participaba en la decisión de responder

El onboarding utilizaba `SpeakerVerifier` para crear embeddings ECAPA y guardaba un `SpeakerProfile`. Sin embargo, el flujo normal de `VoiceManager` no invocaba `verify_speaker()`. La activación dependía de VAD, Whisper, wake word y filtros de transcripción; una voz ambiental que superara esos filtros podía llegar al cerebro sin comprobar que perteneciera al usuario registrado.

**Cambio aplicado:**
- VoiceManager recibe la política biométrica y verifica el segmento de la consulta antes de enviarlo al cerebro.
- Se exige coincidencia con `speaker_<user_id>`, y que el perfil exista, sea primario y esté autorizado.
- La falta de perfil, una muestra demasiado corta o un error del verificador deniegan la consulta después de completar el onboarding.
- Se conecta la política al inicio, al estado de voz y a Push-to-Talk; si la inicialización biométrica falla, el runtime falla cerrado.
- Se exponen en `/voice/status` el requisito y la disponibilidad de la verificación biométrica.
- Un wake word aislado todavía puede producir el acuse de activación, pero no envía una consulta al LLM; la consulta posterior sí debe superar la verificación biométrica.

### 4. El entrenamiento biométrico aceptaba transcripciones no relacionadas

La captura de cada muestra se aceptaba si Whisper devolvía al menos dos palabras. No se comparaba la transcripción con la frase solicitada. Esto permitía incorporar audio ambiental o una transcripción ajena a la muestra esperada.

**Cambio aplicado:**
- La transcripción debe compartir al menos dos palabras y un 60% de los términos de la frase objetivo para que la muestra sea aceptada.

## Riesgos y trabajo estructural pendiente

1. **Calibración biométrica real:** el umbral ECAPA actual sigue siendo global. Debe calibrarse con muestras reales del usuario y de voces externas; no se debe afirmar que el reconocimiento es infalible.
2. **Calidad de enrolamiento:** la comparación de frase reduce contaminación, pero no demuestra por sí sola que toda la muestra pertenezca al usuario. Falta un flujo de enrolamiento con validación de hablante y control de calidad por muestra.
3. **Wake word ambiental:** una voz externa podría activar el estado de escucha y generar un acuse. La barrera biométrica evita que su consulta llegue al LLM, pero la activación y el acuse todavía pueden ocurrir.
4. **Orquestación de voz:** `VoiceManager` sigue concentrando captura, VAD, STT, wake word, AEC, turnos, streaming y TTS. Es una responsabilidad excesiva. La siguiente refactorización debe separar captura/percepción, autorización de hablante, gestor de turnos y salida de voz bajo una máquina de estados única.
5. **Identidad/autenticación:** `user_id` sigue siendo un identificador local, no una autenticación criptográfica. La biometría añade una barrera de hablante, pero no reemplaza un modelo completo de autorización multiusuario.

## Límites de esta intervención

- Se modificó exclusivamente la rama `mark8/poc-screen-browser`; no se modificó ni se fusionó `master`.
- No se ejecutaron pruebas automatizadas ni validaciones físicas, conforme a la decisión de no repetir suites. Los cambios son modificaciones de código revisadas estáticamente, no una certificación de funcionamiento.
- No se atribuye de forma concluyente el recuerdo concreto de humor negro a una fila o transcripción determinada; el código sí contenía una ruta que podía anunciar pendientes no relacionados de forma espontánea.
