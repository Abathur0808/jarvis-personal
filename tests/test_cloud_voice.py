"""Offline voice-provider and authenticated route contract tests."""
import asyncio
import io
import wave

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from types import SimpleNamespace

from backend.api import cloud_voice
from backend.api.cloud_accounts import AccountAPI, SESSION_COOKIE
from backend.api.cloud_gate import CloudGate

ORIGIN = "https://jarvis.example"
TOKEN = "z"*48
UID = "g_"+"a"*64


def sample_wav():
    buffer = io.BytesIO()
    with wave.open(buffer,"wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\x01\x00"*4410)
    return buffer.getvalue()


def test_groq_stt_contract(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY","test-groq")
    def handler(req):
        assert str(req.url) == "https://api.groq.com/openai/v1/audio/transcriptions"
        assert req.headers["authorization"] == "Bearer test-groq"
        assert b"whisper-large-v3-turbo" in req.content
        assert b"recording.m4a" in req.content
        assert b'name="language"' in req.content
        return httpx.Response(200,json={"text":"Hola Jarvis"})
    assert asyncio.run(cloud_voice.transcribe(b"audio","audio/mp4",
        transport=httpx.MockTransport(handler))) == "Hola Jarvis"


def test_fish_free_only_and_opt_in(monkeypatch):
    monkeypatch.setenv("FISH_API_KEY","test-fish")
    monkeypatch.delenv("JARVIS_CLOUD_FISH_ENABLED",raising=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(cloud_voice.synthesize("Hola"))
    assert exc.value.status_code == 503
    monkeypatch.setenv("JARVIS_CLOUD_FISH_ENABLED","1")
    def handler(req):
        assert str(req.url) == "https://api.fish.audio/v1/tts"
        assert req.headers["model"] == "s2.1-pro-free"
        assert b'"format":"wav"' in req.content
        assert b'"sample_rate":44100' in req.content
        assert b'"reference_id":"21adf3cda02a4aa88dc593353cc9d715"' in req.content
        return httpx.Response(200,content=sample_wav())
    assert asyncio.run(cloud_voice.synthesize("Hola",
        transport=httpx.MockTransport(handler))) == sample_wav()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(cloud_voice.synthesize("Hola",
            transport=httpx.MockTransport(lambda r:httpx.Response(402))))
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException) as exc:
        asyncio.run(cloud_voice.synthesize("Hola",
            transport=httpx.MockTransport(lambda r:httpx.Response(200,content=b"not audio"))))
    assert exc.value.status_code == 502


def test_account_voice_routes(tmp_path,monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID","test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET","test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",ORIGIN+"/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS","a@example.com")
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path)
    accounts = AccountAPI(core)
    calls = []
    def user(request):
        if request.cookies.get(SESSION_COOKIE) != "session":
            raise HTTPException(401)
        return {"user_id":UID}
    async def stt(audio,mime):
        calls.append(("stt",audio,mime))
        return "Hola"
    async def tts(text):
        calls.append(("tts",text))
        return sample_wav()
    monkeypatch.setattr(accounts,"_user",user)
    monkeypatch.setattr(cloud_voice,"transcribe",stt)
    monkeypatch.setattr(cloud_voice,"synthesize",tts)
    with TestClient(CloudGate(core,TOKEN,accounts=accounts),base_url=ORIGIN) as c:
        assert c.get("/account/voice/status").status_code == 401
        assert c.post("/account/voice/stt",headers={"Authorization":"Bearer "+TOKEN}).status_code == 401
        c.cookies.set(SESSION_COOKIE,"session")
        assert c.get("/account/voice/status").json()["user_id"] == UID
        assert c.post("/account/voice/stt",content=b"a").status_code == 403
        headers = {"Origin":ORIGIN,"Content-Type":"audio/mp4"}
        assert c.post("/account/voice/stt",headers={**headers,"Origin":"https://evil.example"},content=b"a").status_code == 403
        assert c.post("/account/voice/stt",headers={**headers,"Content-Type":"text/plain"},content=b"a").status_code == 415
        assert c.post("/account/voice/stt",headers=headers,content=b"").status_code == 400
        assert c.post("/account/voice/stt",headers=headers,content=b"a"*(cloud_voice.MAX_AUDIO+1)).status_code == 413
        assert calls == []
        r = c.post("/account/voice/stt",headers=headers,content=b"audio")
        assert r.status_code == 200
        assert r.json()["text"] == "Hola"
        assert r.json()["user_id"] == UID
        assert r.headers["cache-control"] == "no-store"
        assert c.post("/account/voice/stt",headers=headers,content=b"audio").status_code == 429
        r = c.post("/account/voice/tts",headers={"Origin":ORIGIN},json={"text":"Hola"})
        assert r.status_code == 200 and r.content == sample_wav()
        assert r.headers["content-type"] == "audio/wav"
        assert r.headers["cache-control"] == "no-store"
        assert len(calls)==2


def test_voice_diagnostic_page(tmp_path,monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID","test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET","test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",ORIGIN+"/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS","a@example.com")
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path)
    accounts = AccountAPI(core)
    def user(request):
        if request.cookies.get(SESSION_COOKIE) != "session":
            raise HTTPException(401)
        return {"user_id":UID}
    monkeypatch.setattr(accounts,"_user",user)
    with TestClient(CloudGate(core,TOKEN,accounts=accounts),base_url=ORIGIN) as c:
        assert c.get("/account/voice/test",follow_redirects=False).status_code == 303
        assert c.get("/account/voice/test.js").status_code == 401
        c.cookies.set(SESSION_COOKIE,"session")
        page = c.get("/account/voice/test")
        assert page.status_code == 200
        assert 'src="/account/voice/test.js"' in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
        assert "connect-src 'self'" in page.headers["content-security-policy"]
        assert page.headers["referrer-policy"] == "same-origin"
        assert page.headers["cache-control"] == "no-store"
        js = c.get("/account/voice/test.js")
        assert js.status_code == 200
        assert js.headers["content-type"].startswith("application/javascript")
        assert "MediaRecorder" in js.text and "/account/voice/stt" in js.text
        assert "/account/chat" in js.text
        assert "/account/voice/tts" in js.text
        assert "submitAudio(false)" in js.text and "submitAudio(true)" in js.text
        assert "media-src blob:" in page.headers["content-security-policy"]
        assert 'id="player"' in page.text and 'id="converse"' in page.text
        assert "URL.revokeObjectURL" in js.text
        assert 'id="voiceStatus"' in page.text
        assert "(!blob && !transcript)" in js.text
        assert "const reused = !audio" in js.text
        assert "const data=transcript" in js.text
        assert 'player.addEventListener("error"' in js.text
        assert "sayStatus(active.signal.aborted" in js.text
        assert "media-src" not in c.get("/account/voice/status").headers["content-security-policy"]
        assert "script-src" not in c.get("/account/voice/status").headers["content-security-policy"]


def test_direct_fish_form(tmp_path, monkeypatch):
    import re
    monkeypatch.setenv("GOOGLE_CLIENT_ID","test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET","test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",ORIGIN+"/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS","a@example.com")
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path)
    accounts = AccountAPI(core)
    calls = []
    def user(request):
        if request.cookies.get(SESSION_COOKIE) != "session":
            raise HTTPException(401)
        return {"user_id":UID}
    async def tts(text):
        calls.append(text)
        return sample_wav()
    monkeypatch.setattr(accounts,"_user",user)
    monkeypatch.setattr(cloud_voice,"synthesize",tts)
    route = "/account/voice/fish-test"
    with TestClient(CloudGate(core,TOKEN,accounts=accounts),base_url=ORIGIN) as c:
        assert c.get(route,follow_redirects=False).status_code == 303
        assert c.post(route,data={"csrf":"bad"}).status_code == 401
        c.cookies.set(SESSION_COOKIE,"session")
        page = c.get(route)
        assert page.status_code == 200
        assert "script-src" not in page.headers["content-security-policy"]
        token = re.search(r'name="csrf" value="([a-f0-9]{64})"',page.text).group(1)
        assert c.post(route,data={"csrf":"bad"}).status_code == 403
        assert c.post(route,headers={"Origin":"https://evil.example"},data={"csrf":token}).status_code == 403
        assert c.post(route,headers={"Sec-Fetch-Site":"cross-site"},data={"csrf":token}).status_code == 403
        assert calls == []
        result = c.post(route,headers={"Origin":"null","Sec-Fetch-Site":"same-origin"},data={"csrf":token},follow_redirects=False)
        assert result.status_code == 303
        location = result.headers["location"]
        assert location.startswith(route+"?clip=")
        page = c.get(location)
        assert page.status_code == 200 and "WAV verificado" in page.text
        assert "0.1 segundos" in page.text and "44100 Hz" in page.text
        assert "media-src 'self'" in page.headers["content-security-policy"]
        location = location.replace(route+"?",route+"/audio?")
        result = c.get(location)
        assert result.status_code == 200
        assert result.content == sample_wav()
        assert result.headers["content-type"] == "audio/wav"
        assert result.headers["cache-control"] == "no-store"
        assert result.headers["content-disposition"].startswith("inline")
        assert result.headers["accept-ranges"] == "bytes"
        assert c.head(location).headers["content-length"] == str(len(sample_wav()))
        part = c.get(location,headers={"Range":"bytes=0-1"})
        assert part.status_code == 206 and part.content == b"RI"
        assert part.headers["content-range"] == f"bytes 0-1/{len(sample_wav())}"
        assert c.get(location,headers={"Range":"bytes=-3"}).content == sample_wav()[-3:]
        assert c.get(location,headers={"Range":"bytes=999999-"}).status_code == 416
        c.cookies.clear()
        assert c.get(location).status_code == 401
        c.cookies.set(SESSION_COOKIE,"session")
        assert len(calls) == 1
        assert c.post("/account/voice/tts",headers={"Origin":ORIGIN},json={"text":"Hola"}).status_code == 429


