"""Diagnóstico 3: base float32 vs small int8/float32."""
import numpy as np
from backend.voice.tts.local import PiperTTS

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
phrases = ["Jarvis", "Jarvis, qué hora es", "Oye Jarvis"]
audios = [tts.synthesize(p) for p in phrases]

def pad(audio, sr, ms=400):
    n = int(sr * ms / 1000)
    return np.concatenate([np.zeros(n, np.float32), audio, np.zeros(n, np.float32)])

def trial(model_size, compute_type, language):
    from faster_whisper import WhisperModel
    m = WhisperModel(model_size, device="cpu", compute_type=compute_type)
    print(f"--- {model_size}/{compute_type}/lang={language} ---")
    for p, a in zip(phrases, audios):
        a16 = pad(a, tts.sample_rate).astype(np.float32)
        segs, _ = m.transcribe(a16, language=language, beam_size=5,
                               vad_filter=False, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segs).strip()
        print(f"  [{p!r}] -> {text!r}")
    del m

trial("base", "float32", "es")
trial("small", "int8", "es")
