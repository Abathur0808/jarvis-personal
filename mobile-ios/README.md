# JARVIS MOBILE MARK I — integrated pilot

Independent iOS target based on the validated desktop branch cloud/desktop-client-integration. The existing JarvisCore shader, desktop styles, plasma calibration and MARK VIII layout are reused; touch navigation is adapted to portrait. The local web bundle is embedded in the native app. No desktop API or PC is required for mobile account/chat.

## Build
Windows, from mobile-ios/web (Node 20.19+ or 22.12+):
```
npm install --no-audit --no-fund
npm run build
```
Copy Package.swift, Info.plist, xtool.yml and Sources to a separate Linux-side folder. From there run xtool dev build, then xtool dev run with the previously validated Apple Devices bridge.

## Existing cloud contract
- Health: /health.
- Link using the existing portal /account/devices, then /device/pair. Credential stored in native Keychain, never returned to JavaScript. Snapshot checks account identity.
- /device/snapshot: read-only memory and history.
- /device/chat/stream: NDJSON final reply and account identity checks; currently buffers the response, not live fragments.
- /device/voice/status, /device/voice/stt, /device/voice/tts: optional future endpoints, prepared separately on cloud/mobile-native-voice, not deployed. If unavailable, do not call them or silently change Fish voice.
- Local audio: manual 15-second recording, playback and metering; on-device Spanish transcription if supported, user confirms text before sending. No wake word or background capture. Temporary file removed on stop/background/new capture.
- No arbitrary PC control, legacy tokens or browser cookies. Local unlink does not revoke the server token; revocation remains in the existing portal.

## Acceptance
Build and launch on iPhone, verify actual core and controls, test local microphone/playback, then pair and test chat/memory when Altare serves the existing endpoints. Future cloud voice requires separate backend tests, deployment and provider validation. No production change is required for the existing account/chat routes.

## MARK II — conversación automática en primer plano
- Núcleo: Activar Yarbis (palabra local, requiere reconocimiento español en el dispositivo) o Conversar ahora (sin wake word).
- Espera local: no se envía audio al servidor antes de reconocer Yarbis. Detección de voz por energía y silencio, no un detector especializado; puede requerir ajuste en ambientes ruidosos. La palabra puede tardar hasta terminar la frase y completar el reconocimiento local.
- Conversación por turnos: fin de habla por silencio, Groq STT, chat autenticado y Fish TTS automático por bloques. El micrófono no graba durante la respuesta. Tras aproximadamente 12 s sin voz regresa a espera si se inició con wake word, o sale del modo directo. Detener modo voz cancela la sesión.
- Conserva la captura manual y la cuenta Keychain. Se cancela al ir a segundo plano o por interrupción del audio. No reemplaza a Siri ni ofrece overlay del sistema o full-duplex. No agrega dependencias ni endpoints.
- Antes de instalar: reconstruir el bundle web (npm run build), copiar Sources e Info.plist al proyecto xtool, compilar, firmar. Verificar permisos, despertar local, respuesta automática, segundo turno, silencio, detener durante red/audio, salida a segundo plano y recuperación manual. No considerar esta versión validada hasta probarla en el iPhone.
