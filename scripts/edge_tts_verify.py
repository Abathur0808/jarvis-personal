"""Verificación real EdgeTTS: sintetiza y reproduce por altavoces."""
import time
import numpy as np
import sounddevice as sd
from backend.voice.tts.edge import EdgeTTS

tts = EdgeTTS(voice="es-CL-LorenzoNeural")
t0 = time.perf_counter()
audio = tts.synthesize(
    "Hola, soy Jarvis. Sistema de voz neuronal en línea. "
    "Esta voz es chilena y debería sonar bastante más natural."
)
ms = (time.perf_counter() - t0) * 1000
print(f"EdgeTTS: {len(audio)} samples @ {tts.sample_rate}Hz en {ms:.0f}ms")
sd.play(audio, tts.sample_rate)
sd.wait()
print("reproducido")
