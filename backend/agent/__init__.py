"""JARVIS Intelligence Core — motor de agente.

Ciclo: COMPRENDER → PLANIFICAR → EJECUTAR → VERIFICAR → RESPONDER.

Módulo independiente que reutiliza BrainManager (Ollama) y ToolRegistry
existentes. No ejecuta comandos arbitrarios: solo herramientas registradas,
validadas y con control de riesgo.
"""
