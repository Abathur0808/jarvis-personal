"""Account-scoped cloud voice pilot; no desktop audio, GPU, or paid TTS fallback."""
from __future__ import annotations

import asyncio
import hmac
import io
import logging
import wave
import re
import secrets
from urllib.parse import parse_qs
import os
import time
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from backend.brain.speech_text import spoken_text

ROUTES = {("GET", "/account/voice/status"),
          ("POST", "/account/voice/stt"), ("POST", "/account/voice/tts"),
          ("GET", "/device/voice/status"), ("POST", "/device/voice/stt"), ("POST", "/device/voice/tts"),
          ("GET", "/account/voice/fish-test"), ("POST", "/account/voice/fish-test"),
          ("GET", "/account/voice/fish-test/audio"), ("HEAD", "/account/voice/fish-test/audio")}
STT_MODEL = "whisper-large-v3-turbo"
TTS_MODEL = "s2.1-pro-free"
REFERENCE = "21adf3cda02a4aa88dc593353cc9d715"
MAX_AUDIO = 2 * 1024 * 1024
MAX_REPLY = 4 * 1024 * 1024
TEST_AUDIO_TTL = 300
MAX_TEST_AUDIO = 4
VOICE_INTERVAL = 2.0
NATIVE_TTS_WAIT = 8.0
NATIVE_STT_WAIT = 1.5
NATIVE_STT_INTERVAL = 0.35
LOG = logging.getLogger(__name__)
FORMATS = {"audio/mp4":"m4a", "audio/x-m4a":"m4a", "audio/m4a":"m4a",
           "audio/webm":"webm", "audio/wav":"wav", "audio/x-wav":"wav",
           "audio/mpeg":"mp3", "audio/ogg":"ogg", "video/mp4":"mp4"}


class SpeakInput(BaseModel):
    text: str = Field(min_length=1, max_length=1200)


def groq_key():
    return os.getenv("GROQ_API_KEY") or os.getenv("JARVIS_GROQ_API_KEY", "")


def fish_key():
    if os.getenv("JARVIS_CLOUD_FISH_ENABLED") != "1":
        return ""
    return os.getenv("FISH_API_KEY", "").strip()


def upstream_error(status):
    if status == 429:
        return HTTPException(429, "Cuota del proveedor temporalmente agotada")
    if status == 402:
        return HTTPException(503, "Modalidad gratuita no disponible; no se activó un modelo de pago")
    return HTTPException(502, "Proveedor de voz no disponible")


async def transcribe(audio, mime, *, transport=None):
    key = groq_key()
    if not key:
        raise HTTPException(503, "Groq STT no configurado")
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False, transport=transport) as client:
            r = await client.post("https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": "Bearer "+key},
                files={"file":("recording."+FORMATS[mime], audio, mime)},
                data={"model":STT_MODEL,"language":"es","temperature":"0","response_format":"json"})
            if r.status_code != 200:
                raise upstream_error(r.status_code)
            text = r.json()["text"]
            if not isinstance(text,str) or len(text)>8000:
                raise ValueError()
            return text.strip()
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "No se pudo transcribir") from None


def wav_info(audio):
    """Decode PCM header and frames without adding native dependencies."""
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            frames, rate = wav.getnframes(), wav.getframerate()
            channels, width = wav.getnchannels(), wav.getsampwidth()
            samples = wav.readframes(frames)
            if (not frames or not rate or channels not in (1,2) or width != 2
                    or len(samples) != frames*channels*width or not any(samples)):
                raise ValueError("Invalid PCM")
            return {"duration_s": round(frames/rate,3), "sample_rate":rate,
                    "channels":channels, "bytes":len(audio)}
    except (wave.Error, EOFError, ValueError, OverflowError):
        raise HTTPException(502,"Fish Audio no devolvió WAV PCM de 16 bits íntegro y no vacío") from None


