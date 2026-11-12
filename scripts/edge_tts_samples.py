"""Genera muestras de Edge TTS para evaluación de voz de JARVIS.

Uso: python scripts/edge_tts_samples.py
Salida: data/voices/samples/*.mp3
"""
import asyncio
from pathlib import Path

import edge_tts

OUT = Path("data/voices/samples")
OUT.mkdir(parents=True, exist_ok=True)

TEXT = (
    "Hola, soy Jarvis, tu asistente personal. "
    "Sistemas en línea. ¿En qué puedo ayudarte hoy? "
    "Puedo revisar tu calendario, controlar el volumen "
    "o responder preguntas mientras descansas."
)

VOICES = {
    "es-CL-LorenzoNeural": "lorenzo_cl",
    "es-MX-JorgeNeural": "jorge_mx",
    "es-AR-TomasNeural": "tomas_ar",
    "es-ES-AlvaroNeural": "alvaro_es",
}


async def main():
    for voice, name in VOICES.items():
        out = OUT / f"{name}.mp3"
        communicate = edge_tts.Communicate(TEXT, voice)
        await communicate.save(str(out))
        print(f"OK {voice} -> {out}")


if __name__ == "__main__":
    asyncio.run(main())
