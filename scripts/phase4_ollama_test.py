"""Pruebas reales Fase 4: Ollama como cerebro principal."""
import httpx, json, time

B = "http://127.0.0.1:47821"

print("== 1. /health (proveedor activo) ==")
h = httpx.get(f"{B}/health", timeout=10).json()
print(h)
assert h["provider"] == "ollama", f"esperaba ollama, got {h['provider']}"

print("\n== 2. /chat con Llama (no echo) ==")
r = httpx.post(f"{B}/chat", json={
    "user_id": "test_ollama",
    "message": "¿Qué es la fotosíntesis? Responde en una frase.",
}, timeout=120)
d = r.json()
print("provider:", d["provider"])
print("reply:", d["reply"][:300])
assert d["provider"] == "ollama"
assert "[eco]" not in d["reply"]

print("\n== 3. Memoria: recordar y recuperar en contexto ==")
# Guardar un recuerdo aprobado para el usuario
r = httpx.post(f"{B}/memory/test_ollama/remember", json={
    "key": "color_favorito", "value": "el azul", "shared": False,
}, timeout=15)
print("remember:", r.status_code, r.json())
# Preguntar algo que requiera el recuerdo
r = httpx.post(f"{B}/chat", json={
    "user_id": "test_ollama",
    "message": "¿Cuál es mi color favorito?",
}, timeout=120)
d = r.json()
print("reply:", d["reply"][:300])

print("\n== 4. Aislamiento: otro usuario NO ve el recuerdo ==")
r = httpx.post(f"{B}/chat", json={
    "user_id": "otro_usuario",
    "message": "¿Cuál es mi color favorito?",
}, timeout=120)
d = r.json()
print("reply:", d["reply"][:300])

print("\n== 5. Historial/memoria conservada ==")
r = httpx.get(f"{B}/memory/test_ollama/search?q=fotosíntesis", timeout=15)
print(json.dumps(r.json(), ensure_ascii=False)[:400])

print("\n== LISTO ==")
