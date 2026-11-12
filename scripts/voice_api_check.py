"""Verificación de endpoints de voz contra el servidor real."""
import httpx, json

B = "http://127.0.0.1:47821"

print("== /voice/status ==")
r = httpx.get(f"{B}/voice/status", timeout=10)
print(r.status_code, json.dumps(r.json(), indent=1, ensure_ascii=False)[:800])

print("== /voice/devices (primeros 5) ==")
r = httpx.get(f"{B}/voice/devices", timeout=10)
d = r.json()
print(r.status_code, "default_in:", d.get("default_input"), "default_out:", d.get("default_output"))
for dev in d.get("devices", [])[:5]:
    print(" ", dev["index"], dev["name"][:60])

print("== /voice/config ==")
r = httpx.get(f"{B}/voice/config", timeout=10)
print(r.status_code, r.json())
