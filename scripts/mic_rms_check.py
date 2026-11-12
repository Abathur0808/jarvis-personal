"""Mide el RMS por bloque de 30ms del mic mientras suena voz amplificada."""
import numpy as np
import sounddevice as sd
import time

from backend.voice.tts.local import PiperTTS

SR = 16000
BLOCK = int(SR * 0.03)  # 30ms como el VAD

def amplify(audio, target_peak=0.98):
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    return np.clip(audio * (target_peak / peak), -1.0, 1.0).astype(np.float32) if peak else audio

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
phrase = amplify(tts.synthesize("Yarvis, qué hora es"))

print("Grabando 8s; el audio sonará a los 2s...")
rec = sd.rec(int(SR * 8), samplerate=SR, channels=1, dtype="float32")
time.sleep(2)
sd.play(phrase, samplerate=tts.sample_rate)
sd.wait()
sd.wait()  # fin de grabación

rec = rec.flatten()
blocks = [rec[i:i+BLOCK] for i in range(0, len(rec)-BLOCK, BLOCK)]
rms = [float(np.sqrt(np.mean(b.astype(np.float64)**2))) for b in blocks]
print(f"RMS máx por bloque: {max(rms):.5f}")
print(f"RMS medio: {np.mean(rms):.5f}")
print(f"Umbral VAD start: 0.015 | end: 0.008")
print(f"Bloques > 0.015: {sum(1 for r in rms if r > 0.015)} / {len(rms)}")
print(f"Bloques > 0.008: {sum(1 for r in rms if r > 0.008)} / {len(rms)}")
