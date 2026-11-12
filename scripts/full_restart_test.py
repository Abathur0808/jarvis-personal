"""Test completo post-reinicio: status, voz Edge, start/stop."""
import httpx, json, time

B = "http://127.0.0.1:47821"

print("== /health ==")
print(httpx.get(f"{B}/health", timeout=10).json())

print("\n== /voice/status ==")
d = httpx.get(f"{B}/voice/status", timeout=10).json()
print(json.dumps({k: d[k] for k in ("available","state","wake_mode","wake_word","user_id")}, ensure_ascii=False))
print("tts:", d.get("tts"))

print("\n== /voice/speak (voz Edge Lorenzo) ==")
r = httpx.post(f"{B}/voice/speak", json={"text": "Hola, soy Jarvis. Voz neuronal chilena en línea."}, timeout=60)
print(r.status_code, r.json())

print("\n== /voice/start ==")
r = httpx.post(f"{B}/voice/start", timeout=15)
print(r.status_code, r.json())
time.sleep(6)
d = httpx.get(f"{B}/voice/status", timeout=10).json()
print("state:", d["state"], "| stt ready:", d["stt"]["ready"])

print("\n== /voice/stop ==")
r = httpx.post(f"{B}/voice/stop", timeout=15)
print(r.status_code, r.json())
