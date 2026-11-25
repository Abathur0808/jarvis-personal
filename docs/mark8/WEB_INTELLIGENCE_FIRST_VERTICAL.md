# MARK 8 — primera vertical de inteligencia web

Base: c7c1e37. Se añade búsqueda pública bajo demanda, en chat escrito y callbacks de voz existentes. No se modifica VoiceManager, STT, TTS ni onboarding. Se conserva una respuesta hablada sin enlaces y una respuesta persistida con fuentes. La herramienta web_search también queda registrada.

## Instalación
En la venv existente: python -m pip install "ddgs>=9,<11"
Alternativamente configure JARVIS_SEARXNG_URL con una instancia confiable que habilite JSON (sin DDGS).

## Pruebas
python -m pytest tests/test_web_intelligence.py -q
Prueba real (requiere Internet): python -c "from backend.brain.web import search_web; print(search_web('noticias Chile hoy', news=True))"
Reinicie JARVIS como habitualmente y pruebe por texto y voz "Busca en internet las noticias de Chile hoy". Verifique enlaces en historial y un saludo posterior normal. Active modo privado y confirme que rechaza la búsqueda.

## Límites
Solo resultados y fragmentos de búsqueda, no lectura completa de páginas, ni browser/PC control. No se promete disponibilidad de proveedores sin cuota. No se accede a cookies ni a la memoria para formar la consulta directa. No se envían URLs al sintetizador por el camino streaming. La síntesis del modelo no es verificación independiente: revisar enlaces para afirmaciones importantes. Las búsquedas tienen timeout; un hilo de red ya iniciado puede concluir después de una cancelación. Enrutamiento inicial conservador; no cubre toda consulta implícitamente temporal. No habilitar acciones físicas hasta endurecer permisos y cancelación. Pruebas físicas y suite de regresión pendientes.
