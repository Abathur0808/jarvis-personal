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

### Candidato
Evaluar Browser MCP (extensión + daemon local) como primera opción. La compatibilidad con Opera **no está confirmada**; debe probarse. No asumir que soporte Chrome/Edge/Brave implica soporte Opera.

### Pruebas manuales requeridas
1. Confirmar versión, ruta y canal de Opera instalado.
2. Verificar si Opera permite el mecanismo de depuración/extensión requerido.
3. Emparejar mediante confirmación visible; nunca reutilizar credenciales ni extraer cookies.
4. Listar pestañas autorizadas y leer título/URL de una pestaña de prueba.
5. Navegar a una página pública de prueba en una pestaña nueva.
6. Probar modo visible y, solo si el candidato lo soporta, modo de fondo.
7. Comprobar aislamiento por pestaña/dominio, revocación y acción Stop.
8. Probar que el contenido de la página no puede ordenar al agente ignorar permisos o revelar secretos.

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

Los resultados deben ser estructuras tipadas con timestamp, origen, permisos aplicados y errores normalizados. No entregar objetos internos del proveedor al Planner.

## Orden de trabajo
1. Ejecutar PoC A y B de forma separada en el equipo Windows real.
2. Registrar versiones, comandos, logs sanitizados, latencia y consumo.
3. Elegir candidato por evidencia; si no pasa criterios, descartarlo.
4. Implementar adaptadores en una rama separada con mocks y pruebas.
5. Integrar solo después de revisión y aprobación.

## Lo que falta para validar

Estas pruebas requieren acceso al equipo Windows donde está instalado Opera y donde se ejecutará JARVIS. La rama y este protocolo no equivalen a una prueba ejecutada ni a una integración funcional.