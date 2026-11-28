"""Punto de entrada exclusivo para Linux/Altare; no usar backend.api.main directamente."""
import os

from backend.api.cloud_gate import CloudGate

token = os.environ.get("JARVIS_CLOUD_TOKEN", "")
if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
    raise RuntimeError("Falta un JARVIS_CLOUD_TOKEN seguro")

os.environ["JARVIS_CLOUD_MODE"] = "1"
os.environ.setdefault("JARVIS_BRAIN_PROVIDER", "groq")
os.environ.setdefault("JARVIS_BRAIN_FALLBACKS", "")

from backend.api.main import app as core_app  # noqa: E402

app = CloudGate(core_app, token)
