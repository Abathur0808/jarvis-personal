"""Verificación API post-fix: status + transcripts."""
import httpx, json, time

B = "http://127.0.0.1:47822"
r = httpx.get(f"{B}/voice/status", timeout=10)
d = r.json()
print("status:", d["state"], "| stt:", d["stt"]["model"], "ready:", d["stt"]["ready"])

r = httpx.post(f"{B}/voice/start", timeout=15)
print("start:", r.json())
time.sleep(8)  # dar tiempo a la precarga del modelo small
r = httpx.get(f"{B}/voice/status", timeout=10)
print("tras warmup -> stt ready:", r.json()["stt"]["ready"])

r = httpx.post(f"{B}/voice/stop", timeout=15)
print("stop:", r.json())

r = httpx.get(f"{B}/voice/transcripts", timeout=10)
print("transcripts:", json.dumps(r.json(), ensure_ascii=False)[:400])
