import asyncio
import json
import httpx
from backend.brain.speech_text import spoken_text, ORAL_STYLE
from backend.api import cloud_voice

def test_spoken_cleanup():
    assert spoken_text("✅ **Hola**, señor.") == "Hola, señor."
    assert spoken_text("1. Primero\n2. Segundo") == "Primero. Segundo"
    assert spoken_text("• Python\n● SQLite") == "Python. SQLite"
    assert spoken_text("👨‍💻 🚀") == ""
    assert spoken_text("Cuesta $25.000 y mide 3.14 metros en 2026.") == "Cuesta $25.000 y mide 3.14 metros en 2026."
    assert spoken_text("La versión es 5.2 y quedan 16 pruebas.") == "La versión es 5.2 y quedan 16 pruebas."
    assert spoken_text("## Informe\n- Todo correcto") == "Informe. Todo correcto"
    assert "No uses emojis" in ORAL_STYLE

def test_fish_receives_clean_text(monkeypatch):
    import io, wave
    def sample_wav():
        out = io.BytesIO()
        with wave.open(out, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(44100)
            wav.writeframes(b'\x01\x00' * 100)
        return out.getvalue()
    monkeypatch.setenv("FISH_API_KEY","test-fish")
    monkeypatch.setenv("JARVIS_CLOUD_FISH_ENABLED","1")
    def handler(req):
        assert json.loads(req.content)["text"] == "Todo correcto."
        return httpx.Response(200,content=sample_wav())
    assert asyncio.run(cloud_voice.synthesize("✅ **Todo correcto.**",transport=httpx.MockTransport(handler))) == sample_wav()