def test_wav_validation():
    info = cloud_voice.wav_info(sample_wav())
    assert info["duration_s"] == 0.1 and info["sample_rate"] == 44100
    for bad in (b"", b"ID3not-wav", sample_wav()[:-4], sample_wav()[:44]+bytes(len(sample_wav())-44)):
        with pytest.raises(HTTPException) as exc:
            cloud_voice.wav_info(bad)
        assert exc.value.status_code == 502

def test_native_device_voice(tmp_path,monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID","test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET","test")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",ORIGIN+"/auth/google/callback")
    monkeypatch.setenv("JARVIS_GOOGLE_ALLOWED_EMAILS","a@example.com")
    core = FastAPI()
    core.state.settings = SimpleNamespace(data_dir=tmp_path)
    accounts = AccountAPI(core)
    def device(request):
        if request.headers.get("authorization") != "Bearer d_"+"a"*43:
            raise HTTPException(401)
        return {"user_id":UID}
    def browser(request):
        if request.cookies.get(SESSION_COOKIE) != "session":
            raise HTTPException(401)
        return {"user_id":UID}
    async def stt(audio,mime):
        assert audio == b"audio" and mime == "audio/mp4"
        return "Hola"
    async def tts(text):
        return sample_wav()
    monkeypatch.setattr(accounts,"_device_user",device)
    monkeypatch.setattr(accounts,"_user",browser)
    monkeypatch.setattr(cloud_voice,"transcribe",stt)
    monkeypatch.setattr(cloud_voice,"synthesize",tts)
    with TestClient(CloudGate(core,TOKEN,accounts=accounts),base_url=ORIGIN) as c:
        auth = {"Authorization":"Bearer d_"+"a"*43}
        for headers in ({},{"Authorization":"Bearer "+TOKEN}):
            assert c.get("/device/voice/status",headers=headers).status_code == 401
            assert c.post("/device/voice/tts",headers=headers,json={"text":"Hola"}).status_code == 401
        c.cookies.set(SESSION_COOKIE,"session")
        assert c.get("/device/voice/status").status_code == 401
        assert c.get("/device/voice/status",headers=auth).json()["user_id"] == UID
        r = c.post("/device/voice/stt",headers={**auth,"Content-Type":"audio/mp4"},content=b"audio")
        assert r.status_code == 200 and r.json()["text"] == "Hola"
        r = c.post("/device/voice/tts",headers=auth,json={"text":"Hola"})
        assert r.status_code == 200 and r.content == sample_wav()
        assert r.headers["content-type"] == "audio/wav"
        assert c.post("/account/voice/tts",headers={"Origin":ORIGIN},json={"text":"Hola"}).status_code == 429
        # Streaming native clients can submit the next fragment before 2 seconds.
        r = c.post("/device/voice/tts",headers=auth,json={"text":"Segundo fragmento"})
        assert r.status_code == 200 and r.content == sample_wav()



