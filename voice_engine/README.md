# JARVIS Voice Engine — CPU pilot

Separate Altare application. Do not replace the existing brain service.
Pocket TTS 4.0.1 (Kyutai), Spanish 6-layer model; see https://github.com/kyutai-labs/pocket-tts and https://huggingface.co/kyutai/pocket-tts (CC BY 4.0 weights, access conditions apply). Use authorized voice samples only.

## Deploy
Python 3.11. Repository root. Branch cloud/voice-engine-pocket.
Install command:
```sh
pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r voice_engine/requirements.txt
```
Start command:
```sh
python -m uvicorn voice_engine.service:app --host 0.0.0.0 --port "$PORT" --workers 1 --limit-concurrency 4
```
Set JARVIS_VOICE_TOKEN (separate random 32+ character bearer secret), HF_TOKEN (read-only token after accepting model access conditions), and JARVIS_VOICE_DATA_DIR (provider-confirmed persistent directory). The default is voice_data, which may not survive redeployment. If model access fails, check the Hugging Face token and model terms. No credentials in Git.
First startup uses Lola (Spanish preset) unless a saved profile is available. It is a test voice, not JARVIS's final voice. One torch thread; RAM and speed must be measured on the actual quota. Do not reduce the brain's allocation before verifying its usage.

## API
- GET /health public, readiness after warm-up.
- GET /voice/status authenticated.
- POST /tts JSON {"text":"Hola"} returns WAV and first-audio and generation timing headers.
- POST /tts/stream same JSON, returns PCM signed 16-bit LE mono with X-Sample-Rate header. This streams synthesized audio, not LLM text.
- PUT /voice/reference authenticated raw PCM WAV 16-bit, mono/stereo, 8–48kHz, 5–30s, max 6 MiB. Use only a recording with explicit permission. No source audio retained after processing; the voice profile is stored in jarvis.safetensors. Do not commit profiles or recordings. Persistent storage must be verified separately.

Tests (mock engine; no model downloads): python -m pytest voice_engine/test_service.py -q
This branch does not change the desktop voice manager or replace Fish Audio.
