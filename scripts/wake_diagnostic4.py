"""Diagnóstico 4: initial_prompt para sesgar el nombre propio."""
import numpy as np
from backend.voice.tts.local import PiperTTS

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
phrases = ["Jarvis", "Jarvis, qué hora es", "Oye Jarvis", "buenos días"]
audios = [tts.synthesize(p) for p in phrases]

def pad(audio, sr, ms=400):
    n = int(sr * ms / 1000)
    return np.concatenate([np.zeros(n, np.float32), audio, np.zeros(n, np.float32)])

PROMPT = "Transcripción en español. El asistente se llama JARVIS."

from faster_whisper import WhisperModel
for size, ct in [("base", "int8"), ("small", "int8")]:
    m = WhisperModel(size, device="cpu", compute_type=ct)
    print(f"--- {size}/{ct} con initial_prompt ---")
    for p, a in zip(phrases, audios):
        a16 = pad(a, tts.sample_rate).astype(np.float32)
        segs, _ = m.transcribe(a16, language="es", beam_size=5,
                               vad_filter=False, condition_on_previous_text=False,
                               initial_prompt=PROMPT)
        text = " ".join(s.text.strip() for s in segs).strip()
        print(f"  [{p!r}] -> {text!r}")
    del m
