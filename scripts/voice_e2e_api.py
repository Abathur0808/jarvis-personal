"""E2E por API: altavoces -> mic (voz standby del servidor) -> Llama -> Lorenzo.

Reproduce «Yarvis, qué hora es» amplificado por los altavoces mientras el
servidor está en standby. Verifica wake word + cerebro Llama + voz Edge.
"""
import time
import numpy as np
import sounddevice as sd
import httpx

from backend.voice.tts.local import PiperTTS

B = "http://127.0.0.1:47821"

def amplify(audio, target_peak=0.98):
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak == 0:
        return audio
    return np.clip(audio * (target_peak / peak), -1.0, 1.0).astype(np.float32)

print("1. estado antes:", httpx.get(f"{B}/voice/status", timeout=10).json()["state"])

print("2. reproduciendo 'Yarvis, qué hora es' amplificado...")
tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
audio = tts.synthesize("Yarvis, qué hora es")
sd.play(amplify(audio), samplerate=tts.sample_rate)
sd.wait()

print("3. esperando pipeline (Whisper+Llama+Edge ~15s)...")
time.sleep(15)

d = httpx.get(f"{B}/voice/status", timeout=10).json()
print("4. metrics:", d["metrics"])
print("   state:", d["state"], "| last_error:", d["last_error"])

r = httpx.get(f"{B}/voice/transcripts?limit=10", timeout=10)
print("5. transcripts:")
for t in r.json()["transcripts"]:
    print("  ", t)
