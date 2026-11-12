"""Prueba E2E real con audio amplificado: altavoces -> mic -> wake -> brain -> voz.

Usa los componentes reales (AudioManager, Whisper small, Piper) pero con
VAD más sensible y playback amplificado para compensar la atenuación
altavoz->micrófono del entorno de prueba.
"""
import asyncio
import time
import numpy as np

from backend.voice.audio import AudioManager
from backend.voice.manager import VoiceConfig, VoiceManager
from backend.voice.stt.whisper import FasterWhisperSTT
from backend.voice.tts.local import PiperTTS
from backend.voice.vad.detector import VadConfig

SR = 16000

async def chat_fn(user_id, text):
    print(f"   [BRAIN] consulta recibida: {text!r}")
    return {"reply": "Recibido. La prueba de activación fue exitosa.", "provider": "test"}

def amplify(audio, target_peak=0.95):
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak == 0:
        return audio
    return np.clip(audio * (target_peak / peak), -1.0, 1.0).astype(np.float32)

audio = AudioManager(sample_rate=SR)
stt = FasterWhisperSTT(model_size="small", device="cpu", compute_type="int8")
tts = PiperTTS("data/voices/es_ES-davefx-medium.onnx")

cfg = VoiceConfig(
    wake_mode="whisper",
    vad=VadConfig(sample_rate=SR, threshold_start=0.004, threshold_end=0.002,
                  silence_ms=900, min_speech_ms=250),
)
mgr = VoiceManager(audio=audio, stt=stt, tts=tts, chat_fn=chat_fn, config=cfg)

print("1. start (mic real)...")
mgr.start()
time.sleep(6)  # warmup STT
print("   stt ready:", stt.is_ready(), "| state:", mgr.state.state.value)

print("2. reproduciendo 'Jarvis, qué hora es' AMPLIFICADO por altavoces...")
phrase = tts.synthesize("Jarvis, qué hora es")
audio.play(amplify(phrase), sample_rate=tts.sample_rate)
time.sleep(1.0)

print("3. esperando pipeline (STT+brain+TTS ~10s)...")
time.sleep(10)

print("4. métricas:", mgr.metrics)
print("   state:", mgr.state.state.value)
print("5. transcripts:")
for t in mgr.recent_transcripts(10):
    print("  ", t)

print("6. stop...")
mgr.stop()
