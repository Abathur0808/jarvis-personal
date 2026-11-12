"""Ejecutar precheck y mostrar resumen."""
from backend.voice.precheck import run_precheck
import json

r = run_precheck()
print("OVERALL:", r["overall_status"])
for x in r["results"][:4]:
    print(f"{x['check']}: {x['status']} - {x['message']}")
