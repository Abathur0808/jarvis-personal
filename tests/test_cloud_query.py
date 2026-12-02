from datetime import datetime, timezone

from backend.api.cloud_query import route, clock_reply

def test_local_clock(monkeypatch):
    monkeypatch.setenv("JARVIS_CLOUD_TIMEZONE", "America/Santiago")
    assert route("¿Qué hora es ahora?")[0] == "clock"
    assert route("¿Puedes verlo en Google?", "¿Qué hora es?")[0] == "clock"
    assert "16 horas con 05 minutos" in clock_reply(datetime(2026,12,2,19,5,tzinfo=timezone.utc))
    assert route("¿Qué hora es en Tokio?")[0] != "clock"

def test_web_intents():
    assert route("Busca en Google noticias de Chile")[0] == "web"
    assert route("¿Puedes verlo en Google?", "¿Cuándo salió el iPhone 12?") == ("web", "¿Cuándo salió el iPhone 12?")
    assert route("¿Puedes verlo en Google?")[0] == "clarify"
    assert route("No busques en Google")[0] == "chat"
    assert route("Abre Google")[0] == "chat"
    assert route("Busca mi contraseña en Google")[0] == "clarify"
    assert route("¿Puedes verlo en Google?", "Mi contraseña es secreta")[0] == "clarify"
