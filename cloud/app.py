import os
import secrets
import time
import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="JARVIS Cloud", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)

@app.get("/")
@app.get("/health")
def health():
    return {"service": "jarvis-cloud", "status": "ok", "version": "0.1.0"}

@app.post("/chat")
async def chat(body: ChatRequest, authorization: str = Header(default="")):
    token = os.getenv("JARVIS_API_TOKEN", "")
    key = os.getenv("GROQ_API_KEY", "")
    if not token or not key:
        raise HTTPException(503, "Service not configured")
    if not secrets.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "Unauthorized")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={"model": model, "messages": [
                    {"role": "system", "content": "Eres Yarbis, un asistente personal. Responde en español de forma natural y concisa. No afirmes tener memoria, navegación ni control de dispositivos si no están disponibles."},
                    {"role": "user", "content": body.message}
                ], "max_completion_tokens": 512}
            )
            if response.status_code == 429:
                raise HTTPException(429, "Provider quota exceeded")
            response.raise_for_status()
            data = response.json()
            answer = data["choices"][0]["message"]["content"]
            if not answer:
                raise ValueError("Empty response")
    except httpx.TimeoutException:
        raise HTTPException(504, "Provider timeout")
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        raise HTTPException(502, "Provider unavailable")
    return {"reply": answer, "model": model, "latency_ms": round((time.perf_counter()-start)*1000)}
