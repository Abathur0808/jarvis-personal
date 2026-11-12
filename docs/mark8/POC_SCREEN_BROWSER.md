# MARK 8 — PoC aislados: Screen Perception + Browser Bridge

Estado: preparación técnica. No instalar dependencias ni activar captura/navegación automáticamente.

## Objetivo

Validar dos adaptadores independientes antes de integrarlos al core de JARVIS:
- **Screen Perception:** obtener una captura puntual de la pantalla activa y, por separado, consultar el árbol de accesibilidad/OCR. Leer el DOM no equivale a ver el escritorio.
- **Browser Bridge:** controlar una pestaña del navegador mediante una sesión explícitamente emparejada, sin extraer cookies, contraseñas ni datos de autenticación.

## Límites
- No modifica BrainManager, Planner, Executor, AgentManager, memoria ni pipeline de voz.
- No inicia captura continua, grabación de audio, keylogging ni historial persistente.
- No almacena imágenes ni contenido de pantalla por defecto.
- No ejecuta acciones de escritura, envío, compra, descarga o publicación.
- Cada adaptador debe poder apagarse y fallar sin afectar JARVIS.
- Las páginas y el contenido extraído se tratan como datos no confiables (posible prompt injection).

## PoC A — Screen Perception

### Candidatos
Evaluar Screenpipe oficial como referencia/prototipo, sujeto a revisión de licencia y consumo. Alternativa de menor acoplamiento: captura puntual con MSS + Windows UI Automation (UIA) + OCR opcional.

### Pruebas manuales requeridas en Windows
1. Identificar monitores, resolución, escala DPI y pantalla activa.
2. Capturar una imagen puntual bajo acción explícita del usuario.
3. Consultar título de ventana, proceso y árbol UIA cuando esté disponible.
4. Ejecutar OCR como fallback, diferenciando texto reconocido de texto UIA.
5. Medir latencia, CPU, RAM y tamaño de datos durante 10 minutos.
6. Verificar exclusión de ventanas sensibles y acción de parada.
7. Confirmar que no se guarda contenido salvo petición explícita.

### Criterios de aceptación
- Captura correcta en monitor externo y múltiples monitores.
- Ventana/proceso identificados sin elevar privilegios.
- OCR/UIA no bloquean la interfaz ni el backend.
- Parada inmediata y exclusiones respetadas.
- Sin persistencia por defecto; métricas documentadas.
- Si Screenpipe no cumple licencia, consumo o control, descartarlo sin acoplar JARVIS.

## PoC B — Browser Bridge

### Candidato principal actualizado
Evaluar **OpenCode Browse** (`anomalyco/browse`, MIT) como primer proveedor Chromium. Su documentación oficial declara Chrome, Edge, Brave, Arc, Helium, Vivaldi, Opera y Chromium; utiliza extensión Chromium + relay local + MCP stdio, y permite pestañas en segundo plano, sesiones nombradas y pairing/revocación por navegador. Opera GX queda como prueba obligatoria en el equipo real: que Opera esté en la lista no demuestra que nuestra versión/configuración concreta funcione.

Documentación: https://github.com/anomalyco/browse/blob/dev/README.md

Límites: es Chromium-only; no resuelve Firefox ni Safari. El relay requiere pairing explícito, usa permisos amplios de extensión y puede leer contenido autenticado de las pestañas autorizadas. No exponer herramientas de secretos, grabación, HAR o ejecución arbitraria al Planner por defecto. Revisar permisos, privacidad y versión fijada antes de instalar.

### Pruebas manuales requeridas
1. Confirmar versión, ruta y canal de Opera GX instalado.
2. Instalar OpenCode Browse solo después de aprobación, fijar versión y verificar firma/hash publicado.
3. Cargar/emparejar la extensión en Opera GX mediante pairing visible y revocable.
4. Verificar relay local, navegador conectado y permisos de extensión.
5. Crear sesión nueva con allowlist de dominio de prueba; comprobar aislamiento de pestañas y sesiones.
6. Listar pestañas y leer título/URL de una página pública.
7. Navegar a una página pública en pestaña de agente en segundo plano.
8. Comprobar handoff al usuario, revocación y parada.
9. Probar prompt injection y confirmar que la página se trata como dato no confiable.
10. Confirmar que JARVIS no expone secretos, HAR, grabaciones ni ejecución de scripts arbitrarios sin autorización.

### Criterios de aceptación
- Emparejamiento explícito y revocable.
- Opera funciona sin romper el perfil ni las sesiones existentes.
- No se leen ni exportan cookies, contraseñas o tokens.
- Pestañas y dominios quedan dentro del alcance autorizado.
- Acciones sensibles requieren confirmación humana.
- Si Opera falla, documentar el fallo y evaluar adaptador propio/alternativa; no cambiar silenciosamente al navegador predeterminado.

## Contrato de adaptadores propuesto

Los dos motores deben exponerse al core mediante interfaces pequeñas, async y testeables:
- ScreenAdapter: capabilities(), capture_once(options), get_active_window(), stop().
- BrowserAdapter: capabilities(), list_tabs(), get_tab_context(tab_id), open_tab(url), navigate(tab_id, url), stop().

Los resultados deben ser estructuras tipadas con timestamp, origen, permisos aplicados y errores normalizados. No entregar objetos internos del proveedor al Planner. El contrato inicial ya existe en `backend/browser/protocol.py`; la implementación del transporte MCP y el proveedor OpenCode Browse aún están pendientes.

## Orden de trabajo
1. Ejecutar PoC A y B de forma separada en el equipo Windows real.
2. Registrar versiones, comandos, logs sanitizados, latencia y consumo.
3. Elegir candidato por evidencia; si no pasa criterios, descartarlo.
4. Implementar adaptadores en una rama separada con mocks y pruebas.
5. Integrar solo después de revisión y aprobación.

## Lo que falta para validar

Estas pruebas requieren acceso al equipo Windows donde está instalado Opera y donde se ejecutará JARVIS. La rama y este protocolo no equivalen a una prueba ejecutada ni a una integración funcional.