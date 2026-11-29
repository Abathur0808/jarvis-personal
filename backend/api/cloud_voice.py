"""Account-scoped cloud voice pilot; no desktop audio, GPU, or paid TTS fallback."""
from __future__ import annotations

import asyncio
import hmac
import re
import secrets
from urllib.parse import parse_qs
import os
import time
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

ROUTES = {("GET", "/account/voice/status"),
          ("POST", "/account/voice/stt"), ("POST", "/account/voice/tts"),
          ("GET", "/account/voice/fish-test"), ("POST", "/account/voice/fish-test"),
          ("GET", "/account/voice/fish-test/audio"), ("HEAD", "/account/voice/fish-test/audio")}
STT_MODEL = "whisper-large-v3-turbo"
TTS_MODEL = "s2.1-pro-free"
REFERENCE = "21adf3cda02a4aa88dc593353cc9d715"
MAX_AUDIO = 2 * 1024 * 1024
MAX_REPLY = 4 * 1024 * 1024
TEST_AUDIO_TTL = 300
MAX_TEST_AUDIO = 4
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
    return os.getenv("FISH_API_KEY", "")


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


async def synthesize(text, *, transport=None):
    key = fish_key()
    if not key:
        raise HTTPException(503, "Fish Audio cloud no habilitado")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False, transport=transport) as client:
            async with client.stream("POST","https://api.fish.audio/v1/tts",
                    headers={"Authorization":"Bearer "+key,"model":TTS_MODEL},
                    json={"text":text,"reference_id":REFERENCE,"format":"mp3","normalize":True,"latency":"normal"}) as r:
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
                # Basic signature check, not a full decoder. Never serve JSON/HTML as MP3.
                if not (audio.startswith(b"ID3") or (len(audio)>2 and audio[0]==255 and audio[1]&224==224)):
                    raise HTTPException(502,"Fish Audio devolvió datos sin cabecera MP3 reconocible")
                return bytes(audio)
    except httpx.HTTPError:
        raise HTTPException(502,"No se pudo sintetizar") from None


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
    last = {}
    test_audio = {}

    def authorize(request):
        user = accounts._user(request)
        accounts._csrf(request)
        if request.headers.get("sec-fetch-site") in ("cross-site","same-site"):
            raise HTTPException(403,"Origen no autorizado")
        return user

    async def run(user, operation, callback):
        uid = user["user_id"]
        now = time.monotonic()
        if uid in busy or len(busy)>=2 or now-last.get((uid,operation),-100)<2:
            raise HTTPException(429,"Otra operación de voz está activa o es demasiado reciente")
        busy.add(uid)
        last[(uid,operation)] = now
        started = time.perf_counter()
        try:
            result = await callback()
            return result, round((time.perf_counter()-started)*1000)
        finally:
            busy.discard(uid)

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
        return Response(audio,media_type="audio/mpeg",headers={"X-Jarvis-TTS-Ms":str(ms)})


    def fish_form_token(request):
        return hmac.new(accounts._form_token(request).encode("ascii"),
                        b"jarvis:fish-test:v1", "sha256").hexdigest()

    @app.get("/account/voice/fish-test")
    async def fish_test_page(request: Request):
        try:
            accounts._user(request)
        except HTTPException as exc:
            if exc.status_code == 401:
                return RedirectResponse("/auth", 303)
            raise
        token = fish_form_token(request)
        return HTMLResponse(f"""<!doctype html><html lang="es"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>JARVIS - Fish Audio directo</title>
        <h1>Prueba directa de Fish Audio</h1>
        <p>Sin micrófono, sin transcripción y sin JavaScript. Genera una frase fija.
        Si funciona, Safari abrirá o descargará el MP3. Si falla, mostrará el error.</p>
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
        return RedirectResponse("/account/voice/fish-test/audio?clip="+clip_id, status_code=303)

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
                   "Content-Disposition":'inline; filename="jarvis-prueba.mp3"'}
        if request.method == "HEAD":
            return Response(b"", media_type="audio/mpeg", headers=headers)
        value = request.headers.get("range")
        if not value:
            return Response(audio, media_type="audio/mpeg", headers=headers)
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
                return Response(audio[start:end+1],status_code=206,media_type="audio/mpeg",headers=headers)
        return Response(status_code=416,headers={"Accept-Ranges":"bytes","Content-Range":f"bytes */{size}"})
