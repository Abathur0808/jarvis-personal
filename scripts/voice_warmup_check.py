import httpx, time
B = "http://127.0.0.1:47822"
httpx.post(f"{B}/voice/start", timeout=15)
for i in range(12):
    time.sleep(5)
    d = httpx.get(f"{B}/voice/status", timeout=10).json()
    ready = d["stt"]["ready"]
    print(f"{(i+1)*5}s stt ready: {ready}")
    if ready:
        break
httpx.post(f"{B}/voice/stop", timeout=15)
