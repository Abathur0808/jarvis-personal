"""Diagnóstico 2: padding + beam_size sobre el mismo audio."""
import numpy as np
from backend.voice.tts.local import PiperTTS
from backend.voice.stt.whisper import FasterWhisperSTT

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
stt = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
stt.load()

def pad(audio, sr, ms=500):
    n = int(sr * ms / 1000)
    return np.concatenate([np.zeros(n, np.float32), audio, np.zeros(n, np.float32)])

for phrase in ["Jarvis", "Jarvis, qué hora es", "Oye Jarvis"]:
    audio = tts.synthesize(phrase)
    for beam in (1, 5):
        for p in (0, 500):
            a = pad(audio, tts.sample_rate, p) if p else audio
            segs, _ = stt._model.transcribe(
                a.astype(np.float32), language="es", beam_size=beam,
                vad_filter=False, condition_on_previous_text=False,
            )
            text = " ".join(s.text.strip() for s in segs).strip()
            print(f"[{phrase!r}] beam={beam} pad={p}ms -> {text!r}")
