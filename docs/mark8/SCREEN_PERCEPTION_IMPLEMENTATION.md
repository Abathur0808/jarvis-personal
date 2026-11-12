# MARK 8 — Screen Perception: primera implementación

Estado: código inicial añadido a `mark8/poc-screen-browser`. Pendiente de
ejecución en el Windows del usuario.

## Incluido

- `backend/perception/screen.py`: captura puntual mediante Pillow
  `ImageGrab`, devuelta como objeto en memoria.
- Captura de escritorio virtual disponible explícitamente con
  `capture_once(all_screens=True)` en Windows.
- Metadatos de ventana foreground: título, PID, HWND y nombre de proceso.
- Contrato independiente `backend/browser/protocol.py` para futuros
  proveedores de navegador.
- Pruebas unitarias con captura simulada.

## Límites actuales

- No existe captura continua ni almacenamiento automático.
- No se ha conectado OCR ni un modelo de visión.
- La lectura de ventana foreground no sustituye el árbol UI Automation.
- El contrato BrowserAdapter aún no tiene un proveedor MCP conectado.
- No se ha modificado FastAPI, BrainManager, Planner, Executor, memoria ni voz.
- No se ha instalado ninguna dependencia ni extensión en el equipo.

## Validación requerida

1. Ejecutar `pytest tests/test_screen_perception.py -q`.
2. Ejecutar captura puntual en Windows con `all_screens=False`.
3. Ejecutar captura de todos los monitores solo bajo petición explícita.
4. Comparar dimensiones con el escritorio virtual y revisar monitores con
   coordenadas negativas.
5. Validar ventana foreground, PID y nombre de proceso.
6. Medir latencia y memoria; comprobar que no aparecen archivos nuevos.

## Siguiente vertical

Implementar el cliente MCP local para OpenCode Browse, descubrir sus
herramientas y mapearlas a BrowserAdapter. El emparejamiento del navegador
seguirá siendo una acción explícita del usuario. Firefox requerirá un
proveedor independiente; OpenCode Browse es Chromium-only.
