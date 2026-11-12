"""Prueba real TTS->STT offline (Fase 3). Uso: python scripts/voice_roundtrip.py"""
import time
import numpy as np
from backend.voice.tts.local import PiperTTS
from backend.voice.stt.whisper import FasterWhisperSTT

tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")
t0 = time.perf_counter()
audio = tts.synthesize("Hola, soy Jarvis. ¿En qué puedo ayudarte hoy?")
tts_ms = (time.perf_counter() - t0) * 1000
print(f"TTS: {len(audio)} samples @ {tts.sample_rate}Hz en {tts_ms:.0f}ms")

stt = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
t0 = time.perf_counter()
text = stt.transcribe(audio, sample_rate=tts.sample_rate)
stt_ms = (time.perf_counter() - t0) * 1000
print(f'STT: "{text}" en {stt_ms:.0f}ms')
