"""Diagnóstico de captura: ¿el micrófono oye algo? Mide RMS ambiente y con sonido."""
import numpy as np
import sounddevice as sd
import time

SR = 16000
DUR = 4.0

print("Dispositivos de entrada:")
for i, d in enumerate(sd.query_devices()):
    if d["max_input_channels"] > 0:
        print(f"  [{i}] {d['name'][:60]}")

print(f"\nGrabando {DUR}s de ambiente (no hables)...")
rec = sd.rec(int(SR * DUR), samplerate=SR, channels=1, dtype="float32")
sd.wait()
rms = float(np.sqrt(np.mean(rec**2)))
peak = float(np.max(np.abs(rec)))
print(f"  RMS ambiente: {rms:.5f} | peak: {peak:.4f}")

print("\nAhora reproduce un sonido fuerte por los altavoces en 2s...")
time.sleep(2)
# tono de prueba por los altavoces
sd.play(0.5 * np.sin(2 * np.pi * 440 * np.arange(SR * 2) / SR).astype(np.float32), samplerate=SR)
sd.wait()

print(f"Grabando {DUR}s mientras suena el tono...")
rec2 = sd.rec(int(SR * DUR), samplerate=SR, channels=1, dtype="float32")
sd.wait()
rms2 = float(np.sqrt(np.mean(rec2**2)))
peak2 = float(np.max(np.abs(rec2)))
print(f"  RMS con tono: {rms2:.5f} | peak: {peak2:.4f}")
print(f"\nUmbral VAD actual (speech): ~0.008 | ¿señal suficiente? {'SÍ' if peak2 > 0.02 else 'NO — el mic no oye los altavoces'}")
