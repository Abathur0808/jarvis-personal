"""Diagnóstico de voz real: graba 12s del mic y analiza VAD + Whisper + wake.

Ejecutar y HABLAR cuando aparezca '>>> GRABANDO <<<' (di: "Yarvis, qué hora es").
"""
import time
import numpy as np
import sounddevice as sd

from backend.voice.vad.detector import VoiceActivityDetector, VadConfig
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.wake.detector import WhisperWakeDetector

SR = 16000
DUR = 12
BLOCK = int(SR * 0.03)

print("Preparando modelo STT (primera vez ~5s)...")
stt = FasterWhisperSTT(model_size="small", device="cpu", compute_type="int8")
stt.transcribe(np.zeros(SR, dtype=np.float32), sample_rate=SR)  # warmup
print("Listo. Grabando 12s...")
time.sleep(1)
print(">>> GRABANDO — HABLA AHORA <<<")
rec = sd.rec(int(SR * DUR), samplerate=SR, channels=1, dtype="float32")
sd.wait()
audio = rec.flatten()
print(">>> FIN <<<")

# 1. Niveles (con y sin ganancia digital x8, como el fix del VoiceManager)
audio_gain = np.clip(audio * 8.0, -1.0, 1.0).astype(np.float32)
blocks = [audio_gain[i:i+BLOCK] for i in range(0, len(audio_gain)-BLOCK, BLOCK)]
rms = [float(np.sqrt(np.mean(b.astype(np.float64)**2))) for b in blocks]
print(f"\nRMS máx bloque (x8): {max(rms):.5f} | medio: {np.mean(rms):.5f}")
print(f"Bloques > 0.015 (VAD start): {sum(1 for r in rms if r > 0.015)}")
print(f"Bloques > 0.008 (VAD end):   {sum(1 for r in rms if r > 0.008)}")

# 2. VAD real
vad = VoiceActivityDetector(VadConfig(sample_rate=SR))
events = []
for b in blocks:
    ev, seg = vad.process(b)
    if ev == "speech_end" and seg is not None:
        events.append(seg)
print(f"Segmentos VAD detectados: {len(events)}")
for i, seg in enumerate(events):
    print(f"  seg{i}: {len(seg)/SR:.2f}s")

# 3. STT + wake sobre cada segmento
wake = WhisperWakeDetector("jarvis")
for i, seg in enumerate(events):
    text = stt.transcribe(seg, sample_rate=SR)
    print(f"\nseg{i} STT: {text!r}")
    print(f"  wake={wake.check(text)} | query={wake.strip_wake_word(text)!r}")

# 4. STT sobre TODO el audio (por si el VAD cortó)
print("\nSTT sobre audio completo (x8):")
text = stt.transcribe(audio_gain, sample_rate=SR)
print(f"  {text!r} | wake={wake.check(text)}")
