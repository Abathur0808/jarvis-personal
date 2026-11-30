# Despliegue inicial en Altare (Linux, Python 3.11)

Base: mark8/web-intelligence-computer-control. No sustituye la app Windows.

- Directorio: raíz del repositorio.
- Instalar: pip install -r requirements-cloud.txt
- Compilar: ninguno.
- Iniciar: python -m uvicorn backend.api.cloud_main:app --host 0.0.0.0 --port "$PORT" --workers 1
- Despliegues automáticos: deshabilitados.
- Configurar JARVIS_CLOUD_TOKEN con un valor aleatorio privado (32 caracteres ASCII como mínimo). Generar localmente con python -c "import secrets; print(secrets.token_urlsafe(48))".
- Primera prueba: JARVIS_BRAIN_PROVIDER=echo, sin secretos de proveedores ni datos personales.
- Tras verificar HTTPS y autenticación: JARVIS_BRAIN_PROVIDER=groq y GROQ_API_KEY como secreto del alojamiento.
- JARVIS_BRAIN_FALLBACKS vacío inicialmente.
- JARVIS_DATA_DIR debe apuntar a almacenamiento persistente comprobado; no asumir que el checkout sobrevive a redeploys.
- GET /health público sin detalles. POST /chat y rutas limitadas de memoria/historial requieren Authorization: Bearer <token>.
- No se publica la UI, herramientas de control, agentes, WebSockets, documentación ni audio físico. Chat se fuerza al perfil default y modo chat, con búsqueda web existente.
- No subir credenciales al repositorio. Auditar historial y archivos antes de autorizar un tercero; usar claves revocables y HTTPS.
- Verificar que el alojamiento sea gratis, que no consuma créditos y que el endpoint sobreviva al reposo/reinicio.
- Pruebas locales: pip install -r requirements-cloud.txt pytest && python -m pytest tests/test_cloud_gate.py -q
- Falta verificar el arranque real, la persistencia, el acceso móvil autenticado, el rendimiento, voz remota y compatibilidad del resto de la suite.
