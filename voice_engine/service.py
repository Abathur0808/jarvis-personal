"""Independent, authenticated CPU-only Spanish voice service for JARVIS."""
from __future__ import annotations

import hmac
import io
import logging
import os
import tempfile
import threading
import time
import wave
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

log = logging.getLogger("uvicorn.error")
MAX_WAV = 6 * 1024 * 1024


def valid_reference(data: bytes) -> None:
    """Only uncompressed WAV, 5–30 s, with a bounded decoded size."""
    try:
        with wave.open(io.BytesIO(data), "rb") as f:
            rate, channels, width, frames = (
                f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getnframes()
            )
            if not (8000 <= rate <= 48000 and channels in (1, 2)
                    and width == 2 and 5 * rate <= frames <= 30 * rate):
                raise ValueError()
            if len(f.readframes(frames)) != frames * channels * width:
                raise ValueError()
    except (wave.Error, EOFError, ValueError, OverflowError):
        raise HTTPException(422, "Use WAV PCM 16-bit, 5–30 seconds, 8–48 kHz") from None


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=400)


class VoiceEngine:
    def __init__(self, folder: Path):
        import torch
        from pocket_tts import TTSModel
        torch.set_num_threads(1)
        self.model = TTSModel.load_model(language="spanish")
        self.folder = folder
        self.profile = folder / "jarvis.safetensors"
        folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        source = str(self.profile) if self.profile.is_file() else "lola"
        self.state = self.model.get_state_for_audio_prompt(source)
        self.custom = self.profile.is_file()
        self.rate = int(self.model.sample_rate)
        # Warm the model before reporting readiness.
        for _ in self.model.generate_audio_stream(self.state, "Hola."):
            pass

    def chunks(self, text):
        for chunk in self.model.generate_audio_stream(self.state, text):
            # Pocket TTS returns normalized mono PCM as a tensor.
            yield (chunk.detach().cpu().float().clamp(-1, 1).numpy() * 32767).astype("<i2").tobytes()

    def wav(self, text):
        if not self.lock.acquire(blocking=False):
            raise HTTPException(429, "Voice engine busy")
        try:
            start = time.perf_counter()
            first = None
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(self.rate)
                for chunk in self.chunks(text):
                    if first is None:
                        first = time.perf_counter() - start
                    out.writeframesraw(chunk)
            if first is None:
                raise HTTPException(502, "No audio generated")
            total = time.perf_counter() - start
            return buffer.getvalue(), first, total
        finally:
            self.lock.release()

    def stream(self, text):
        # Serialize model access. Do not hold the lock before iteration starts.
        with self.lock:
            yield from self.chunks(text)

    def replace_reference(self, data):
        from pocket_tts import export_model_state
        valid_reference(data)
        if not self.lock.acquire(blocking=False):
            raise HTTPException(429, "Voice engine busy")
        try:
            with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
                wav = Path(tmp) / "sample.wav"
                wav.write_bytes(data)
                new_state = self.model.get_state_for_audio_prompt(str(wav))
                profile = Path(tmp) / "voice.safetensors"
                export_model_state(new_state, str(profile))
                os.replace(profile, self.profile)
                self.state = new_state
                self.custom = True
        finally:
            self.lock.release()


def create_app(engine_factory=VoiceEngine):
    @asynccontextmanager
    async def lifespan(app):
        token = os.getenv("JARVIS_VOICE_TOKEN", "")
        if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
            raise RuntimeError("Missing or invalid JARVIS_VOICE_TOKEN")
        app.state.token = token
        log.info("VOICE_LOADING")
        app.state.engine = await run_in_threadpool(
            engine_factory, Path(os.getenv("JARVIS_VOICE_DATA_DIR", "voice_data"))
        )
        log.info("VOICE_READY")
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def authorize(request: Request):
        header = request.headers.get("Authorization", "")
        expected = "Bearer " + request.app.state.token
        if not hmac.compare_digest(header.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(401, "Unauthorized")

    @app.get("/health")
    def health():
        return {"ok": True, "mode": "voice"}

    @app.get("/voice/status", dependencies=[Depends(authorize)])
    def status():
        e = app.state.engine
        return {"engine": "pocket-tts", "language": "spanish",
                "sample_rate": e.rate, "custom_voice": e.custom}

    @app.post("/tts", dependencies=[Depends(authorize)])
    def synthesize(req: Speech):
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "Empty text")
        wav, first, total = app.state.engine.wav(text)
        return Response(wav, media_type="audio/wav", headers={
            "X-First-Audio-Ms": str(round(first * 1000)),
            "X-Generation-Ms": str(round(total * 1000)),
            "Cache-Control": "no-store",
        })

    @app.post("/tts/stream", dependencies=[Depends(authorize)])
    def stream(req: Speech):
        text = req.text.strip()
        if not text:
            raise HTTPException(422, "Empty text")
        e = app.state.engine
        return StreamingResponse(e.stream(text), media_type="application/octet-stream",
                                 headers={"X-Sample-Rate": str(e.rate),
                                          "X-Audio-Format": "pcm_s16le_mono",
                                          "Cache-Control": "no-store"})

    @app.put("/voice/reference", dependencies=[Depends(authorize)])
    async def reference(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_WAV:
                raise HTTPException(413, "Reference too large")
            data.extend(chunk)
        await run_in_threadpool(app.state.engine.replace_reference, bytes(data))
        return {"ok": True, "custom_voice": True}

    return app


app = create_app()