def test_native_stt_and_tts_overlap(monkeypatch):
    """Same account may listen and synthesize concurrently; duplicate STT may not."""
    app=FastAPI()
    user={"user_id":UID}
    accounts=SimpleNamespace(app=app,_device_user=lambda request:user)
    cloud_voice.install(accounts)
    monkeypatch.setattr(cloud_voice,"NATIVE_STT_WAIT",0.05)
    monkeypatch.setattr(cloud_voice,"NATIVE_STT_INTERVAL",0)
    async def scenario():
        tts_started=asyncio.Event()
        stt_started=asyncio.Event()
        release=asyncio.Event()
        async def tts(text):
            tts_started.set()
            await release.wait()
            return sample_wav()
        async def stt(audio,mime):
            stt_started.set()
            await release.wait()
            return "Hola"
        monkeypatch.setattr(cloud_voice,"synthesize",tts)
        monkeypatch.setattr(cloud_voice,"transcribe",stt)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=ORIGIN) as client:
            playing=asyncio.create_task(client.post("/device/voice/tts",json={"text":"Hola"}))
            listening=None
            try:
                await asyncio.wait_for(tts_started.wait(),1)
                listening=asyncio.create_task(client.post("/device/voice/stt",headers={"Content-Type":"audio/mp4"},content=b"audio"))
                await asyncio.wait_for(stt_started.wait(),1)
                duplicate=await client.post("/device/voice/stt",headers={"Content-Type":"audio/mp4"},content=b"audio")
                assert duplicate.status_code==429
            finally:
                release.set()
                await playing
                if listening is not None:
                    await listening
            assert playing.result().status_code==200
            assert listening.result().json()["text"]=="Hola"
            fresh=await client.post("/device/voice/stt",headers={"Content-Type":"audio/mp4"},content=b"audio")
            assert fresh.status_code==200
    asyncio.run(scenario())


def test_voice_slot_released_after_failure(monkeypatch):
    app=FastAPI()
    accounts=SimpleNamespace(app=app,_device_user=lambda request:{"user_id":UID})
    cloud_voice.install(accounts)
    monkeypatch.setattr(cloud_voice,"NATIVE_STT_INTERVAL",0)
    async def scenario():
        calls=0
        async def stt(audio,mime):
            nonlocal calls
            calls+=1
            if calls==1:
                raise HTTPException(502,"upstream")
            return "Hola"
        monkeypatch.setattr(cloud_voice,"transcribe",stt)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=ORIGIN) as client:
            for status in (502,200):
                response=await client.post("/device/voice/stt",headers={"Content-Type":"audio/mp4"},content=b"audio")
                assert response.status_code==status
    asyncio.run(scenario())
