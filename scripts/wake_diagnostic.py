"""Diagnóstico wake word: TTS 'Jarvis' -> STT -> wake detector (camino real)."""
import numpy as np
from backend.voice.tts.local import PiperTTS
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.wake.detector import WhisperWakeDetector

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
stt = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
wake = WhisperWakeDetector("jarvis")

for phrase in ["Jarvis", "Jarvis, qué hora es", "Oye Jarvis", "Javier"]:
    audio = tts.synthesize(phrase)
    # Simular padding que añade el VAD real (segmento sin silencio alrededor)
    text = stt.transcribe(audio, sample_rate=tts.sample_rate)
    print(f"[{phrase!r}] -> STT: {text!r} | wake.check={wake.check(text)} | strip={wake.strip_wake_word(text)!r}")
