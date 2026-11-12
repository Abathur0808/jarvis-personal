"""Verificación real: Piper pronuncia «Yarvis» (yeísmo español) -> Whisper -> detector."""
from backend.voice.tts.local import PiperTTS
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.wake.detector import WhisperWakeDetector

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
stt = FasterWhisperSTT(model_size="small", device="cpu", compute_type="int8")
wake = WhisperWakeDetector("jarvis")

# Piper es_ES pronuncia «Yarvis» con /ʝ/ (yeísmo) = pronunciación chilena
for phrase in ["Yarvis", "Yarvis, qué hora es", "Llarvis, apaga la luz", "buenos días"]:
    audio = tts.synthesize(phrase)
    text = stt.transcribe(audio, sample_rate=tts.sample_rate)
    print(f"[{phrase!r}] -> STT: {text!r} | wake={wake.check(text)} | query={wake.strip_wake_word(text)!r}")