async def synthesize(text, *, transport=None):
    text = spoken_text(text)
    if not text:
        raise HTTPException(400, "No hay texto pronunciable")
    key = fish_key()
    if not key:
        raise HTTPException(503, "Fish Audio cloud no habilitado")
    if not key.isascii() or any(c.isspace() for c in key):
        raise HTTPException(503,"La credencial de Fish en Altare tiene un formato inválido")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False, transport=transport) as client:
            async with client.stream("POST","https://api.fish.audio/v1/tts",
                    headers={"Authorization":"Bearer "+key,"model":TTS_MODEL},
                    json={"text":text,"reference_id":REFERENCE,"format":"wav","sample_rate":44100,"normalize":True,"latency":"normal"}) as r:
                if r.status_code != 200:
                    err = upstream_error(r.status_code)
                    raise HTTPException(err.status_code, f"Fish Audio HTTP {r.status_code}: {err.detail}")
                audio = bytearray()
                async for chunk in r.aiter_bytes():
                    if len(audio)+len(chunk)>MAX_REPLY:
                        raise HTTPException(502,"Respuesta de audio demasiado grande")
                    audio.extend(chunk)
                if not audio:
                    raise HTTPException(502,"Audio vacío")
                wav_info(audio)
                return bytes(audio)
    except httpx.HTTPError as exc:
        raise HTTPException(502,"Conexión con Fish Audio: "+type(exc).__name__) from None


async def read_audio(request):
    mime = request.headers.get("content-type","").split(";")[0].strip().lower()
    if mime not in FORMATS:
        raise HTTPException(415,"Formato de audio no admitido")
    data = bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>MAX_AUDIO:
            raise HTTPException(413,"Audio demasiado grande")
        data.extend(chunk)
    if not data:
        raise HTTPException(400,"Audio vacío")
    return bytes(data),mime


