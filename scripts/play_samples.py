"""Reproduce las muestras de Edge TTS por los altavoces (sounddevice)."""
from pathlib import Path

import sounddevice as sd
import soundfile as sf

OUT = Path("data/voices/samples")

for f in sorted(OUT.glob("*.mp3")):
    print(f"\n>>> {f.name}")
    data, sr = sf.read(str(f), dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    sd.play(data, sr)
    sd.wait()
    print("    (fin)")
