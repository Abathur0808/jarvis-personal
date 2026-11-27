# Contrato universal de audio de JARVIS

## Objetivo
La captura debe funcionar con cualquier dispositivo de entrada compatible (USB,
integrado, Bluetooth, auriculares, interfaz profesional, dispositivo virtual),
sin asumir marca, controlador o índice PortAudio fijo. La salida es independiente.

## Política implementada en esta rama
1. `auto`: usar la **entrada predeterminada del sistema operativo** cuando
   esté visible. Si no existe, ordenar alternativas por API y tipo de
   entrada, sin favorecer marcas; `manual` conserva la decisión explícita.
2. Inicio de escucha: intentar abrir la entrada; ante un error real de
   PortAudio, probar como máximo **tres** candidatos diferentes, una vez
   cada uno. Exponer el cambio y los errores. No cambiar salida, TTS,
   memoria ni umbrales STT.
3. Si la elección manual está temporalmente ausente, conservar su ID
   solicitado; usar entrada efectiva de respaldo en ejecución sin
   sobrescribir la intención del usuario.
4. Si cambia el conjunto de dispositivos, resolver el índice vigente y
   reiniciar el stream cuando cambie la entrada. Informar errores de
   reconexión.
5. En el onboarding, etiquetar el modo `auto` como tal aunque haya un
   `input_device_id` runtime resuelto. Nunca mostrar la selección
   automática como una elección manual.
6. La selección directa por nombre de fabricante (heredada) permanece
   solo por compatibilidad con configuraciones antiguas. **No forma parte
   de la política `auto`.**

## Pendiente para completar la promesa de autodetección acústica
**Abrir un stream no prueba que capture habla.** El nivel RMS/peak tampoco
basta por sí solo para distinguir una voz de un ruido. No se debe convertir
`heard=True` en una afirmación de reconocimiento del usuario.

- En onboarding, ofrecer una única prueba de voz explícita con VAD o STT,
  indicador de grabación preciso y detección de señal real.
- Si el micrófono está mudo o tiene señal insuficiente, mostrar el dato.
  Una búsqueda automática de alternativas debe ser **acotada, visible,
  consentida y sin capturas simultáneas** sobre el mismo dispositivo.
  Solicitar al usuario hablar durante la evaluación y seleccionar un
  candidato solo con evidencia de voz.
- Si todos los candidatos fallan, mostrar el error y permitir selección
  manual, sin ciclos de reintento, inventar una transcripción ni avanzar
  al entrenamiento biométrico.
- No almacenar PCM de pruebas, ni tocar perfiles de hablante, Fish,
  memorias, AEC ni parámetros de salida sin consentimiento.

## Validación antes de distribuir
- Por lo menos USB genérico, micrófono integrado, Bluetooth, dispositivo
  virtual, desconexión/reconexión, cambio de predeterminado, entradas
  mono y estéreo, y equipo **sin micrófono**.
- Separar resultados: enumerado / stream abierto / señal recibida /
  habla verificada / voz biométrica registrada.
- Ejecutar tests con hardware simulado y una prueba de extremo a extremo
  en Windows. Aún **no validado físicamente** en el equipo del usuario.

El producto nunca debe depender del AVerMedia AM310 de desarrollo.
