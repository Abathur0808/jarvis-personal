"""Prueba end-to-end autónoma: altavoces -> micrófono -> wake word -> respuesta.

Reproduce «Jarvis, qué hora es» por los altavoces mientras el sistema
está en standby; el micrófono debe captarlo, detectar la wake word,
enviar la consulta al cerebro y responder en voz.
"""
import httpx, time, json

B = "http://127.0.0.1:47823"

print("1. start...")
print(httpx.post(f"{B}/voice/start", timeout=15).json())

print("2. esperando warmup del modelo STT (~6s)...")
time.sleep(6)
d = httpx.get(f"{B}/voice/status", timeout=10).json()
print("   stt ready:", d["stt"]["ready"], "| state:", d["state"])

print("3. reproduciendo 'Jarvis, qué hora es' por altavoces...")
r = httpx.post(f"{B}/voice/speak", json={"text": "Jarvis, qué hora es"}, timeout=60)
print("   speak:", r.status_code, r.json())

print("4. esperando procesamiento (STT+brain+TTS ~8s)...")
time.sleep(8)

d = httpx.get(f"{B}/voice/status", timeout=10).json()
print("5. status:", json.dumps(d["metrics"], indent=1), "| state:", d["state"])

r = httpx.get(f"{B}/voice/transcripts?limit=10", timeout=10)
print("6. transcripts:")
for t in r.json()["transcripts"]:
    print("  ", json.dumps(t, ensure_ascii=False))

print("7. stop...")
print(httpx.post(f"{B}/voice/stop", timeout=15).json())