def install(accounts):
    app = accounts.app
    busy = set()
    waiting = set()
    last = {}
    test_audio = {}

    def authorize(request):
        user = accounts._user(request)
        accounts._csrf(request)
        if request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
            raise HTTPException(403,"Origen no autorizado")
        return user

    async def run(user, operation, callback, *, reauthorize=None):
        uid = user["user_id"]
        slot = (uid, operation)
        native = reauthorize is not None
        interval = NATIVE_STT_INTERVAL if native and operation == "stt" else VOICE_INTERVAL
        deadline = time.monotonic() + (NATIVE_STT_WAIT if operation == "stt" else NATIVE_TTS_WAIT)

        def reason(now):
            if slot in busy:
                return "same_operation_busy"
            if len(busy)>=2:
                return "server_busy"
            if now-last.get(slot,-100)<interval:
                return "interval"
            return None

        def reject(why):
            LOG.warning("VOICE_LIMIT operation=%s reason=%s", operation, why)
            raise HTTPException(429,"Otra operación de voz está activa o es demasiado reciente",
                                headers={"Retry-After":"2"})

        # One slot per operation and account; retain the global concurrency cap.
        # A short bounded STT wait avoids building a backlog of stale recordings.
        why = reason(time.monotonic())
        if slot in waiting:
            reject("queue_full")
        if why:
            if not native or len(waiting)>=2:
                reject(why)
            waiting.add(slot)
            LOG.warning("VOICE_QUEUE operation=%s reason=%s", operation, why)
            try:
                while reason(time.monotonic()):
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        reject("wait_timeout")
                    await asyncio.sleep(min(0.1,remaining))
                # Device may have been revoked while waiting.
                if reauthorize()["user_id"] != uid:
                    raise HTTPException(401,"Autorización inválida")
            finally:
                waiting.discard(slot)
        busy.add(slot)
        last[slot] = time.monotonic()
        started = time.perf_counter()
        try:
            if (uid, "tts" if operation == "stt" else "stt") in busy:
                LOG.warning("VOICE_PARALLEL operation=%s", operation)
            # Bound total duration, not just individual upstream network reads.
            try:
                result = await asyncio.wait_for(callback(), timeout=25 if operation == "stt" else 35)
            except asyncio.TimeoutError:
                LOG.warning("VOICE_TIMEOUT operation=%s", operation)
                raise HTTPException(504, "La operación de voz agotó el tiempo de espera") from None
            return result, round((time.perf_counter()-started)*1000)
        except HTTPException as exc:
            LOG.warning("VOICE_UPSTREAM operation=%s status=%d",operation,exc.status_code)
            raise
        finally:
            busy.discard(slot)

    @app.get("/account/voice/status")
    async def status(request: Request):
        user = accounts._user(request)
        return {"user_id":user["user_id"],"stt_configured":bool(groq_key()),
                "tts_configured":bool(fish_key()),"stt_model":STT_MODEL,"tts_model":TTS_MODEL,
                "mode":"turn_based","max_audio_bytes":MAX_AUDIO}

    @app.post("/account/voice/stt")
    async def stt(request: Request):
        user = authorize(request)
        audio,mime = await read_audio(request)
        text,ms = await run(user,"stt",lambda:transcribe(audio,mime))
        accounts._user(request)
        return {"user_id":user["user_id"],"text":text,"stt_ms":ms,"model":STT_MODEL}

    @app.post("/account/voice/tts")
    async def tts(request: Request, body: SpeakInput):
        user = authorize(request)
        if not body.text.strip():
            raise HTTPException(400,"Texto vacío")
        audio,ms = await run(user,"tts",lambda:synthesize(body.text.strip()))
        accounts._user(request)
        return Response(audio,media_type="audio/wav",headers={"X-Jarvis-TTS-Ms":str(ms)})


    # Native clients use the existing paired-device credential, never the legacy token
    # or a copied browser cookie. Share the existing per-account rate limiter.
    @app.get("/device/voice/status")
    async def device_status(request: Request):
        user = accounts._device_user(request)
        return {"user_id":user["user_id"],"stt_configured":bool(groq_key()),
                "tts_configured":bool(fish_key()),"stt_model":STT_MODEL,"tts_model":TTS_MODEL}

    @app.post("/device/voice/stt")
    async def device_stt(request: Request):
        user = accounts._device_user(request)
        audio,mime = await read_audio(request)
        text,ms = await run(user,"stt",lambda:transcribe(audio,mime),
                            reauthorize=lambda:accounts._device_user(request))
        accounts._device_user(request)
        return {"user_id":user["user_id"],"text":text,"stt_ms":ms,"model":STT_MODEL}

    @app.post("/device/voice/tts")
    async def device_tts(request: Request, body: SpeakInput):
        user = accounts._device_user(request)
        if not body.text.strip():
            raise HTTPException(400,"Texto vacío")
        audio,ms = await run(user,"tts",lambda:synthesize(body.text.strip()),
                             reauthorize=lambda:accounts._device_user(request))
        accounts._device_user(request)
        return Response(audio,media_type="audio/wav",headers={"X-Jarvis-TTS-Ms":str(ms)})

    def fish_form_token(request):
        return hmac.new(accounts._form_token(request).encode("ascii"),
                        b"jarvis:fish-test:v1", "sha256").hexdigest()

    @app.get("/account/voice/fish-test")
    async def fish_test_page(request: Request, clip: str = ""):
        try:
            accounts._user(request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/auth", 303)
            raise
        token = fish_form_token(request)
        if clip:
            user = accounts._user(request)
            entry = test_audio.get(clip)
            if (entry is None or entry[0] <= time.monotonic() or entry[1] != user["user_id"]
                    or not hmac.compare_digest(entry[2],token)):
                raise HTTPException(404,"Audio vencido. Genera una nueva prueba.")
            _, _, _, audio, ms = entry
            info = wav_info(audio)
            url = "/account/voice/fish-test/audio?clip="+clip
            return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <title>JARVIS - Resultado Fish Audio</title><h1>Fish Audio: WAV verificado</h1>
            <p>Audio PCM de 16 bits: {info['bytes']} bytes, {info['duration_s']} segundos,
            {info['sample_rate']} Hz, {info['channels']} canal(es). Síntesis: {ms} ms.</p>
            <audio controls playsinline preload="metadata" src="{url}"></audio>
            <p><a href="{url}" download="jarvis-prueba.wav">Descargar WAV</a></p>
            <p><a href="/account/voice/fish-test">Volver a la prueba</a></p></html>""")
        return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>JARVIS - Fish Audio directo</title>
        <h1>Prueba directa de Fish Audio</h1>
        <p>Sin micrófono, sin transcripción y sin JavaScript. Genera una frase fija.
        El servidor verificará las muestras PCM del WAV antes de mostrar el reproductor. Si falla, mostrará el error.</p>
        <form method="post" action="/account/voice/fish-test">
        <input type="hidden" name="csrf" value="{token}">
        <button type="submit">Generar audio de prueba</button></form>
        <p><a href="/account/voice/test">Volver al diagnóstico</a></p></html>""")

    @app.post("/account/voice/fish-test")
    async def fish_test_submit(request: Request):
        user = accounts._user(request)
        if (request.headers.get("origin") not in (None, "null", accounts.origin)
                or request.headers.get("sec-fetch-site") in ("cross-site", "same-site")):
            raise HTTPException(403, "Origen no autorizado")
        if request.headers.get("content-type","").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
            raise HTTPException(415, "Formato no admitido")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>512:
                raise HTTPException(413, "Formulario demasiado grande")
            raw.extend(chunk)
        try:
            fields = parse_qs(raw.decode("ascii"), strict_parsing=True, max_num_fields=1)
            tokens = fields.get("csrf", [])
        except (ValueError, UnicodeError):
            raise HTTPException(400, "Formulario inválido") from None
        if len(tokens)!=1 or not hmac.compare_digest(tokens[0].encode("utf-8"), fish_form_token(request).encode("ascii")):
            raise HTTPException(403, "Formulario no autorizado")
        audio,ms = await run(user,"tts",lambda:synthesize("Hola, señor. Soy Yarbis. Esta es una prueba de mi voz remota."))
        accounts._user(request)
        # Do not navigate to a media body returned by POST: Safari may refetch it with GET/Range.
        # Only the current authenticated session may retrieve this short-lived immutable sample.
        now = time.monotonic()
        for old_id, entry in list(test_audio.items()):
            if entry[0] <= now:
                test_audio.pop(old_id, None)
        while len(test_audio) >= MAX_TEST_AUDIO:
            test_audio.pop(next(iter(test_audio)))
        clip_id = secrets.token_urlsafe(24)
        test_audio[clip_id] = (now+TEST_AUDIO_TTL, user["user_id"], fish_form_token(request), audio, ms)
        asyncio.get_running_loop().call_later(TEST_AUDIO_TTL, test_audio.pop, clip_id, None)
        return RedirectResponse("/account/voice/fish-test?clip="+clip_id, status_code=303)

    @app.api_route("/account/voice/fish-test/audio", methods=["GET","HEAD"])
    async def fish_test_audio(request: Request, clip: str = ""):
        user = accounts._user(request)
        if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
            raise HTTPException(403, "Origen no autorizado")
        entry = test_audio.get(clip)
        if entry is None or entry[0] <= time.monotonic():
            test_audio.pop(clip, None)
            raise HTTPException(404, "Audio vencido o no disponible. Genera una nueva prueba.")
        _, uid, session, audio, ms = entry
        if uid != user["user_id"] or not hmac.compare_digest(session, fish_form_token(request)):
            raise HTTPException(404, "Audio no disponible")
        size = len(audio)
        headers = {"Accept-Ranges":"bytes", "Content-Length":str(size),
                   "X-Jarvis-TTS-Ms":str(ms),
                   "Content-Disposition":'inline; filename="jarvis-prueba.wav"'}
        if request.method == "HEAD":
            return Response(b"", media_type="audio/wav", headers=headers)
        value = request.headers.get("range")
        if not value:
            return Response(audio, media_type="audio/wav", headers=headers)
        # Single byte range (including open-ended and suffix ranges).
        match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", value)
        if match and (match[1] or match[2]):
            if match[1]:
                start = int(match[1])
                end = min(int(match[2]),size-1) if match[2] else size-1
            else:
                start = max(0,size-int(match[2]))
                end = size-1
            if 0 <= start <= end < size:
                headers.update({"Content-Range":f"bytes {start}-{end}/{size}",
                                "Content-Length":str(end-start+1)})
                return Response(audio[start:end+1],status_code=206,media_type="audio/wav",headers=headers)
        return Response(status_code=416,headers={"Accept-Ranges":"bytes","Content-Range":f"bytes */{size}"})
