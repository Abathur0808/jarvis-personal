"""Prueba real: TTS por API + inicio/detención de escucha."""
import httpx, json, time

B = "http://127.0.0.1:47821"

print("== /voice/speak (TTS real + altavoces) ==")
r = httpx.post(f"{B}/voice/speak", json={"text": "Sistemas de voz inicializados. JARVIS en línea."}, timeout=60)
print(r.status_code, r.json())

print("== /voice/start ==")
r = httpx.post(f"{B}/voice/start", timeout=15)
print(r.status_code, r.json())
time.sleep(2)

print("== /voice/status tras start ==")
r = httpx.get(f"{B}/voice/status", timeout=10)
print(r.status_code, r.json()["state"], "| stt ready:", r.json()["stt"]["ready"])

print("== /voice/stop ==")
r = httpx.post(f"{B}/voice/stop", timeout=15)
print(r.status_code, r.json())
