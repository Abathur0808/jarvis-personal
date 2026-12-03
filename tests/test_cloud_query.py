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


def test_cloud_capability_routing():
    assert route("¿Puedes revisar mi correo?")[0] == "mail"
    assert route("Lee mis correos electrónicos")[0] == "mail"
    assert route("No revises mi correo")[0] == "mail_noop"
    assert route("Envía un correo por Gmail")[0] == "mail_write"
    assert route("¿Puedes navegar por internet?")[0] == "web_cap"
    assert route("Busca Cobreloa")[0] == "web"
    assert route("Busca en mi memoria")[0] == "chat"
    assert route("Dame el resumen del día")[0] == "brief"
    assert route("¿Qué temperatura hay en Calama?")[0] == "weather"
    assert route("¿Puedes verlo en Google?", "Lee mi correo")[0] == "clarify"


def test_weather_factual():
    from backend.api.cloud_capabilities import weather_text
    text = weather_text({"current":{"temperature_2m":24,"wind_speed_10m":18,"wind_gusts_10m":30},
        "daily":{"temperature_2m_max":[26],"temperature_2m_min":[8],"precipitation_probability_max":[10]}})
    assert "24 grados" in text and "18 kilómetros" in text and "10 por ciento" in text


def test_public_research_followups():
    assert route("Investiga más", "¿Cuándo salió el iPhone 12?")==("web","¿Cuándo salió el iPhone 12?")
    assert route("Comprueba eso", "Mi contraseña es secreta")[0]=="clarify"
    assert route("Investiga más", "Aprende que Python es un lenguaje")[0]=="clarify"
    assert route("Busca eso", "Revisa mi historial")[0]=="clarify"
    assert route("Investiga más")[0]=="clarify"
